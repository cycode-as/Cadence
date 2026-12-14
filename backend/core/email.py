"""Email delivery helper placeholder for CADENCE.

Limitation:
    Outbound SMTP/email transport is intentionally not wired yet.
    ``POST /auth/mfa/email-otp`` persists hashed one-time codes in the ``OtpCode``
    table via ``modules.auth.service.generate_otp``, and ``verify_otp`` validates
    codes against those stored hashes, but no external email message is dispatched
    from this module until an SMTP provider integration is configured.
"""
