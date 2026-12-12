"""TikTok Login Kit for Web + Display API (fork experiment).

Confirmed from developers.tiktok.com (Dec 2026): authorize URL and params, redirect rules (registered, absolute https,
no query or fragment), user info endpoint and scope per field, video list endpoint (POST, max_count <= 20, cursor),
access token 2 h, refresh token 180 days and rotated on every refresh.
NOT confirmed (TikTok's pages refused automated reading): the token endpoint's exact URL and form fields, whether PKCE is
required for web, and the video fields `view_count`/`like_count`/`comment_count`. Values below follow TikTok's v2 API as
commonly documented; check them on the first real login and adjust here only.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx

from . import clock
from .config import Settings

AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"  # to verify
USER_INFO_URL = "https://open.tiktokapis.com/v2/user/info/"
VIDEO_LIST_URL = "https://open.tiktokapis.com/v2/video/list/"
# Content Posting API, "upload" flow: the video lands in the creator's TikTok inbox as a draft; they finish and post it
# in the TikTok app. Needs the video.upload scope (Content Posting API product). Unaudited apps can't post publicly.
INBOX_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
PUBLISH_STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
UPLOAD_SCOPE = "video.upload"
USER_FIELDS = "open_id,display_name,avatar_url,username,is_verified,follower_count,likes_count,video_count"
VIDEO_FIELDS = "id,view_count,like_count,comment_count,share_url"  # stats fields to verify
VIDEO_ID = re.compile(r"/video/(\d+)")
TIMEOUT = 20


class TikTokError(Exception):
    pass


@dataclass
class Tokens:
    open_id: str
    scope: str
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime


def configured(settings: Settings) -> bool:
    return bool(settings.tiktok_client_key and settings.tiktok_client_secret and settings.tiktok_redirect_uri)


def new_state() -> str:
    return secrets.token_urlsafe(24)


def authorize_url(settings: Settings, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "client_key": settings.tiktok_client_key, "response_type": "code", "scope": settings.tiktok_scopes,
        "redirect_uri": settings.tiktok_redirect_uri, "state": state})


def _json(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError as error:
        raise TikTokError(f"TikTok answered {response.status_code} without JSON") from error
    error = body.get("error")
    # Token endpoint errors are flat ({"error": "invalid_grant", ...}); API errors are nested ({"error": {"code": ...}}).
    if isinstance(error, str) or (isinstance(error, dict) and error.get("code") not in (None, "ok")) or response.is_error:
        detail = error if isinstance(error, str) else (error or {}).get("message") or (error or {}).get("code")
        raise TikTokError(f"TikTok error {response.status_code}: {detail or body.get('error_description') or 'unknown'}")
    return body


def _tokens(body: dict) -> Tokens:
    now = clock.now()
    try:
        return Tokens(open_id=body["open_id"], scope=body.get("scope", ""), access_token=body["access_token"],
                      access_expires_at=now + timedelta(seconds=int(body["expires_in"])),
                      refresh_token=body["refresh_token"],
                      refresh_expires_at=now + timedelta(seconds=int(body["refresh_expires_in"])))
    except (KeyError, ValueError) as error:
        raise TikTokError(f"unexpected token answer: missing {error}") from error


def exchange_code(settings: Settings, code: str) -> Tokens:
    """Server-side only: the request carries the client secret."""
    response = httpx.post(TOKEN_URL, data={
        "client_key": settings.tiktok_client_key, "client_secret": settings.tiktok_client_secret, "code": code,
        "grant_type": "authorization_code", "redirect_uri": settings.tiktok_redirect_uri},
        headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=TIMEOUT)
    return _tokens(_json(response))


def refresh(settings: Settings, refresh_token: str) -> Tokens:
    """TikTok rotates the refresh token: always store the new one."""
    response = httpx.post(TOKEN_URL, data={
        "client_key": settings.tiktok_client_key, "client_secret": settings.tiktok_client_secret,
        "grant_type": "refresh_token", "refresh_token": refresh_token},
        headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=TIMEOUT)
    return _tokens(_json(response))


def user_info(access_token: str) -> dict:
    response = httpx.get(USER_INFO_URL, params={"fields": USER_FIELDS},
                         headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT)
    return _json(response).get("data", {}).get("user", {})


def find_video(access_token: str, video_id: str, max_pages: int = 5) -> dict | None:
    """Looks for one of the user's public videos (newest first, 20 per page)."""
    cursor = None
    for _ in range(max_pages):
        body = {"max_count": 20, **({"cursor": cursor} if cursor else {})}
        response = httpx.post(VIDEO_LIST_URL, params={"fields": VIDEO_FIELDS}, json=body,
                              headers={"Authorization": f"Bearer {access_token}"}, timeout=TIMEOUT)
        data = _json(response).get("data", {})
        for video in data.get("videos", []):
            if str(video.get("id")) == video_id:
                return video
        if not data.get("has_more"):
            return None
        cursor = data.get("cursor")
    return None


def upload_to_inbox(access_token: str, path) -> str:
    """Sends a local MP4 to the creator's TikTok inbox (FILE_UPLOAD, one chunk). Returns TikTok's publish_id."""
    data = path.read_bytes()
    size = len(data)
    init = _json(httpx.post(INBOX_INIT_URL, json={"source_info": {
        "source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1}},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8"},
        timeout=TIMEOUT)).get("data", {})
    if not init.get("upload_url") or not init.get("publish_id"):
        raise TikTokError("TikTok did not return an upload address")
    put = httpx.put(init["upload_url"], content=data, headers={
        "Content-Type": "video/mp4", "Content-Length": str(size), "Content-Range": f"bytes 0-{size - 1}/{size}"},
        timeout=120)
    if put.is_error:
        raise TikTokError(f"TikTok upload failed with HTTP {put.status_code}")
    return init["publish_id"]


def publish_status(access_token: str, publish_id: str) -> dict:
    """TikTok's processing state for an upload: status (e.g. PROCESSING_UPLOAD, SEND_TO_USER_INBOX, FAILED) and fail_reason."""
    return _json(httpx.post(PUBLISH_STATUS_URL, json={"publish_id": publish_id},
                            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8"},
                            timeout=TIMEOUT)).get("data", {})
