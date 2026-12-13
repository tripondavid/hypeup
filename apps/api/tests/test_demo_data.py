"""The simulated demo database: every cent adds up, the planned stories are there, and the pages can read it."""
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from hypeup_api import clock, demo_data
from hypeup_api.config import Settings
from hypeup_api.main import create_app

NOW = datetime(2026, 12, 13, 2, 0, tzinfo=timezone.utc)


def test_demo_data(tmp_path, monkeypatch):
    settings = Settings(database_path=tmp_path / "demo.db", uploads_dir=tmp_path / "uploads", worker_mode="mock")
    summary = demo_data.build(settings.database_path, settings, now=NOW, with_media=False)  # also runs demo_data.check
    assert summary["brands"] >= 20 and summary["videos"] > 400
    again = demo_data.build(tmp_path / "again.db", settings, now=NOW, with_media=False)
    assert again == summary  # same day, same data

    monkeypatch.setattr(clock, "now", lambda: NOW)
    client = TestClient(create_app(settings))

    def get(user: str, path: str):
        token = client.post("/auth/login", json={"userId": user}).json()["token"]
        answer = client.get(path, headers={"Authorization": f"Bearer {token}"})
        assert answer.status_code == 200, answer.text
        return answer.json()

    events = {k["title"]: k["id"] for k in get("usr_brand_volt", "/campaigns?mine=true")}
    results = {title: get("usr_brand_volt", f"/campaigns/{events[title]}/results") for title in
               ("VOLT Winter Opening", "VOLT Campus Tour", "VOLT Night Run")}
    assert results["VOLT Winter Opening"]["videosPaid"] < 8  # of 24, with 5 days left
    assert results["VOLT Campus Tour"]["topRejectionReasons"][0]["label"] == "Required Spoken Phrase"
    assert results["VOLT Campus Tour"]["videosRejected"] >= .3 * results["VOLT Campus Tour"]["videosReceived"]
    assert results["VOLT Night Run"]["videosWaiting"] >= 3 and results["VOLT Night Run"]["heldEur"] == 0
    party = get("usr_brand_volt", f"/offers?campaignId={events['VOLT New Year Street Party']}")
    assert sum(o["status"] == "PENDING" for o in party) >= 5
    assert get("usr_team_hypeup", "/platform/analytics?days=90")["videosReceived"] > 300
    for name in ("andrei", "ioana", "maria", "radu"):
        assert get(f"usr_inf_{name}", "/influencers/me/analytics")["videosSent"] >= 3

    # The tech niche has enough brands for price tips, and bigger creators accept higher prices.
    guide = get("usr_brand_volt", "/suggestions/prices?tag=tech")
    assert guide["niche"] == "tech" and guide["events"]["brands"] >= 8 and guide["events"]["samples"] >= 30
    small, middle, big = [row["accepted"] for row in guide["creators"][:3]]
    assert small["lowEur"] < middle["lowEur"] < big["lowEur"]
