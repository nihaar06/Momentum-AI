"""
Supabase Auth verification for the API.

The frontend sends the logged-in user's access token as
`Authorization: Bearer <session.access_token>`. We verify its signature with the
project's public signing keys (JWKS) and take the user id from the `sub` claim,
so the API never trusts a user_id sent by the client.
"""
import os
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from config import SUPABASE_URL

# Supabase issues user tokens with this audience.
AUDIENCE = "authenticated"
# Asymmetric algorithms Supabase can sign with. HS256 is deliberately absent:
# accepting it next to public keys would allow algorithm-confusion attacks.
ALGORITHMS = ["ES256", "RS256"]

_bearer = HTTPBearer(auto_error=False)


def _supabase_url() -> str:
    return (os.getenv("SUPABASE_URL") or SUPABASE_URL).rstrip("/")


def _issuer() -> str:
    return f"{_supabase_url()}/auth/v1"


@lru_cache(maxsize=1)
def _jwks_client() -> jwt.PyJWKClient:
    # Keys are cached for an hour, so normally no network call per request.
    return jwt.PyJWKClient(
        f"{_issuer()}/.well-known/jwks.json",
        cache_keys=True,
        lifespan=3600,
    )


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def verify_token(token: str) -> str:
    """Returns the Supabase user id (uuid string) of a valid access token."""
    try:
        signing_key = _jwks_client().get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=ALGORITHMS,
            audience=AUDIENCE,
            issuer=_issuer(),
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not reach the auth server to verify the token",
        )
    except jwt.ExpiredSignatureError:
        raise _unauthorized("Token has expired")
    except jwt.PyJWTError:
        raise _unauthorized("Invalid token")

    return claims["sub"]


def get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str:
    """FastAPI dependency: the id of the user who sent the request."""
    if credentials is None:
        raise _unauthorized("Missing bearer token")
    return verify_token(credentials.credentials)
