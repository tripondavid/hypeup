"""Regression tests for bugs found in the full review (one test per bug). No network."""
import json
import sqlite3
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from hypeup_api import clock, metrics as metrics_module
from hypeup_api.config import Settings
from hypeup_api.main import create_app
from hypeup_api.suggestions import keyword_tags

from .test_m1 import EVENT, auth, event, ledger, make, submit
from .test_m2 import offer
from .test_m3 import TIKTOK_POST, get, post


def test_a_file_that_is_not_a_video_is_refused(tmp_path):
    client, _ = make(tmp_path)
    r = client.post("/submissions", headers=auth(client, "usr_inf_andrei"),
                    data={"data": json.dumps({"campaignId": EVENT, "platform": "TIKTOK", "caption": "#VOLT #Sunwave #ad"})},
                    files={"video": ("clip.mp4", b"this is a text file", "video/mp4")})
    assert r.status_code == 400 and r.json()["error"]["code"] == "UNREADABLE_VIDEO"
    assert ledger(client) == [("LOCK", 300.0)]


def test_offline_check_measures_duration(tmp_path):
    client, _ = make(tmp_path)
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    card = client.get(f"/submissions/{sub_id}/scorecard", headers=auth(client, "usr_inf_andrei")).json()
    rule = next(c for c in card["ruleChecks"] if c["ruleKey"] == "duration")
    assert rule["result"] == "PASSED" and rule["evidence"].startswith("24.0 s")


def test_audits_cut_off_by_a_restart_resume(tmp_path):
    client, app = make(tmp_path)
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    with sqlite3.connect(app.state.settings.database_path) as c:  # pretend the server died mid-audit
        c.execute("DELETE FROM scorecards")
        c.execute("DELETE FROM ledger_entries WHERE type != 'LOCK'")
        c.execute("UPDATE campaigns SET escrow_remaining_cents = budget_cents")
        c.execute("UPDATE influencers SET wallet_cents = 0")
        c.execute("UPDATE submissions SET status = 'AUDITING', payout_status = NULL")
    restarted = TestClient(create_app(app.state.settings))
    for _ in range(50):
        status = restarted.get(f"/submissions/{sub_id}", headers=auth(restarted, "usr_inf_andrei")).json()["status"]
        if status != "AUDITING":
            break
        time.sleep(0.05)
    assert status == "VERIFIED"
    assert ledger(restarted) == [("LOCK", 300.0), ("RELEASE", 90.0), ("FEE", 10.0)]


def test_top_up_without_add_videos_adds_the_slots_it_pays_for(tmp_path):
    client, _ = make(tmp_path)
    ids = [submit(client, u).json()["id"] for u in ["usr_inf_andrei", "usr_inf_vlad", "usr_inf_maria", "usr_inf_elena"]]
    topped = client.post(f"/campaigns/{EVENT}/top-up", headers=auth(client, "usr_brand_volt"), json={"amountEur": 100}).json()
    assert topped["maxVideos"] == 4
    assert client.get(f"/submissions/{ids[-1]}", headers=auth(client, "usr_inf_elena")).json()["payoutStatus"] == "PAID"
    explicit = client.post(f"/campaigns/{EVENT}/top-up", headers=auth(client, "usr_brand_volt"),
                           json={"amountEur": 250, "addVideos": 0}).json()
    assert explicit["maxVideos"] == 4  # an explicit 0 is respected


def test_tag_keywords_match_whole_words():
    assert keyword_tags("Happy hour brunch with apple juice, a big crowd") == []
    assert set(keyword_tags("DJs, festivals and games on the beach")) == {"music", "festival", "gaming", "travel"}


