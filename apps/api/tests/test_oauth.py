"""TikTok connect (fork experiment). TikTok is faked: no network call is made."""
import json
import sqlite3
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from hypeup_api import clock, tiktok

from .test_m1 import EVENT, MP4, auth, ledger, make

TIKTOK = dict(tiktok_client_key="ck_test", tiktok_client_secret="cs_test",
              tiktok_redirect_uri="https://api.example.test/oauth/tiktok/callback", web_app_url="https://web.example.test")


class FakeTikTok:
    """Answers like TikTok's v2 API and records what was sent."""

    def __init__(self, open_id="oid_andrei", username="andrei.real", views=7000, fail_token=False):
        self.calls, self.open_id, self.username, self.views, self.fail_token = [], open_id, username, views, fail_token
        self.token_n = 0

    def post(self, url, data=None, json=None, params=None, headers=None, timeout=None):
        self.calls.append(("POST", url, data or json))
        if url == tiktok.TOKEN_URL:
            if self.fail_token:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "bad code"},
                                      request=httpx.Request("POST", url))
            self.token_n += 1
            return httpx.Response(200, json={"open_id": self.open_id, "scope": "user.info.basic,video.list",
                                             "access_token": f"act_{self.token_n}", "expires_in": 7200,
                                             "refresh_token": f"rft_{self.token_n}", "refresh_expires_in": 15552000,
                                             "token_type": "Bearer"}, request=httpx.Request("POST", url))
        if url == tiktok.VIDEO_LIST_URL:
            videos = [{"id": "7400000000000000999", "view_count": self.views, "like_count": 400, "comment_count": 20}]
            return httpx.Response(200, json={"data": {"videos": videos, "has_more": False}, "error": {"code": "ok"}},
                                  request=httpx.Request("POST", url))
        raise AssertionError(url)

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, params))
        assert url == tiktok.USER_INFO_URL
        user = {"open_id": self.open_id, "username": self.username, "display_name": "Andrei", "follower_count": 190000,
                "likes_count": 2_000_000, "video_count": 320, "is_verified": False}
        return httpx.Response(200, json={"data": {"user": user}, "error": {"code": "ok"}}, request=httpx.Request("GET", url))


@pytest.fixture()
def fake(monkeypatch):
    fake = FakeTikTok()
    monkeypatch.setattr(tiktok.httpx, "post", fake.post)
    monkeypatch.setattr(tiktok.httpx, "get", fake.get)
    return fake


def connect(client, user="usr_inf_andrei"):
    start = client.get("/oauth/tiktok/start", headers=auth(client, user)).json()
    state = parse_qs(urlparse(start["authorizeUrl"]).query)["state"][0]
    return client.get("/oauth/tiktok/callback", params={"code": "c0de", "state": state}, follow_redirects=False), state


