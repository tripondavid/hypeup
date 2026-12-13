"""Milestone M2: offers and the budget, top-up paying waiting videos, suggestions, footage and clips. No network."""
import json

import httpx
import pytest

from contracts.schemas import TAGS, EventClip, SuggestedInfluencer
from hypeup_api import worker

from .test_m1 import EVENT, auth, event, ledger, make, mp4, submit


@pytest.fixture()
def app_client(tmp_path):
    return make(tmp_path)


def offer(client, influencer="inf_andrei_tiktok", price=100, user="usr_brand_volt", event_id=EVENT):
    return client.post("/offers", headers=auth(client, user), json={"campaignId": event_id, "influencerId": influencer,
                                                                     "offeredPayoutEur": price, "message": "Hi!"})


# ---- offers and budget
def test_offer_sets_money_aside_and_can_be_declined(app_client):
    client, _ = app_client
    sent = offer(client, price=120)
    assert sent.status_code == 201 and sent.json()["status"] == "PENDING"
    assert event(client)["committedEur"] == 120.0
    assert offer(client, price=50).json()["error"]["code"] == "OFFER_PENDING"
    declined = client.post(f"/offers/{sent.json()['id']}/decline", headers=auth(client, "usr_inf_andrei"))
    assert declined.json()["status"] == "DECLINED" and event(client)["committedEur"] == 0
    again = client.post(f"/offers/{sent.json()['id']}/accept", headers=auth(client, "usr_inf_andrei"))
    assert again.status_code == 409 and again.json()["error"]["code"] == "OFFER_ANSWERED"


def test_offer_above_free_budget_is_refused_with_amounts(app_client):
    client, _ = app_client
    assert offer(client, "inf_vlad_tiktok", price=250).status_code == 201
    refused = offer(client, price=100)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "BUDGET_EXHAUSTED"
    assert refused.json()["error"]["details"] == {"freeEur": 50.0, "neededEur": 100.0}


def test_only_the_recipient_answers_and_only_the_owner_sends(app_client):
    client, _ = app_client
    offer_id = offer(client).json()["id"]
    assert client.post(f"/offers/{offer_id}/accept", headers=auth(client, "usr_inf_vlad")).status_code == 403
    assert offer(client, user="usr_brand_nordic").status_code == 403
    mine = client.get("/offers", headers=auth(client, "usr_inf_andrei")).json()
    assert [o["id"] for o in mine] == [offer_id]
    assert client.get("/offers", headers=auth(client, "usr_inf_vlad")).json() == []
    assert [o["id"] for o in client.get(f"/offers?campaignId={EVENT}", headers=auth(client, "usr_brand_volt")).json()] == [offer_id]


def test_offer_video_end_to_end(app_client):
    client, _ = app_client
    offer_id = offer(client, price=150).json()["id"]
    client.post(f"/offers/{offer_id}/accept", headers=auth(client, "usr_inf_andrei"))
    sub_id = submit(client, "usr_inf_andrei", offer_id=offer_id).json()["id"]
    card = client.get(f"/submissions/{sub_id}/scorecard", headers=auth(client, "usr_brand_volt")).json()
    assert (card["payoutGrossEur"], card["feeEur"], card["payoutReleasedEur"]) == (150.0, 15.0, 135.0)
    after = event(client)
    assert after["escrowRemainingEur"] == 150.0 and after["committedEur"] == 0


def test_top_up_pays_videos_waiting_for_budget(app_client):
    client, _ = app_client
    offer(client, "inf_vlad_tiktok", price=250)  # leaves €50 free
    sub_id = submit(client, "usr_inf_andrei").json()["id"]
    waiting = client.get(f"/submissions/{sub_id}", headers=auth(client, "usr_inf_andrei")).json()
    assert waiting["status"] == "VERIFIED" and waiting["payoutStatus"] == "AWAITING_BUDGET"
    topped = client.post(f"/campaigns/{EVENT}/top-up", headers=auth(client, "usr_brand_volt"), json={"amountEur": 100})
    assert topped.status_code == 200
    assert topped.json()["budgetEur"] == 400.0 and topped.json()["escrowRemainingEur"] == 300.0
    paid = client.get(f"/submissions/{sub_id}", headers=auth(client, "usr_inf_andrei")).json()
    assert paid["payoutStatus"] == "PAID"
    card = client.get(f"/submissions/{sub_id}/scorecard", headers=auth(client, "usr_inf_andrei")).json()
    assert (card["payoutGrossEur"], card["feeEur"], card["payoutReleasedEur"]) == (100.0, 10.0, 90.0)
    assert ledger(client) == [("LOCK", 300.0), ("LOCK", 100.0), ("RELEASE", 90.0), ("FEE", 10.0)]