@pytest.mark.parametrize("caption,status", [
    ("VOLT #VOLTAGE #SunwaveFest #ad", "REJECTED"),        # look-alike hashtags don't count
    ("VOLT #volt #sunwave #ad", "VERIFIED"),               # case doesn't matter
    ("Revolting night #VOLT #Sunwave #ad", "VERIFIED"),
    ("Better than Zyntra Energys? #VOLT #Sunwave #ad", "VERIFIED"),  # 'Zyntra Energys' is not the competitor 'Zyntra Energy'
    ("Better than zyntra energy! #VOLT #Sunwave #ad", "REJECTED"),
])
def test_caption_rules_use_whole_words(tmp_path, caption, status):
    client, _ = make(tmp_path)
    sub_id = submit(client, "usr_inf_andrei", caption=caption).json()["id"]
    assert client.get(f"/submissions/{sub_id}", headers=auth(client, "usr_inf_andrei")).json()["status"] == status


def test_forgotten_offer_is_attached(tmp_path):
    client, _ = make(tmp_path)
    offer_id = offer(client, price=150).json()["id"]
    client.post(f"/offers/{offer_id}/accept", headers=auth(client, "usr_inf_andrei"))
    sub = submit(client, "usr_inf_andrei").json()  # no offerId sent
    assert sub["offerId"] == offer_id
    card = client.get(f"/submissions/{sub['id']}/scorecard", headers=auth(client, "usr_inf_andrei")).json()
    assert card["payoutGrossEur"] == 150.0 and event(client)["committedEur"] == 0


def test_recheck_keeps_waiting_when_numbers_are_unavailable(tmp_path, monkeypatch):
    client, _ = make(tmp_path)
    sub_id = post(client, "usr_inf_andrei", TIKTOK_POST)
    monkeypatch.setattr(metrics_module, "_cache", lambda: {})  # scraper down
    after = client.post(f"/submissions/{sub_id}/recheck-metrics", headers=auth(client, "usr_brand_volt")).json()
    assert after["status"] == "AWAITING_METRICS"


def test_bad_settings_are_refused(tmp_path):
    with pytest.raises(ValueError):
        Settings(database_path=tmp_path / "x.db", platform_fee_pct=Decimal("120"))
    with pytest.raises(ValueError):
        Settings(database_path=tmp_path / "x.db", worker_mode="real")


def test_unexpected_errors_keep_the_error_shape(tmp_path, monkeypatch):
    client, app = make(tmp_path)
    headers = auth(client, "usr_brand_volt")
    monkeypatch.setattr(app.state.store, "list_influencers", lambda **_: 1 / 0)
    response = TestClient(app, raise_server_exceptions=False).get("/influencers", headers=headers)
    assert response.status_code == 500 and response.json()["error"]["code"] == "INTERNAL"


# ---- independent review findings (1-9)
def _accept(client, influencer, user, price):
    offer_id = offer(client, influencer, price=price).json()["id"]
    client.post(f"/offers/{offer_id}/accept", headers=auth(client, user))
    return offer_id


def test_1_a_one_video_offer_pays_once(tmp_path):
    """A one-video offer pays once, and the money set aside for another influencer's offer is untouched.
    (Uploads still being checked in parallel are covered by test_1b.)"""
    client, app = make(tmp_path)
    offer_id = _accept(client, "inf_andrei_tiktok", "usr_inf_andrei", 100)
    _accept(client, "inf_vlad_tiktok", "usr_inf_vlad", 100)
    first = submit(client, "usr_inf_andrei", offer_id=offer_id)
    assert get(client, first.json()["id"])["payoutStatus"] == "PAID"
    second = submit(client, "usr_inf_andrei", offer_id=offer_id)  # sent after the first was paid
    assert second.status_code == 409 and second.json()["error"]["code"] == "OFFER_COMPLETED"
    assert event(client)["committedEur"] == 100.0  # only Vlad's offer is still set aside
    assert get(client, submit(client, "usr_inf_vlad").json()["id"])["payoutStatus"] == "PAID"  # auto-attached, paid


