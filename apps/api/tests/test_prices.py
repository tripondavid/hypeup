"""Usual prices in a niche: only over several other brands, and never one brand's own numbers."""
import json

from hypeup_api import clock
from hypeup_api.prices import usual_range

from .test_m1 import auth, make


def rows(brands: int, each: int, start: int = 10000) -> list[tuple[str, int]]:
    return [(f"brand{b}", start + 1000 * i) for i in range(each) for b in range(brands)]


def test_a_range_needs_enough_prices_and_brands():
    found = usual_range(rows(5, 3))
    assert (found.samples, found.brands) == (15, 5) and found.lowEur <= found.highEur
    assert usual_range([]) is None
    assert usual_range(rows(5, 3)[:14]) is None  # 14 prices
    assert usual_range(rows(4, 10)) is None  # 4 brands
    assert usual_range(rows(5, 3) + [("brand0", 10000)] * 20) is None  # one brand behind most of them


def test_the_range_is_the_middle_half():
    prices = [100 * euros for euros in range(10, 210, 10)]  # €10 to €200
    found = usual_range((f"brand{i % 5}", price) for i, price in enumerate(prices))
    assert (found.lowEur, found.highEur) == (60, 150)


def add_events(client, tag: str, brands: int, price_cents: int, per_brand: int = 3) -> None:
    store = client.app.state.store
    now = clock.iso(clock.now())
    with store.conn() as c:
        person = c.execute("SELECT id FROM influencers WHERE followers BETWEEN 50000 AND 249999").fetchone()[0]
        for b in range(brands):
            c.execute("INSERT OR IGNORE INTO users (id, role, display_name) VALUES (?, 'BRAND', ?)", (f"usr_{tag}{b}", f"{tag}{b}"))
            for i in range(per_brand):
                event = f"cmp_{tag}{b}_{i}"
                c.execute("INSERT INTO campaigns (id, brand_id, org_name, logo_url, title, description, website_url, tags, status, budget_cents,"
                          " escrow_remaining_cents, max_videos, max_videos_per_influencer, payout_per_video_cents, rules, created_at, ends_at)"
                          " VALUES (?, ?, 'x', 'x', 'x', 'x', 'https://x.example', ?, 'CLOSED', ?, 0, 3, 1, ?, '{}', ?, ?)",
                          (event, f"usr_{tag}{b}", json.dumps([tag]), 3 * price_cents, price_cents, now, now))
                for n, status in enumerate(("ACCEPTED", "DECLINED")):  # the declined one offered next to nothing
                    c.execute("INSERT INTO offers (id, campaign_id, influencer_id, offered_cents, message, status, created_at)"
                              " VALUES (?, ?, ?, ?, 'x', ?, ?)", (f"off_{event}_{n}", event, person, 100 if n else 2 * price_cents, status, now))


def test_price_guide(tmp_path):
    client, _ = make(tmp_path)
    brand = auth(client, "usr_brand_volt")

    def guide(*tags):
        answer = client.get("/suggestions/prices", params={"tag": tags}, headers=brand)
        assert answer.status_code == 200, answer.text
        return answer.json()

    empty = guide("tech")
    assert "niche" not in empty and "events" not in empty
    assert [row["market"]["offerUsd"] for row in empty["creators"]] == [150, 200, 650, 3000]  # published prices are always there

    add_events(client, "tech", 5, 20000)
    add_events(client, "food", 4, 5000)  # too few brands
    found = guide("food", "tech")  # the first tag with enough events
    assert found["niche"] == "tech"
    assert found["events"] == {"lowEur": 200, "highEur": 200, "samples": 15, "brands": 5}
    by_size = {row["minFollowers"]: row.get("accepted") for row in found["creators"]}
    assert by_size == {1000: None, 10000: None, 50000: {"lowEur": 400, "highEur": 400, "samples": 15, "brands": 5}, 250000: None}

    # A brand's own events don't count: without them only four brands are left.
    own = client.get("/suggestions/prices", params={"tag": "tech"}, headers=auth(client, "usr_tech0"))
    assert own.status_code == 200 and "niche" not in own.json()


def test_price_guide_is_for_brands(tmp_path):
    client, _ = make(tmp_path)
    assert client.get("/suggestions/prices", params={"tag": "tech"}, headers=auth(client, "usr_inf_andrei")).status_code == 403
    assert client.get("/suggestions/prices", headers=auth(client, "usr_brand_volt")).status_code == 422
