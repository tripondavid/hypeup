"""Connect a TikTok account to an influencer profile (fork experiment).

Flow: the web app calls GET /oauth/tiktok/start (signed-in influencer) and sends the browser to the returned URL.
TikTok redirects the browser to GET /oauth/tiktok/callback, which checks the one-time state, exchanges the code
server-side, reads the profile, stores the tokens (never returned), updates the influencer's handle and followers, and
redirects to the web app with ?tiktok=connected or ?tiktok=error&reason=...
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import timedelta
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from contracts.schemas import User

from . import clock, db, tiktok
from .auth import get_store, influencer_user
from .config import Settings
from .errors import ApiError
from .store import Store

router = APIRouter()
log = logging.getLogger("hypeup.oauth")
STATE_TTL = timedelta(minutes=10)


class StartAnswer(BaseModel):
    authorizeUrl: str


class Connection(BaseModel):
    connected: bool
    platform: str = "TIKTOK"
    username: Optional[str] = None
    displayName: Optional[str] = None
    avatarUrl: Optional[str] = None
    followers: Optional[int] = None
    likes: Optional[int] = None
    videoCount: Optional[int] = None
    isVerified: Optional[bool] = None
    connectedAt: Optional[str] = None


def _tiktok_profile(store: Store, user: User):
    profile = next((i for i in store.influencers_of_user(user.id) if i.platform == "TIKTOK"), None)
    if profile is None:
        raise ApiError(400, "BAD_REQUEST", "Your account has no TikTok profile")
    return profile


def save_tokens(c: sqlite3.Connection, influencer_id: str, tokens: tiktok.Tokens, info: dict | None) -> None:
    now = clock.iso(clock.now())
    info = info or {}
    c.execute(
        "INSERT INTO social_accounts VALUES (?, 'TIKTOK', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(influencer_id) DO UPDATE SET open_id = excluded.open_id, username = COALESCE(excluded.username, username), "
        "display_name = COALESCE(excluded.display_name, display_name), avatar_url = COALESCE(excluded.avatar_url, avatar_url), "
        "followers = COALESCE(excluded.followers, followers), likes = COALESCE(excluded.likes, likes), "
        "video_count = COALESCE(excluded.video_count, video_count), is_verified = COALESCE(excluded.is_verified, is_verified), "
        "scope = excluded.scope, access_token = excluded.access_token, access_expires_at = excluded.access_expires_at, "
        "refresh_token = excluded.refresh_token, refresh_expires_at = excluded.refresh_expires_at",
        (influencer_id, tokens.open_id, info.get("username"), info.get("display_name"), info.get("avatar_url"),
         info.get("follower_count"), info.get("likes_count"), info.get("video_count"),
         None if info.get("is_verified") is None else int(bool(info["is_verified"])), tokens.scope, tokens.access_token,
         clock.iso(tokens.access_expires_at), tokens.refresh_token, clock.iso(tokens.refresh_expires_at), now))


def access_token(store: Store, settings: Settings, influencer_id: str) -> str | None:
    """A valid access token for this influencer's TikTok, refreshing it if needed; None if not connected or expired."""
    with store.conn() as c:
        r = c.execute("SELECT * FROM social_accounts WHERE influencer_id = ? AND platform = 'TIKTOK'",
                      (influencer_id,)).fetchone()
    if r is None:
        return None
    now = clock.now()
    if clock.parse(r["access_expires_at"]) - timedelta(minutes=5) > now:
        return r["access_token"]
    if clock.parse(r["refresh_expires_at"]) <= now:
        return None  # the influencer has to connect again
    try:
        tokens = tiktok.refresh(settings, r["refresh_token"])
    except Exception as error:
        log.warning("TikTok token refresh failed for %s: %s", influencer_id, error)
        return None
    with store.conn() as c:
        save_tokens(c, influencer_id, tokens, None)
    return tokens.access_token


@router.get("/oauth/tiktok/start", response_model=StartAnswer)
def start(request: Request, user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> StartAnswer:
    settings: Settings = request.app.state.settings
    if not tiktok.configured(settings):
        raise ApiError(503, "OAUTH_NOT_CONFIGURED", "TikTok sign-in is not set up on this server")
    profile = _tiktok_profile(store, user)
    state = tiktok.new_state()
    with store.conn() as c:
        c.execute("DELETE FROM oauth_states WHERE created_at < ?", (clock.iso(clock.now() - STATE_TTL),))
        c.execute("INSERT INTO oauth_states VALUES (?, ?, ?, 0)", (state, profile.id, clock.iso(clock.now())))
    return StartAnswer(authorizeUrl=tiktok.authorize_url(settings, state))


def _back_to_web(settings: Settings, **params: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.web_app_url.rstrip('/')}/influencer?{urlencode(params)}", status_code=303)


@router.get("/oauth/tiktok/callback", include_in_schema=False)
def callback(request: Request, state: str = "", code: str = "", error: str = "", error_description: str = "",
             store: Store = Depends(get_store)) -> RedirectResponse:
    """Browser redirect from TikTok; no bearer token here, the one-time state identifies the influencer."""
    settings: Settings = request.app.state.settings
    with store.conn() as c, db.transaction(c):
        row = c.execute("SELECT * FROM oauth_states WHERE state = ?", (state,)).fetchone()
        valid = (row is not None and not state.startswith("yt_") and not row["used"]
                 and clock.parse(row["created_at"]) + STATE_TTL > clock.now())
        if row is not None:
            c.execute("UPDATE oauth_states SET used = 1 WHERE state = ?", (state,))
    if not valid:
        return _back_to_web(settings, tiktok="error", reason="expired")
    if error or not code:
        return _back_to_web(settings, tiktok="error", reason=error or "no_code")
    influencer_id = row["influencer_id"]
    try:
        tokens = tiktok.exchange_code(settings, code)
        info = tiktok.user_info(tokens.access_token)
    except Exception as failure:
        log.warning("TikTok connect failed for %s: %s", influencer_id, failure)
        return _back_to_web(settings, tiktok="error", reason="tiktok")
    try:
        with store.conn() as c, db.transaction(c):
            save_tokens(c, influencer_id, tokens, info)
            if info.get("username"):
                c.execute("UPDATE OR IGNORE influencers SET handle = ? WHERE id = ?", (f"@{info['username']}", influencer_id))
            if info.get("follower_count") is not None:
                c.execute("UPDATE influencers SET followers = ? WHERE id = ?", (int(info["follower_count"]), influencer_id))
    except sqlite3.IntegrityError:  # this TikTok account is already connected to another profile
        return _back_to_web(settings, tiktok="error", reason="already_connected")
    return _back_to_web(settings, tiktok="connected")


@router.get("/oauth/tiktok/status", response_model=Connection, response_model_exclude_none=True)
def status(user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> Connection:
    profile = _tiktok_profile(store, user)
    with store.conn() as c:
        r = c.execute("SELECT * FROM social_accounts WHERE influencer_id = ?", (profile.id,)).fetchone()
    if r is None:
        return Connection(connected=False)
    return Connection(connected=True, username=r["username"], displayName=r["display_name"], avatarUrl=r["avatar_url"],
                      followers=r["followers"], likes=r["likes"], videoCount=r["video_count"],
                      isVerified=None if r["is_verified"] is None else bool(r["is_verified"]), connectedAt=r["connected_at"])


@router.delete("/oauth/tiktok", response_model=Connection)
def disconnect(user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> Connection:
    profile = _tiktok_profile(store, user)
    with store.conn() as c:
        c.execute("DELETE FROM social_accounts WHERE influencer_id = ?", (profile.id,))
    return Connection(connected=False)
