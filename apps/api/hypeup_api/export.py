"""Export clips for editing programs and social apps. Read-only; built from stored footage, clips and transcripts.

GET /footage/{id}/export/xml   Final Cut Pro 7 XML (xmeml v4): opens as a timeline in Premiere Pro and DaVinci Resolve
GET /footage/{id}/export/edl   CMX 3600 edit decision list: Premiere, Resolve, VEGAS and most editors
GET /footage/{id}/export/zip   everything: the original recording, the finished clips, subtitles, XML, EDL, how-to
GET /clips/{id}/export/srt     subtitles for one clip, from its word timestamps

The XML and EDL cut the ORIGINAL recording at each clip's in/out point, so an editor can re-trim, re-frame or grade
from full quality. The finished 9:16 clips (with hook text) are in the zip for posting as they are.
"""
from __future__ import annotations

import io
import re
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from contracts.schemas import Campaign, EventClip, Footage, User

from . import media
from .auth import brand_user, current_user, get_store
from .errors import ApiError, forbidden, not_found
from .events import owned_campaign
from .store import Store

router = APIRouter()
RECORD_START = 3600.0  # the edit starts at 01:00:00:00, the usual convention for a program timeline


def ascii_text(text: str, limit: int = 60) -> str:
    """EDL comments and file names: plain ASCII ("Pregătiri" -> "Pregatiri"), no line breaks."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", plain).strip()[:limit]


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ._-]+", "", ascii_text(text, 50)).strip() or "clip"


def timebase(fps: float) -> tuple[int, bool]:
    """(nominal frames per second, NTSC) as editors expect: 29.97 -> (30, True), 25 -> (25, False)."""
    nominal = round(fps)
    return nominal, abs(fps - nominal) > 0.01


def frames(seconds: float, fps: float) -> int:
    return int(round(seconds * timebase(fps)[0]))


def timecode(seconds: float, fps: float) -> str:
    """Non-drop-frame timecode HH:MM:SS:FF on the nominal frame rate."""
    base = timebase(fps)[0]
    total = frames(seconds, fps)
    ff, total_sec = total % base, total // base
    return f"{total_sec // 3600:02d}:{total_sec // 60 % 60:02d}:{total_sec % 60:02d}:{ff:02d}"


def _ready_clips(store: Store, footage: Footage) -> list[EventClip]:
    clips = [k for k in store.campaign_clips(footage.campaignId)
             if k.footageId == footage.id and getattr(k, "status", "READY") == "READY"]
    return sorted(clips, key=lambda k: (k.startSec, k.endSec))


def _clip_label(clip: EventClip) -> str:
    kind = f"Said \"{clip.phrase}\"" if clip.phrase else ("Sponsor" if clip.mode == "SPONSOR" else "Highlight")
    return f"{clip.title} ({kind})"


def edl(campaign: Campaign, footage: Footage, clips: list[EventClip], fps: float, source_name: str) -> str:
    lines = [f"TITLE: {ascii_text(f'HypeUp - {campaign.title}', 70)}", "FCM: NON-DROP FRAME", ""]
    record = RECORD_START
    for n, clip in enumerate(clips, start=1):
        length = clip.endSec - clip.startSec
        lines.append(f"{n:03d}  AX       AA/V  C        {timecode(clip.startSec, fps)} {timecode(clip.endSec, fps)} "
                     f"{timecode(record, fps)} {timecode(record + length, fps)}")
        lines.append(f"* FROM CLIP NAME: {source_name}")
        lines.append(f"* COMMENT: {ascii_text(_clip_label(clip), 120)}")
        lines.append("")
        record += length
    return "\r\n".join(lines)  # CRLF: the safest choice for older EDL readers


def _rate(fps: float) -> str:
    base, ntsc = timebase(fps)
    return f"<rate><timebase>{base}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"


def xmeml(campaign: Campaign, footage: Footage, clips: list[EventClip], fmt: dict, source_name: str) -> str:
    """Final Cut Pro 7 XML. One video and one stereo audio track, each clip a cut of the original recording."""
    fps = fmt["fps"]
    source_frames = frames(footage.durationSec, fps)
    file_full = (f'<file id="file-1"><name>{escape(source_name)}</name><pathurl>file://localhost/{escape(source_name)}</pathurl>'
                 f"{_rate(fps)}<duration>{source_frames}</duration><media><video><samplecharacteristics>{_rate(fps)}"
                 f"<width>{fmt['width']}</width><height>{fmt['height']}</height></samplecharacteristics></video>"
                 f"<audio><channelcount>2</channelcount></audio></media></file>")
    video, audio, record = [], [], 0
    for n, clip in enumerate(clips, start=1):
        src_in, src_out = frames(clip.startSec, fps), frames(clip.endSec, fps)
        rec_out = record + (src_out - src_in)
        name = escape(clip.title)
        common = (f"<name>{name}</name><duration>{source_frames}</duration>{_rate(fps)}"
                  f"<start>{record}</start><end>{rec_out}</end><in>{src_in}</in><out>{src_out}</out>")
        file_ref = file_full if n == 1 else '<file id="file-1"/>'
        video.append(f'<clipitem id="clipitem-v{n}">{common}{file_ref}'
                     f"<marker><name>{escape(_clip_label(clip))}</name><comment>{escape(clip.reason or '')}</comment>"
                     f"<in>{src_in}</in><out>-1</out></marker></clipitem>")
        audio.append(f'<clipitem id="clipitem-a{n}">{common}<file id="file-1"/>'
                     f"<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack></clipitem>")
        record = rec_out
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">'
            f'<sequence id="sequence-1"><name>{escape(f"HypeUp - {campaign.title}")}</name><duration>{record}</duration>'
            f"{_rate(fps)}<timecode>{_rate(fps)}<string>01:00:00:00</string><frame>{frames(RECORD_START, fps)}</frame>"
            "<displayformat>NDF</displayformat></timecode><media>"
            f"<video><format><samplecharacteristics>{_rate(fps)}<width>{fmt['width']}</width><height>{fmt['height']}</height>"
            f"</samplecharacteristics></format><track>{''.join(video)}</track></video>"
            f"<audio><track>{''.join(audio)}</track></audio></media></sequence></xmeml>\n")


def srt(clip: EventClip, max_words: int = 7, max_sec: float = 3.5, gap_sec: float = 0.8) -> str:
    """Subtitle lines from the clip's word timestamps (relative to the clip): short lines, broken at pauses."""
    words = [w for w in clip.transcriptWords if w.word.strip()]
    groups, current = [], []
    for w in words:
        if current and (len(current) >= max_words or w.end - current[0].start > max_sec or w.start - current[-1].end > gap_sec):
            groups.append(current)
            current = []
        current.append(w)
    if current:
        groups.append(current)

    def stamp(sec: float) -> str:
        ms = int(round(max(0.0, sec) * 1000))
        return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "\n".join(f"{n}\n{stamp(g[0].start)} --> {stamp(max(g[-1].end, g[0].start + 0.3))}\n{' '.join(w.word.strip() for w in g)}\n"
                     for n, g in enumerate(groups, start=1))


