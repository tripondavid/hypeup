"""Configuration and media path helpers for HYPEUP AI Worker (Port 8001)."""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

WORKER_DIR = Path(__file__).resolve().parent
REPO_ROOT = WORKER_DIR.parents[1]

# Ensure repo root and worker directory are importable regardless of launch CWD.
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

load_dotenv(REPO_ROOT / ".env", override=False)


def _parse_bool(raw: str | None, default: bool = True) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_float(raw: str | None, default: float, min_val: float = 0.1, max_val: float = 2.0) -> float:
    if raw is None or raw.strip() == "":
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return max(min_val, min(max_val, val))


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    deepgram_api_key: str
    mock_ai: bool
    clips_use_watch: bool
    clips_auto_hook: bool
    framing_scan_hz: float
    repo_root: Path
    worker_dir: Path
    uploads_dir: Path
    demo_dir: Path


def get_settings() -> Settings:
    """Return current runtime settings, reading env vars dynamically."""
    raw_uploads = os.getenv("UPLOADS_DIR", "").strip()
    uploads_dir = Path(raw_uploads).resolve() if raw_uploads else (REPO_ROOT / "uploads")
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
        deepgram_api_key=os.getenv("DEEPGRAM_API_KEY", "").strip(),
        mock_ai=_parse_bool(os.getenv("MOCK_AI"), default=True),
        clips_use_watch=_parse_bool(os.getenv("CLIPS_USE_WATCH"), default=True),
        clips_auto_hook=_parse_bool(os.getenv("CLIPS_AUTO_HOOK"), default=False),
        framing_scan_hz=_parse_float(os.getenv("FRAMING_SCAN_HZ"), default=0.5, min_val=0.1, max_val=2.0),
        repo_root=REPO_ROOT,
        worker_dir=WORKER_DIR,
        uploads_dir=uploads_dir,
        demo_dir=uploads_dir / "demo",
    )


def ensure_ffmpeg_on_path() -> None:
    """Ensure ffmpeg and ffprobe are available on PATH, falling back to static-ffmpeg."""
    if shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None:
        return
    try:
        import static_ffmpeg

        static_ffmpeg.add_paths()
    except Exception:
        pass


ensure_ffmpeg_on_path()


def check_ffmpeg() -> tuple[bool, bool]:
    """Return (ffmpeg_ok, ffprobe_ok) based on PATH lookup."""
    ensure_ffmpeg_on_path()
    return shutil.which("ffmpeg") is not None, shutil.which("ffprobe") is not None


def resolve_media_path(path_or_url: str) -> Path:
    """Resolve an absolute path, repo-relative path, or /media/... URL to disk."""
    s = get_settings()
    raw = (path_or_url or "").strip()
    if raw.startswith("/media/"):
        rel = raw[len("/media/"):]
        return (s.uploads_dir / rel).resolve()
    if raw.startswith("/demo/"):
        rel = raw[len("/demo/"):]
        return (s.demo_dir / rel).resolve()
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    repo_candidate = (s.repo_root / candidate).resolve()
    if repo_candidate.exists():
        return repo_candidate
    return (s.uploads_dir / candidate).resolve()


def to_media_url(path: Path) -> str:
    """Convert an on-disk path inside uploads/ to a /media/... URL."""
    s = get_settings()
    resolved = path.resolve()
    uploads_resolved = s.uploads_dir.resolve()
    try:
        rel = resolved.relative_to(uploads_resolved)
        return f"/media/{rel.as_posix()}"
    except ValueError:
        return resolved.as_posix()
