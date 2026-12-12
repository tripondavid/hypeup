"""Clerk sign-in (fork): verifies Clerk session tokens without calling Clerk on every request.

The web app signs people in with Clerk and sends Clerk's short-lived session token (a JWT signed with RS256) as
`Authorization: Bearer ...`. We check its signature against Clerk's public keys (JWKS, cached), its expiry, its issuer
and, when present, its authorized party (the web app's address). Only the publishable key is needed here: it encodes
the Clerk instance's address. The secret key stays with the web app's server side.
"""
from __future__ import annotations

import base64
import binascii
from functools import lru_cache

import jwt

from .config import Settings


class ClerkError(Exception):
    pass


def issuer(publishable_key: str) -> str | None:
    """pk_test_<base64("example.clerk.accounts.dev$")> -> https://example.clerk.accounts.dev"""
    try:
        encoded = publishable_key.split("_", 2)[2]
        host = base64.b64decode(encoded + "=" * (-len(encoded) % 4)).decode().rstrip("$")
    except (IndexError, ValueError, binascii.Error, UnicodeDecodeError):
        return None
    return f"https://{host}" if host and "." in host else None


@lru_cache(maxsize=4)
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def enabled(settings: Settings) -> bool:
    return issuer(settings.clerk_publishable_key) is not None


def looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2 and token.startswith("ey")


def verify(settings: Settings, token: str) -> dict:
    """Returns the token's claims, or raises ClerkError with a short reason."""
    iss = issuer(settings.clerk_publishable_key)
    if iss is None:
        raise ClerkError("Clerk sign-in is not set up on this server")
    try:
        key = _jwks(f"{iss}/.well-known/jwks.json").get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], issuer=iss, leeway=10,
                            options={"require": ["exp", "iat", "sub", "iss"], "verify_aud": False})
    except jwt.PyJWTError as error:
        raise ClerkError(f"invalid Clerk token: {error}") from error
    parties = settings.clerk_authorized_parties or settings.cors_origins
    if claims.get("azp") and claims["azp"] not in parties:
        raise ClerkError("token issued for another site")
    return claims
