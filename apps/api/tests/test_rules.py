"""Events with several rules: each rule has its own checks, price, number of videos and money."""
import json
import sqlite3

from hypeup_api import db
from hypeup_api.store import Store

from .test_m1 import EVENT, PNG, auth, event, ledger, make, new_event_payload, submit

BRAND = "usr_brand_volt"
CHEAP = {"name": "Short mention", "maxVideos": 1, "payoutPerVideoEur": 20, "rules": {"targetBrandName": "VOLT", "requireLogoVisibility": False}}
STRICT = {"name": "Full review", "maxVideos": 2, "payoutPerVideoEur": 80,
          "rules": {"targetBrandName": "VOLT", "requiredHashtags": ["#FullReview"]}}


def create(client, *extra, **changes):
    payload = new_event_payload(**{"maxVideos": 1, "payoutPerVideoEur": 50, "rules": {"targetBrandName": "VOLT"},
                                   "ruleName": "Story", "extraRules": list(extra), **changes})
    response = client.post("/campaigns", headers=auth(client, BRAND), data={"data": json.dumps(payload)},
                           files={"logo": ("logo.png", PNG, "image/png")})
    assert response.status_code == 201, response.text
    return response.json()


def send(client, event_id, user, rule_id=None, caption="VOLT #ad"):
    """Sends a video for a rule and returns it after the check."""
    data = {"campaignId": event_id, "platform": "TIKTOK", "caption": caption, **({"ruleId": rule_id} if rule_id else {})}
    from .test_m1 import MP4
    sent = client.post("/submissions", headers=auth(client, user), data={"data": json.dumps(data)},
                       files={"video": ("clip.mp4", MP4, "video/mp4")})
    assert sent.status_code == 201, sent.text
    return client.get(f"/submissions/{sent.json()['id']}", headers=auth(client, user)).json()


def money(row):
    return row["budgetEur"], row["escrowRemainingEur"], row["committedEur"]


def offer(client, event_id, price, rule_id=None, person="inf_andrei_tiktok"):
    return client.post("/offers", headers=auth(client, BRAND), json={
        "campaignId": event_id, "influencerId": person, "offeredPayoutEur": price, "message": "Hi",
        **({"ruleId": rule_id} if rule_id else {})})


def test_each_rule_holds_and_pays_its_own_money(tmp_path):
    client, _ = make(tmp_path)
    created = create(client, CHEAP, STRICT)
    cheap, strict = created["extraRules"]
    assert created["ruleName"] == "Story" and money(created) == (230, 230, 0)
    assert money(cheap) == (20, 20, 0) and money(strict) == (160, 160, 0)

    paid = send(client, created["id"], "usr_inf_andrei", cheap["id"])
    assert paid["payoutStatus"] == "PAID" and paid["ruleId"] == cheap["id"]
    waiting = send(client, created["id"], "usr_inf_vlad", cheap["id"])
    assert waiting["payoutStatus"] == "AWAITING_BUDGET"  # 210 left in the event, none of it for this rule
    # The limit of one video per influencer counts for each rule on its own.
    first = send(client, created["id"], "usr_inf_andrei")
    assert first["payoutStatus"] == "PAID" and "ruleId" not in first
    now = event(client, event_id=created["id"])
    assert money(now) == (230, 160, 0) and [money(r) for r in now["extraRules"]] == [(20, 0, 0), (160, 160, 0)]
    assert sum(amount for kind, amount in ledger(client, event_id=created["id"]) if kind in ("RELEASE", "FEE")) == 70


def test_a_video_is_checked_against_its_own_rule(tmp_path):
    client, _ = make(tmp_path)
    created = create(client, STRICT)
    rule = created["extraRules"][0]["id"]
    assert send(client, created["id"], "usr_inf_andrei", rule)["status"] == "REJECTED"  # no #FullReview
    assert send(client, created["id"], "usr_inf_andrei")["status"] == "VERIFIED"
    assert send(client, created["id"], "usr_inf_andrei", rule, "VOLT #ad #FullReview")["payoutStatus"] == "PAID"


def test_top_up_pays_only_the_waiting_videos_of_that_rule(tmp_path):
    client, _ = make(tmp_path)
    created = create(client, CHEAP)
    rule = created["extraRules"][0]["id"]
    for user in ("usr_inf_andrei", "usr_inf_vlad"):
        send(client, created["id"], user)
    for user in ("usr_inf_andrei", "usr_inf_vlad"):
        last = send(client, created["id"], user, rule)
    assert last["payoutStatus"] == "AWAITING_BUDGET"
    # An older video still waits under the first rule; it must not block the second one.
    after = client.post(f"/campaigns/{created['id']}/top-up", headers=auth(client, BRAND), json={"amountEur": 20, "ruleId": rule}).json()
    assert after["maxVideos"] == 1 and after["extraRules"][0]["maxVideos"] == 2
    assert money(after) == (90, 0, 0) and money(after["extraRules"][0]) == (40, 0, 0)
    status = {(v.get("ruleId"), v["payoutStatus"]) for v in
              client.get(f"/campaigns/{created['id']}/submissions", headers=auth(client, BRAND)).json()}
    assert status == {(None, "PAID"), (None, "AWAITING_BUDGET"), (rule, "PAID")}


