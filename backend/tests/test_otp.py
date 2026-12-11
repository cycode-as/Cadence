"""Unit and integration tests for finalized OTP rules and verification logic."""

from datetime import timedelta

import pytest
from database.base import utc_now
from database.models import OtpCode
from fastapi import HTTPException

from modules.auth.service import OtpPurpose, generate_otp, verify_otp


def test_otp_generation_and_verification(seed_data, db_session):
    user = seed_data["cadet1"]
    otp_code = generate_otp(db_session, user, OtpPurpose.EMAIL_MFA)

    assert len(otp_code) == 6
    assert otp_code.isdigit()

    # Verify code is hashed in database, not stored plaintext
    record = (
        db_session.query(OtpCode)
        .filter(OtpCode.user_id == user.id, OtpCode.purpose == "mfa_email")
        .first()
    )
    assert record is not None
    assert record.code_hash != otp_code
    assert record.attempt_count == 0
    assert record.consumed_at is None

    # Verify OTP successfully
    assert verify_otp(db_session, user, OtpPurpose.EMAIL_MFA, otp_code) is True

    # Single-use enforcement: record should now be consumed
    db_session.refresh(record)
    assert record.consumed_at is not None

    # Subsequent verification must fail (single-use)
    with pytest.raises(HTTPException, match="No active OTP found"):
        verify_otp(db_session, user, OtpPurpose.EMAIL_MFA, otp_code)


def test_otp_five_attempt_limit_and_persisted_attempts(seed_data, db_session):
    user = seed_data["cadet1"]
    otp_code = generate_otp(db_session, user, OtpPurpose.PASSWORD_RESET)

    record = (
        db_session.query(OtpCode)
        .filter(OtpCode.user_id == user.id, OtpCode.purpose == "password_reset")
        .first()
    )

    # Attempts 1 through 4 fail with attempts remaining
    for i in range(1, 5):
        with pytest.raises(HTTPException, match="attempt\\(s\\) remaining"):
            verify_otp(db_session, user, OtpPurpose.PASSWORD_RESET, "000000")
        db_session.refresh(record)
        assert record.attempt_count == i

    # 5th attempt fails and invalidates the OTP
    with pytest.raises(HTTPException, match="attempt\\(s\\) remaining"):
        verify_otp(db_session, user, OtpPurpose.PASSWORD_RESET, "000000")

    db_session.refresh(record)
    assert record.attempt_count == 5
    assert record.consumed_at is not None

    # 6th attempt reports maximum verification attempts exceeded or no active OTP
    with pytest.raises(HTTPException, match="Maximum verification attempts exceeded|No active OTP"):
        verify_otp(db_session, user, OtpPurpose.PASSWORD_RESET, otp_code)


def test_otp_expiration(seed_data, db_session):
    user = seed_data["cadet1"]
    otp_code = generate_otp(db_session, user, OtpPurpose.EMAIL_MFA)

    record = (
        db_session.query(OtpCode)
        .filter(OtpCode.user_id == user.id, OtpCode.purpose == "mfa_email")
        .first()
    )
    # Simulate expired OTP
    record.expires_at = utc_now() - timedelta(minutes=1)
    db_session.add(record)
    db_session.commit()

    with pytest.raises(HTTPException, match="OTP has expired"):
        verify_otp(db_session, user, OtpPurpose.EMAIL_MFA, otp_code)


def test_previous_otp_invalidation(seed_data, db_session):
    user = seed_data["cadet1"]

    # Issue first OTP
    first_otp = generate_otp(db_session, user, OtpPurpose.PASSWORD_RESET)

    # Issue second OTP for same user and purpose
    second_otp = generate_otp(db_session, user, OtpPurpose.PASSWORD_RESET)

    assert first_otp != second_otp

    # Attempting to use the first OTP must fail because it was invalidated
    with pytest.raises(HTTPException, match="Invalid OTP code"):
        verify_otp(db_session, user, OtpPurpose.PASSWORD_RESET, first_otp)

    # Second OTP succeeds
    assert verify_otp(db_session, user, OtpPurpose.PASSWORD_RESET, second_otp) is True
