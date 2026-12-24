import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

import src.auth as auth

SUPABASE_URL = "https://demo.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
USER_ID = "7890155d-157b-47e4-abf3-556e2135224f"

PROJECT_KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


@pytest.fixture(autouse=True)
def project_keys(monkeypatch):
    """Pretends the project's JWKS endpoint serves PROJECT_KEY's public key."""
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    fake_client = SimpleNamespace(
        get_signing_key_from_jwt=lambda token: SimpleNamespace(key=PROJECT_KEY.public_key())
    )
    monkeypatch.setattr(auth, "_jwks_client", lambda: fake_client)


def make_token(key=PROJECT_KEY, **overrides):
    claims = {
        "sub": USER_ID,
        "aud": "authenticated",
        "iss": ISSUER,
        "role": "authenticated",
        "exp": int(time.time()) + 3600,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="ES256")


def assert_rejected(token, status=401):
    with pytest.raises(HTTPException) as exc:
        auth.verify_token(token)
    assert exc.value.status_code == status


def test_valid_token_returns_user_id():
    assert auth.verify_token(make_token()) == USER_ID


def test_expired_token_rejected():
    assert_rejected(make_token(exp=int(time.time()) - 10))


def test_token_signed_by_another_key_rejected():
    assert_rejected(make_token(key=OTHER_KEY))


def test_wrong_audience_rejected():
    # e.g. an anon-role token
    assert_rejected(make_token(aud="anon"))


def test_other_project_issuer_rejected():
    assert_rejected(make_token(iss="https://other.supabase.co/auth/v1"))


def test_token_without_subject_rejected():
    assert_rejected(make_token(sub=None))


def test_hs256_token_rejected():
    token = jwt.encode(
        {"sub": USER_ID, "aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 3600},
        "x" * 32,
        algorithm="HS256",
    )
    assert_rejected(token)


def test_garbage_rejected():
    assert_rejected("not-a-jwt")


def test_missing_header_rejected():
    with pytest.raises(HTTPException) as exc:
        auth.get_current_user_id(None)
    assert exc.value.status_code == 401


def test_unreachable_auth_server_is_503(monkeypatch):
    def unreachable(token):
        raise jwt.PyJWKClientConnectionError("down")

    monkeypatch.setattr(
        auth, "_jwks_client", lambda: SimpleNamespace(get_signing_key_from_jwt=unreachable)
    )
    assert_rejected(make_token(), status=503)