def test_top_up_with_more_videos_after_all_slots_are_paid(app_client):
    client, _ = app_client
    ids = [submit(client, u).json()["id"] for u in ["usr_inf_andrei", "usr_inf_vlad", "usr_inf_maria", "usr_inf_elena"]]
    assert client.get(f"/submissions/{ids[-1]}", headers=auth(client, "usr_inf_elena")).json()["payoutStatus"] == "AWAITING_BUDGET"
    client.post(f"/campaigns/{EVENT}/top-up", headers=auth(client, "usr_brand_volt"), json={"amountEur": 100, "addVideos": 1})
    assert client.get(f"/submissions/{ids[-1]}", headers=auth(client, "usr_inf_elena")).json()["payoutStatus"] == "PAID"
    assert event(client)["maxVideos"] == 4 and event(client)["escrowRemainingEur"] == 0


# ---- suggestions
def test_tag_suggestions_offline(app_client):
    client, _ = app_client
    tags = client.post("/suggestions/tags", headers=auth(client, "usr_brand_volt"),
                       json={"title": "Summer music festival", "description": "DJs all night on the beach"}).json()["tags"]
    assert {"music", "festival", "nightlife", "travel"} <= set(tags) and set(tags) <= set(TAGS) and len(tags) <= 5


def test_tag_suggestions_from_worker_and_bad_worker_answer(tmp_path, monkeypatch):
    answers = iter([{"tags": ["food", "food", "travel"]}, {"tags": ["not-a-tag"]}])
    monkeypatch.setattr(worker.httpx, "post", lambda url, json, timeout: httpx.Response(
        200, json=next(answers), request=httpx.Request("POST", url)))
    client, _ = make(tmp_path, worker_mode="worker")
    body = {"title": "Coffee and concerts", "description": "Live gigs"}
    first = client.post("/suggestions/tags", headers=auth(client, "usr_brand_volt"), json=body).json()["tags"]
    assert first == ["food", "travel"]
    fallback = client.post("/suggestions/tags", headers=auth(client, "usr_brand_volt"), json=body).json()["tags"]
    assert "concerts" in fallback


def test_suggested_influencers_ranked_with_reasons(app_client):
    client, _ = app_client
    found = client.get(f"/campaigns/{EVENT}/suggested-influencers", headers=auth(client, "usr_brand_volt")).json()
    [SuggestedInfluencer.model_validate(s) for s in found]
    ids = [s["influencer"]["id"] for s in found]
    assert ids[0] == "inf_andrei_tiktok" and "inf_elena_tiktok" not in ids
    assert found[0]["reasons"][0].startswith("3 of 3 tags")
    assert client.get(f"/campaigns/{EVENT}/suggested-influencers", headers=auth(client, "usr_brand_nordic")).status_code == 403


# ---- footage and clips
def upload_footage(client, seconds=48.0, user="usr_brand_volt"):
    return client.post(f"/campaigns/{EVENT}/footage", headers=auth(client, user),
                       files={"video": ("show.mp4", mp4(seconds), "video/mp4")})


def put_demo_clips(app):
    demo = app.state.settings.uploads_dir / "demo"
    demo.mkdir(parents=True, exist_ok=True)
    for name in ["highlight-1.mp4", "highlight-2.mp4", "highlight-3.mp4", "volt.png"]:
        (demo / name).write_bytes(b"x")


def test_footage_duration_and_unreadable_video(app_client):
    client, _ = app_client
    footage = upload_footage(client).json()
    assert footage["durationSec"] == 48.0 and footage["videoUrl"].startswith("/media/footage/")
    bad = client.post(f"/campaigns/{EVENT}/footage", headers=auth(client, "usr_brand_volt"),
                      files={"video": ("x.mp4", b"not a video", "video/mp4")})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "UNREADABLE_VIDEO"
    assert upload_footage(client, user="usr_brand_nordic").status_code == 403


