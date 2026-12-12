"""Send a video to the creator's TikTok inbox or YouTube channel (private), with TikTok and Google faked."""
import httpx
import pytest

from hypeup_api import tiktok, youtube

from .test_m1 import auth, make, submit
from .test_oauth import TIKTOK, FakeTikTok, connect as connect_tiktok
from .test_youtube import GOOGLE, FakeGoogle, connect as connect_youtube


class Uploads:
    """Fakes the two upload endpoints; everything else goes to the TikTok or Google fake."""

    def __init__(self, tiktok_fake=None, google_fake=None, fail=False):
        self.tiktok, self.google, self.fail, self.sent = tiktok_fake, google_fake, fail, []

    def post(self, url, data=None, json=None, params=None, headers=None, content=None, timeout=None):
        if url == tiktok.INBOX_INIT_URL:
            self.sent.append(("tiktok-init", json))
            return httpx.Response(200, json={"data": {"publish_id": "v_inbox_file~v2.123", "upload_url": "https://upload.tiktok.test/x"},
                                             "error": {"code": "ok"}}, request=httpx.Request("POST", url))
        if url == youtube.UPLOAD_URL:
            self.sent.append(("youtube", params, headers["Content-Type"], len(content)))
            if self.fail:
                return httpx.Response(403, json={"error": {"message": "quotaExceeded"}}, request=httpx.Request("POST", url))
            return httpx.Response(200, json={"id": "yt_abc123", "status": {"privacyStatus": "private"}}, request=httpx.Request("POST", url))
        if url == youtube.TOKEN_URL:
            return self.google.post(url, data=data, timeout=timeout)
        return self.tiktok.post(url, data=data, json=json, params=params, headers=headers, timeout=timeout)

    def put(self, url, content=None, headers=None, timeout=None):
        self.sent.append(("tiktok-put", headers["Content-Range"], len(content)))
        return httpx.Response(201, request=httpx.Request("PUT", url))

    def get(self, url, params=None, headers=None, timeout=None):
        return (self.google if url == youtube.CHANNELS_URL else self.tiktok).get(url, params=params, headers=headers, timeout=timeout)


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    client, app = make(tmp_path, **GOOGLE, **{k: v for k, v in TIKTOK.items() if k != "web_app_url"})
    google, tt = FakeGoogle(), FakeTikTok()
    fake = Uploads(tt, google)
    for name in ("post", "put", "get"):
        monkeypatch.setattr(httpx, name, getattr(fake, name))
    video = submit(client, "usr_inf_andrei").json()["id"]
    return client, app, fake, tt, video


def grant_upload(app, platform):
    with app.state.store.conn() as c:
        if platform == "TIKTOK":
            c.execute("UPDATE social_accounts SET scope = scope || ',video.upload'")
        else:
            c.execute("UPDATE youtube_accounts SET scope = ?", (youtube.SCOPE,))


def test_tiktok_draft_goes_to_the_inbox(setup):
    client, app, fake, _, video = setup
    me = auth(client, "usr_inf_andrei")
    assert client.post("/publish", json={"platform": "TIKTOK", "submissionId": video}, headers=me).json()["error"]["code"] == "NOT_CONNECTED"
    connect_tiktok(client)
    old_scope = client.post("/publish", json={"platform": "TIKTOK", "submissionId": video}, headers=me)
    assert old_scope.status_code == 403 and old_scope.json()["error"]["code"] == "RECONNECT_NEEDED"
    grant_upload(app, "TIKTOK")
    r = client.post("/publish", json={"platform": "TIKTOK", "submissionId": video}, headers=me)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "IN_TIKTOK_INBOX" and r.json()["externalId"] == "v_inbox_file~v2.123" and "sandbox" in r.json()["note"]
    init = next(s for s in fake.sent if s[0] == "tiktok-init")[1]["source_info"]
    put = next(s for s in fake.sent if s[0] == "tiktok-put")
    assert init["source"] == "FILE_UPLOAD" and init["total_chunk_count"] == 1 and put[2] == init["video_size"]
    assert put[1] == f"bytes 0-{init['video_size'] - 1}/{init['video_size']}"


def test_youtube_upload_is_private(setup):
    client, app, fake, _, video = setup
    me = auth(client, "usr_inf_andrei")
    connect_youtube(client)
    with app.state.store.conn() as c:
        c.execute("UPDATE youtube_accounts SET scope = ?", (youtube.READ_SCOPE,))
    assert client.post("/publish", json={"platform": "YOUTUBE", "submissionId": video}, headers=me).json()["error"]["code"] == "RECONNECT_NEEDED"
    grant_upload(app, "YOUTUBE")
    r = client.post("/publish", json={"platform": "YOUTUBE", "submissionId": video, "caption": "Energie la Sunwave #VOLT #ad"}, headers=me).json()
    assert (r["status"], r["externalId"], r["url"]) == ("PRIVATE_ON_YOUTUBE", "yt_abc123", "https://studio.youtube.com/video/yt_abc123/edit")
    sent = next(s for s in fake.sent if s[0] == "youtube")
    assert sent[1] == {"uploadType": "multipart", "part": "snippet,status"} and sent[2].startswith("multipart/related")


def test_only_own_videos_and_clean_errors(setup):
    client, app, fake, _, video = setup
    connect_youtube(client)
    grant_upload(app, "YOUTUBE")
    other = auth(client, "usr_inf_vlad")
    assert client.post("/publish", json={"platform": "YOUTUBE", "submissionId": video}, headers=other).status_code in (400, 403)
    assert client.post("/publish", json={"platform": "YOUTUBE", "submissionId": video}, headers=auth(client, "usr_brand_volt")).status_code == 403
    assert client.post("/publish", json={"platform": "YOUTUBE"}, headers=auth(client, "usr_inf_andrei")).status_code == 422
    fake.fail = True
    r = client.post("/publish", json={"platform": "YOUTUBE", "submissionId": video}, headers=auth(client, "usr_inf_andrei"))
    assert r.status_code == 502 and r.json()["error"]["code"] == "PUBLISH_FAILED"


def test_status_reports_what_the_platform_did(setup, monkeypatch):
    client, app, fake, tt, video = setup
    me = auth(client, "usr_inf_andrei")
    connect_tiktok(client)
    answers = iter([{"status": "PROCESSING_UPLOAD"}, {"status": "SEND_TO_USER_INBOX"}, {"status": "FAILED", "fail_reason": "frame_rate_check_failed"}])
    real_post = fake.post

    def post(url, **kw):
        if url == tiktok.PUBLISH_STATUS_URL:
            return httpx.Response(200, json={"data": next(answers), "error": {"code": "ok"}}, request=httpx.Request("POST", url))
        return real_post(url, **kw)
    monkeypatch.setattr(httpx, "post", post)
    states = [client.get("/publish/TIKTOK/v_inbox_file~v2.123/status", headers=me).json() for _ in range(3)]
    assert [s["state"] for s in states] == ["PROCESSING", "READY", "FAILED"]
    assert "Inbox" in states[1]["message"] and "frame rate" in states[2]["message"]
    assert client.get("/publish/TIKTOK/x/status", headers=auth(client, "usr_brand_volt")).status_code == 403
