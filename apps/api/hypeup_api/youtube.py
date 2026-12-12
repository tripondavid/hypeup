"""Google OAuth 2.0 (web server flow) + YouTube Data API v3, read-only (fork experiment).

Scope https://www.googleapis.com/auth/youtube.readonly. Authorize at accounts.google.com, exchange the code at
oauth2.googleapis.com/token (server side, with the client secret), then GET youtube/v3/channels?mine=true for the
creator's own channel: id, title, handle (customUrl), avatar, subscribers, total views and video count.
access_type=offline + prompt=consent so Google returns a refresh token. While the Google Cloud app is in "Testing",
only listed test users can connect and refresh tokens expire after 7 days (they connect again).
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

from . import clock
from .config import Settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
STATE_PREFIX = "yt_"  # oauth_states is shared with TikTok; each callback only accepts its own states
TIMEOUT = 20


class YouTubeError(Exception):
    pass


@dataclass
class Tokens:
    scope: str
    access_token: str
    access_expires_at: datetime
    refresh_token: str | None  # Google sends it on the first consent (prompt=consent asks for it every time)


def configured(settings: Settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret and settings.youtube_redirect_uri)


def new_state() -> str:
    return STATE_PREFIX + secrets.token_urlsafe(24)


def authorize_url(settings: Settings, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": settings.google_client_id, "redirect_uri": settings.youtube_redirect_uri, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "state": state})


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError as error:
        raise YouTubeError(f"Google answered {response.status_code} without JSON") from error
    if response.is_error or "error" in body:
        error = body.get("error")
        detail = error.get("message") if isinstance(error, dict) else error
        raise YouTubeError(f"Google error {response.status_code}: {detail or body.get('error_description') or 'unknown'}")
    return body


def _tokens(body: dict) -> Tokens:
    try:
        return Tokens(scope=body.get("scope", ""), access_token=body["access_token"],
                      access_expires_at=clock.now() + timedelta(seconds=int(body["expires_in"])),
                      refresh_token=body.get("refresh_token"))
    except (KeyError, ValueError) as error:
        raise YouTubeError(f"unexpected token answer: missing {error}") from error


def exchange_code(settings: Settings, code: str) -> Tokens:
    """Server-side only: the request carries the client secret."""
    return _tokens(_json(httpx.post(TOKEN_URL, data={
        "code": code, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
        "redirect_uri": settings.youtube_redirect_uri, "grant_type": "authorization_code"}, timeout=TIMEOUT)))


def refresh(settings: Settings, refresh_token: str) -> Tokens:
    """Google keeps the same refresh token; the answer usually has none, so the caller keeps the old one."""
    return _tokens(_json(httpx.post(TOKEN_URL, data={
        "client_id": settings.google_client_id, "client_secret": settings.google_client_secret,
        "refresh_token": refresh_token, "grant_type": "refresh_token"}, timeout=TIMEOUT)))


def my_channel(access_token: str) -> dict | None:
    """The signed-in user's own channel, or None if the Google account has no YouTube channel."""
    body = _json(httpx.get(CHANNELS_URL, params={"part": "snippet,statistics", "mine": "true"},
                           headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT))
    items = body.get("items") or []
    if not items:
        return None
    item = items[0]
    snippet, stats = item.get("snippet", {}), item.get("statistics", {})
    number = lambda key: int(stats[key]) if str(stats.get(key, "")).isdigit() else None  # noqa: E731
    thumbs = snippet.get("thumbnails", {})
    return {
        "channel_id": item["id"], "title": snippet.get("title"), "handle": snippet.get("customUrl"),
        "avatar_url": (thumbs.get("default") or thumbs.get("medium") or {}).get("url"),
        "subscribers": None if stats.get("hiddenSubscriberCount") else number("subscriberCount"),
        "views": number("viewCount"), "video_count": number("videoCount"),
    }