HOW_TO = """HypeUp export: {title}

recording/{source}       the original recording, full quality
clips/                   the finished 9:16 clips (ready to post) and their subtitles (.srt)
{base}.xml               timeline for Premiere Pro and DaVinci Resolve (Final Cut Pro 7 XML)
{base}.edl               the same cuts as a CMX 3600 edit list, for any editor

Premiere Pro:     File > Import > {base}.xml. If the recording shows as offline, right-click it > Link Media >
                  recording/{source}.
DaVinci Resolve:  File > Import > Timeline > {base}.xml (or the .edl), then point Resolve to the recording/ folder.
VEGAS Pro:        File > Import > Edit Decision List (if your version has it) and pick {base}.edl; otherwise put
                  the clips/ files on the timeline.
TikTok / Reels:   post the files in clips/ as they are; add the event's required hashtags and #ad.
Subtitles:        drag the .srt next to its clip in any editor, or upload it on YouTube.

{count} clips, cut from the recording at the points HypeUp's AI chose (or you edited).
"""


def _footage_bundle(request: Request, footage_id: str, user: User, store: Store):
    footage = store.get_footage(footage_id)
    if footage is None:
        raise not_found("Recording")
    campaign = owned_campaign(store, footage.campaignId, user)
    path = media.url_to_path(request.app.state.settings.uploads_dir, footage.videoUrl)
    if path is None or not path.is_file():
        raise ApiError(404, "NOT_FOUND", "The recording file is no longer available")
    clips = _ready_clips(store, footage)
    if not clips:
        raise ApiError(409, "NO_CLIPS", "Make clips from this recording first")
    return campaign, footage, clips, path