def test_not_configured(tmp_path):
    # Explicitly empty: the developer's own .env may hold real TikTok credentials.
    client, _ = make(tmp_path, tiktok_client_key="", tiktok_client_secret="", tiktok_redirect_uri="")
    r = client.get("/oauth/tiktok/start", headers=auth(client, "usr_inf_andrei"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "OAUTH_NOT_CONFIGURED"


def test_authorize_url(tmp_path):
    client, _ = make(tmp_path, **TIKTOK)
    url = urlparse(client.get("/oauth/tiktok/start", headers=auth(client, "usr_inf_andrei")).json()["authorizeUrl"])
    q = parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == tiktok.AUTHORIZE_URL
    assert q["client_key"] == ["ck_test"] and q["response_type"] == ["code"]
    assert q["redirect_uri"] == [TIKTOK["tiktok_redirect_uri"]] and "video.list" in q["scope"][0]
    assert client.get("/oauth/tiktok/start", headers=auth(client, "usr_brand_volt")).status_code == 403


def test_connect_updates_profile_and_hides_tokens(tmp_path, fake):
    client, _ = make(tmp_path, **TIKTOK)
    response, _ = connect(client)
    assert response.status_code == 303 and response.headers["location"] == "https://web.example.test/influencer?tiktok=connected"
    token_call = next(call for call in fake.calls if call[1] == tiktok.TOKEN_URL)[2]
    assert token_call["grant_type"] == "authorization_code" and token_call["client_secret"] == "cs_test"
    status = client.get("/oauth/tiktok/status", headers=auth(client, "usr_inf_andrei")).json()
    assert status["connected"] and status["username"] == "andrei.real" and status["followers"] == 190000
    assert "act_1" not in json.dumps(status) and "rft_1" not in json.dumps(status)
    me = client.get("/me", headers=auth(client, "usr_inf_andrei")).json()["influencer"]
    assert me["handle"] == "@andrei.real" and me["followers"] == 190000


def test_state_is_one_time_and_expires(tmp_path, fake, monkeypatch):
    client, _ = make(tmp_path, **TIKTOK)
    _, state = connect(client)
    replay = client.get("/oauth/tiktok/callback", params={"code": "c0de", "state": state}, follow_redirects=False)
    assert replay.headers["location"].endswith("tiktok=error&reason=expired")
    forged = client.get("/oauth/tiktok/callback", params={"code": "c0de", "state": "nope"}, follow_redirects=False)
    assert forged.headers["location"].endswith("reason=expired")
    start = client.get("/oauth/tiktok/start", headers=auth(client, "usr_inf_andrei")).json()
    old = parse_qs(urlparse(start["authorizeUrl"]).query)["state"][0]
    later = clock.now() + timedelta(minutes=11)
    monkeypatch.setattr(clock, "now", lambda: later)
    late = client.get("/oauth/tiktok/callback", params={"code": "c0de", "state": old}, follow_redirects=False)
    assert late.headers["location"].endswith("reason=expired")


def test_user_cancels_or_tiktok_fails(tmp_path, monkeypatch):
    client, _ = make(tmp_path, **TIKTOK)
    start = client.get("/oauth/tiktok/start", headers=auth(client, "usr_inf_andrei")).json()
    state = parse_qs(urlparse(start["authorizeUrl"]).query)["state"][0]
    denied = client.get("/oauth/tiktok/callback", params={"state": state, "error": "access_denied"}, follow_redirects=False)
    assert denied.headers["location"].endswith("reason=access_denied")
    bad = FakeTikTok(fail_token=True)
    monkeypatch.setattr(tiktok.httpx, "post", bad.post)
    response, _ = connect(client)
    assert response.headers["location"].endswith("reason=tiktok")
    assert client.get("/oauth/tiktok/status", headers=auth(client, "usr_inf_andrei")).json() == {"connected": False, "platform": "TIKTOK"}


def test_one_tiktok_account_per_profile(tmp_path, fake):
    client, _ = make(tmp_path, **TIKTOK)
    connect(client, "usr_inf_andrei")
    response, _ = connect(client, "usr_inf_vlad")  # same TikTok open_id
    assert response.headers["location"].endswith("reason=already_connected")


def test_real_views_from_the_connected_account(tmp_path, fake):
    client, _ = make(tmp_path, metrics_source="tiktok", **TIKTOK)
    connect(client)
    data = {"campaignId": EVENT, "platform": "TIKTOK", "caption": "VOLT #VOLT #Sunwave #ad",
            "postUrl": "https://www.tiktok.com/@andrei.real/video/7400000000000000999"}
    sub = client.post("/submissions", headers=auth(client, "usr_inf_andrei"), data={"data": json.dumps(data)},
                      files={"video": ("clip.mp4", MP4, "video/mp4")}).json()
    card = client.get(f"/submissions/{sub['id']}/scorecard", headers=auth(client, "usr_brand_volt")).json()
    assert card["metrics"]["views"] == 7000 and card["status"] == "VERIFIED"
    assert ledger(client)[-2:] == [("RELEASE", 90.0), ("FEE", 10.0)]


def test_expired_access_token_is_refreshed(tmp_path, fake, monkeypatch):
    client, app = make(tmp_path, metrics_source="tiktok", **TIKTOK)
    connect(client)
    later = clock.now() + timedelta(hours=3)
    monkeypatch.setattr(clock, "now", lambda: later)
    from hypeup_api import oauth
    assert oauth.access_token(app.state.store, app.state.settings, "inf_andrei_tiktok") == "act_2"
    with sqlite3.connect(app.state.settings.database_path) as c:
        assert c.execute("SELECT refresh_token FROM social_accounts").fetchone()[0] == "rft_2"  # rotated token stored


def test_disconnect(tmp_path, fake):
    client, _ = make(tmp_path, **TIKTOK)
    connect(client)
    assert client.delete("/oauth/tiktok", headers=auth(client, "usr_inf_andrei")).json()["connected"] is False
    assert client.get("/oauth/tiktok/status", headers=auth(client, "usr_inf_andrei")).json()["connected"] is False