def test_offline_clips_from_the_rehearsal_pack(app_client):
    client, app = app_client
    footage_id = upload_footage(client).json()["id"]
    no_cache = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "HIGHLIGHTS"})
    assert no_cache.status_code == 503 and no_cache.json()["error"]["code"] == "WORKER_UNAVAILABLE"
    put_demo_clips(app)
    clips = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "HIGHLIGHTS"}).json()
    assert len(clips) == 3 and all(c["footageId"] == footage_id and c["title"].endswith("(offline)") for c in clips)
    listed = client.get(f"/campaigns/{EVENT}/clips", headers=auth(client, "usr_inf_andrei")).json()
    assert [c["id"] for c in listed] == [c["id"] for c in clips]
    short = upload_footage(client, seconds=20).json()["id"]  # only the 6-18 s rehearsal clip fits in 20 s
    assert len(client.post(f"/footage/{short}/clips", headers=auth(client, "usr_brand_volt"),
                           json={"mode": "HIGHLIGHTS"}).json()) == 1


def test_clips_from_worker_and_hook_edit(tmp_path, monkeypatch):
    client, app = make(tmp_path, worker_mode="worker")
    put_demo_clips(app)
    calls = []

    def fake_worker(url, json, timeout):
        calls.append((url.rsplit("/", 1)[-1], json))
        if url.endswith("/clips"):
            f = json["footage"]
            body = [{"id": "w1", "campaignId": f["campaignId"], "footageId": f["id"], "title": "Sponsor moment",
                     "mode": json["mode"], "reasonTag": "SPONSOR_VISIBLE", "startSec": 10, "endSec": 22,
                     "hookText": "Spot the can", "aspectRatio": "9:16", "reframe": "LOGO_AWARE_CROP",
                     "clipUrl": str(app.state.settings.uploads_dir / "clips" / "w1.mp4")}]
        else:
            body = {**json["clip"], "clipUrl": "/media/clips/w1-v2.mp4"}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))
    monkeypatch.setattr(worker.httpx, "post", fake_worker)
    footage_id = upload_footage(client, seconds=80.0).json()["id"]
    clips = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "SPONSOR"}).json()
    sent = calls[0][1]
    assert calls[0][0] == "clips" and sent["brandName"] == "VOLT"
    assert sent["sponsorLogoPath"] == str(app.state.settings.uploads_dir / "demo" / "volt.png")
    assert clips[0]["clipUrl"] == "/media/clips/w1.mp4" and clips[0]["reframe"] == "LOGO_AWARE_CROP"
    assert clips[0]["id"] == "w1"  # kept, so the worker's re-render finds its clean cut
    again = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "SPONSOR"}).json()
    assert [c["id"] for c in again] == ["w1"]  # same footage and mode: replaced, no duplicate id
    other = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "HIGHLIGHTS"}).json()
    assert other[0]["id"] != "w1"  # a different mode reusing the id gets a new one
    clip_id = clips[0]["id"]
    edited = client.patch(f"/clips/{clip_id}", headers=auth(client, "usr_brand_volt"), json={"hookText": "Wait for it"}).json()
    assert edited["hookText"] == "Wait for it" and edited["clipUrl"] == "/media/clips/w1-v2.mp4"
    EventClip.model_validate(edited)
    extended = client.patch(f"/clips/{clip_id}", headers=auth(client, "usr_brand_volt"), json={"endSec": 40, "reanalyze": False})
    assert extended.status_code == 200 and extended.json()["endSec"] == 40
    too_long = client.patch(f"/clips/{clip_id}", headers=auth(client, "usr_brand_volt"), json={"endSec": 75})
    assert too_long.status_code == 422
    too_short = client.patch(f"/clips/{clip_id}", headers=auth(client, "usr_brand_volt"), json={"endSec": 10.2})
    assert too_short.status_code == 422
    assert client.patch(f"/clips/{clip_id}", headers=auth(client, "usr_brand_nordic"), json={"hookText": "x"}).status_code == 403


