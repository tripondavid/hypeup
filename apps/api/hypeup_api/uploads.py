"""Saves uploaded files under uploads/ in chunks, with a size and type check."""
from __future__ import annotations

from pathlib import Path

from fastapi import UploadFile

from .errors import ApiError

CHUNK = 1 << 20
VIDEO_TYPES = {".mp4": "video/mp4"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_VIDEO_BYTES = 100 * CHUNK  # about 100 MB (Pillar III research: free storage tiers cap single files near this)
MAX_IMAGE_BYTES = 5 * CHUNK


def used_bytes(uploads_dir: Path) -> int:
    return sum(p.stat().st_size for p in uploads_dir.rglob("*") if p.is_file()) if uploads_dir.exists() else 0


def save(file: UploadFile, uploads_dir: Path, folder: str, name: str, allowed: dict[str, str],
         max_bytes: int, storage_limit_bytes: int = 0) -> tuple[Path, str]:
    """Returns (absolute path, /media URL). Raises 400 for a wrong type or a file too large, 507 when the server's
    storage limit (MAX_STORAGE_MB) would be passed."""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in allowed:
        raise ApiError(400, "UNSUPPORTED_FILE", f"Expected {', '.join(sorted(allowed))}, got '{ext or 'no extension'}'")
    already = used_bytes(uploads_dir) if storage_limit_bytes else 0
    if storage_limit_bytes and already >= storage_limit_bytes:
        raise ApiError(507, "STORAGE_FULL", "The server's storage for uploads is full. Try again later.")
    target_dir = uploads_dir / folder
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{name}{ext}"
    size = 0
    with path.open("wb") as out:
        while chunk := file.file.read(CHUNK):
            size += len(chunk)
            if storage_limit_bytes and already + size > storage_limit_bytes:
                out.close()
                path.unlink(missing_ok=True)
                raise ApiError(507, "STORAGE_FULL", "The server's storage for uploads is full. Try again later.")
            if size > max_bytes:
                out.close()
                path.unlink(missing_ok=True)
                raise ApiError(400, "FILE_TOO_LARGE", f"File is larger than {max_bytes // CHUNK} MB")
            out.write(chunk)
    if size == 0:
        path.unlink(missing_ok=True)
        raise ApiError(400, "EMPTY_FILE", "The uploaded file is empty")
    return path, f"/media/{folder}/{path.name}"


def save_video(file: UploadFile, settings, folder: str, name: str) -> tuple[Path, str]:
    return save(file, settings.uploads_dir, folder, name, VIDEO_TYPES, settings.max_video_mb * CHUNK,
                settings.max_storage_mb * CHUNK)


def save_image(file: UploadFile, settings, folder: str, name: str) -> tuple[Path, str]:
    return save(file, settings.uploads_dir, folder, name, IMAGE_TYPES, MAX_IMAGE_BYTES, settings.max_storage_mb * CHUNK)