def test_an_offer_uses_only_its_rules_money(tmp_path):
    client, _ = make(tmp_path)
    created = create(client, CHEAP, STRICT)
    cheap, strict = (r["id"] for r in created["extraRules"])
    too_much = offer(client, created["id"], 30, cheap)
    assert too_much.status_code == 409 and too_much.json()["error"]["details"] == {"freeEur": 20.0, "neededEur": 30.0}
    assert offer(client, created["id"], 51).json()["error"]["details"]["freeEur"] == 50.0  # the first rule's money

    first = offer(client, created["id"], 100, strict).json()
    assert first["ruleId"] == strict and money(event(client, event_id=created["id"])["extraRules"][1]) == (160, 160, 100)
    client.post(f"/offers/{first['id']}/withdraw", headers=auth(client, BRAND))
    second = offer(client, created["id"], 100, strict).json()
    client.post(f"/offers/{second['id']}/decline", headers=auth(client, "usr_inf_andrei"))
    assert money(event(client, event_id=created["id"])) == (230, 230, 0)

    third = offer(client, created["id"], 100, strict).json()
    client.post(f"/offers/{third['id']}/accept", headers=auth(client, "usr_inf_andrei"))
    video = send(client, created["id"], "usr_inf_andrei", cheap, "VOLT #ad #FullReview")  # the accepted offer decides the rule
    assert video["ruleId"] == strict and video["payoutStatus"] == "PAID"
    now = event(client, event_id=created["id"])
    assert money(now) == (230, 130, 0) and money(now["extraRules"][1]) == (160, 60, 0)


def test_adding_a_rule_later_and_closing(tmp_path):
    client, _ = make(tmp_path)
    added = client.post(f"/campaigns/{EVENT}/rules", headers=auth(client, BRAND), json=CHEAP)
    assert added.status_code == 201 and money(added.json()) == (320, 320, 0)
    rule = added.json()["extraRules"][0]["id"]
    # The first rule can't be changed with the new rule's money.
    edit = client.patch(f"/campaigns/{EVENT}", headers=auth(client, BRAND), json={"payoutPerVideoEur": 105})
    assert edit.json()["error"]["details"] == {"freeEur": 300.0, "neededEur": 315.0}
    assert submit(client, "usr_inf_andrei").status_code == 201
    for path, body in ((f"/campaigns/{EVENT}/top-up", {"amountEur": 5, "ruleId": "rule_x"}),
                       ("/offers", {"campaignId": EVENT, "influencerId": "inf_andrei_tiktok", "offeredPayoutEur": 5, "message": "x", "ruleId": "rule_x"})):
        assert client.post(path, headers=auth(client, BRAND), json=body).status_code == 404
    assert client.post(f"/campaigns/{EVENT}/rules", headers=auth(client, "usr_brand_nordic"), json=CHEAP).status_code == 403

    closed = client.post(f"/campaigns/{EVENT}/close", headers=auth(client, BRAND)).json()
    assert money(closed) == (320, 0, 0) and money(closed["extraRules"][0]) == (20, 0, 0)
    assert ("REFUND", 220.0) in ledger(client)
    assert client.post(f"/campaigns/{EVENT}/rules", headers=auth(client, BRAND), json=CHEAP).status_code == 409
    assert rule == closed["extraRules"][0]["id"]


def test_at_most_ten_rules_and_delete(tmp_path):
    client, app = make(tmp_path)
    created = create(client, *[CHEAP] * 9)
    full = client.post(f"/campaigns/{created['id']}/rules", headers=auth(client, BRAND), json=CHEAP)
    assert full.status_code == 409 and full.json()["error"]["code"] == "TOO_MANY_RULES"
    offer(client, created["id"], 10, created["extraRules"][0]["id"])
    assert client.delete(f"/campaigns/{created['id']}", headers=auth(client, BRAND)).status_code == 200
    with app.state.store.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM campaign_rules").fetchone()[0] == 0


def test_database_from_before_rules_and_covers_still_works(tmp_path):
    client, app = make(tmp_path)
    submit(client, "usr_inf_andrei")
    before = event(client)
    path = app.state.settings.database_path
    with sqlite3.connect(path) as c:
        for table, column in (("campaigns", "rule_name"), ("campaigns", "cover_url"), ("offers", "rule_id"), ("submissions", "rule_id")):
            c.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        c.execute("DROP TABLE campaign_rules")
    db.init(path)
    assert Store(path).get_campaign(EVENT).extraRules == [] and event(client) == before
    assert client.post(f"/campaigns/{EVENT}/rules", headers=auth(client, BRAND), json=CHEAP).status_code == 201


def test_event_banner(tmp_path):
    client, _ = make(tmp_path)
    covers = tmp_path / "uploads" / "covers"

    def upload(event_id, user=BRAND, name="banner.png"):
        return client.post(f"/campaigns/{event_id}/cover", headers=auth(client, user), files={"cover": (name, PNG, "image/png")})

    created = create(client)
    assert "coverUrl" not in created
    first = upload(created["id"]).json()["coverUrl"]
    second = upload(created["id"]).json()["coverUrl"]
    assert first != second and client.get(second).status_code == 200 and client.get(first).status_code == 404
    assert event(client, "usr_inf_andrei", created["id"])["coverUrl"] == second
    assert upload(created["id"], "usr_brand_nordic").status_code == 403
    assert upload(created["id"], name="banner.svg").json()["error"]["code"] == "UNSUPPORTED_FILE"
    client.post(f"/campaigns/{EVENT}/close", headers=auth(client, BRAND))
    assert upload(EVENT).status_code == 200
    client.delete(f"/campaigns/{created['id']}", headers=auth(client, BRAND))
    assert len(list(covers.iterdir())) == 1  # only the other event's
