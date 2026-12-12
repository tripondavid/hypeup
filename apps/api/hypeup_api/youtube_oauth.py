"""Connect a YouTube channel to an influencer profile (fork experiment), read-only.

Same flow as TikTok (oauth.py): GET /oauth/youtube/start → Google → GET /oauth/youtube/callback, which checks the
one-time state, exchanges the code server-side, reads the creator's own channel and stores it with the tokens (never
returned), then redirects to the web app with ?youtube=connected or ?youtube=error&reason=...
The influencer's handle and platform stay as they are: YouTube is an extra, verified channel on the same profile.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from contracts.schemas import User

from . import clock, db, youtube
from .auth import get_store, influencer_user
from .config import Settings
from .errors import ApiError
from .oauth import STATE_TTL, StartAnswer
from .store import Store

router = APIRouter()
log = logging.getLogger("hypeup.youtube")


class YouTubeConnection(BaseModel):
    connected: bool
    channelId: Optional[str] = None
    title: Optional[str] = None
    handle: Optional[str] = None  # e.g. "@tripondavid"
    avatarUrl: Optional[str] = None
    subscribers: Optional[int] = None  # None when the channel hides it
    views: Optional[int] = None  # total channel views
    videoCount: Optional[int] = None
    connectedAt: Optional[str] = None


def _profile(store: Store, user: User):
    profiles = store.influencers_of_user(user.id)
    if not profiles:
        raise ApiError(400, "BAD_REQUEST", "Your account has no influencer profile")
    return profiles[0]


def _back(settings: Settings, **params: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.web_app_url.rstrip('/')}/influencer?{urlencode(params)}", status_code=303)


@router.get("/oauth/youtube/start", response_model=StartAnswer)
def start(request: Request, user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> StartAnswer:
    settings: Settings = request.app.state.settings
    if not youtube.configured(settings):
        raise ApiError(503, "OAUTH_NOT_CONFIGURED", "YouTube sign-in is not set up on this server")
    profile = _profile(store, user)
    state = youtube.new_state()
    with store.conn() as c:
        c.execute("DELETE FROM oauth_states WHERE created_at < ?", (clock.iso(clock.now() - STATE_TTL),))
        c.execute("INSERT INTO oauth_states VALUES (?, ?, ?, 0)", (state, profile.id, clock.iso(clock.now())))
    return StartAnswer(authorizeUrl=youtube.authorize_url(settings, state))


@router.get("/oauth/youtube/callback", include_in_schema=False)
def callback(request: Request, state: str = "", code: str = "", error: str = "",
             store: Store = Depends(get_store)) -> RedirectResponse:
    """Browser redirect from Google; no bearer token here, the one-time state identifies the influencer."""
    settings: Settings = request.app.state.settings
    with store.conn() as c, db.transaction(c):
        row = c.execute("SELECT * FROM oauth_states WHERE state = ?", (state,)).fetchone()
        valid = (row is not None and state.startswith(youtube.STATE_PREFIX) and not row["used"]
                 and clock.parse(row["created_at"]) + STATE_TTL > clock.now())
        if row is not None:
            c.execute("UPDATE oauth_states SET used = 1 WHERE state = ?", (state,))
    if not valid:
        return _back(settings, youtube="error", reason="expired")
    if error or not code:
        return _back(settings, youtube="error", reason=error or "no_code")
    influencer_id = row["influencer_id"]
    try:
        tokens = youtube.exchange_code(settings, code)
        channel = youtube.my_channel(tokens.access_token)
    except Exception as failure:
        log.warning("YouTube connect failed for %s: %s", influencer_id, failure)
        return _back(settings, youtube="error", reason="youtube")
    if channel is None:
        return _back(settings, youtube="error", reason="no_channel")
    now = clock.iso(clock.now())
    try:
        with store.conn() as c, db.transaction(c):
            c.execute(
                "INSERT INTO youtube_accounts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(influencer_id) DO UPDATE SET channel_id = excluded.channel_id, title = excluded.title, "
                "handle = excluded.handle, avatar_url = excluded.avatar_url, subscribers = excluded.subscribers, "
                "views = excluded.views, video_count = excluded.video_count, scope = excluded.scope, "
                "access_token = excluded.access_token, access_expires_at = excluded.access_expires_at, "
                "refresh_token = COALESCE(excluded.refresh_token, refresh_token), connected_at = excluded.connected_at",
                (influencer_id, channel["channel_id"], channel["title"], channel["handle"], channel["avatar_url"],
                 channel["subscribers"], channel["views"], channel["video_count"], tokens.scope, tokens.access_token,
                 clock.iso(tokens.access_expires_at), tokens.refresh_token, now))
    except sqlite3.IntegrityError:  # this channel is already connected to another profile
        return _back(settings, youtube="error", reason="already_connected")
    return _back(settings, youtube="connected")


@router.get("/oauth/youtube/status", response_model=YouTubeConnection, response_model_exclude_none=True)
def status(user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> YouTubeConnection:
    profile = _profile(store, user)
    with store.conn() as c:
        r = c.execute("SELECT * FROM youtube_accounts WHERE influencer_id = ?", (profile.id,)).fetchone()
    if r is None:
        return YouTubeConnection(connected=False)
    return YouTubeConnection(connected=True, channelId=r["channel_id"], title=r["title"], handle=r["handle"],
                             avatarUrl=r["avatar_url"], subscribers=r["subscribers"], views=r["views"],
                             videoCount=r["video_count"], connectedAt=r["connected_at"])


@router.delete("/oauth/youtube", response_model=YouTubeConnection, response_model_exclude_none=True)
def disconnect(user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> YouTubeConnection:
    profile = _profile(store, user)
    with store.conn() as c:
        c.execute("DELETE FROM youtube_accounts WHERE influencer_id = ?", (profile.id,))
    return YouTubeConnection(connected=False)


def access_token(store: Store, settings: Settings, influencer_id: str) -> tuple[str, str] | None:
    """(valid access token, granted scope) for this influencer's YouTube, refreshing it if needed; None if not connected."""
    from datetime import timedelta
    with store.conn() as c:
        r = c.execute("SELECT * FROM youtube_accounts WHERE influencer_id = ?", (influencer_id,)).fetchone()
    if r is None:
        return None
    if clock.parse(r["access_expires_at"]) - timedelta(minutes=5) > clock.now():
        return r["access_token"], r["scope"]
    if not r["refresh_token"]:
        return None
    try:
        tokens = youtube.refresh(settings, r["refresh_token"])
    except Exception as failure:
        log.warning("YouTube token refresh failed for %s: %s", influencer_id, failure)
        return None
    with store.conn() as c:
        c.execute("UPDATE youtube_accounts SET access_token = ?, access_expires_at = ? WHERE influencer_id = ?",
                  (tokens.access_token, clock.iso(tokens.access_expires_at), influencer_id))
    return tokens.access_token, r["scope"]