def _download(content: str | bytes, filename: str, media_type: str) -> Response:
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/footage/{footage_id}/export/edl")
def export_edl(footage_id: str, request: Request, user: User = Depends(brand_user), store: Store = Depends(get_store)):
    campaign, footage, clips, path = _footage_bundle(request, footage_id, user, store)
    fps = media.video_format(path)["fps"]
    return _download(edl(campaign, footage, clips, fps, path.name), f"{safe_name(campaign.title)}.edl", "text/plain")


@router.get("/footage/{footage_id}/export/xml")
def export_xml(footage_id: str, request: Request, user: User = Depends(brand_user), store: Store = Depends(get_store)):
    campaign, footage, clips, path = _footage_bundle(request, footage_id, user, store)
    return _download(xmeml(campaign, footage, clips, media.video_format(path), path.name),
                     f"{safe_name(campaign.title)}.xml", "application/xml")


@router.get("/footage/{footage_id}/export/zip")
def export_zip(footage_id: str, request: Request, user: User = Depends(brand_user), store: Store = Depends(get_store)):
    campaign, footage, clips, path = _footage_bundle(request, footage_id, user, store)
    settings = request.app.state.settings
    fmt = media.video_format(path)
    base = safe_name(campaign.title)
    temp = tempfile.NamedTemporaryFile(prefix="hypeup-export-", suffix=".zip", delete=False)
    temp.close()
    with zipfile.ZipFile(temp.name, "w") as z:
        z.write(path, f"recording/{path.name}", compress_type=zipfile.ZIP_STORED)  # video: compressing gains nothing
        for n, clip in enumerate(clips, start=1):
            stem = f"clips/{n:02d} - {safe_name(clip.title)}"
            rendered = media.url_to_path(settings.uploads_dir, clip.clipUrl)
            if rendered and rendered.is_file():
                z.write(rendered, f"{stem}.mp4", compress_type=zipfile.ZIP_STORED)
            subtitles = srt(clip)
            if subtitles:
                z.writestr(f"{stem}.srt", subtitles, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{base}.xml", xmeml(campaign, footage, clips, fmt, f"recording/{path.name}"), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{base}.edl", edl(campaign, footage, clips, fmt["fps"], path.name), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("HOW-TO-IMPORT.txt", HOW_TO.format(title=campaign.title, source=path.name, base=base, count=len(clips)),
                   compress_type=zipfile.ZIP_DEFLATED)
    return FileResponse(temp.name, media_type="application/zip", filename=f"{base} - HypeUp export.zip",
                        background=BackgroundTask(lambda: Path(temp.name).unlink(missing_ok=True)))


@router.get("/clips/{clip_id}/export/srt")
def export_srt(clip_id: str, user: User = Depends(current_user), store: Store = Depends(get_store)):
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    campaign = store.get_campaign(clip.campaignId)
    if user.role == "BRAND" and (campaign is None or campaign.brandId != user.id):
        raise forbidden("This clip belongs to another brand's event")
    if user.role == "INFLUENCER" and getattr(clip, "visibility", "SHARED_WITH_CREATORS") != "SHARED_WITH_CREATORS":
        raise forbidden("This clip isn't shared with creators")
    subtitles = srt(clip)
    if not subtitles:
        raise ApiError(404, "NO_TRANSCRIPT", "No speech was found in this clip")
    return _download(subtitles, f"{safe_name(clip.title)}.srt", "application/x-subrip")
