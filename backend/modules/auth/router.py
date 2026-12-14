"""FastAPI Router for authentication and authorization workflows (JSON API + Browser Forms)."""

from __future__ import annotations

import pyotp
from database.base import new_uuid, utc_now
from database.models import AuditLog, RefreshToken, Role, User
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from frontend.pages.common import ROLE_DASHBOARD_MAP, templates
from pydantic import ValidationError
from sqlalchemy.orm import Session

from core.config import settings
from core.csrf import ensure_csrf_cookie
from core.database import get_db
from core.dependencies import get_current_user, require_roles
from core.security import (
    create_mfa_pending_token,
    decode_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from modules.auth.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    MFASetupResponse,
    MFAVerifyRequest,
    RefreshTokenRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserBrief,
)
from modules.auth.service import (
    OtpPurpose,
    authenticate_user,
    build_totp_qr_data_uri,
    generate_otp,
    issue_tokens,
    revoke_tokens,
    rotate_refresh_token,
    setup_mfa,
    verify_and_enable_mfa,
    verify_otp,
)
from policy.permissions import enforce_scope, require_ano_contingent

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _is_json_request(request: Request) -> bool:
    ct = request.headers.get("content-type", "").lower()
    return "application/json" in ct or not (
        "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct
    )


def _issue_mfa_pending_cookie(response: Response, user: User) -> None:
    response.delete_cookie("access_token")
    response.delete_cookie("refresh_token")
    token = create_mfa_pending_token(
        subject=str(user.id),
        role=user.role.value if hasattr(user.role, "value") else str(user.role),
    )
    response.set_cookie(
        key="mfa_pending",
        value=token,
        httponly=True,
        secure=not settings.debug,
        samesite="lax",
        max_age=600,
    )


def _resolve_mfa_or_active_user(request: Request, db: Session) -> User:
    pending = request.cookies.get("mfa_pending")
    if pending:
        try:
            payload = decode_token(pending, expected_type="mfa_pending")
            sub = payload.get("sub")
            if sub:
                u = db.query(User).filter(User.id == str(sub), User.is_active.is_(True)).first()
                if u:
                    return u
        except Exception:
            pass

    token = request.cookies.get("access_token")
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth.split(" ", 1)[1].strip()
    if token:
        try:
            payload = decode_token(token, expected_type="access")
            sub = payload.get("sub")
            if sub:
                u = db.query(User).filter(User.id == str(sub), User.is_active.is_(True)).first()
                if u:
                    return u
        except Exception:
            pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication or pending MFA session required",
    )


def _render_auth_template(
    request: Request,
    template_name: str,
    context: dict,
    status_code: int = 200,
    auth_user: User | None = None,
) -> HTMLResponse:
    csrf = ensure_csrf_cookie(request)
    if auth_user is not None:
        role_val = auth_user.role.value if hasattr(auth_user.role, "value") else str(auth_user.role)
        user_ctx = {
            "id": str(auth_user.id),
            "full_name": auth_user.full_name,
            "role": role_val,
            "rank": None,
            "scope_type": role_val,
            "scope_name": auth_user.email,
        }
    else:
        user_ctx = {
            "id": None,
            "full_name": "Guest Visitor",
            "role": "GUEST",
            "rank": None,
            "scope_type": "PUBLIC",
            "scope_name": "Public Portal",
        }
    ctx = {
        "request": request,
        "user": user_ctx,
        "nav_items": [],
        "bell": {"unread_notices": 0, "pending_actions": 0},
        "csrf_token": csrf,
        "current_path": request.url.path,
        "dev_mode": False,
        **context,
    }
    resp = templates.TemplateResponse(
        request=request,
        name=template_name,
        context=ctx,
        status_code=status_code,
    )
    ensure_csrf_cookie(request, resp)
    return resp