def test_1b_the_first_video_to_pass_is_paid_not_the_first_sent(tmp_path):
    client, app = make(tmp_path)
    offer_id = _accept(client, "inf_andrei_tiktok", "usr_inf_andrei", 100)
    with sqlite3.connect(app.state.settings.database_path) as c:  # two uploads still being checked
        for sid, at in (("sub_early", "2026-12-12T10:00:00Z"), ("sub_late", "2026-12-12T10:05:00Z")):
            c.execute("INSERT INTO submissions (id, campaign_id, influencer_id, offer_id, platform, video_url, post_url, "
                  "caption, submitted_at, status, metrics_deadline, payout_status, price_cents) VALUES (?, ?, 'inf_andrei_tiktok', ?, 'TIKTOK', '/media/x.mp4', NULL, "
                      "'VOLT #VOLT #Sunwave #ad', ?, 'AUDITING', NULL, NULL, 10000)", (sid, EVENT, offer_id, at))
    from hypeup_api.audit import run_audit
    run_audit(app.state.store, app.state.settings, "sub_late", "/nonexistent.mp4")   # finishes first
    run_audit(app.state.store, app.state.settings, "sub_early", "/nonexistent.mp4")
    assert get(client, "sub_late")["payoutStatus"] == "PAID" and get(client, "sub_early")["payoutStatus"] == "LIMIT_REACHED"


def test_1c_offer_for_several_videos(tmp_path):
    client, _ = make(tmp_path)
    too_big = client.post("/offers", headers=auth(client, "usr_brand_volt"), json={
        "campaignId": EVENT, "influencerId": "inf_andrei_tiktok", "offeredPayoutEur": 100, "videoCount": 4, "message": "Hi"})
    assert too_big.json()["error"]["details"] == {"freeEur": 300.0, "neededEur": 400.0}
    sent = client.post("/offers", headers=auth(client, "usr_brand_volt"), json={
        "campaignId": EVENT, "influencerId": "inf_andrei_tiktok", "offeredPayoutEur": 100, "videoCount": 2, "message": "Hi"}).json()
    assert sent["videoCount"] == 2 and sent["videosPaid"] == 0 and event(client)["committedEur"] == 200.0
    client.post(f"/offers/{sent['id']}/accept", headers=auth(client, "usr_inf_andrei"))
    results = [get(client, submit(client, "usr_inf_andrei", offer_id=sent["id"]).json()["id"])["payoutStatus"]
               for _ in range(2)]
    assert results == ["PAID", "PAID"]  # more than the event's 1-per-influencer limit, because the offer asked for 2
    done = client.get(f"/offers?campaignId={EVENT}", headers=auth(client, "usr_brand_volt")).json()[0]
    assert done["videosPaid"] == 2 and done["status"] == "ACCEPTED" and event(client)["committedEur"] == 0
    assert submit(client, "usr_inf_andrei", offer_id=sent["id"]).json()["error"]["code"] == "OFFER_COMPLETED"
    open_call = submit(client, "usr_inf_andrei").json()  # complete offers are not auto-attached
    assert "offerId" not in open_call and get(client, open_call["id"])["payoutStatus"] == "PAID"


def test_1d_declining_a_multi_video_offer_frees_all_of_it(tmp_path):
    client, _ = make(tmp_path)
    sent = client.post("/offers", headers=auth(client, "usr_brand_volt"), json={
        "campaignId": EVENT, "influencerId": "inf_vlad_tiktok", "offeredPayoutEur": 100, "videoCount": 3, "message": "Hi"}).json()
    assert event(client)["committedEur"] == 300.0
    client.post(f"/offers/{sent['id']}/decline", headers=auth(client, "usr_inf_vlad"))
    assert event(client)["committedEur"] == 0


