"""Milestone M0: health, demo login, profile, tags, events and influencers from the seed. No network calls."""
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from contracts.schemas import Campaign, Influencer
from hypeup_api.config import Settings
from hypeup_api.main import create_app


@pytest.fixture()
def client(tmp_path):
    settings = Settings(database_path=tmp_path / "test.db", uploads_dir=tmp_path / "uploads", token_secret="test")
    return TestClient(create_app(settings))


def login(client, user_id):
    response = client.post("/auth/login", json={"userId": user_id})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_health(client):
    body = client.get("/health").json()
    assert body == {"ok": True, "service": "api", "platformFeePct": 10.0}


def test_login_unknown_user_has_error_shape(client):
    response = client.post("/auth/login", json={"userId": "nobody"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "UNKNOWN_USER"


def test_routes_need_a_valid_token(client):
    assert client.get("/me").status_code == 401
    forged = {"Authorization": "Bearer usr_brand_volt.0000"}
    assert client.get("/me", headers=forged).status_code == 401
    assert client.get("/me").json()["error"]["code"] == "UNAUTHORIZED"


def test_me_for_brand_and_influencer(client):
    brand = client.get("/me", headers=login(client, "usr_brand_volt")).json()
    assert brand["user"]["role"] == "BRAND" and "influencer" not in brand
    assert brand["platformFeePct"] == 10.0
    inf = client.get("/me", headers=login(client, "usr_inf_andrei")).json()
    assert inf["influencer"]["handle"] == "@andrei.vibes"
    Influencer.model_validate(inf["influencer"])


def test_tags(client):
    tags = client.get("/tags", headers=login(client, "usr_brand_volt")).json()
    assert "festival" in tags and len(tags) == len(set(tags))


def test_seeded_event_matches_contract_and_money_is_exact(client):
    headers = login(client, "usr_brand_volt")
    events = client.get("/campaigns?mine=true", headers=headers).json()
    assert [e["id"] for e in events] == ["cmp_sunwave_volt"]
    event = Campaign.model_validate(events[0])
    assert event.budgetEur == Decimal("300.00") and event.escrowRemainingEur == event.budgetEur
    assert events[0]["endsAt"].endswith("Z")
    other_brand = client.get("/campaigns?mine=true", headers=login(client, "usr_brand_nordic")).json()
    assert other_brand == []
    assert client.get("/campaigns/missing", headers=headers).status_code == 404


def test_influencers_filter(client):
    headers = login(client, "usr_brand_volt")
    assert len(client.get("/influencers", headers=headers).json()) == 6
    festival = client.get("/influencers?tag=festival", headers=headers).json()
    assert {i["id"] for i in festival} == {"inf_andrei_tiktok", "inf_ioana_instagram"}


def test_seed_runs_once(tmp_path):
    settings = Settings(database_path=tmp_path / "test.db", uploads_dir=tmp_path / "uploads", token_secret="test")
    create_app(settings)
    client = TestClient(create_app(settings))  # second start must not duplicate rows
    assert len(client.get("/influencers", headers=login(client, "usr_brand_volt")).json()) == 6