@router.post("/login")
async def login(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Authenticate user via JSON payload (API) or HTML form submission (Browser)."""
    ct = request.headers.get("content-type", "").lower()
    if "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct:
        form = dict(await request.form())
        email = str(form.get("email") or "").strip().lower()
        password = str(form.get("password") or "")
        if not email or not password:
            return _render_auth_template(
                request,
                "auth/login.html",
                {"form_email": email, "error_message": "Email and password are required."},
                status_code=422,
            )

        user = db.query(User).filter(User.email == email).first()
        if not user or not verify_password(password, user.password_hash or ""):
            return _render_auth_template(
                request,
                "auth/login.html",
                {"form_email": email, "error_message": "Incorrect email or password."},
                status_code=422,
            )
        if not user.is_active:
            return _render_auth_template(
                request,
                "auth/login.html",
                {"form_email": email, "error_message": "Account is deactivated."},
                status_code=403,
            )
        if needs_rehash(user.password_hash or ""):
            user.password_hash = hash_password(password)
            db.add(user)
            db.commit()

        role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
        requires_mfa = user.mfa_enabled or role_val in {"CO", "ANO"}
        if requires_mfa:
            target = "/mfa/verify" if (user.mfa_enabled and user.totp_secret) else "/mfa/setup"
            redir = RedirectResponse(url=target, status_code=303)
            _issue_mfa_pending_cookie(redir, user)
            ensure_csrf_cookie(request, redir)
            return redir

        target = (
            "/change-password"
            if user.must_change_password
            else ROLE_DASHBOARD_MAP.get(role_val, "/dashboard")
        )
        redir = RedirectResponse(url=target, status_code=303)
        issue_tokens(db, user, response=redir)
        ensure_csrf_cookie(request, redir)
        return redir

    # JSON API flow
    body = await request.json()
    try:
        payload = LoginRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        ) from exc
    user = authenticate_user(
        db,
        email=payload.email,
        password=payload.password,
        mfa_code=payload.mfa_code,
    )
    token_res = issue_tokens(db, user, response=response)
    ensure_csrf_cookie(request, response)
    return token_res


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    request: Request,
    response: Response,
    payload: RefreshTokenRequest | None = None,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Rotate and refresh an existing session using a valid refresh token."""
    token_str = None
    if payload and payload.refresh_token:
        token_str = payload.refresh_token
    elif "refresh_token" in request.cookies:
        token_str = request.cookies.get("refresh_token")

    if not token_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token required",
        )

    return rotate_refresh_token(db, token_str, response=response)


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Logout user, revoke stored refresh token, and clear cookies."""
    ct = request.headers.get("content-type", "").lower()
    is_form = "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct
    token_str = request.cookies.get("refresh_token")

    if not is_form and "application/json" in ct:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("refresh_token"):
                token_str = body["refresh_token"]
        except Exception:
            pass

    if is_form or "text/html" in request.headers.get("accept", ""):
        redir = RedirectResponse(url="/login", status_code=303)
        revoke_tokens(db, token_str, response=redir)
        redir.delete_cookie(key="mfa_pending")
        return redir

    revoke_tokens(db, token_str, response=response)
    response.delete_cookie(key="mfa_pending")
    return {"message": "Successfully logged out"}


@router.post("/change-password", status_code=status.HTTP_200_OK)
async def change_password(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Allow an authenticated user to change their password (JSON or HTML form)."""
    ct = request.headers.get("content-type", "").lower()
    is_form = "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct

    if is_form:
        form = dict(await request.form())
        cur_pw = str(form.get("current_password") or "")
        new_pw = str(form.get("new_password") or "")
        conf_pw = str(form.get("confirm_password") or "")
        if len(new_pw) < 8 or new_pw != conf_pw:
            return _render_auth_template(
                request,
                "auth/change_password.html",
                {"error_message": "Passwords must match and be at least 8 characters."},
                status_code=422,
                auth_user=current_user,
            )
        if not verify_password(cur_pw, current_user.password_hash or ""):
            return _render_auth_template(
                request,
                "auth/change_password.html",
                {"error_message": "Current password is incorrect."},
                status_code=422,
                auth_user=current_user,
            )
        if cur_pw == new_pw:
            return _render_auth_template(
                request,
                "auth/change_password.html",
                {"error_message": "New password must be different from current password."},
                status_code=422,
                auth_user=current_user,
            )
        current_user.password_hash = hash_password(new_pw)
        current_user.must_change_password = False
        db.add(current_user)
        now = utc_now()
        db.query(RefreshToken).filter(
            RefreshToken.user_id == current_user.id, RefreshToken.revoked_at.is_(None)
        ).update({"revoked_at": now})
        db.add(
            AuditLog(
                id=new_uuid(),
                unit_id=current_user.unit_id,
                contingent_id=current_user.contingent_id,
                actor_id=current_user.id,
                action="PASSWORD_CHANGED",
                entity_type="User",
                entity_id=current_user.id,
                after_data={"must_change_password": False},
            )
        )
        db.commit()
        return _render_auth_template(
            request,
            "auth/change_password.html",
            {"success_message": "Password updated successfully."},
            status_code=200,
            auth_user=current_user,
        )

    body = await request.json()
    payload = ChangePasswordRequest.model_validate(body)
    curr_hash = current_user.password_hash or ""
    if not verify_password(payload.current_password, curr_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from current password",
        )

    current_user.password_hash = hash_password(payload.new_password)
    current_user.must_change_password = False
    db.add(current_user)
    now = utc_now()
    db.query(RefreshToken).filter(
        RefreshToken.user_id == current_user.id, RefreshToken.revoked_at.is_(None)
    ).update({"revoked_at": now})
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=current_user.unit_id,
            contingent_id=current_user.contingent_id,
            actor_id=current_user.id,
            action="PASSWORD_CHANGED",
            entity_type="User",
            entity_id=current_user.id,
            after_data={"must_change_password": False},
        )
    )
    db.commit()
    return {"message": "Password updated successfully"}