def test_2_waiting_video_keeps_the_price_it_was_sent_at(tmp_path):
    client, _ = make(tmp_path)
    offer(client, "inf_vlad_tiktok", price=250)  # €50 free
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    client.patch(f"/campaigns/{EVENT}", headers=auth(client, "usr_brand_volt"), json={"payoutPerVideoEur": 1})
    client.post(f"/campaigns/{EVENT}/top-up", headers=auth(client, "usr_brand_volt"), json={"amountEur": 100, "addVideos": 0})
    card = client.get(f"/submissions/{sub_id}/scorecard", headers=auth(client, "usr_inf_andrei")).json()
    assert card["payoutGrossEur"] == 100.0


def test_3a_closing_runs_the_final_views_check_first(tmp_path):
    client, _ = make(tmp_path)
    sub_id = post(client, "usr_inf_andrei", TIKTOK_POST)  # 1,200 views now, 6,400 on the next read
    closed = client.post(f"/campaigns/{EVENT}/close", headers=auth(client, "usr_brand_volt")).json()
    assert get(client, sub_id)["payoutStatus"] == "PAID"
    assert closed["status"] == "CLOSED" and ledger(client)[-1] == ("REFUND", 200.0)


def test_3b_earlier_end_date_moves_the_views_deadline(tmp_path):
    client, _ = make(tmp_path)
    sub_id = post(client, "usr_inf_andrei", TIKTOK_POST)
    from datetime import timedelta
    new_end = clock.iso(clock.now() + timedelta(days=1))
    client.patch(f"/campaigns/{EVENT}", headers=auth(client, "usr_brand_volt"), json={"endsAt": new_end})
    assert get(client, sub_id)["metricsDeadline"] == new_end


def test_3c_event_does_not_close_while_a_video_is_being_checked(tmp_path):
    client, app = make(tmp_path)
    with sqlite3.connect(app.state.settings.database_path) as c:
        c.execute("INSERT INTO submissions (id, campaign_id, influencer_id, offer_id, platform, video_url, post_url, "
                  "caption, submitted_at, status, metrics_deadline, payout_status, price_cents) VALUES ('sub_busy', ?, 'inf_andrei_tiktok', NULL, 'TIKTOK', '/media/x.mp4', NULL,"
                  " 'c', '2026-12-12T10:00:00Z', 'AUDITING', NULL, NULL, 10000)", (EVENT,))
    busy = client.post(f"/campaigns/{EVENT}/close", headers=auth(client, "usr_brand_volt"))
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "AUDIT_IN_PROGRESS"
    assert event(client)["status"] == "OPEN"


def test_5_edit_counts_money_promised_to_offers(tmp_path):
    client, _ = make(tmp_path)
    offer(client, "inf_vlad_tiktok", price=250)  # €50 free
    r = client.patch(f"/campaigns/{EVENT}", headers=auth(client, "usr_brand_volt"), json={"payoutPerVideoEur": 150, "maxVideos": 2})
    assert r.status_code == 409 and r.json()["error"]["details"] == {"freeEur": 50.0, "neededEur": 300.0}


def test_6_declining_an_offer_pays_the_waiting_video(tmp_path):
    client, _ = make(tmp_path)
    offer_id = offer(client, "inf_vlad_tiktok", price=250).json()["id"]
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    assert get(client, sub_id)["payoutStatus"] == "AWAITING_BUDGET"
    client.post(f"/offers/{offer_id}/decline", headers=auth(client, "usr_inf_vlad"))
    assert get(client, sub_id)["payoutStatus"] == "PAID"


def test_7_needs_review_frees_the_offer_and_can_be_rejected(tmp_path):
    client, _ = make(tmp_path)
    offer_id = _accept(client, "inf_andrei_tiktok", "usr_inf_andrei", 100)
    bad = post(client, "usr_inf_andrei", "https://www.tiktok.com/@andrei.vibes/video/typo")  # offer auto-attached
    assert get(client, bad)["status"] == "NEEDS_REVIEW"
    rejected = client.post(f"/submissions/{bad}/review", headers=auth(client, "usr_brand_volt"), json={"approve": False}).json()
    assert rejected["status"] == "REJECTED"
    again = submit(client, "usr_inf_andrei", offer_id=offer_id)
    assert again.status_code == 201 and get(client, again.json()["id"])["payoutStatus"] == "PAID"
    assert client.post(f"/submissions/{bad}/review", headers=auth(client, "usr_brand_volt"),
                       json={"approve": True}).json()["error"]["code"] == "NOT_IN_REVIEW"


