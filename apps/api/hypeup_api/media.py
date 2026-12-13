"""Local media helpers: MP4 duration and /media URL <-> uploads/ path. No external services."""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path


def _mvhd_duration(path: Path) -> float | None:
    """Reads the duration from the MP4 'moov/mvhd' box, without FFmpeg."""
    with path.open("rb") as f:
        size_total = path.stat().st_size

        def boxes(start: int, end: int):
            pos = start
            while pos + 8 <= end:
                f.seek(pos)
                size, kind = struct.unpack(">I4s", f.read(8))
                header = 8
                if size == 1:
                    size, header = struct.unpack(">Q", f.read(8))[0], 16
                elif size == 0:
                    size = end - pos
                if size < header:
                    return
                yield kind, pos + header, pos + size
                pos += size

        for kind, body, end in boxes(0, size_total):
            if kind != b"moov":
                continue
            for child, cbody, _ in boxes(body, end):
                if child != b"mvhd":
                    continue
                f.seek(cbody)
                version = f.read(1)[0]
                f.read(3)
                if version == 1:
                    f.read(16)
                    timescale, duration = struct.unpack(">IQ", f.read(12))
                else:
                    f.read(8)
                    timescale, duration = struct.unpack(">II", f.read(8))
                return duration / timescale if timescale else None
    return None


def duration_sec(path: Path) -> float | None:
    """Duration of a video in seconds via ffprobe if installed, otherwise from the MP4 header; None if unreadable."""
    if shutil.which("ffprobe"):
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                                 capture_output=True, text=True, timeout=30)
            value = float(json.loads(out.stdout or "{}").get("format", {}).get("duration", 0))
            if value > 0:
                return value
        except (subprocess.SubprocessError, ValueError):
            pass
    try:
        value = _mvhd_duration(path)
    except (OSError, struct.error, IndexError):
        return None
    return value if value and value > 0 else None


def url_to_path(uploads_dir: Path, url: str) -> Path | None:
    """/media/x/y.mp4 -> uploads/x/y.mp4, only if it stays inside uploads/."""
    if not url.startswith("/media/"):
        return None
    path = (uploads_dir / url.removeprefix("/media/")).resolve()
    return path if path.is_relative_to(uploads_dir.resolve()) else None


def path_to_url(uploads_dir: Path, value: str) -> str:
    """Worker answers may give a disk path under uploads/; the web needs a /media URL."""
    if value.startswith("/media/") or value.startswith("http"):
        return value
    path = Path(value).resolve()
    root = uploads_dir.resolve()
    return f"/media/{path.relative_to(root).as_posix()}" if path.is_relative_to(root) else value


def video_format(path: Path) -> dict:
    """Frame rate, width and height of the first video stream via ffprobe; defaults (30 fps, 1920x1080) if unknown.
    Edit lists need a frame rate for timecodes; editors re-read the real values from the file on import anyway."""
    info = {"fps": 30.0, "width": 1920, "height": 1080}
    if not shutil.which("ffprobe"):
        return info
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=avg_frame_rate,r_frame_rate,width,height", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=30)
        stream = (json.loads(out.stdout or "{}").get("streams") or [{}])[0]
        for key in ("avg_frame_rate", "r_frame_rate"):
            num, _, den = str(stream.get(key, "0/0")).partition("/")
            if float(num or 0) > 0 and float(den or 1) > 0:
                fps = float(num) / float(den or 1)
                if 10 <= fps <= 120:
                    info["fps"] = round(fps, 3)
                    break
        info["width"] = int(stream.get("width") or info["width"])
        info["height"] = int(stream.get("height") or info["height"])
    except (subprocess.SubprocessError, ValueError, TypeError):
        pass
    return info
