"""Demo login: a seeded user id signed with HMAC. No passwords (no real accounts in the hackathon build)."""
from __future__ import annotations

import hashlib
import hmac

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from contracts.schemas import User

from . import clerk
from .errors import ApiError, forbidden
from .store import Store


def make_token(user_id: str, secret: str) -> str:
    signature = hmac.new(secret.encode(), user_id.encode(), hashlib.sha256).hexdigest()
    return f"{user_id}.{signature}"


def read_token(token: str, secret: str) -> str | None:
    user_id, _, signature = token.rpartition(".")
    if not user_id or not hmac.compare_digest(make_token(user_id, secret), token):
        return None
    return user_id


def get_store(request: Request) -> Store:
    return request.app.state.store


# A declared bearer scheme (not a plain header parameter): the /docs page then shows an "Authorize" button and sends
# the token. Browsers and Swagger UI drop a header parameter named "Authorization", so that never reached the api.
bearer = HTTPBearer(auto_error=False, description="A Clerk session token, or locally the token from POST /auth/login "
                                                     "(without 'Bearer').")


def signed_in_id(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    """Who is calling: a Clerk user id (verified Clerk token) or a demo account id (demo token, if demo login is on)."""
    settings = request.app.state.settings
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "UNAUTHORIZED", "Sign in to continue")
    token = credentials.credentials.strip()
    if clerk.looks_like_jwt(token):
        try:
            return clerk.verify(settings, token)["sub"]
        except clerk.ClerkError as error:
            raise ApiError(401, "UNAUTHORIZED", str(error))
    user_id = read_token(token, settings.token_secret) if settings.demo_login else None
    if user_id is None:
        raise ApiError(401, "UNAUTHORIZED", "Invalid token")
    return user_id


def current_user(user_id: str = Depends(signed_in_id), store: Store = Depends(get_store)) -> User:
    user = store.get_user(user_id)
    if user is None:  # signed in with Clerk but hasn't chosen brand or influencer yet
        raise ApiError(409, "ONBOARDING_REQUIRED", "Choose whether you're a brand or an influencer to finish signing up")
    return user


def brand_user(user: User = Depends(current_user)) -> User:
    if user.role != "BRAND":
        raise forbidden("Only brand accounts can do this")
    return user


def team_user(user: User = Depends(current_user)) -> User:
    if user.role != "ADMIN":
        raise forbidden("Only the HypeUp team can see platform analytics")
    return user


def influencer_user(user: User = Depends(current_user)) -> User:
    if user.role != "INFLUENCER":
        raise forbidden("Only influencer accounts can do this")
    return user