def test_9_a_decided_video_never_goes_back_to_auditing(tmp_path):
    client, app = make(tmp_path)
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    from hypeup_api.audit import run_audit
    run_audit(app.state.store, app.state.settings, sub_id, "/nonexistent.mp4")  # a second, stale audit of the same video
    assert get(client, sub_id)["status"] == "VERIFIED"


# ---- brand withdraws a pending offer
def test_withdraw_frees_the_money_and_pays_the_waiting_video(tmp_path):
    """The 'Test' event case: €400 held, all of it promised to two unanswered offers, a normal video waiting."""
    client, _ = make(tmp_path)
    client.post(f"/campaigns/{EVENT}/top-up", headers=auth(client, "usr_brand_volt"), json={"amountEur": 100})
    radu = offer(client, "inf_radu_instagram", price=100).json()
    elena = offer(client, "inf_elena_tiktok", price=300).json()
    assert event(client)["committedEur"] == 400.0
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    assert get(client, sub_id)["payoutStatus"] == "AWAITING_BUDGET"
    withdrawn = client.post(f"/offers/{elena['id']}/withdraw", headers=auth(client, "usr_brand_volt"))
    assert withdrawn.status_code == 200 and withdrawn.json()["status"] == "WITHDRAWN"
    assert get(client, sub_id)["payoutStatus"] == "PAID"
    after = event(client)
    assert after["committedEur"] == 100.0 and after["escrowRemainingEur"] == 300.0  # Radu's €100 still promised
    assert client.post(f"/offers/{elena['id']}/accept", headers=auth(client, "usr_inf_elena")).json()["error"]["code"] == "OFFER_ANSWERED"
    assert radu["status"] == "PENDING"


def test_only_pending_offers_of_your_own_event_can_be_withdrawn(tmp_path):
    client, _ = make(tmp_path)
    offer_id = _accept(client, "inf_andrei_tiktok", "usr_inf_andrei", 100)
    accepted = client.post(f"/offers/{offer_id}/withdraw", headers=auth(client, "usr_brand_volt"))
    assert accepted.status_code == 409 and accepted.json()["error"]["code"] == "OFFER_ANSWERED"
    pending = offer(client, "inf_vlad_tiktok", price=50).json()["id"]
    assert client.post(f"/offers/{pending}/withdraw", headers=auth(client, "usr_brand_nordic")).status_code == 403
    assert client.post(f"/offers/{pending}/withdraw", headers=auth(client, "usr_inf_vlad")).status_code == 403
    assert client.post("/offers/off_missing/withdraw", headers=auth(client, "usr_brand_volt")).status_code == 404


def test_a_database_from_before_withdraw_is_upgraded(tmp_path):
    """Old CHECK constraint without WITHDRAWN: the table is rebuilt on start, rows and links kept."""
    from hypeup_api import db as db_module
    path = tmp_path / "old.db"
    old = db_module.SCHEMA.replace("'PENDING', 'ACCEPTED', 'DECLINED', 'WITHDRAWN'", "'PENDING', 'ACCEPTED', 'DECLINED'")
    conn = sqlite3.connect(path)
    conn.executescript(old)
    conn.close()
    client, app = make(tmp_path, database_path=path)  # seeds, then we add an offer the old way
    offer_id = offer(client, "inf_vlad_tiktok", price=50).json()["id"]
    with sqlite3.connect(path) as c:
        assert "WITHDRAWN" in c.execute("SELECT sql FROM sqlite_master WHERE name = 'offers'").fetchone()[0]
    assert client.post(f"/offers/{offer_id}/withdraw", headers=auth(client, "usr_brand_volt")).json()["status"] == "WITHDRAWN"


