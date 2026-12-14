"""Authentication service implementing shared database models, token rotation, and OTP rules."""

import base64
import enum
import hashlib
import io
import secrets
from datetime import datetime, timedelta, timezone

import pyotp
import qrcode
from database.base import new_uuid, utc_now
from database.models import AuditLog, OtpCode, RefreshToken, Role, User
from fastapi import HTTPException, Response, status
from sqlalchemy.orm import Session

from core.config import settings
from core.security import (
    TOKEN_TYPE_REFRESH,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from modules.auth.schemas import MFASetupResponse, TokenResponse, UserBrief


class OtpPurpose(str, enum.Enum):
    """Agreed OTP purposes for authentication and recovery."""

    EMAIL_MFA = "mfa_email"
    PASSWORD_RESET = "password_reset"


def hash_token_or_code(value: str) -> str:
    """Compute SHA-256 hash of a token string or OTP code."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_otp_purpose(purpose: OtpPurpose | str) -> str:
    """Normalize OTP purpose to contract-standard string."""
    if hasattr(purpose, "value"):
        val = purpose.value
    else:
        val = str(purpose)
    if val == "EMAIL_MFA":
        return "mfa_email"
    if val == "PASSWORD_RESET":
        return "password_reset"
    return val


def authenticate_user(
    db: Session,
    email: str,
    password: str,
    mfa_code: str | None = None,
) -> User:
    """Verify user credentials, Argon2/PBKDF2 password hash, and TOTP MFA if enabled."""
    clean_email = email.strip().lower() if email else ""
    user = db.query(User).filter(User.email == clean_email).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    current_hash = user.password_hash or ""
    if not verify_password(password, current_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )

    # Rehash password if algorithm parameters updated or upgrading from PBKDF2 seed hash
    if needs_rehash(current_hash):
        user.password_hash = hash_password(password)
        db.add(user)
        db.commit()

    # Mandatory MFA for CO and ANO, or any user with MFA enabled
    requires_mfa = user.mfa_enabled or user.role in (Role.CO, Role.ANO)
    if requires_mfa:
        if not user.mfa_enabled or not user.totp_secret:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="MFA enrollment required before login. Complete TOTP setup via /mfa/setup.",
            )
        if not mfa_code or not str(mfa_code).strip():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="MFA code required for this account",
            )
        totp = pyotp.TOTP(user.totp_secret)
        if not totp.verify(str(mfa_code).strip(), valid_window=1):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid MFA code",
            )

    return user


def issue_tokens(
    db: Session,
    user: User,
    response: Response | None = None,
    replaced_token_id: str | None = None,
    family_id: str | None = None,
) -> TokenResponse:
    """Generate access and refresh tokens, store refresh session, and set cookies."""
    cadet_profile = getattr(user, "cadet_profile", None)
    squad_id = getattr(cadet_profile, "squad_id", None)
    scopes = {
        "unit_id": str(user.unit_id) if user.unit_id else None,
        "squad_id": str(squad_id) if squad_id else None,
    }
    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    access_token = create_access_token(
        subject=str(user.id),
        role=role_val,
        scopes=scopes,
    )
    refresh_token = create_refresh_token(subject=str(user.id))

    # Decode refresh token to get exp
    payload = decode_token(refresh_token, expected_type=TOKEN_TYPE_REFRESH)
    exp_ts = payload["exp"]
    expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc)

    # Store hashed refresh token in database with family_id for rotation reuse tracking
    token_hash = hash_token_or_code(refresh_token)
    stored_token = RefreshToken(
        id=new_uuid(),
        unit_id=user.unit_id,
        contingent_id=user.contingent_id,
        user_id=user.id,
        token_hash=token_hash,
        family_id=family_id or new_uuid(),
        expires_at=expires_at,
        revoked_at=None,
        replaced_by_token_id=None,
    )
    db.add(stored_token)
    db.flush()

    # Link previous token if this was a rotation
    if replaced_token_id:
        old_token = db.query(RefreshToken).filter(RefreshToken.id == replaced_token_id).first()
        if old_token:
            old_token.replaced_by_token_id = stored_token.id
            old_token.revoked_at = utc_now()
            db.add(old_token)
            db.flush()

    db.commit()

    # Set HTTP-only secure cookies if response object is provided
    if response:
        is_secure = not settings.debug
        response.set_cookie(
            key="access_token",
            value=access_token,
            httponly=True,
            secure=is_secure,
            samesite="lax",
            max_age=settings.access_token_expire_minutes * 60,
        )
        response.set_cookie(
            key="refresh_token",
            value=refresh_token,
            httponly=True,
            secure=is_secure,
            samesite="lax",
            max_age=settings.refresh_token_expire_days * 86400,
        )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        user=UserBrief.model_validate(user),
    )


def rotate_refresh_token(
    db: Session,
    refresh_token: str,
    response: Response | None = None,
) -> TokenResponse:
    """Validate old refresh token, revoke it, and issue a fresh pair (with reuse detection)."""
    if not refresh_token or not isinstance(refresh_token, str) or not refresh_token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    clean_token = refresh_token.strip()
    try:
        payload = decode_token(clean_token, expected_type=TOKEN_TYPE_REFRESH)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        ) from exc

    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed refresh token",
        )

    token_hash = hash_token_or_code(clean_token)
    token_record = db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()

    now = utc_now()
    if not token_record or token_record.revoked_at is not None:
        # Reuse detection: an already-revoked or non-existent token was submitted!
        # Invalidate all active tokens in the family as a security measure.
        if token_record and token_record.family_id:
            db.query(RefreshToken).filter(
                RefreshToken.family_id == token_record.family_id,
                RefreshToken.revoked_at.is_(None),
            ).update({"revoked_at": now})
        else:
            db.query(RefreshToken).filter(
                RefreshToken.user_id == str(sub),
                RefreshToken.revoked_at.is_(None),
            ).update({"revoked_at": now})
        db.commit()  # CRITICAL: Persist revocation even though 401 is raised!
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Revoked refresh token presented. Security alert: session terminated.",
        )

    # Check expiration
    rec_exp = token_record.expires_at
    if rec_exp.tzinfo is None:
        rec_exp = rec_exp.replace(tzinfo=timezone.utc)
    if now > rec_exp:
        token_record.revoked_at = now
        db.add(token_record)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired",
        )

    token_record.revoked_at = now
    db.add(token_record)
    db.flush()

    user = db.query(User).filter(User.id == str(sub)).first()
    if not user or not user.is_active:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer active",
        )

    fam_id = token_record.family_id or new_uuid()
    return issue_tokens(
        db, user, response=response, replaced_token_id=token_record.id, family_id=fam_id
    )


def revoke_tokens(
    db: Session,
    refresh_token: str | None = None,
    response: Response | None = None,
) -> None:
    """Revoke refresh token session and clear authentication cookies."""
    if refresh_token and isinstance(refresh_token, str) and refresh_token.strip():
        try:
            token_hash = hash_token_or_code(refresh_token.strip())
            token_record = (
                db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()
            )
            if token_record and token_record.revoked_at is None:
                token_record.revoked_at = utc_now()
                db.add(token_record)
                db.commit()
        except Exception:
            db.rollback()

    if response:
        response.delete_cookie(key="access_token")
        response.delete_cookie(key="refresh_token")


# =========================================================================
# Finalized OTP Service Rules (EMAIL_MFA & PASSWORD_RESET)
# =========================================================================


def generate_otp(
    db: Session,
    user: User,
    purpose: OtpPurpose | str,
) -> str:
    """Generate a single-use 6-digit OTP adhering to finalized requirements:

    - 10 minutes expiration per shared contract.
    - Invalidates any previous active OTP for the same user and purpose.
    - Stores SHA-256 hash of the OTP code in database.
    - Returns the plaintext code to be delivered to the user.
    """
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )
    purpose_str = normalize_otp_purpose(purpose)
    now = utc_now()

    # Rule: Issuing a new OTP invalidates the previous active OTP for the same user and purpose
    db.query(OtpCode).filter(
        OtpCode.user_id == user.id,
        OtpCode.purpose == purpose_str,
        OtpCode.consumed_at.is_(None),
    ).update({"consumed_at": now})

    # Generate 6-digit secure numerical OTP
    code = f"{secrets.randbelow(1_000_000):06d}"
    code_hash = hash_token_or_code(code)
    # Per contract: 10 minutes expiry
    expires_at = now + timedelta(minutes=10)

    otp_record = OtpCode(
        id=new_uuid(),
        user_id=user.id,
        unit_id=user.unit_id,
        contingent_id=user.contingent_id,
        code_hash=code_hash,
        purpose=purpose_str,
        expires_at=expires_at,
        consumed_at=None,
        attempt_count=0,
    )
    db.add(otp_record)
    db.commit()

    return code


def verify_otp(
    db: Session,
    user: User,
    purpose: OtpPurpose | str,
    code: str,
) -> bool:
    """Verify an OTP adhering to finalized verification rules:

    - Maximum 5 attempts per OTP.
    - Invalidate OTP after 5 failed attempts.
    - Expiration: 10 minutes.
    - Single-use verification.
    - Reject expired or consumed OTPs.
    """
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )
    if not code or not isinstance(code, str) or not code.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OTP code format",
        )

    clean_code = code.strip()
    purpose_str = normalize_otp_purpose(purpose)
    now = utc_now()

    otp_record = (
        db.query(OtpCode)
        .filter(
            OtpCode.user_id == user.id,
            OtpCode.purpose == purpose_str,
            OtpCode.consumed_at.is_(None),
        )
        .order_by(OtpCode.created_at.desc())
        .first()
    )

    if not otp_record:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active OTP found. Please request a new OTP.",
        )

    # Check expiration
    rec_exp = otp_record.expires_at
    if rec_exp.tzinfo is None:
        rec_exp = rec_exp.replace(tzinfo=timezone.utc)

    if now > rec_exp:
        otp_record.consumed_at = now
        db.add(otp_record)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OTP has expired. Please request a new OTP.",
        )

    # Check 5-attempt limit
    if otp_record.attempt_count >= 5:
        otp_record.consumed_at = now
        db.add(otp_record)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Maximum verification attempts exceeded. Please request a new OTP.",
        )

    # Increment attempt count
    otp_record.attempt_count += 1
    input_hash = hash_token_or_code(clean_code)

    if input_hash != otp_record.code_hash:
        if otp_record.attempt_count >= 5:
            otp_record.consumed_at = now
        db.add(otp_record)
        db.commit()  # CRITICAL: Persist failed attempt even on 400 error!
        remaining = max(0, 5 - otp_record.attempt_count)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid OTP code. {remaining} attempt(s) remaining.",
        )

    # Single-use enforcement: mark as consumed
    otp_record.consumed_at = now
    db.add(otp_record)
    db.commit()
    return True


# =========================================================================
# PyOTP TOTP MFA (Authenticator app)
# =========================================================================


def build_totp_qr_data_uri(email: str, secret: str) -> tuple[str, str]:
    """Return (provisioning_uri, data_uri) for an existing TOTP secret."""
    totp = pyotp.TOTP(secret)
    provisioning_uri = totp.provisioning_uri(
        name=email,
        issuer_name="Cadence NCC Platform",
    )

    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=8,
        border=2,
    )
    qr.add_data(provisioning_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    b64_qr = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return provisioning_uri, f"data:image/png;base64,{b64_qr}"


def setup_mfa(db: Session, user: User) -> MFASetupResponse:
    """Generate a TOTP secret and QR code for MFA enrollment (cannot overwrite active MFA)."""
    if user.mfa_enabled and user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="MFA is already enabled for this account",
        )

    secret = user.totp_secret or pyotp.random_base32()
    if not user.totp_secret:
        user.totp_secret = secret
        db.add(user)
        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=user.unit_id,
                contingent_id=user.contingent_id,
                actor_id=user.id,
                action="MFA_SETUP_INITIATED",
                entity_type="User",
                entity_id=user.id,
            )
        )
        db.commit()

    provisioning_uri, qr_data_uri = build_totp_qr_data_uri(user.email, secret)

    return MFASetupResponse(
        secret=secret,
        provisioning_uri=provisioning_uri,
        qr_code_data_uri=qr_data_uri,
    )


def verify_and_enable_mfa(db: Session, user: User, code: str) -> bool:
    """Verify code and officially activate MFA on the user account."""
    if not code or not isinstance(code, str) or not code.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid MFA verification code",
        )
    clean_code = code.strip()
    if not user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="MFA setup has not been initiated for this account",
        )

    totp = pyotp.TOTP(user.totp_secret)
    if not totp.verify(clean_code, valid_window=1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid MFA verification code",
        )

    was_enabled = bool(user.mfa_enabled)
    user.mfa_enabled = True
    db.add(user)
    if not was_enabled:
        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=user.unit_id,
                contingent_id=user.contingent_id,
                actor_id=user.id,
                action="MFA_ENABLED",
                entity_type="User",
                entity_id=user.id,
            )
        )
    db.commit()
    return True
