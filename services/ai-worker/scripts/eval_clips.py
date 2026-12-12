"""Standalone A/B evaluation: Pillar I /clips with YAMNet OFF (Run A) vs YAMNet ON (Run B).

Usage:
    PYTHONPATH=.:services/ai-worker services/ai-worker/.venv/bin/python services/ai-worker/scripts/eval_clips.py --init-gt --video uploads/demo/beachplease.mp4
    PYTHONPATH=.:services/ai-worker services/ai-worker/.venv/bin/python services/ai-worker/scripts/eval_clips.py --video uploads/demo/beachplease.mp4
    PYTHONPATH=.:services/ai-worker services/ai-worker/.venv/bin/python services/ai-worker/scripts/eval_clips.py --video uploads/demo/beachplease.mp4 --gt uploads/demo/eval_gt.json
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

WORKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WORKER_DIR.parents[1]
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
from adapters import gemini_adapter, yamnet_adapter
from contracts.schemas import ClipMode, EventClip, Footage
from main import ClipsRequest
from pipelines.clips import generate_clips, probe_footage_sync


def compute_tiou(pred_start: float, pred_end: float, gt_start: float, gt_end: float) -> float:
    inter = max(0.0, min(pred_end, gt_end) - max(pred_start, gt_start))
    union = max(1e-9, max(pred_end, gt_end) - min(pred_start, gt_start))
    return round(inter / union, 4)


def evaluate_against_gt(
    clips: List[Dict[str, Any]],
    gt_moments: List[Dict[str, Any]],
    tiou_threshold: float = 0.5,
) -> Dict[str, Any]:
    if not gt_moments:
        return {
            "has_gt": False,
            "recall_at_3": None,
            "hits": 0,
            "total_gt": 0,
            "mean_best_tiou": None,
            "per_gt": [],
        }

    # Per-clip best GT match
    for clip in clips:
        best_tiou = 0.0
        best_note = ""
        for idx, gt in enumerate(gt_moments):
            score = compute_tiou(clip["startSec"], clip["endSec"], float(gt["startSec"]), float(gt["endSec"]))
            if score >= best_tiou:
                best_tiou = score
                best_note = gt.get("note") or gt.get("reasonTag") or f"GT #{idx + 1}"
        clip["bestGtTiou"] = best_tiou
        clip["bestGtNote"] = best_note

    # Per-GT best clip match (Recall@3 & Mean Best tIoU)
    per_gt: List[Dict[str, Any]] = []
    hits = 0
    best_tious: List[float] = []
    for idx, gt in enumerate(gt_moments):
        gs, ge = float(gt["startSec"]), float(gt["endSec"])
        best_score = 0.0
        matched_clip_id = None
        for clip in clips:
            score = compute_tiou(clip["startSec"], clip["endSec"], gs, ge)
            if score > best_score:
                best_score = score
                matched_clip_id = clip["id"]
        hit = best_score >= tiou_threshold
        if hit:
            hits += 1
        best_tious.append(best_score)
        per_gt.append(
            {
                "index": idx + 1,
                "startSec": gs,
                "endSec": ge,
                "expectedTag": gt.get("reasonTag"),
                "note": gt.get("note", ""),
                "bestTiou": best_score,
                "matchedClipId": matched_clip_id,
                "hit": hit,
            }
        )

    return {
        "has_gt": True,
        "recall_at_3": round(hits / len(gt_moments), 4),
        "hits": hits,
        "total_gt": len(gt_moments),
        "mean_best_tiou": round(sum(best_tious) / len(best_tious), 4),
        "per_gt": per_gt,
    }


def write_init_gt(video_path: Path, out_gt_path: Path) -> None:
    meta = probe_footage_sync(video_path)
    dur = round(meta.duration_sec, 2)
    step = max(7.0, dur / 3.0)
    moments = []
    for i in range(3):
        s = round(min(max(0.0, i * step), max(0.0, dur - 10.0)), 2)
        e = round(min(dur, s + 10.0), 2)
        moments.append(
            {
                "startSec": s,
                "endSec": e,
                "reasonTag": "CROWD_PEAK",
                "note": f"Moment {i + 1} (replace with real startSec/endSec/reasonTag/note)",
            }
        )
    payload = {
        "video": str(video_path),
        "durationSec": dur,
        "moments": moments,
    }
    out_gt_path.parent.mkdir(parents=True, exist_ok=True)
    out_gt_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote starter ground-truth template ({dur}s) to: {out_gt_path}")


def _extract_poster(mp4_path: Path, jpg_path: Path) -> bool:
    if not mp4_path.exists():
        return False
    config.ensure_ffmpeg_on_path()
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                "1.0",
                "-i",
                str(mp4_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(jpg_path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return proc.returncode == 0 and jpg_path.exists() and jpg_path.stat().st_size > 0
    except (OSError, subprocess.SubprocessError):
        return False


def _copy_run_clips(clips: List[EventClip], dest_dir: Path, rel_prefix: str) -> List[Dict[str, Any]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    out: List[Dict[str, Any]] = []
    for idx, clip in enumerate(clips, start=1):
        src = config.resolve_media_path(clip.clipUrl)
        dst = dest_dir / f"clip_{idx}.mp4"
        poster = dest_dir / f"clip_{idx}.jpg"
        if src.exists():
            shutil.copy2(src, dst)
        has_poster = _extract_poster(dst, poster)
        item = clip.model_dump(mode="json")
        item["evalRelPath"] = f"{rel_prefix}/clip_{idx}.mp4"
        item["evalPosterPath"] = f"{rel_prefix}/clip_{idx}.jpg" if has_poster else ""
        item["audioSummary"] = ""
        item["bestGtTiou"] = None
        item["bestGtNote"] = None
        out.append(item)
    return out


async def _run_single_arm(
    arm_label: str,
    footage_id: str,
    video_path: Path,
    duration_sec: float,
    mode: ClipMode,
    brand_name: Optional[str],
    sponsor_logo: Optional[str],
    eval_dir: Path,
    rel_prefix: str,
) -> Dict[str, Any]:
    req = ClipsRequest(
        footage=Footage(
            id=footage_id,
            campaignId="camp_eval",
            videoUrl=config.to_media_url(video_path),
            durationSec=duration_sec,
            uploadedAt=datetime.now(timezone.utc),
        ),
        footagePath=str(video_path),
        mode=mode,
        aspectRatio="9:16",
        maxClips=3,
        sponsorLogoPath=sponsor_logo,
        brandName=brand_name,
    )
    gemini_adapter.reset_usage_telemetry()
    t0 = time.perf_counter()
    clips = await generate_clips(req)
    latency_ms = round((time.perf_counter() - t0) * 1000)
    telemetry = gemini_adapter.get_usage_telemetry()
    serialized = _copy_run_clips(clips, eval_dir / rel_prefix, rel_prefix)
    return {
        "label": arm_label,
        "latency_ms": latency_ms,
        "telemetry": telemetry,
        "clips": serialized,
    }


def _build_markdown(report: Dict[str, Any]) -> str:
    ra = report["run_a"]
    rb = report["run_b"]
    ma = ra["metrics"]
    mb = rb["metrics"]
    has_gt = ma["has_gt"]

    def _fmt_pct(v: Optional[float]) -> str:
        return f"{v * 100:.1f}%" if v is not None else "N/A (no `--gt`)"

    def _fmt_num(v: Optional[float]) -> str:
        return f"{v:.3f}" if v is not None else "N/A (no `--gt`)"

    lines = [
        f"# HYPEUP Pillar I A/B Evaluation (`{report['mode']}`)",
        "",
        f"- **Video:** `{report['video']}` ({report['duration_sec']:.2f}s)",
        f"- **Ground Truth:** `{report['gt_path']}`" if has_gt else "- **Ground Truth:** None provided (run with `--init-gt` + `--gt` for Recall@3 / tIoU)",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Run A (Baseline: YAMNet OFF) | Run B (YAMNet ON) |",
        "| --- | ---: | ---: |",
        f"| Recall@3 (tIoU >= 0.5) | {_fmt_pct(ma['recall_at_3'])} | {_fmt_pct(mb['recall_at_3'])} |",
        f"| Mean Best tIoU | {_fmt_num(ma['mean_best_tiou'])} | {_fmt_num(mb['mean_best_tiou'])} |",
        f"| Total Latency | {ra['latency_ms']} ms | {rb['latency_ms']} ms |",
        f"| YAMNet Latency | 0 ms | {report['yamnet']['latency_ms']} ms |",
        f"| Gemini Cost (USD) | ${ra['telemetry']['cost_usd']:.6f} | ${rb['telemetry']['cost_usd']:.6f} |",
        f"| Gemini Tokens (in / out) | {ra['telemetry']['input_tokens']} / {ra['telemetry']['output_tokens']} | {rb['telemetry']['input_tokens']} / {rb['telemetry']['output_tokens']} |",
        "",
        "## Side-by-Side Clips",
        "",
        "| # | Run A (Baseline) | Run B (YAMNet ON) |",
        "| --- | --- | --- |",
    ]

    for i in range(max(len(ra["clips"]), len(rb["clips"]))):
        ca = ra["clips"][i] if i < len(ra["clips"]) else None
        cb = rb["clips"][i] if i < len(rb["clips"]) else None

        def _fmt_clip(c: Optional[Dict[str, Any]], show_audio: bool) -> str:
            if not c:
                return "—"
            tiou_str = f" · tIoU `{c['bestGtTiou']:.2f}` ({c['bestGtNote']})" if c.get("bestGtTiou") is not None else ""
            audio_str = f"<br/>Audio: {c['audioSummary']}" if show_audio and c.get("audioSummary") else ""
            return (
                f"**{c['startSec']:.2f}s–{c['endSec']:.2f}s** · `{c['reasonTag']}` · `{c['reframe']}`"
                f"<br/>Hook: \"{c.get('hookText') or ''}\"{tiou_str}{audio_str}"
            )

        lines.append(f"| {i + 1} | {_fmt_clip(ca, False)} | {_fmt_clip(cb, True)} |")

    top_labels = ", ".join(f"{x['label']} ({x['max_score']:.2f})" for x in report["yamnet"]["top_labels"][:6])
    lines.extend([
        "",
        f"**YAMNet Top AudioSet Labels (Run B):** {top_labels or 'None'}",
        f"**YAMNet Peaks (Run B):** `{json.dumps(report['yamnet']['peaks'])}`",
        "",
    ])
    return "\n".join(lines)


def _build_viewer_html(report: Dict[str, Any]) -> str:
    ra = report["run_a"]
    rb = report["run_b"]
    ma = ra["metrics"]
    mb = rb["metrics"]

    def _stat(val: Optional[float], pct: bool = False) -> str:
        if val is None:
            return "N/A"
        return f"{val * 100:.1f}%" if pct else f"{val:.3f}"

    payload_json = json.dumps(
        {
            "runA": ra,
            "runB": rb,
            "yamnet": report["yamnet"],
            "hasGt": ma["has_gt"],
        }
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>HYPEUP Pillar I A/B Evaluation</title>
<style>
  :root {{ --bg:#0d0e12; --card:#161820; --border:#272a36; --text:#eef0f6; --muted:#9aa1b4; --accent:#7c5cff; --good:#22c55e; --bad:#ef4444; --warn:#f59e0b; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:24px; background:var(--bg); color:var(--text); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  .wrap {{ max-width: 1280px; margin: 0 auto; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:16px; margin-bottom:20px; }}
  h1 {{ margin:0; font-size:22px; }}
  .sub {{ color:var(--muted); font-size:13px; margin-top:4px; }}
  .controls {{ display:flex; gap:10px; flex-wrap:wrap; }}
  button {{ cursor:pointer; border:1px solid var(--border); background:var(--card); color:var(--text); padding:9px 14px; border-radius:8px; font-weight:600; font-size:13px; }}
  button.primary {{ background:var(--accent); border-color:var(--accent); color:#fff; }}
  button.active-yes {{ background:rgba(34,197,94,.2); border-color:var(--good); color:#86efac; }}
  button.active-no {{ background:rgba(239,68,68,.2); border-color:var(--bad); color:#fca5a5; }}
  .summary {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap:12px; margin-bottom:22px; }}
  .stat {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .stat .k {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }}
  .stat .v {{ margin-top:6px; font-size:18px; font-weight:700; display:flex; justify-content:space-between; gap:12px; }}
  .grid {{ display:grid; grid-template-columns: 1fr 1fr; gap:18px; }}
  .col-head {{ font-size:16px; font-weight:700; padding:10px 14px; background:var(--card); border:1px solid var(--border); border-radius:10px; margin-bottom:12px; display:flex; justify-content:space-between; align-items:center; }}
  .clip-card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:14px; margin-bottom:16px; display:grid; gap:10px; }}
  .clip-card video {{ width:100%; max-height:460px; background:#000; border-radius:8px; display:block; }}
  .file-warn {{ background:rgba(245,158,11,.14); border:1px solid var(--warn); color:#fde68a; border-radius:10px; padding:12px 16px; margin-bottom:18px; font-size:13px; display:none; }}
  .video-err {{ font-size:12px; color:#fca5a5; display:none; }}
  .row {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; }}
  .badge {{ font-size:11px; font-weight:700; padding:3px 8px; border-radius:999px; background:#232635; border:1px solid var(--border); }}
  .badge.good {{ background:rgba(34,197,94,.16); border-color:var(--good); color:#86efac; }}
  .badge.accent {{ background:rgba(124,92,255,.2); border-color:var(--accent); color:#c4b5fd; }}
  .hook {{ font-size:15px; font-weight:700; }}
  .meta {{ font-size:12px; color:var(--muted); line-height:1.45; }}
  .rate-bar {{ border-top:1px solid var(--border); padding-top:10px; display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; }}
  .rate-group {{ display:flex; gap:6px; align-items:center; font-size:12px; color:var(--muted); }}
  .reveal-box {{ background:var(--card); border:1px solid var(--accent); border-radius:10px; padding:14px 18px; margin-bottom:18px; display:none; }}
  .hidden {{ display:none !important; }}
  @media (max-width: 820px) {{ .grid {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>HYPEUP Pillar I — A/B Clip Evaluation ({html.escape(report['mode'])})</h1>
      <div class="sub">Video: {html.escape(report['video'])} ({report['duration_sec']:.2f}s)</div>
    </div>
    <div class="controls">
      <button id="blindBtn" class="primary" onclick="toggleBlind()">Blind Review Mode: OFF</button>
      <button id="revealBtn" class="hidden" onclick="revealWinner()">Reveal A vs B</button>
    </div>
  </header>

  <div id="fileWarn" class="file-warn">
    Opened via <code>file://</code> — Safari/IDE previews often block local MP4 playback here. Run
    <code>PYTHONPATH=.:services/ai-worker services/ai-worker/.venv/bin/python services/ai-worker/scripts/eval_clips.py --serve</code>
    and open <a href="http://127.0.0.1:8765/viewer.html" style="color:#fff">http://127.0.0.1:8765/viewer.html</a>.
  </div>
  <div id="revealBanner" class="reveal-box"></div>

  <div id="summaryBar" class="summary">
    <div class="stat"><div class="k">Recall@3 (tIoU ≥ 0.5)</div><div class="v"><span>A: {_stat(ma['recall_at_3'], True)}</span><span>B: {_stat(mb['recall_at_3'], True)}</span></div></div>
    <div class="stat"><div class="k">Mean Best tIoU</div><div class="v"><span>A: {_stat(ma['mean_best_tiou'])}</span><span>B: {_stat(mb['mean_best_tiou'])}</span></div></div>
    <div class="stat"><div class="k">Total Latency</div><div class="v"><span>A: {ra['latency_ms']} ms</span><span>B: {rb['latency_ms']} ms</span></div></div>
    <div class="stat"><div class="k">Gemini Cost (USD)</div><div class="v"><span>A: ${ra['telemetry']['cost_usd']:.5f}</span><span>B: ${rb['telemetry']['cost_usd']:.5f}</span></div></div>
  </div>

  <div class="grid" id="gridRoot"></div>
</div>

<script>
const DATA = {payload_json};
let blindMode = false;
let revealed = false;
let swapped = false;
const ratings = {{ A: {{}}, B: {{}} }};

function setRating(arm, idx, key, val) {{
  ratings[arm][idx] = ratings[arm][idx] || {{}};
  ratings[arm][idx][key] = val;
  document.querySelectorAll(`button[data-arm="${{arm}}"][data-idx="${{idx}}"][data-key="${{key}}"]`).forEach(btn => {{
    const isYes = btn.dataset.val === 'true';
    btn.classList.toggle('active-yes', val === true && isYes);
    btn.classList.toggle('active-no', val === false && !isYes);
  }});
}}

function handleVideoError(el) {{
  const msg = el.parentElement.querySelector('.video-err');
  if (msg) msg.style.display = 'block';
}}

function scoreArm(arm) {{
  let yes = 0, total = 0;
  for (const idx of Object.keys(ratings[arm])) {{
    for (const k of ['tag', 'frame']) {{
      if (ratings[arm][idx][k] !== undefined) {{
        total++;
        if (ratings[arm][idx][k]) yes++;
      }}
    }}
  }}
  return {{ yes, total }};
}}

function toggleBlind() {{
  blindMode = !blindMode;
  revealed = false;
  swapped = blindMode ? (Math.random() < 0.5) : false;
  document.getElementById('blindBtn').textContent = blindMode ? 'Blind Review Mode: ON' : 'Blind Review Mode: OFF';
  document.getElementById('revealBtn').classList.toggle('hidden', !blindMode);
  document.getElementById('summaryBar').classList.toggle('hidden', blindMode && !revealed);
  document.getElementById('revealBanner').style.display = 'none';
  render();
}}

function revealWinner() {{
  revealed = true;
  document.getElementById('summaryBar').classList.remove('hidden');
  const sA = scoreArm('A');
  const sB = scoreArm('B');
  let winner = 'Tie';
  if (sB.yes > sA.yes) winner = 'Run B (YAMNet ON) wins!';
  else if (sA.yes > sB.yes) winner = 'Run A (Baseline) wins!';
  const banner = document.getElementById('revealBanner');
  banner.style.display = 'block';
  banner.innerHTML = `<strong>Revealed:</strong> Left = <b>${{swapped ? 'Run B (YAMNet ON)' : 'Run A (Baseline)'}}</b>, Right = <b>${{swapped ? 'Run A (Baseline)' : 'Run B (YAMNet ON)'}}</b> · Human score — Run A: <b>${{sA.yes}}/${{sA.total}}</b> vs Run B: <b>${{sB.yes}}/${{sB.total}}</b> · <b>${{winner}}</b>`;
  render();
}}

function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function renderCol(arm, sideTitle) {{
  const run = arm === 'A' ? DATA.runA : DATA.runB;
  const hideMeta = blindMode && !revealed;
  let cards = '';
  run.clips.forEach((c, idx) => {{
    const r = ratings[arm][idx] || {{}};
    const tiouBadge = (!hideMeta && c.bestGtTiou !== null)
      ? `<span class="badge ${{c.bestGtTiou >= 0.5 ? 'good' : ''}}">tIoU ${{c.bestGtTiou.toFixed(2)}}</span>` : '';
    const audioLine = (!hideMeta && c.audioSummary)
      ? `<div class="meta"><b>YAMNet audio:</b> ${{esc(c.audioSummary)}}</div>` : '';
    const posterAttr = c.evalPosterPath ? `poster="${{esc(c.evalPosterPath)}}"` : '';
    cards += `
      <div class="clip-card">
        <video controls playsinline preload="metadata" ${{posterAttr}} src="${{esc(c.evalRelPath)}}#t=0.1" onerror="handleVideoError(this)">
          <source src="${{esc(c.evalRelPath)}}" type="video/mp4" />
        </video>
        <div class="video-err">Video blocked by browser (likely <code>file://</code> security). Open via the local HTTP server or click Open MP4 below.</div>
        <div class="row">
          <span class="badge accent">${{esc(c.reasonTag)}}</span>
          <span class="badge">${{c.startSec.toFixed(1)}}s – ${{c.endSec.toFixed(1)}}s</span>
          <span class="badge">${{esc(c.reframe)}}</span>
          ${{tiouBadge}}
          <a class="badge" href="${{esc(c.evalRelPath)}}" target="_blank" style="color:#eef0f6;text-decoration:none;">Open MP4 ↗</a>
        </div>
        <div class="hook">${{esc(c.hookText || '(no hook)')}}</div>
        <div class="meta">${{esc(c.title)}}</div>
        ${{audioLine}}
        <div class="rate-bar">
          <div class="rate-group">
            Tag honest?
            <button data-arm="${{arm}}" data-idx="${{idx}}" data-key="tag" data-val="true" class="${{r.tag === true ? 'active-yes' : ''}}" onclick="setRating('${{arm}}',${{idx}},'tag',true)">Yes</button>
            <button data-arm="${{arm}}" data-idx="${{idx}}" data-key="tag" data-val="false" class="${{r.tag === false ? 'active-no' : ''}}" onclick="setRating('${{arm}}',${{idx}},'tag',false)">No</button>
          </div>
          <div class="rate-group">
            Good framing?
            <button data-arm="${{arm}}" data-idx="${{idx}}" data-key="frame" data-val="true" class="${{r.frame === true ? 'active-yes' : ''}}" onclick="setRating('${{arm}}',${{idx}},'frame',true)">Yes</button>
            <button data-arm="${{arm}}" data-idx="${{idx}}" data-key="frame" data-val="false" class="${{r.frame === false ? 'active-no' : ''}}" onclick="setRating('${{arm}}',${{idx}},'frame',false)">No</button>
          </div>
        </div>
      </div>`;
  }});
  return `<div><div class="col-head"><span>${{esc(sideTitle)}}</span><span class="meta">${{hideMeta ? 'blinded' : run.latency_ms + ' ms · $' + run.telemetry.cost_usd.toFixed(5)}}</span></div>${{cards}}</div>`;
}}

function render() {{
  const leftArm = swapped ? 'B' : 'A';
  const rightArm = swapped ? 'A' : 'B';
  const labelFor = (arm, pos) => (blindMode && !revealed)
    ? (pos === 0 ? 'System Alpha (Blinded)' : 'System Beta (Blinded)')
    : (arm === 'A' ? 'Run A — Baseline (YAMNet OFF)' : 'Run B — YAMNet ON');
  document.getElementById('gridRoot').innerHTML =
    renderCol(leftArm, labelFor(leftArm, 0)) + renderCol(rightArm, labelFor(rightArm, 1));
}}

if (window.location.protocol === 'file:') {{
  document.getElementById('fileWarn').style.display = 'block';
}}
render();
</script>
</body>
</html>
"""