# ---- delete an event
def _new_event(client, brand="usr_brand_nordic"):
    payload = {"title": "Jazz Nights", "description": "Coffee and jazz", "websiteUrl": "https://example.com",
               "tags": ["music"], "maxVideos": 2, "payoutPerVideoEur": 50,
               "endsAt": clock.iso(clock.now() + timedelta(days=3)), "rules": {"targetBrandName": "Nordic Brew"}}
    return client.post("/campaigns", headers=auth(client, brand), data={"data": json.dumps(payload)},
                       files={"logo": ("logo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")}).json()


def test_delete_an_untouched_event_removes_it_and_its_files(tmp_path):
    from .test_m2 import mp4
    client, app = make(tmp_path)
    created = _new_event(client)
    headers = auth(client, "usr_brand_nordic")
    footage = client.post(f"/campaigns/{created['id']}/footage", headers=headers,
                          files={"video": ("show.mp4", mp4(30), "video/mp4")}).json()
    pending = client.post("/offers", headers=headers, json={"campaignId": created["id"], "influencerId": "inf_vlad_tiktok",
                                                            "offeredPayoutEur": 50, "message": "Hi"}).json()
    uploads = app.state.settings.uploads_dir
    logo, video = uploads / created["logoUrl"][7:], uploads / footage["videoUrl"][7:]
    assert logo.is_file() and video.is_file()
    deleted = client.delete(f"/campaigns/{created['id']}", headers=headers)
    assert deleted.status_code == 200 and deleted.json() == {"id": created["id"], "deleted": True}
    assert client.get(f"/campaigns/{created['id']}", headers=headers).status_code == 404
    assert not logo.exists() and not video.exists()
    assert client.post(f"/offers/{pending['id']}/accept", headers=auth(client, "usr_inf_vlad")).status_code == 404


def test_events_with_videos_or_accepted_offers_must_be_closed_instead(tmp_path):
    client, _ = make(tmp_path)
    submit(client, "usr_inf_andrei")  # the seeded event now has a paid video
    blocked = client.delete(f"/campaigns/{EVENT}", headers=auth(client, "usr_brand_volt"))
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "EVENT_HAS_ACTIVITY"
    created = _new_event(client)
    offer_id = client.post("/offers", headers=auth(client, "usr_brand_nordic"), json={
        "campaignId": created["id"], "influencerId": "inf_vlad_tiktok", "offeredPayoutEur": 50, "message": "Hi"}).json()["id"]
    client.post(f"/offers/{offer_id}/accept", headers=auth(client, "usr_inf_vlad"))
    assert client.delete(f"/campaigns/{created['id']}", headers=auth(client, "usr_brand_nordic")).status_code == 409


def test_only_the_owner_can_delete(tmp_path):
    client, _ = make(tmp_path)
    assert client.delete(f"/campaigns/{EVENT}", headers=auth(client, "usr_brand_nordic")).status_code == 403
    assert client.delete(f"/campaigns/{EVENT}", headers=auth(client, "usr_inf_andrei")).status_code == 403
    assert client.delete("/campaigns/cmp_missing", headers=auth(client, "usr_brand_volt")).status_code == 404


def test_deleting_the_seeded_event_keeps_the_shared_demo_logo(tmp_path):
    client, app = make(tmp_path)
    demo = app.state.settings.uploads_dir / "demo"
    demo.mkdir(parents=True)
    (demo / "volt.png").write_bytes(b"x")  # the seeded event's logo is shared demo media
    assert client.delete(f"/campaigns/{EVENT}", headers=auth(client, "usr_brand_volt")).status_code == 200
    assert (demo / "volt.png").exists()
