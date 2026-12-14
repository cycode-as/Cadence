"""CSRF protection helpers and middleware for browser cookie-authenticated requests."""

from __future__ import annotations

import hmac
import json
import secrets
from urllib.parse import parse_qs

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def _is_https_request(request: Request) -> bool:
    """Return True if the client connection is HTTPS (direct or via TLS-terminating proxy)."""
    if request.url.scheme == "https":
        return True
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    first_proto = forwarded_proto.split(",")[0].strip().lower()
    return first_proto == "https"


def ensure_csrf_cookie(request: Request, response: Response | None = None) -> str:
    """Return existing CSRF token from cookie/request state or generate a fresh token."""
    existing = request.cookies.get(CSRF_COOKIE_NAME)
    if existing and len(existing) >= 16:
        token = existing
    else:
        state_token = getattr(request.state, "csrf_token", None)
        if isinstance(state_token, str) and len(state_token) >= 16:
            token = state_token
        else:
            token = secrets.token_urlsafe(32)
            request.state.csrf_token = token

    if response is not None:
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=token,
            httponly=False,
            secure=_is_https_request(request),
            samesite="lax",
            path="/",
        )
    return token


def _extract_submitted_csrf(request: Request, body_bytes: bytes) -> str | None:
    header_val = request.headers.get(CSRF_HEADER_NAME)
    if header_val:
        return header_val.strip()

    content_type = request.headers.get("content-type", "").lower()
    if "application/x-www-form-urlencoded" in content_type and body_bytes:
        parsed = parse_qs(body_bytes.decode("utf-8", errors="ignore"))
        vals = parsed.get("csrf_token")
        if vals:
            return vals[0].strip()
    elif "multipart/form-data" in content_type and body_bytes:
        marker = b'name="csrf_token"'
        idx = body_bytes.find(marker)
        if idx != -1:
            tail = body_bytes[idx + len(marker) :]
            sep = tail.find(b"\r\n\r\n")
            if sep != -1:
                val_part = tail[sep + 4 :]
                end = val_part.find(b"\r\n")
                if end != -1:
                    return val_part[:end].decode("utf-8", errors="ignore").strip()
    return None


class CSRFMiddleware(BaseHTTPMiddleware):
    """Enforce CSRF token checks on cookie-authenticated state-changing requests.

    Requests authenticating via Bearer Authorization header (API clients / test suites)
    are exempt from cookie CSRF checks, while browser cookie sessions require a matching
    X-CSRF-Token header or csrf_token form field.
    """

    async def dispatch(self, request: Request, call_next):
        if request.method in SAFE_METHODS:
            return await call_next(request)

        # Bearer-authenticated API callers do not rely on browser cookies
        if request.headers.get("authorization", "").lower().startswith("bearer "):
            return await call_next(request)

        has_auth_cookie = bool(
            request.cookies.get("access_token")
            or request.cookies.get("refresh_token")
            or request.cookies.get("mfa_pending")
        )
        cookie_csrf = request.cookies.get(CSRF_COOKIE_NAME)

        # Require CSRF whenever an auth cookie is active, or on browser form auth posts
        # that carry a csrf_token cookie.
        content_type = request.headers.get("content-type", "").lower()
        is_form_submission = (
            "application/x-www-form-urlencoded" in content_type
            or "multipart/form-data" in content_type
        )
        requires_check = has_auth_cookie or (
            bool(cookie_csrf)
            and (is_form_submission or request.headers.get("hx-request") == "true")
        )

        if requires_check:
            body_bytes = await request.body()

            async def _receive():
                return {"type": "http.request", "body": body_bytes, "more_body": False}

            request._receive = _receive  # Preserve body for downstream handlers

            # JSON API calls sending explicit non-empty token payloads (mobile/test clients)
            # do not rely on cookie auth; cookie-only refresh/logout still enforce CSRF.
            has_explicit_refresh_token = False
            if (
                "application/json" in content_type
                and request.headers.get("hx-request") != "true"
                and request.url.path in {"/auth/refresh", "/auth/logout"}
                and body_bytes
            ):
                try:
                    parsed_body = json.loads(body_bytes.decode("utf-8", errors="ignore"))
                    has_explicit_refresh_token = isinstance(parsed_body, dict) and bool(
                        str(parsed_body.get("refresh_token") or "").strip()
                    )
                except Exception:
                    has_explicit_refresh_token = False

            if (
                "application/json" in content_type
                and request.headers.get("hx-request") != "true"
                and (request.url.path == "/auth/login" or has_explicit_refresh_token)
            ):
                return await call_next(request)

            submitted = _extract_submitted_csrf(request, body_bytes)

            if not cookie_csrf or not submitted or not hmac.compare_digest(cookie_csrf, submitted):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={
                        "error": {
                            "code": "FORBIDDEN",
                            "message": "Invalid or missing CSRF token.",
                            "details": {},
                        },
                        "detail": "Invalid or missing CSRF token.",
                    },
                )

        return await call_next(request)
