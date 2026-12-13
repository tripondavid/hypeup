"""Cross-service HTTP end-to-end regression suite for HYPEUP (`services/ai-worker` + `apps/api`).

Boots both real FastAPI services on ephemeral localhost ports against an isolated temp SQLite DB
and temp `uploads/` directory with `MOCK_AI=true`, `WORKER_MODE=worker`, and `NO_PROXY` enabled.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKER_DIR = REPO_ROOT / "services" / "ai-worker"
API_DIR = REPO_ROOT / "apps" / "api"

for _p in (str(REPO_ROOT), str(WORKER_DIR), str(API_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from contracts.schemas import EventClip as ContractEventClip  # noqa: E402
from pipelines.audit import find_spoken_matches  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _python_for(venv_dir: Path) -> str:
    candidate = venv_dir / "bin" / "python"
    return str(candidate) if candidate.is_file() else sys.executable


def _fixture_video() -> Path:
    for candidate in (
        REPO_ROOT / "uploads" / "demo" / "festival-fixture.mp4",
        REPO_ROOT / "apps" / "web" / "public" / "demo" / "festival-fixture.mp4",
    ):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("festival-fixture.mp4 not found in uploads/demo or apps/web/public/demo")


def _fixture_logo() -> Path:
    for candidate in (
        REPO_ROOT / "uploads" / "demo" / "volt.png",
        REPO_ROOT / "apps" / "web" / "public" / "demo" / "volt.png",
    ):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("volt.png not found in uploads/demo or apps/web/public/demo")


def _wait_health(client: httpx.Client, url: str, name: str, proc: subprocess.Popen[bytes], log_path: Path) -> dict:
    deadline = time.monotonic() + 25.0
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            logs = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
            raise RuntimeError(f"{name} exited early ({proc.returncode}). Logs:\n{logs}")
        try:
            resp = client.get(url, timeout=1.5)
            if resp.status_code == 200:
                return resp.json()
            last_err = f"HTTP {resp.status_code}: {resp.text}"
        except Exception as exc:  # pragma: no cover - startup poll
            last_err = str(exc)
        time.sleep(0.2)
    logs = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    raise RuntimeError(f"Timed out waiting for {name} at {url} ({last_err}). Logs:\n{logs}")


def _terminate_proc(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _login(client: httpx.Client, api_url: str, user_id: str) -> dict[str, str]:
    resp = client.post(f"{api_url}/auth/login", json={"userId": user_id})
    assert resp.status_code == 200, f"Login failed for {user_id}: {resp.text}"
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _poll_until(fn, timeout: float = 20.0, interval: float = 0.25):
    deadline = time.monotonic() + timeout
    last_val = None
    while time.monotonic() < deadline:
        last_val = fn()
        if last_val:
            return last_val
        time.sleep(interval)
    raise AssertionError(f"Condition not met within {timeout}s (last={last_val!r})")


@pytest.fixture(scope="module")
def stack():
    worker_port = _free_port()
    api_port = _free_port()
    while api_port == worker_port:
        api_port = _free_port()

    with tempfile.TemporaryDirectory(prefix="hypeup_e2e_") as raw_tmp:
        tmp_dir = Path(raw_tmp)
        tmp_db = tmp_dir / "hypeup_e2e.db"
        tmp_uploads = tmp_dir / "uploads"
        (tmp_uploads / "demo").mkdir(parents=True, exist_ok=True)
        shutil.copy2(_fixture_logo(), tmp_uploads / "demo" / "volt.png")
        shutil.copy2(_fixture_video(), tmp_uploads / "demo" / "festival-fixture.mp4")

        worker_log = tmp_dir / "worker.log"
        api_log = tmp_dir / "api.log"

        base_env = os.environ.copy()
        base_env.update({
            "MOCK_AI": "true",
            "WORKER_MODE": "worker",
            "DATABASE_URL": f"sqlite:///{tmp_db}",
            "UPLOADS_DIR": str(tmp_uploads),
            "AI_WORKER_URL": f"http://127.0.0.1:{worker_port}",
            "API_CORS_ORIGINS": "http://localhost:3000,http://127.0.0.1:3000",
            "NO_PROXY": "localhost,127.0.0.1",
            "no_proxy": "localhost,127.0.0.1",
        })

        worker_env = {**base_env, "PYTHONPATH": os.pathsep.join([str(REPO_ROOT), str(WORKER_DIR)])}
        api_env = {**base_env, "PYTHONPATH": os.pathsep.join([str(REPO_ROOT), str(API_DIR)])}

        w_file = worker_log.open("wb")
        a_file = api_log.open("wb")
        worker_proc = subprocess.Popen(
            [
                _python_for(WORKER_DIR / ".venv"),
                "-m",
                "uvicorn",
                "main:app",
                "--app-dir",
                str(WORKER_DIR),
                "--host",
                "127.0.0.1",
                "--port",
                str(worker_port),
            ],
            cwd=str(REPO_ROOT),
            env=worker_env,
            stdout=w_file,
            stderr=subprocess.STDOUT,
        )
        api_proc = subprocess.Popen(
            [
                _python_for(API_DIR / ".venv"),
                "-m",
                "uvicorn",
                "--factory",
                "hypeup_api.main:create_app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
            ],
            cwd=str(REPO_ROOT),
            env=api_env,
            stdout=a_file,
            stderr=subprocess.STDOUT,
        )

        worker_url = f"http://127.0.0.1:{worker_port}"
        api_url = f"http://127.0.0.1:{api_port}"

        try:
            with httpx.Client(trust_env=False, timeout=30.0) as client:
                w_health = _wait_health(client, f"{worker_url}/health", "ai-worker", worker_proc, worker_log)
                a_health = _wait_health(client, f"{api_url}/health", "api", api_proc, api_log)
                assert w_health["ok"] is True and w_health["mockAi"] is True
                assert a_health["ok"] is True and a_health["service"] == "api"
                yield {
                    "client": client,
                    "worker_url": worker_url,
                    "api_url": api_url,
                    "uploads_dir": tmp_uploads,
                    "fixture_video": _fixture_video(),
                    "fixture_logo": _fixture_logo(),
                }
        finally:
            _terminate_proc(api_proc)
            _terminate_proc(worker_proc)
            a_file.close()
            w_file.close()


def test_contract_and_config_parity(stack):
    ts_text = (REPO_ROOT / "contracts" / "types.ts").read_text(encoding="utf-8")
    m = re.search(r"export interface EventClip\s*\{(.*?)\n\}", ts_text, re.DOTALL)
    assert m is not None, "EventClip interface missing in contracts/types.ts"
    ts_body = m.group(1)

    for field in ("trackedBoxes", "reframeGeometry", "transcriptWords", "origin", "status", "visibility", "reason"):
        assert field in ContractEventClip.model_fields, f"{field} missing on schemas.EventClip"
        assert re.search(rf"\b{re.escape(field)}\??\s*:", ts_body), f"{field} missing on types.ts EventClip"

    client: httpx.Client = stack["client"]
    api_url: str = stack["api_url"]
    worker_url: str = stack["worker_url"]
    brand_headers = _login(client, api_url, "usr_brand_volt")

    with stack["fixture_video"].open("rb") as fh:
        ftg_resp = client.post(
            f"{api_url}/campaigns/cmp_sunwave_volt/footage",
            headers=brand_headers,
            files={"video": ("fixture.mp4", fh, "video/mp4")},
        )
    assert ftg_resp.status_code == 201, ftg_resp.text
    footage = ftg_resp.json()
    footage_path = str(stack["uploads_dir"] / footage["videoUrl"].removeprefix("/media/"))

    # maxClips 1..6 accepted; 7 rejected with 422 on both services
    ok_worker = client.post(
        f"{worker_url}/clips",
        json={"footage": footage, "footagePath": footage_path, "mode": "HIGHLIGHTS", "maxClips": 6},
    )
    assert ok_worker.status_code == 200, ok_worker.text
    bad_worker = client.post(
        f"{worker_url}/clips",
        json={"footage": footage, "footagePath": footage_path, "mode": "HIGHLIGHTS", "maxClips": 7},
    )
    assert bad_worker.status_code == 422

    ok_api = client.post(
        f"{api_url}/footage/{footage['id']}/clips",
        headers=brand_headers,
        json={"mode": "HIGHLIGHTS", "maxClips": 6},
    )
    assert ok_api.status_code == 200, ok_api.text
    bad_api = client.post(
        f"{api_url}/footage/{footage['id']}/clips",
        headers=brand_headers,
        json={"mode": "HIGHLIGHTS", "maxClips": 7},
    )
    assert bad_api.status_code == 422

    # Clip duration bounds: 0.5..60s accepted, <0.5s and >60s rejected on both services
    sample_clip = ok_api.json()[0]
    bad_short_worker = client.post(
        f"{worker_url}/render-clip",
        json={"clip": {**sample_clip, "startSec": 1.0, "endSec": 1.2}, "footagePath": footage_path},
    )
    assert bad_short_worker.status_code == 422
    bad_long_worker = client.post(
        f"{worker_url}/render-clip",
        json={"clip": {**sample_clip, "startSec": 0.0, "endSec": 65.0}, "footagePath": footage_path},
    )
    assert bad_long_worker.status_code == 422

    bad_short_api = client.patch(
        f"{api_url}/clips/{sample_clip['id']}",
        headers=brand_headers,
        json={"startSec": 1.0, "endSec": 1.2},
    )
    assert bad_short_api.status_code == 422


def test_pillar2_audit_and_escrow_integrity(stack):
    # Direct unit sanity check for spoken compound matching & short-brand negative guard
    words = [
        {"word": "Energie", "start": 0.4, "end": 0.8},
        {"word": "hack", "start": 1.0, "end": 1.3},
        {"word": "stage", "start": 1.35, "end": 1.7},
        {"word": "revolt", "start": 2.0, "end": 2.5},
    ]
    assert len(find_spoken_matches(words, "Energie hack stage revolt", "hackstage")) == 1
    assert find_spoken_matches(words, "Energie hack stage revolt", "VOLT") == []

    client: httpx.Client = stack["client"]
    api_url: str = stack["api_url"]
    brand_headers = _login(client, api_url, "usr_brand_volt")
    andrei_headers = _login(client, api_url, "usr_inf_andrei")
    maria_headers = _login(client, api_url, "usr_inf_maria")

    ends_at = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    campaign_payload = {
        "title": "HackStage Escrow Regression",
        "description": "Show HackStage energy.",
        "websiteUrl": "https://example.com/hackstage",
        "tags": ["tech", "music"],
        "maxVideos": 2,
        "maxVideosPerInfluencer": 1,
        "payoutPerVideoEur": 100,
        "endsAt": ends_at,
        "rules": {
            "targetBrandName": "hackstage",
            "requiredSpokenPhrase": "hackstage",
            "minBrandMentions": 1,
            "requireLogoVisibility": True,
            "minLogoAreaPct": 0.5,
            "blockNegativeSentiment": True,
            "requireCampaignDisclosure": True,
            "bannedCompetitors": ["Red Bull"],
            "blockHateSpeech": True,
            "minDurationSec": 5,
            "maxDurationSec": 60,
            "requiredHashtags": ["#hackstage"],
        },
    }
    with stack["fixture_logo"].open("rb") as logo_fh:
        cmp_resp = client.post(
            f"{api_url}/campaigns",
            headers=brand_headers,
            files={"logo": ("volt.png", logo_fh, "image/png")},
            data={"data": json.dumps(campaign_payload)},
        )
    assert cmp_resp.status_code == 201, cmp_resp.text
    campaign = cmp_resp.json()
    cid = campaign["id"]
    assert campaign["budgetEur"] == 200.0 and campaign["escrowRemainingEur"] == 200.0

    # 1. Passing submission (uses compound "hack stage" in caption + real api->worker /audit)
    with stack["fixture_video"].open("rb") as vid_fh:
        sub_ok = client.post(
            f"{api_url}/submissions",
            headers=andrei_headers,
            files={"video": ("pass.mp4", vid_fh, "video/mp4")},
            data={"data": json.dumps({
                "campaignId": cid,
                "platform": "TIKTOK",
                "caption": "Energie maxima la hack stage! #hackstage #ad",
            })},
        )
    assert sub_ok.status_code == 201, sub_ok.text
    sub_ok_id = sub_ok.json()["id"]

    final_ok = _poll_until(lambda: (
        r.json() if (r := client.get(f"{api_url}/submissions/{sub_ok_id}", headers=andrei_headers)).json()["status"]
        in {"VERIFIED", "REJECTED", "NEEDS_REVIEW"} else None
    ))
    assert final_ok["status"] == "VERIFIED", final_ok
    assert final_ok["payoutStatus"] == "PAID", final_ok

    card_ok = client.get(f"{api_url}/submissions/{sub_ok_id}/scorecard", headers=brand_headers).json()
    by_rule = {row["ruleKey"]: row["result"] for row in card_ok["ruleChecks"]}
    assert by_rule["brand_mentions"] == "PASSED"
    assert by_rule["spoken_phrase"] == "PASSED"
    assert by_rule["logo_visibility"] == "PASSED"
    assert by_rule["hashtags"] == "PASSED"
    assert card_ok["payoutGrossEur"] == 100.0
    assert card_ok["feeEur"] == 10.0
    assert card_ok["payoutReleasedEur"] == 90.0

    after_pass_cmp = client.get(f"{api_url}/campaigns/{cid}", headers=brand_headers).json()
    assert after_pass_cmp["escrowRemainingEur"] == 100.0

    andrei_ledger = client.get(f"{api_url}/influencers/me/ledger", headers=andrei_headers).json()
    releases = [entry for entry in andrei_ledger if entry.get("submissionId") == sub_ok_id]
    assert len(releases) == 1 and releases[0]["type"] == "RELEASE" and releases[0]["amountEur"] == 90.0

    # 2. Banned competitor rejection path leaves escrow untouched
    with stack["fixture_video"].open("rb") as vid_fh:
        sub_bad = client.post(
            f"{api_url}/submissions",
            headers=maria_headers,
            files={"video": ("reject.mp4", vid_fh, "video/mp4")},
            data={"data": json.dumps({
                "campaignId": cid,
                "platform": "TIKTOK",
                "caption": "Better than Red Bull at hack stage #hackstage #ad",
            })},
        )
    assert sub_bad.status_code == 201, sub_bad.text
    sub_bad_id = sub_bad.json()["id"]

    final_bad = _poll_until(lambda: (
        r.json() if (r := client.get(f"{api_url}/submissions/{sub_bad_id}", headers=maria_headers)).json()["status"]
        in {"VERIFIED", "REJECTED", "NEEDS_REVIEW"} else None
    ))
    assert final_bad["status"] == "REJECTED", final_bad

    card_bad = client.get(f"{api_url}/submissions/{sub_bad_id}/scorecard", headers=brand_headers).json()
    by_rule_bad = {row["ruleKey"]: row["result"] for row in card_bad["ruleChecks"]}
    assert by_rule_bad["brand_safety"] == "FAILED"

    after_reject_cmp = client.get(f"{api_url}/campaigns/{cid}", headers=brand_headers).json()
    assert after_reject_cmp["escrowRemainingEur"] == 100.0
    cmp_ledger = client.get(f"{api_url}/campaigns/{cid}/ledger", headers=brand_headers).json()
    assert not any(entry.get("submissionId") == sub_bad_id for entry in cmp_ledger)


def test_pillar1_clip_studio_golden_flow(stack):
    client: httpx.Client = stack["client"]
    api_url: str = stack["api_url"]
    uploads_dir: Path = stack["uploads_dir"]
    brand_headers = _login(client, api_url, "usr_brand_volt")
    other_brand_headers = _login(client, api_url, "usr_brand_nordic")
    inf_headers = _login(client, api_url, "usr_inf_andrei")

    # 1. Upload footage & run automated Sponsor clips
    with stack["fixture_video"].open("rb") as vid_fh:
        ftg_resp = client.post(
            f"{api_url}/campaigns/cmp_sunwave_volt/footage",
            headers=brand_headers,
            files={"video": ("festival.mp4", vid_fh, "video/mp4")},
        )
    assert ftg_resp.status_code == 201, ftg_resp.text
    footage = ftg_resp.json()
    footage_disk_path = uploads_dir / footage["videoUrl"].removeprefix("/media/")
    assert footage_disk_path.is_file()

    ai_resp = client.post(
        f"{api_url}/footage/{footage['id']}/clips",
        headers=brand_headers,
        json={"mode": "SPONSOR", "aspectRatio": "9:16", "maxClips": 2},
    )
    assert ai_resp.status_code == 200, ai_resp.text
    ai_clips = ai_resp.json()
    assert len(ai_clips) >= 1
    for c in ai_clips:
        assert c.get("reframeGeometry") is not None
        assert c.get("reason")
        disk_mp4 = uploads_dir / c["clipUrl"].removeprefix("/media/")
        assert disk_mp4.is_file() and disk_mp4.stat().st_size > 1000
    assert any(len(c.get("trackedBoxes") or []) > 0 for c in ai_clips)

    # 2. Create manual clip (18s span verifies >15s support) -> ANALYZING -> READY
    manual_resp = client.post(
        f"{api_url}/footage/{footage['id']}/clips/manual",
        headers=brand_headers,
        json={"startSec": 4.0, "endSec": 22.0, "title": "Manual stage drop", "mode": "SPONSOR"},
    )
    assert manual_resp.status_code == 201, manual_resp.text
    created_manual = manual_resp.json()
    manual_id = created_manual["id"]
    assert created_manual["origin"] == "MANUAL"
    assert created_manual["visibility"] == "PRIVATE_BRAND"

    ready_manual = _poll_until(lambda: next(
        (c for c in client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=brand_headers).json()
         if c["id"] == manual_id and c.get("status") == "READY"),
        None,
    ))
    assert len(ready_manual.get("trackedBoxes") or []) > 0
    assert ready_manual.get("reframeGeometry") is not None
    assert ready_manual.get("transcriptSnippet")

    # 3. Re-running automated AI clips on same footage preserves MANUAL clip
    rerun_hl = client.post(
        f"{api_url}/footage/{footage['id']}/clips",
        headers=brand_headers,
        json={"mode": "HIGHLIGHTS", "aspectRatio": "9:16", "maxClips": 2},
    )
    assert rerun_hl.status_code == 200
    rerun_sp = client.post(
        f"{api_url}/footage/{footage['id']}/clips",
        headers=brand_headers,
        json={"mode": "SPONSOR", "aspectRatio": "9:16", "maxClips": 2},
    )
    assert rerun_sp.status_code == 200

    all_after_rerun = client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=brand_headers).json()
    assert any(c["id"] == manual_id for c in all_after_rerun), "MANUAL clip was wiped by AI rerun"

    # 4. Trim/extend clip via PATCH -> settles READY, then hook-only PATCH uses _clean.mp4 & preserves trackedBoxes
    trim_resp = client.patch(
        f"{api_url}/clips/{manual_id}",
        headers=brand_headers,
        json={"startSec": 6.0, "endSec": 24.0},
    )
    assert trim_resp.status_code == 200, trim_resp.text
    trimmed = _poll_until(lambda: next(
        (c for c in client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=brand_headers).json()
         if c["id"] == manual_id and c.get("status") == "READY"),
        None,
    ))
    assert abs(trimmed["startSec"] - 6.0) < 0.1 and abs(trimmed["endSec"] - 24.0) < 0.1
    boxes_before_hook = trimmed["trackedBoxes"]
    assert len(boxes_before_hook) > 0

    hook_resp = client.patch(
        f"{api_url}/clips/{manual_id}",
        headers=brand_headers,
        json={"hookText": "Energie VOLT!"},
    )
    assert hook_resp.status_code == 200, hook_resp.text
    hooked = hook_resp.json()
    assert hooked["hookText"] == "Energie VOLT!"
    assert hooked["clipUrl"] != trimmed["clipUrl"]
    assert hooked["trackedBoxes"] == boxes_before_hook
    assert (uploads_dir / "clips" / f"{manual_id}_clean.mp4").is_file()
    assert (uploads_dir / "clips" / f"{manual_id}_clean.meta.json").is_file()

    # 5. Visibility security gate
    inf_hidden = client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=inf_headers).json()
    assert not any(c["id"] == manual_id for c in inf_hidden)
    assert client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=other_brand_headers).status_code == 403

    vis_resp = client.patch(
        f"{api_url}/clips/{manual_id}/visibility",
        headers=brand_headers,
        json={"visibility": "SHARED_WITH_CREATORS"},
    )
    assert vis_resp.status_code == 200 and vis_resp.json()["visibility"] == "SHARED_WITH_CREATORS"
    inf_visible = client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=inf_headers).json()
    assert any(c["id"] == manual_id for c in inf_visible)

    # 6. Delete cleanup gate (files in uploads/clips removed, source footage preserved)
    del_resp = client.delete(f"{api_url}/clips/{manual_id}", headers=brand_headers)
    assert del_resp.status_code == 204
    remaining = client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=brand_headers).json()
    assert not any(c["id"] == manual_id for c in remaining)
    assert list((uploads_dir / "clips").glob(f"{manual_id}*")) == []
    assert footage_disk_path.is_file(), "Deleting a clip must never delete source footage"


def test_video_scrubbing_range_and_cors_headers(stack):
    client: httpx.Client = stack["client"]
    api_url: str = stack["api_url"]
    brand_headers = _login(client, api_url, "usr_brand_volt")

    clips = client.get(f"{api_url}/campaigns/cmp_sunwave_volt/clips", headers=brand_headers).json()
    assert clips, "Expected at least one clip from earlier steps"
    clip_url = clips[0]["clipUrl"]

    resp = client.get(
        f"{api_url}{clip_url}",
        headers={"Range": "bytes=0-1023", "Origin": "http://localhost:3000"},
    )
    assert resp.status_code == 206, f"Expected 206 Partial Content, got {resp.status_code}: {resp.text}"
    assert len(resp.content) == 1024
    assert resp.headers.get("accept-ranges") == "bytes"
    assert resp.headers.get("content-range", "").startswith("bytes 0-1023/")
    expose = resp.headers.get("access-control-expose-headers", "").lower()
    assert "accept-ranges" in expose and "content-range" in expose, f"Expose headers missing range metadata: {expose}"