@router.post("/reset-password", status_code=status.HTTP_200_OK)
@router.post("/reset/{user_id}", status_code=status.HTTP_200_OK)
def reset_password(
    payload: ResetPasswordRequest,
    user_id: str | None = None,
    current_user: User = Depends(require_roles(Role.CO, Role.ANO)),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Administrative password reset initiated by ANO (contingent-scoped) or CO (unit-scoped)."""
    target_id = user_id or (str(payload.user_id) if payload.user_id else None)
    if not target_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="user_id is required",
        )
    target_user = db.query(User).filter(User.id == target_id).first()
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    if not current_user.unit_id or str(target_user.unit_id) != str(current_user.unit_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Cannot reset password for a user outside your unit",
        )

    actor_role = (
        current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role)
    )
    target_role = (
        target_user.role.value if hasattr(target_user.role, "value") else str(target_user.role)
    )
    if actor_role == "ANO":
        require_ano_contingent(
            current_user, "Forbidden: ANO account has no assigned contingent."
        )
        if target_role in {"CO", "ANO"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Forbidden: ANO cannot reset CO or ANO account passwords.",
            )
        target_cp = getattr(target_user, "cadet_profile", None)
        target_contingent_id = (
            (target_cp.contingent_id if target_cp else None) or target_user.contingent_id
        )
        enforce_scope(
            current_user,
            target_unit_id=target_user.unit_id,
            target_contingent_id=target_contingent_id,
        )

    target_user.password_hash = hash_password(payload.new_password)
    target_user.must_change_password = True
    db.add(target_user)
    now = utc_now()
    db.query(RefreshToken).filter(
        RefreshToken.user_id == target_user.id, RefreshToken.revoked_at.is_(None)
    ).update({"revoked_at": now})
    db.add(
        AuditLog(
            id=new_uuid(),
            unit_id=target_user.unit_id,
            contingent_id=target_user.contingent_id,
            actor_id=current_user.id,
            action="PASSWORD_RESET_BY_ADMIN",
            entity_type="User",
            entity_id=target_user.id,
            after_data={"target_email": target_user.email, "must_change_password": True},
            reason=f"Administrative password reset for {target_user.email}",
        )
    )
    db.commit()
    return {"message": f"Password reset successfully for user {target_user.email}"}


@router.post("/mfa/setup", response_model=MFASetupResponse)
@router.get("/mfa/setup", response_model=MFASetupResponse)
def mfa_setup(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MFASetupResponse:
    """Generate TOTP secret and QR code for MFA enrollment."""
    return setup_mfa(db, current_user)


@router.post("/mfa/setup/confirm")
async def mfa_setup_confirm(
    request: Request,
    db: Session = Depends(get_db),
):
    """Confirm TOTP MFA enrollment from browser form and issue session cookies if pending."""
    user = _resolve_mfa_or_active_user(request, db)
    form = dict(await request.form())
    code = str(form.get("code") or "").strip()
    try:
        verify_and_enable_mfa(db, user, code)
    except HTTPException as exc:
        qr_data_uri = (
            build_totp_qr_data_uri(user.email, user.totp_secret)[1]
            if user.totp_secret
            else ""
        )
        return _render_auth_template(
            request,
            "auth/mfa_setup.html",
            {
                "secret_key": user.totp_secret,
                "qr_data_uri": qr_data_uri,
                "error_message": exc.detail,
            },
            status_code=422,
        )

    role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
    target = (
        "/change-password"
        if user.must_change_password
        else ROLE_DASHBOARD_MAP.get(role_val, "/dashboard")
    )
    redir = RedirectResponse(url=target, status_code=303)
    issue_tokens(db, user, response=redir)
    redir.delete_cookie("mfa_pending")
    ensure_csrf_cookie(request, redir)
    return redir


@router.post("/mfa/verify", status_code=status.HTTP_200_OK)
async def mfa_verify(
    request: Request,
    db: Session = Depends(get_db),
):
    """Verify TOTP or email OTP code (JSON API or browser form)."""
    ct = request.headers.get("content-type", "").lower()
    is_form = "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct

    if is_form:
        user = _resolve_mfa_or_active_user(request, db)
        form = dict(await request.form())
        code = str(form.get("code") or "").strip()
        method = str(form.get("method") or "totp").strip().lower()
        try:
            if method == "email":
                verify_otp(db, user, OtpPurpose.EMAIL_MFA, code)
            else:
                if not user.totp_secret:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Authenticator MFA not configured.",
                    )
                totp = pyotp.TOTP(user.totp_secret)
                if not totp.verify(code, valid_window=1):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid 6-digit authenticator code.",
                    )
                if not user.mfa_enabled:
                    user.mfa_enabled = True
                    db.add(user)
                    db.commit()
        except HTTPException as exc:
            return _render_auth_template(
                request,
                "auth/mfa_verify.html",
                {"active_method": method, "error_message": str(exc.detail)},
                status_code=422,
            )

        role_val = user.role.value if hasattr(user.role, "value") else str(user.role)
        target = (
            "/change-password"
            if user.must_change_password
            else ROLE_DASHBOARD_MAP.get(role_val, "/dashboard")
        )
        redir = RedirectResponse(url=target, status_code=303)
        issue_tokens(db, user, response=redir)
        redir.delete_cookie("mfa_pending")
        ensure_csrf_cookie(request, redir)
        return redir

    # JSON API flow
    user = _resolve_mfa_or_active_user(request, db)
    body = await request.json()
    payload = MFAVerifyRequest.model_validate(body)
    verify_and_enable_mfa(db, user, payload.code or "")
    return {"message": "MFA has been successfully activated"}


@router.post("/mfa/email-otp")
def mfa_email_otp(
    request: Request,
    db: Session = Depends(get_db),
):
    """Generate and persist a 10-minute email OTP in OtpCode table."""
    user = _resolve_mfa_or_active_user(request, db)
    generate_otp(db, user, OtpPurpose.EMAIL_MFA)
    if request.headers.get("hx-request", "").lower() == "true":
        return HTMLResponse(
            '<span class="text-emerald-600 dark:text-emerald-400 font-medium">'
            "One-time 6-digit code dispatched to your registered email (valid 10 min)."
            "</span>"
        )
    return {"message": "One-time code generated and dispatched."}


@router.get("/me", response_model=UserBrief)
def get_current_user_profile(
    current_user: User = Depends(get_current_user),
) -> UserBrief:
    """Retrieve authenticated user's profile and active session scope."""
    return UserBrief.model_validate(current_user)
