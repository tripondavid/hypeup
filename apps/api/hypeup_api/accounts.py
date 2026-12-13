"""Sign-up completion for Clerk accounts (fork): the new user picks brand or influencer once."""
from __future__ import annotations

import re
import secrets
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from contracts.schemas import Influencer, User

from .auth import get_store, signed_in_id
from .errors import ApiError
from .store import Store

router = APIRouter()


class Onboarding(BaseModel):
    role: Literal["BRAND", "INFLUENCER"]
    displayName: str = Field(min_length=1, max_length=80)
    email: Optional[str] = Field(default=None, max_length=200)


class OnboardingAnswer(BaseModel):
    user: User
    influencer: Optional[Influencer] = None


@router.get("/auth/config")
def auth_config(request: Request) -> dict:
    """What the web app may offer: Clerk sign-in, demo accounts, or both."""
    from . import clerk
    settings = request.app.state.settings
    return {"clerk": clerk.enabled(settings), "demoLogin": settings.demo_login, "syntheticDemo": settings.synthetic_demo}


@router.post("/auth/onboard", response_model=OnboardingAnswer, response_model_exclude_none=True, status_code=201)
def onboard(body: Onboarding, user_id: str = Depends(signed_in_id), store: Store = Depends(get_store)) -> OnboardingAnswer:
    """Creates the HYPEUP account for a new Clerk user. The role can't be changed afterwards. Influencers start with an
    empty profile: their handle and numbers come from connecting TikTok, their tags from HypeUp."""
    if store.get_user(user_id) is not None:
        raise ApiError(409, "ALREADY_ONBOARDED", "This account is already set up")
    user = User(id=user_id, role=body.role, displayName=body.displayName.strip(), email=body.email)
    influencer = None
    if body.role == "INFLUENCER":
        slug = re.sub(r"[^a-z0-9.]+", "", body.displayName.lower())[:20] or "creator"
        influencer = Influencer(id=f"inf_{secrets.token_hex(6)}", userId=user_id, handle=f"@{slug}.{secrets.token_hex(2)}",
                                platform="TIKTOK", zone="", tags=[], followers=0, avgViews=0, engagementRatio=0,
                                avatarUrl="", walletBalanceEur=0)
    store.create_account(user, influencer)
    return OnboardingAnswer(user=user, influencer=influencer)