async def run_evaluation(args: argparse.Namespace) -> None:
    video_path = Path(args.video)
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    meta = probe_footage_sync(video_path)
    duration_sec = round(meta.duration_sec, 2)

    if args.init_gt:
        gt_out = Path(args.gt) if args.gt else (config.get_settings().demo_dir / "eval_gt.json")
        write_init_gt(video_path, gt_out)
        return

    gt_moments: List[Dict[str, Any]] = []
    gt_path_str: Optional[str] = None
    if args.gt:
        gt_path = Path(args.gt)
        if not gt_path.exists():
            raise FileNotFoundError(f"Ground-truth JSON not found: {gt_path}")
        gt_data = json.loads(gt_path.read_text(encoding="utf-8"))
        gt_moments = gt_data.get("moments") or []
        gt_path_str = str(gt_path)

    brand_name = args.brand_name
    if not brand_name:
        brand_name = "Beach, Please!" if "beachplease" in video_path.name.lower() else "Sponsor"

    os.environ["MOCK_AI"] = "false"
    eval_dir = config.get_settings().uploads_dir / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)

    real_detect = yamnet_adapter.detect_audio_events_sync
    captured_yamnet: Dict[str, Any] = yamnet_adapter._empty_result()

    try:
        # Run A: Baseline (YAMNet OFF)
        yamnet_adapter.detect_audio_events_sync = lambda _vp: yamnet_adapter._empty_result()
        run_a = await _run_single_arm(
            arm_label="Run A (Baseline: YAMNet OFF)",
            footage_id="eval_run_a",
            video_path=video_path,
            duration_sec=duration_sec,
            mode=args.mode,
            brand_name=brand_name,
            sponsor_logo=args.sponsor_logo,
            eval_dir=eval_dir,
            rel_prefix="run_a",
        )

        # Run B: YAMNet ON (capture exact events dict for summaries & report)
        def _spy_detect(vp: str | Path) -> Dict[str, Any]:
            nonlocal captured_yamnet
            captured_yamnet = real_detect(vp)
            return captured_yamnet

        yamnet_adapter.detect_audio_events_sync = _spy_detect
        run_b = await _run_single_arm(
            arm_label="Run B (YAMNet ON)",
            footage_id="eval_run_b",
            video_path=video_path,
            duration_sec=duration_sec,
            mode=args.mode,
            brand_name=brand_name,
            sponsor_logo=args.sponsor_logo,
            eval_dir=eval_dir,
            rel_prefix="run_b",
        )
    finally:
        yamnet_adapter.detect_audio_events_sync = real_detect

    for clip in run_b["clips"]:
        clip["audioSummary"] = yamnet_adapter.summarize_window_audio(
            captured_yamnet, float(clip["startSec"]), float(clip["endSec"])
        )

    run_a["metrics"] = evaluate_against_gt(run_a["clips"], gt_moments)
    run_b["metrics"] = evaluate_against_gt(run_b["clips"], gt_moments)

    report: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "video": str(video_path),
        "duration_sec": duration_sec,
        "mode": args.mode,
        "brand_name": brand_name,
        "gt_path": gt_path_str,
        "yamnet": {
            "available": captured_yamnet.get("available", False),
            "latency_ms": captured_yamnet.get("latency_ms", 0),
            "top_labels": captured_yamnet.get("top_labels", []),
            "peaks": captured_yamnet.get("peaks", {}),
        },
        "run_a": run_a,
        "run_b": run_b,
    }

    report_json_path = eval_dir / "report.json"
    report_md_path = eval_dir / "report.md"
    viewer_html_path = eval_dir / "viewer.html"

    md_text = _build_markdown(report)
    html_text = _build_viewer_html(report)

    report_json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    report_md_path.write_text(md_text, encoding="utf-8")
    viewer_html_path.write_text(html_text, encoding="utf-8")

    print(md_text)
    print(f"Saved JSON report : {report_json_path}")
    print(f"Saved MD report   : {report_md_path}")
    print(f"Saved HTML viewer : {viewer_html_path}")


