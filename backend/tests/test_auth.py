"""Integration tests for authentication endpoints."""

import base64
import hashlib

import pyotp

from core.security import verify_password
from tests.conftest import auth_headers_for


def test_login_success(client, seed_data):
    response = client.post(
        "/auth/login",
        json={"email": "cadet1@cadence.ncc", "password": "CadencePass123!"},
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == "cadet1@cadence.ncc"
    assert data["user"]["role"] in ("Cadet", "CADET")


def test_login_invalid_password(client, seed_data):
    response = client.post(
        "/auth/login",
        json={"email": "cadet1@cadence.ncc", "password": "WrongPassword!"},
    )
    assert response.status_code == 401
    assert "Incorrect email or password" in response.json()["detail"]


def test_get_current_user_profile(client, seed_data):
    cadet1 = seed_data["cadet1"]
    headers = auth_headers_for(cadet1)

    response = client.get("/auth/me", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == str(cadet1.id)
    assert data["email"] == cadet1.email
    assert data["full_name"] == cadet1.full_name


def test_get_current_user_unauthorized(client):
    response = client.get("/auth/me")
    assert response.status_code == 401


def test_refresh_token_rotation(client, seed_data):
    # Step 1: Login to get initial tokens
    login_res = client.post(
        "/auth/login",
        json={"email": "cadet1@cadence.ncc", "password": "CadencePass123!"},
    )
    assert login_res.status_code == 200
    initial_refresh = login_res.json()["refresh_token"]

    # Step 2: Use refresh token to rotate
    refresh_res = client.post(
        "/auth/refresh",
        json={"refresh_token": initial_refresh},
    )
    assert refresh_res.status_code == 200
    rotated_data = refresh_res.json()
    new_refresh = rotated_data["refresh_token"]
    assert new_refresh != initial_refresh

    # Step 3: Replaying the old refresh token must be rejected (revoked)
    replay_res = client.post(
        "/auth/refresh",
        json={"refresh_token": initial_refresh},
    )
    assert replay_res.status_code == 401


def test_logout(client, seed_data):
    login_res = client.post(
        "/auth/login",
        json={"email": "cadet1@cadence.ncc", "password": "CadencePass123!"},
    )
    refresh_token = login_res.json()["refresh_token"]

    logout_res = client.post(
        "/auth/logout",
        json={"refresh_token": refresh_token},
    )
    assert logout_res.status_code == 200
    assert logout_res.json()["message"] == "Successfully logged out"

    # Refreshing with the logged out token must fail
    refresh_res = client.post(
        "/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refresh_res.status_code == 401


def test_change_password(client, seed_data, db_session):
    cadet1 = seed_data["cadet1"]
    headers = auth_headers_for(cadet1)

    response = client.post(
        "/auth/change-password",
        json={
            "current_password": "CadencePass123!",
            "new_password": "NewSecretPassword987!",
        },
        headers=headers,
    )
    assert response.status_code == 200

    # Verify password updated in database
    db_session.refresh(cadet1)
    assert verify_password("NewSecretPassword987!", cadet1.password_hash) is True


def test_ano_reset_password(client, seed_data, db_session):
    ano = seed_data["ano"]
    cadet1 = seed_data["cadet1"]
    ano_headers = auth_headers_for(ano)

    response = client.post(
        "/auth/reset-password",
        json={
            "user_id": str(cadet1.id),
            "new_password": "AdminResetPassword456!",
        },
        headers=ano_headers,
    )
    assert response.status_code == 200

    # Verify cadet's password is reset and must_change_password is True
    db_session.refresh(cadet1)
    assert verify_password("AdminResetPassword456!", cadet1.password_hash) is True
    assert cadet1.must_change_password is True


def test_cadet_cannot_reset_password(client, seed_data):
    cadet1 = seed_data["cadet1"]
    cadet2 = seed_data["cadet2"]
    cadet_headers = auth_headers_for(cadet1)

    response = client.post(
        "/auth/reset-password",
        json={
            "user_id": str(cadet2.id),
            "new_password": "UnauthorizedReset!",
        },
        headers=cadet_headers,
    )
    assert response.status_code == 403


def test_mfa_flow(client, seed_data, db_session):
    cadet1 = seed_data["cadet1"]
    headers = auth_headers_for(cadet1)

    # 1. Initiate MFA setup
    setup_res = client.post("/auth/mfa/setup", headers=headers)
    assert setup_res.status_code == 200
    setup_data = setup_res.json()
    secret = setup_data["secret"]
    assert "qr_code_data_uri" in setup_data
    assert setup_data["qr_code_data_uri"].startswith("data:image/png;base64,")

    # 2. Verify with valid TOTP code
    totp = pyotp.TOTP(secret)
    valid_code = totp.now()

    verify_res = client.post(
        "/auth/mfa/verify",
        json={"code": valid_code},
        headers=headers,
    )
    assert verify_res.status_code == 200

    # 3. Next login without MFA code must be blocked
    login_no_mfa = client.post(
        "/auth/login",
        json={"email": "cadet1@cadence.ncc", "password": "CadencePass123!"},
    )
    assert login_no_mfa.status_code == 403

    # 4. Next login with valid MFA code succeeds
    fresh_code = totp.now()
    login_with_mfa = client.post(
        "/auth/login",
        json={
            "email": "cadet1@cadence.ncc",
            "password": "CadencePass123!",
            "mfa_code": fresh_code,
        },
    )
    assert login_with_mfa.status_code == 200
    assert "access_token" in login_with_mfa.json()


def test_pbkdf2_login_and_upgrade_to_argon2(client, seed_data, db_session):
    """Verify Member 3 PBKDF2 seed hash login works and upgrades to Argon2id."""
    cadet2 = seed_data["cadet2"]
    salt = b"test_salt_pbkdf2"
    dk = hashlib.pbkdf2_hmac("sha256", b"SeedPbkdf2Pass123!", salt, 600000)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    pbkdf2_hash = f"$pbkdf2-sha256$600000${salt_b64}${dk_b64}"

    cadet2.password_hash = pbkdf2_hash
    db_session.add(cadet2)
    db_session.commit()

    # Login with PBKDF2 password
    res = client.post(
        "/auth/login",
        json={"email": "cadet2@cadence.ncc", "password": "SeedPbkdf2Pass123!"},
    )
    assert res.status_code == 200
    assert "access_token" in res.json()

    # Check that the hash in the DB was upgraded to Argon2id
    db_session.refresh(cadet2)
    assert cadet2.password_hash.startswith("$argon2id$")
    assert verify_password("SeedPbkdf2Pass123!", cadet2.password_hash) is True


def test_token_family_reuse_detection_and_persisted_revocation(client, seed_data, db_session):
    """Verify reuse of a revoked token invalidates the whole family and persists."""
    from database.models import RefreshToken

    # 1. Login to get token A
    login_res = client.post(
        "/auth/login",
        json={"email": "cadet1@cadence.ncc", "password": "CadencePass123!"},
    )
    token_a = login_res.json()["refresh_token"]

    # 2. Rotate token A -> get token B
    rot1 = client.post("/auth/refresh", json={"refresh_token": token_a})
    assert rot1.status_code == 200
    token_b = rot1.json()["refresh_token"]

    # 3. Rotate token B -> get token C
    rot2 = client.post("/auth/refresh", json={"refresh_token": token_b})
    assert rot2.status_code == 200
    token_c = rot2.json()["refresh_token"]

    # 4. Attacker attempts to replay old token A (reuse detection!)
    reuse_res = client.post("/auth/refresh", json={"refresh_token": token_a})
    assert reuse_res.status_code == 401

    # 5. Token C (legitimate latest token) MUST now also fail because family was revoked
    res_c = client.post("/auth/refresh", json={"refresh_token": token_c})
    assert res_c.status_code == 401

    # 6. Verify in DB that all tokens in family are marked revoked
    user_id_str = str(seed_data["cadet1"].id)
    tokens = db_session.query(RefreshToken).filter(RefreshToken.user_id == user_id_str).all()
    for t in tokens:
        assert t.revoked_at is not None
