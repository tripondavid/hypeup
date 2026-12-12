"""Connect YouTube (fork): Google OAuth web flow + YouTube Data API, with Google faked."""
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from hypeup_api import youtube

from .test_m1 import auth, make

GOOGLE = dict(google_client_id="gid_test.apps.googleusercontent.com", google_client_secret="gsecret_test",
              youtube_redirect_uri="https://api.example.test/oauth/youtube/callback", web_app_url="https://web.example.test")


class FakeGoogle:
    def __init__(self, channel=True, fail_token=False, channel_id="UC_andrei"):
        self.calls, self.channel, self.fail_token, self.channel_id = [], channel, fail_token, channel_id

    def post(self, url, data=None, timeout=None):
        self.calls.append(("POST", url, data))
        assert url == youtube.TOKEN_URL
        if self.fail_token:
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Bad Request"},
                                  request=httpx.Request("POST", url))
        return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3599, "refresh_token": "1//rt",
                                         "scope": youtube.SCOPE, "token_type": "Bearer"}, request=httpx.Request("POST", url))

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, params))
        assert url == youtube.CHANNELS_URL and params["mine"] == "true" and headers["Authorization"] == "Bearer ya29.test"
        items = [{"id": self.channel_id, "snippet": {"title": "Andrei Vibes", "customUrl": "@andreivibes",
                                                     "thumbnails": {"default": {"url": "https://yt3.example/a.jpg"}}},
                  "statistics": {"subscriberCount": "12400", "viewCount": "980000", "videoCount": "57",
                                 "hiddenSubscriberCount": False}}] if self.channel else []
        return httpx.Response(200, json={"kind": "youtube#channelListResponse", "items": items},
                              request=httpx.Request("GET", url))


def use(monkeypatch, fake):
    monkeypatch.setattr(youtube.httpx, "post", fake.post)
    monkeypatch.setattr(youtube.httpx, "get", fake.get)
    return fake


def connect(client, user="usr_inf_andrei", code="c0de"):
    start = client.get("/oauth/youtube/start", headers=auth(client, user)).json()
    state = parse_qs(urlparse(start["authorizeUrl"]).query)["state"][0]
    return client.get("/oauth/youtube/callback", params={"code": code, "state": state}, follow_redirects=False), state


def test_not_configured(tmp_path):
    client, _ = make(tmp_path, google_client_id="", google_client_secret="", youtube_redirect_uri="")
    r = client.get("/oauth/youtube/start", headers=auth(client, "usr_inf_andrei"))
    assert r.status_code == 503 and r.json()["error"]["code"] == "OAUTH_NOT_CONFIGURED"


def test_authorize_url_asks_read_only_and_offline(tmp_path):
    client, _ = make(tmp_path, **GOOGLE)
    url = client.get("/oauth/youtube/start", headers=auth(client, "usr_inf_andrei")).json()["authorizeUrl"]
    q = parse_qs(urlparse(url).query)
    assert url.startswith(youtube.AUTHORIZE_URL)
    assert (q["scope"], q["access_type"], q["prompt"], q["response_type"]) == ([youtube.SCOPE], ["offline"], ["consent"], ["code"])
    assert q["redirect_uri"] == [GOOGLE["youtube_redirect_uri"]] and q["state"][0].startswith("yt_")
    assert client.get("/oauth/youtube/start", headers=auth(client, "usr_brand_volt")).status_code == 403


def test_connect_reads_the_channel_and_keeps_tokens_private(tmp_path, monkeypatch):
    client, _ = make(tmp_path, **GOOGLE)
    fake = use(monkeypatch, FakeGoogle())
    r, _ = connect(client)
    assert r.status_code == 303 and r.headers["location"] == "https://web.example.test/influencer?youtube=connected"
    sent = fake.calls[0][2]
    assert sent["client_secret"] == "gsecret_test" and sent["grant_type"] == "authorization_code"
    status = client.get("/oauth/youtube/status", headers=auth(client, "usr_inf_andrei")).json()
    assert status == {"connected": True, "channelId": "UC_andrei", "title": "Andrei Vibes", "handle": "@andreivibes",
                      "avatarUrl": "https://yt3.example/a.jpg", "subscribers": 12400, "views": 980000, "videoCount": 57,
                      "connectedAt": status["connectedAt"]}
    assert "ya29" not in str(status) and "1//rt" not in str(status)
    me = client.get("/me", headers=auth(client, "usr_inf_andrei")).json()
    assert me["influencer"]["handle"] == "@andrei.vibes"  # the TikTok handle is not replaced
    assert client.delete("/oauth/youtube", headers=auth(client, "usr_inf_andrei")).json() == {"connected": False}
    assert client.get("/oauth/youtube/status", headers=auth(client, "usr_inf_andrei")).json() == {"connected": False}