def rebuild_viewer_from_report() -> Path:
    eval_dir = config.get_settings().uploads_dir / "eval"
    report_path = eval_dir / "report.json"
    if not report_path.exists():
        raise FileNotFoundError(f"No existing report at {report_path}; run evaluation first.")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    for arm_key in ("run_a", "run_b"):
        for clip in report.get(arm_key, {}).get("clips", []):
            rel_mp4 = clip.get("evalRelPath") or ""
            if not rel_mp4:
                continue
            mp4_path = eval_dir / rel_mp4
            jpg_rel = str(Path(rel_mp4).with_suffix(".jpg"))
            if _extract_poster(mp4_path, eval_dir / jpg_rel):
                clip["evalPosterPath"] = jpg_rel
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    viewer_path = eval_dir / "viewer.html"
    viewer_path.write_text(_build_viewer_html(report), encoding="utf-8")
    print(f"Rebuilt viewer + posters: {viewer_path}")
    return viewer_path


def serve_eval_viewer(port: int = 8765) -> None:
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import RedirectResponse
    from starlette.routing import Mount, Route
    from starlette.staticfiles import StaticFiles

    eval_dir = config.get_settings().uploads_dir / "eval"
    if not (eval_dir / "viewer.html").exists() and (eval_dir / "report.json").exists():
        rebuild_viewer_from_report()
    app = Starlette(
        routes=[
            Route("/", lambda _req: RedirectResponse("/viewer.html")),
            Mount("/", StaticFiles(directory=str(eval_dir), html=True), name="eval"),
        ]
    )
    print(f"Serving eval viewer at http://127.0.0.1:{port}/viewer.html")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(description="A/B evaluate Pillar I /clips with YAMNet OFF vs ON.")
    parser.add_argument("--video", default="uploads/demo/beachplease.mp4", help="Path to source MP4")
    parser.add_argument("--gt", default=None, help="Optional ground-truth JSON path")
    parser.add_argument("--mode", choices=("HIGHLIGHTS", "SPONSOR"), default="HIGHLIGHTS")
    parser.add_argument("--brand-name", default=None, help="Optional brand name")
    parser.add_argument("--sponsor-logo", default=None, help="Optional sponsor logo path")
    parser.add_argument("--init-gt", action="store_true", help="Write starter eval_gt.json template and exit")
    parser.add_argument("--rebuild-viewer", action="store_true", help="Regenerate viewer.html and posters from report.json")
    parser.add_argument("--serve", action="store_true", help="Serve uploads/eval/ over HTTP with Range support")
    parser.add_argument("--port", type=int, default=8765, help="Port for --serve (default 8765)")
    args = parser.parse_args()
    if args.rebuild_viewer:
        rebuild_viewer_from_report()
        if not args.serve:
            return
    if args.serve:
        serve_eval_viewer(args.port)
        return
    asyncio.run(run_evaluation(args))


if __name__ == "__main__":
    main()
