"""Event results (brand ROI panel) and "My videos" for influencers."""
from contracts.schemas import EventResults

from .test_m1 import EVENT, auth, client, submit  # noqa: F401  (client is a fixture)


def results(client, user="usr_brand_volt", event_id=EVENT):
    return client.get(f"/campaigns/{event_id}/results", headers=auth(client, user))


def test_results_of_a_fresh_event(client):
    r = results(client)
    assert r.status_code == 200
    body = r.json()
    EventResults.model_validate(body)
    assert (body["videosReceived"], body["videosPaid"], body["videosRejected"], body["videosWaiting"]) == (0, 0, 0, 0)
    assert (body["budgetEur"], body["spentEur"], body["heldEur"], body["blockedEur"]) == (300.0, 0, 300.0, 0)
    for missing in ("costPerPaidVideoEur", "avgCheckSec", "views", "emvPerEuroSpent", "costPer1000ViewsEur"):
        assert missing not in body
    assert body["topRejectionReasons"] == []


def test_results_count_money_and_blocked_videos(client):
    submit(client, "usr_inf_andrei")  # passes: 100 EUR, 90 to the creator + 10 fee
    submit(client, "usr_inf_vlad", caption="Energie la Sunwave cu VOLT! #ad")  # missing #VOLT #Sunwave
    submit(client, "usr_inf_maria", caption="Energie la Sunwave! #ad")  # missing hashtags too
    body = results(client).json()
    EventResults.model_validate(body)
    assert (body["videosReceived"], body["videosPaid"], body["videosRejected"], body["videosWaiting"]) == (3, 1, 2, 0)
    assert body["creators"] == 3
    assert (body["spentEur"], body["heldEur"], body["costPerPaidVideoEur"]) == (100.0, 200.0, 100.0)
    assert body["blockedEur"] == 200.0  # two rejected videos at 100 EUR each were not paid
    assert body["topRejectionReasons"][0]["count"] == 2
    assert body["avgCheckSec"] >= 0
    assert body["emvEur"] >= 0
    assert "views" not in body and "emvPerEuroSpent" not in body  # raw uploads: no views, so no return figure


def test_results_only_for_the_owner_brand(client):
    assert results(client, user="usr_brand_nordic").status_code == 403
    assert results(client, user="usr_inf_andrei").status_code == 403
    assert results(client, event_id="cmp_missing").status_code == 404


def test_my_videos_lists_every_video_of_the_influencer(client):
    first = submit(client, "usr_inf_andrei").json()["id"]
    second = submit(client, "usr_inf_andrei", caption="Energie la Sunwave cu VOLT! #ad").json()["id"]
    submit(client, "usr_inf_vlad")
    mine = client.get("/influencers/me/submissions", headers=auth(client, "usr_inf_andrei"))
    assert mine.status_code == 200
    assert [s["id"] for s in mine.json()] == [second, first]  # newest first, only Andrei's
    assert {s["status"] for s in mine.json()} == {"VERIFIED", "REJECTED"}
    assert client.get("/influencers/me/submissions", headers=auth(client, "usr_brand_volt")).status_code == 403
    assert client.get("/influencers/me/submissions").status_code == 401


def test_brand_analytics_total_every_event(client):
    from contracts.schemas import BrandAnalytics
    submit(client, "usr_inf_andrei")
    submit(client, "usr_inf_vlad", caption="Energie la Sunwave cu VOLT! #ad")
    r = client.get("/brands/me/analytics", headers=auth(client, "usr_brand_volt"))
    assert r.status_code == 200
    body = r.json()
    BrandAnalytics.model_validate(body)
    assert "campaignId" not in body["totals"]
    assert body["totals"]["videosReceived"] == sum(e["videosReceived"] for e in body["events"]) == 2
    assert body["totals"]["budgetEur"] == sum(e["budgetEur"] for e in body["events"])
    assert {e["campaignId"] for e in body["events"]} >= {EVENT} and all(e["title"] for e in body["events"])
    assert client.get("/brands/me/analytics", headers=auth(client, "usr_inf_andrei")).status_code == 403


def test_influencer_analytics(client):
    from contracts.schemas import InfluencerAnalytics
    empty = client.get("/influencers/me/analytics", headers=auth(client, "usr_inf_andrei")).json()
    assert (empty["earnedEur"], empty["videosSent"], empty["events"]) == (0, 0, [])
    assert "passRatePct" not in empty
    submit(client, "usr_inf_andrei")  # paid: 90 EUR net
    submit(client, "usr_inf_andrei", caption="Energie la Sunwave cu VOLT! #ad")  # rejected
    submit(client, "usr_inf_vlad")  # someone else's
    body = client.get("/influencers/me/analytics", headers=auth(client, "usr_inf_andrei")).json()
    InfluencerAnalytics.model_validate(body)
    assert (body["earnedEur"], body["videosSent"], body["videosPaid"], body["videosRejected"]) == (90.0, 2, 1, 1)
    assert body["passRatePct"] == 50.0 and body["avgEarnedPerPaidVideoEur"] == 90.0
    assert body["topRejectionReasons"][0]["count"] == 1
    assert [(e["campaignId"], e["videosSent"], e["earnedEur"]) for e in body["events"]] == [(EVENT, 2, 90.0)]
    assert client.get("/influencers/me/analytics", headers=auth(client, "usr_brand_volt")).status_code == 403