def test_event_lists_all_its_recordings(app_client):
    client, app = app_client
    first = upload_footage(client, seconds=48).json()
    second = upload_footage(client, seconds=30).json()
    listed = client.get(f"/campaigns/{EVENT}/footage", headers=auth(client, "usr_brand_volt"))
    assert listed.status_code == 200
    assert [f["id"] for f in listed.json()] == [second["id"], first["id"]]  # newest first
    assert [f["durationSec"] for f in listed.json()] == [30.0, 48.0]
    put_demo_clips(app)
    for footage in (first, second):  # clipping one recording does not replace the other's clips
        client.post(f"/footage/{footage['id']}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "HIGHLIGHTS"})
    sources = {c["footageId"] for c in client.get(f"/campaigns/{EVENT}/clips", headers=auth(client, "usr_brand_volt")).json()}
    assert sources == {first["id"], second["id"]}
    assert client.get(f"/campaigns/{EVENT}/footage", headers=auth(client, "usr_brand_nordic")).status_code == 403
    assert client.get(f"/campaigns/{EVENT}/footage", headers=auth(client, "usr_inf_andrei")).status_code == 403


def test_clip_deletion_only_removes_the_selected_clip(app_client):
    client, app = app_client
    owner = auth(client, "usr_brand_volt")
    footage_id = upload_footage(client).json()["id"]
    put_demo_clips(app)
    clips = client.post(f"/footage/{footage_id}/clips", headers=owner, json={"mode": "HIGHLIGHTS"}).json()
    url = f"/clips/{clips[0]['id']}"
    assert client.delete(url, headers=auth(client, "usr_brand_nordic")).status_code == 403
    assert client.delete(url, headers=auth(client, "usr_inf_andrei")).status_code == 403
    assert client.delete(url, headers=owner).status_code == 204
    assert client.delete(url, headers=owner).status_code == 404
    remaining = client.get(f"/campaigns/{EVENT}/clips", headers=owner).json()
    assert [clip["id"] for clip in remaining] == [clip["id"] for clip in clips[1:]]
    assert client.get(f"/campaigns/{EVENT}/footage", headers=owner).json()[0]["id"] == footage_id


def test_clips_say_which_phrase_they_were_cut_for(app_client):
    """The live phrase search cuts one clip per time the phrase is said; the clip keeps the phrase, so the web can
    tell it apart from a Highlights clip of the same moment."""
    client, app = app_client
    put_demo_clips(app)
    footage_id = upload_footage(client, seconds=20).json()["id"]
    said = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"),
                       json={"mode": "HIGHLIGHTS", "maxClips": 1, "phrase": "  mergem la hackathon "}).json()
    assert [c["phrase"] for c in said] == ["mergem la hackathon"]
    listed = client.get(f"/campaigns/{EVENT}/clips", headers=auth(client, "usr_inf_andrei")).json()
    assert [c.get("phrase") for c in listed] == ["mergem la hackathon"]
    other = upload_footage(client, seconds=20).json()["id"]
    plain = client.post(f"/footage/{other}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "HIGHLIGHTS"}).json()
    assert all("phrase" not in c for c in plain)  # picked by mode alone: no phrase
    too_long = client.post(f"/footage/{other}/clips", headers=auth(client, "usr_brand_volt"),
                           json={"mode": "HIGHLIGHTS", "phrase": "x" * 81})
    assert too_long.status_code == 422


def test_clip_studio_manual_analyze_visibility_routing_and_cleanup(tmp_path, monkeypatch):
    client, app = make(tmp_path, worker_mode="worker")
    put_demo_clips(app)
    owner = auth(client, "usr_brand_volt")
    inf = auth(client, "usr_inf_andrei")
    other_brand = auth(client, "usr_brand_nordic")
    calls = []
    fail_analyze = False

    def fake_worker(url, json, timeout):
        route = url.rsplit("/", 1)[-1]
        calls.append((route, json))
        if route == "clips":
            f = json["footage"]
            return httpx.Response(200, json=[{
                "id": "ai1", "campaignId": f["campaignId"], "footageId": f["id"], "title": "AI Pick",
                "mode": json["mode"], "reasonTag": "CROWD_PEAK", "startSec": 2, "endSec": 12,
                "aspectRatio": json["aspectRatio"], "reframe": "CENTER_CROP",
                "clipUrl": str(app.state.settings.uploads_dir / "clips" / "ai1.mp4"),
            }], request=httpx.Request("POST", url))
        if route == "analyze-clip":
            if fail_analyze:
                raise httpx.ConnectError("worker down")
            clip = json["clip"]
            cid = clip["id"]
            return httpx.Response(200, json={
                **clip,
                "reasonTag": "SPONSOR_VISIBLE",
                "reason": "VOLT can held up clearly while crowd cheers",
                "transcriptSnippet": "Grab a cold VOLT now",
                "transcriptWords": [{"word": "VOLT", "start": 1.2, "end": 1.6, "confidence": 0.98}],
                "trackedBoxes": [{"tSec": 0.0, "detections": [
                    {"trackId": 1, "label": "VOLT", "isCompetitor": False, "confidence": 0.97,
                     "box2d": [200, 300, 450, 460], "screenAreaPct": 4.0}
                ]}],
                "reframe": "LOGO_AWARE_CROP",
                "reframeGeometry": {"srcWidth": 1920, "srcHeight": 1080, "dstWidth": 720, "dstHeight": 1280,
                                    "method": "LOGO_AWARE_CROP",
                                    "cropTrack": [{"tSec": 0.0, "x": 400.0, "y": 0.0, "w": 607.5, "h": 1080.0}]},
                "clipUrl": f"/media/clips/{cid}_v1.mp4",
            }, request=httpx.Request("POST", url))
        return httpx.Response(200, json={
            **json["clip"],
            "clipUrl": f"/media/clips/{json['clip']['id']}_v2.mp4",
            "reframe": "FIT_BLUR_PAD" if json["clip"]["aspectRatio"] != "9:16" else "CENTER_CROP",
        }, request=httpx.Request("POST", url))

    monkeypatch.setattr(worker.httpx, "post", fake_worker)
    footage_id = upload_footage(client, seconds=48.0).json()["id"]

    # Invalid manual clip bounds -> 422
    assert client.post(f"/footage/{footage_id}/clips/manual", headers=owner,
                       json={"startSec": 10, "endSec": 10.2}).status_code == 422
    assert client.post(f"/footage/{footage_id}/clips/manual", headers=owner,
                       json={"startSec": 5, "endSec": 60}).status_code == 422

    # 1. Create manual clip -> 201 ANALYZING, PRIVATE_BRAND, completes background /analyze-clip -> READY
    created = client.post(f"/footage/{footage_id}/clips/manual", headers=owner,
                          json={"startSec": 5, "endSec": 20, "title": "Stage shoutout", "mode": "HIGHLIGHTS"})
    assert created.status_code == 201
    manual_id = created.json()["id"]
    assert created.json()["origin"] == "MANUAL" and created.json()["visibility"] == "PRIVATE_BRAND"
    assert created.json()["status"] == "ANALYZING"
    assert calls[-1][0] == "analyze-clip" and calls[-1][1]["targetBrandName"] == "VOLT"
    assert calls[-1][1]["sponsorLogoPath"] == str(app.state.settings.uploads_dir / "demo" / "volt.png")

    # Background task completed: owner sees READY + trackedBoxes, influencer does NOT see PRIVATE_BRAND, other brand -> 403
    brand_list = client.get(f"/campaigns/{EVENT}/clips", headers=owner).json()
    manual = next(c for c in brand_list if c["id"] == manual_id)
    assert manual["status"] == "READY" and manual["transcriptSnippet"] == "Grab a cold VOLT now"
    assert manual["trackedBoxes"][0]["detections"][0]["label"] == "VOLT"
    assert manual["reframeGeometry"]["method"] == "LOGO_AWARE_CROP"
    assert client.get(f"/campaigns/{EVENT}/clips", headers=inf).json() == []
    assert client.get(f"/campaigns/{EVENT}/clips", headers=other_brand).status_code == 403

    # 2. Re-running AI clips preserves MANUAL clips in same mode
    ai_clips = client.post(f"/footage/{footage_id}/clips", headers=owner,
                           json={"mode": "HIGHLIGHTS", "maxClips": 6}).json()
    assert len(ai_clips) == 1
    after_ai = client.get(f"/campaigns/{EVENT}/clips", headers=owner).json()
    assert {c["id"] for c in after_ai} == {manual_id, "ai1"}

    # 3. Smart routing on PATCH /clips/{id}
    calls_before = len(calls)
    meta_only = client.patch(f"/clips/{manual_id}", headers=owner, json={"title": "Renamed shoutout"})
    assert meta_only.status_code == 200 and meta_only.json()["title"] == "Renamed shoutout"
    assert len(calls) == calls_before  # 0 worker calls for title/reason metadata edit

    hook_only = client.patch(f"/clips/{manual_id}", headers=owner, json={"hookText": "Catch the can"})
    assert hook_only.status_code == 200 and hook_only.json()["clipUrl"].endswith("_v2.mp4")
    assert calls[-1][0] == "render-clip"

    aspect_only = client.patch(f"/clips/{manual_id}", headers=owner, json={"aspectRatio": "1:1"})
    assert aspect_only.status_code == 200 and aspect_only.json()["reframe"] == "FIT_BLUR_PAD"
    assert calls[-1][0] == "render-clip"

    trim_shift = client.patch(f"/clips/{manual_id}", headers=owner, json={"startSec": 8, "endSec": 26})
    assert trim_shift.status_code == 200 and trim_shift.json()["status"] == "ANALYZING"
    assert calls[-1][0] == "analyze-clip"

    # 4. Visibility toggle & influencer filtering
    shared = client.patch(f"/clips/{manual_id}/visibility", headers=owner,
                          json={"visibility": "SHARED_WITH_CREATORS"})
    assert shared.status_code == 200 and shared.json()["visibility"] == "SHARED_WITH_CREATORS"
    inf_clips = client.get(f"/campaigns/{EVENT}/clips", headers=inf).json()
    assert {c["id"] for c in inf_clips} == {manual_id, "ai1"}

    # 5. Explicit POST /clips/{id}/analyze + graceful FAILED state keeping clipUrl when worker goes down
    fail_analyze = True
    reanalyze = client.post(f"/clips/{manual_id}/analyze", headers=owner, json={"snapToSentences": True})
    assert reanalyze.status_code == 202 and reanalyze.json()["status"] == "ANALYZING"
    failed = next(c for c in client.get(f"/campaigns/{EVENT}/clips", headers=owner).json() if c["id"] == manual_id)
    assert failed["status"] == "FAILED" and failed["clipUrl"].endswith("_v1.mp4")
    # Influencers must NOT see FAILED clips even when shared
    assert [c["id"] for c in client.get(f"/campaigns/{EVENT}/clips", headers=inf).json()] == ["ai1"]

    # 6. DELETE /clips/{id} cleans up all render/clean/meta files in uploads/clips without touching footage
    clips_dir = app.state.settings.uploads_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    for fname in [f"{manual_id}.mp4", f"{manual_id}_clean.mp4", f"{manual_id}_clean.meta.json", f"{manual_id}_v1.mp4"]:
        (clips_dir / fname).write_bytes(b"clip")
    assert client.delete(f"/clips/{manual_id}", headers=owner).status_code == 204
    for fname in [f"{manual_id}.mp4", f"{manual_id}_clean.mp4", f"{manual_id}_clean.meta.json", f"{manual_id}_v1.mp4"]:
        assert not (clips_dir / fname).exists()


def test_worker_mode_does_not_fallback_to_offline_clips(tmp_path, monkeypatch):
    client, app = make(tmp_path, worker_mode="worker")
    put_demo_clips(app)
    footage_id = upload_footage(client).json()["id"]

    def dead_worker(*_args, **_kwargs):
        raise httpx.ConnectError("worker unreachable")

    monkeypatch.setattr(worker.httpx, "post", dead_worker)
    resp = client.post(f"/footage/{footage_id}/clips", headers=auth(client, "usr_brand_volt"), json={"mode": "HIGHLIGHTS"})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "WORKER_UNAVAILABLE"