@pytest.mark.parametrize("fake, reason", [(FakeGoogle(channel=False), "no_channel"), (FakeGoogle(fail_token=True), "youtube")])
def test_failures_go_back_with_a_reason(tmp_path, monkeypatch, fake, reason):
    client, _ = make(tmp_path, **GOOGLE)
    use(monkeypatch, fake)
    r, _ = connect(client)
    assert r.headers["location"].endswith(f"youtube=error&reason={reason}")
    assert client.get("/oauth/youtube/status", headers=auth(client, "usr_inf_andrei")).json() == {"connected": False}


def test_state_is_one_time_and_not_shared_with_tiktok(tmp_path, monkeypatch):
    client, _ = make(tmp_path, **GOOGLE, tiktok_client_key="ck", tiktok_client_secret="cs",
                     tiktok_redirect_uri="https://api.example.test/oauth/tiktok/callback")
    use(monkeypatch, FakeGoogle())
    _, state = connect(client)
    again = client.get("/oauth/youtube/callback", params={"code": "c0de", "state": state}, follow_redirects=False)
    assert again.headers["location"].endswith("youtube=error&reason=expired")
    start = client.get("/oauth/youtube/start", headers=auth(client, "usr_inf_andrei")).json()
    fresh = parse_qs(urlparse(start["authorizeUrl"]).query)["state"][0]
    tiktok_try = client.get("/oauth/tiktok/callback", params={"code": "x", "state": fresh}, follow_redirects=False)
    assert tiktok_try.headers["location"].endswith("tiktok=error&reason=expired")


def test_one_channel_one_profile(tmp_path, monkeypatch):
    client, _ = make(tmp_path, **GOOGLE)
    use(monkeypatch, FakeGoogle())
    connect(client, "usr_inf_andrei")
    r, _ = connect(client, "usr_inf_vlad")
    assert r.headers["location"].endswith("youtube=error&reason=already_connected")


def test_brands_see_verified_accounts_in_suggestions(tmp_path, monkeypatch):
    from .test_oauth import TIKTOK, FakeTikTok, connect as connect_tiktok
    from hypeup_api import tiktok
    client, _ = make(tmp_path, **GOOGLE, **{k: v for k, v in TIKTOK.items() if k != "web_app_url"})
    use(monkeypatch, FakeGoogle())
    connect(client)  # YouTube first: both clients share the httpx module, so each fake is swapped in for its own step
    fake_tt = FakeTikTok()
    monkeypatch.setattr(tiktok.httpx, "post", fake_tt.post)
    monkeypatch.setattr(tiktok.httpx, "get", fake_tt.get)
    connect_tiktok(client)
    rows = client.get("/campaigns/cmp_sunwave_volt/suggested-influencers", headers=auth(client, "usr_brand_volt")).json()
    andrei = next(r for r in rows if r["influencer"]["id"] == "inf_andrei_tiktok")
    assert sorted((v["platform"], v["handle"], v["audience"]) for v in andrei["verified"]) == [
        ("TIKTOK", "@andrei.real", 190000), ("YOUTUBE", "@andreivibes", 12400)]
    assert all(r["verified"] == [] for r in rows if r["influencer"]["id"] != "inf_andrei_tiktok")
    assert "token" not in str(andrei).lower()


def test_verified_creator_without_tags_still_reaches_brands(tmp_path, monkeypatch):
    client, app = make(tmp_path, **GOOGLE)
    use(monkeypatch, FakeGoogle())
    with app.state.store.conn() as c:  # a new creator: no tags, like every fresh sign-up
        c.execute("UPDATE influencers SET tags = '[]' WHERE id = 'inf_andrei_tiktok'")
    rows = lambda: client.get("/campaigns/cmp_sunwave_volt/suggested-influencers", headers=auth(client, "usr_brand_volt")).json()
    assert "inf_andrei_tiktok" not in [r["influencer"]["id"] for r in rows()]  # unverified and untagged: not listed
    connect(client)
    listed = rows()
    assert listed[-1]["influencer"]["id"] == "inf_andrei_tiktok" and listed[-1]["score"] == 0
    assert listed[-1]["reasons"] == ["New creator: no tags yet"] and listed[-1]["verified"][0]["platform"] == "YOUTUBE"