def test_analytics_filters_and_timeline(client):
    from hypeup_api import clock
    submit(client, "usr_inf_andrei")
    submit(client, "usr_inf_vlad", caption="Energie la Sunwave cu VOLT! #ad")
    brand = auth(client, "usr_brand_volt")
    week = client.get("/brands/me/analytics", params={"days": 7}, headers=brand).json()
    today = clock.now().date().isoformat()
    assert len(week["timeline"]) == 7 and week["timeline"][-1]["date"] == today
    assert sum(p["videos"] for p in week["timeline"]) == week["totals"]["videosReceived"] == 2
    assert (week["timeline"][-1]["paid"], week["timeline"][-1]["rejected"], week["timeline"][-1]["amountEur"]) == (1, 1, 100.0)
    one = client.get("/brands/me/analytics", params={"campaignId": EVENT}, headers=brand).json()
    assert [e["campaignId"] for e in one["events"]] == [EVENT]
    assert client.get("/brands/me/analytics", params={"days": 5}, headers=brand).status_code == 422
    assert client.get("/brands/me/analytics", params={"campaignId": "cmp_missing"}, headers=brand).status_code == 404
    mine = client.get("/influencers/me/analytics", params={"days": 30}, headers=auth(client, "usr_inf_andrei")).json()
    assert len(mine["timeline"]) == 30 and mine["timeline"][-1] == {
        "date": today, "videos": 1, "paid": 1, "rejected": 0, "waiting": 0, "amountEur": 90.0}
    other = client.get("/influencers/me/analytics", params={"campaignId": "cmp_missing"}, headers=auth(client, "usr_inf_andrei"))
    assert other.status_code == 404


def test_platform_analytics_for_the_team_only(client):
    from contracts.schemas import PlatformAnalytics
    submit(client, "usr_inf_andrei")
    submit(client, "usr_inf_vlad", caption="Energie la Sunwave cu VOLT! #ad")
    team = auth(client, "usr_team_hypeup")
    me = client.get("/me", headers=team).json()
    assert me["user"]["role"] == "ADMIN" and "influencer" not in me
    body = client.get("/platform/analytics", params={"days": 7}, headers=team).json()
    PlatformAnalytics.model_validate(body)
    assert (body["videosReceived"], body["videosPaid"], body["videosRejected"]) == (2, 1, 1)
    assert (body["paidToCreatorsEur"], body["feesEur"], body["passRatePct"]) == (90.0, 10.0, 50.0)
    assert body["brands"] >= 1 and body["creators"] >= 4 and body["events"] >= 1
    assert body["data"]["videos"] == 2 and body["data"]["scorecards"] == 2 and body["data"]["storageMb"] >= 0
    assert len(body["timeline"]) == 7 and body["timeline"][-1]["amountEur"] == 10.0
    assert {p["platform"] for p in body["platforms"]} == {"TIKTOK", "INSTAGRAM"} and len(body["topTags"]) <= 6
    assert body["topCreators"][0]["handle"] == "@andrei.vibes" and body["topCreators"][0]["earnedEur"] == 90.0
    assert body["topCreators"][0]["passRatePct"] == 100.0 and len(body["topCreators"]) == 2
    assert body["topBrands"][0]["name"] == "VOLT Energy" and body["topBrands"][0]["spentEur"] == 100.0
    assert body["topEvents"][0]["campaignId"] == EVENT and body["topEvents"][0]["videosPaid"] == 1
    econ, funnel, cover = body["economics"], body["funnel"], body["coverage"]
    assert econ["checks"] == 2 and econ["checksPerPaidVideo"] == 2.0 and econ["feePerPaidVideoEur"] == 10.0
    assert econ["aiCostUsd"] >= 0 and "aiCostPerCheckUsd" in econ
    assert (funnel["videosReceived"], funnel["videosPassed"], funnel["videosPaid"]) == (2, 1, 1)
    assert funnel["gmvEur"] == 100.0 and funnel["takeRatePct"] == 10.0 and funnel["eventsWithVideos"] == 1
    assert funnel["medianHoursToFirstVideo"] >= 0
    assert cover["videosChecked"] == 2 and cover["creators"] >= 4 and cover["verifiedCreators"] == 0
    assert 0 <= cover["creatorsWithTagsPct"] <= 100
    assert body["benchmarkMinCreators"] == 5  # two creators sent videos: every segment stays hidden
    assert body["benchmarks"] and all(row["hidden"] and "videos" not in row for row in body["benchmarks"])
    for user in ("usr_brand_volt", "usr_inf_andrei"):
        assert client.get("/platform/analytics", headers=auth(client, user)).status_code == 403


def test_benchmarks_show_numbers_above_the_privacy_floor(tmp_path):
    from .test_m1 import make
    client, _ = make(tmp_path, benchmark_min_creators=2)
    submit(client, "usr_inf_andrei")  # paid: 100 EUR gross
    submit(client, "usr_inf_vlad", caption="Energie la Sunwave cu VOLT! #ad")  # rejected
    rows = client.get("/platform/analytics", headers=auth(client, "usr_team_hypeup")).json()["benchmarks"]
    tiktok = next(r for r in rows if r["dimension"] == "PLATFORM" and r["segment"] == "TIKTOK")
    assert (tiktok["creators"], tiktok["videos"], tiktok["passRatePct"]) == (2, 2, 50.0)
    assert tiktok["medianCostPerPaidVideoEur"] == 100.0 and tiktok["topRejectionReason"]
    assert all(r["hidden"] for r in rows if r.get("creators", 0) < 2)
