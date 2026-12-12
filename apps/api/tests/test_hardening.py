"""Public-deployment hardening (fork): hidden API map, upload size, storage guard, daily caps. No network."""
import json
from datetime import timedelta

from hypeup_api import clock

from .test_m1 import EVENT, MP4, auth, make, submit


def test_api_map_hidden_when_demo_login_is_off(tmp_path):
    client, _ = make(tmp_path, demo_login=False)
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404
    local, _ = make(tmp_path / "local")
    assert local.get("/docs").status_code == 200


def test_video_size_limit(tmp_path):
    client, _ = make(tmp_path, max_video_mb=1)
    big = MP4 + b"0" * (2 * 1024 * 1024)
    r = client.post("/submissions", headers=auth(client, "usr_inf_andrei"), files={"video": ("clip.mp4", big, "video/mp4")},
                    data={"data": json.dumps({"campaignId": EVENT, "platform": "TIKTOK", "caption": "#VOLT #Sunwave #ad"})})
    assert r.status_code == 400 and r.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_storage_guard(tmp_path):
    client, app = make(tmp_path, max_storage_mb=1)
    (app.state.settings.uploads_dir / "filler.bin").write_bytes(b"0" * (1024 * 1024))
    r = submit(client, "usr_inf_andrei")
    assert r.status_code == 507 and r.json()["error"]["code"] == "STORAGE_FULL"


def test_daily_upload_cap_per_account(tmp_path, monkeypatch):
    client, _ = make(tmp_path, uploads_per_day=1)
    assert submit(client, "usr_inf_andrei").status_code == 201
    second = submit(client, "usr_inf_andrei")
    assert second.status_code == 429 and second.json()["error"]["code"] == "RATE_LIMITED"
    assert submit(client, "usr_inf_vlad").status_code == 201  # another account isn't affected
    tomorrow = clock.now() + timedelta(days=1, minutes=1)
    monkeypatch.setattr(clock, "now", lambda: tomorrow)
    assert submit(client, "usr_inf_andrei").status_code == 201


def test_daily_event_cap_per_brand(tmp_path):
    client, _ = make(tmp_path, events_per_day=1)
    def create():
        payload = {"title": "Jazz", "description": "x", "websiteUrl": "https://example.com", "tags": ["music"], "maxVideos": 1,
                   "payoutPerVideoEur": 10, "endsAt": clock.iso(clock.now() + timedelta(days=2)), "rules": {"targetBrandName": "N"}}
        return client.post("/campaigns", headers=auth(client, "usr_brand_nordic"), data={"data": json.dumps(payload)},
                            files={"logo": ("logo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")})
    assert create().status_code == 201
    assert create().json()["error"]["code"] == "RATE_LIMITED"
