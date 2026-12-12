"""Deepgram Nova-3 speech-to-text adapter with FFmpeg audio extraction."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

import config

logger = logging.getLogger(__name__)

DEEPGRAM_LISTEN_URL = "https://api.deepgram.com/v1/listen"
# Deepgram Nova-3 pre-recorded rates (USD / min)
_COST_PER_MIN_MULTI = 0.0052
_COST_PER_MIN_MONO = 0.0043

_DISCLOSURE_TERMS = (
    "parteneriat platit",
    "in parteneriat cu",
    "campania oficiala",
    "paid partnership",
    "sponsored by",
    "reclama",
    "publicitate",
    "sponsorizat",
    "sponsored",
    "advertisement",
    "ad",
)


@dataclass(frozen=True)
class TranscriptWord:
    word: str
    start: float
    end: float
    confidence: float


@dataclass(frozen=True)
class TranscriptResult:
    transcript: str
    words: List[TranscriptWord]
    duration_sec: float
    cost_usd: float
    has_audio: bool
    language: str


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in stripped)
    return " ".join(cleaned.split())


def _has_audio_stream(video_path: Path) -> bool:
    config.ensure_ffmpeg_on_path()
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _probe_duration(video_path: Path) -> float:
    config.ensure_ffmpeg_on_path()
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return float(proc.stdout.strip())
    return 0.0


def _extract_wav(video_path: Path, out_wav: Path) -> None:
    config.ensure_ffmpeg_on_path()
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "wav",
            str(out_wav),
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg audio extraction failed: {proc.stderr[-300:]}")


def _clean_keyterms(keyterms: Optional[Sequence[str]], limit: int = 50) -> List[str]:
    """Normalize plain-string keyterms: strip, drop empties, deduplicate case-insensitively, cap at 50."""
    if not keyterms:
        return []
    cleaned: List[str] = []
    seen: set[str] = set()
    for raw in keyterms:
        term = " ".join(str(raw or "").strip().split())
        if not term:
            continue
        low = term.lower()
        if low in seen:
            continue
        seen.add(low)
        cleaned.append(term)
        if len(cleaned) >= limit:
            break
    return cleaned


async def transcribe_video(
    video_path: Path,
    language: str = "multi",
    api_key: Optional[str] = None,
    keyterms: Optional[Sequence[str]] = None,
) -> TranscriptResult:
    """Extract audio from video_path and transcribe with Deepgram Nova-3 (supports repeated keyterm hints)."""
    settings = config.get_settings()
    key = (api_key or settings.deepgram_api_key).strip()
    if not key:
        raise RuntimeError("DEEPGRAM_API_KEY is not configured")
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    has_audio = await asyncio.to_thread(_has_audio_stream, video_path)
    duration_sec = await asyncio.to_thread(_probe_duration, video_path)
    if not has_audio:
        return TranscriptResult(
            transcript="",
            words=[],
            duration_sec=duration_sec,
            cost_usd=0.0,
            has_audio=False,
            language="none",
        )

    fd, tmp_name = tempfile.mkstemp(prefix="hypeup_audio_", suffix=".wav")
    os.close(fd)
    tmp_wav = Path(tmp_name)
    try:
        await asyncio.to_thread(_extract_wav, video_path, tmp_wav)
        audio_bytes = tmp_wav.read_bytes()
    finally:
        tmp_wav.unlink(missing_ok=True)

    base_params: List[Tuple[str, str]] = [
        ("model", "nova-3"),
        ("language", language),
        ("smart_format", "true"),
        ("punctuate", "true"),
    ]
    cleaned_terms = _clean_keyterms(keyterms, limit=50)
    params: List[Tuple[str, str]] = [*base_params, *[("keyterm", term) for term in cleaned_terms]]
    headers = {
        "Authorization": f"Token {key}",
        "Content-Type": "audio/wav",
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        response = await client.post(
            DEEPGRAM_LISTEN_URL,
            params=params,
            headers=headers,
            content=audio_bytes,
        )
        if cleaned_terms and response.status_code == 400:
            logger.warning("Deepgram rejected keyterm query params with HTTP 400; retrying without keyterms")
            response = await client.post(
                DEEPGRAM_LISTEN_URL,
                params=base_params,
                headers=headers,
                content=audio_bytes,
            )
        response.raise_for_status()
        payload = response.json()

    channels = payload.get("results", {}).get("channels", [])
    alt = channels[0].get("alternatives", [{}])[0] if channels else {}
    transcript = (alt.get("transcript") or "").strip()
    raw_words = alt.get("words") or []
    words = [
        TranscriptWord(
            word=str(w.get("punctuated_word") or w.get("word") or ""),
            start=float(w.get("start") or 0.0),
            end=float(w.get("end") or 0.0),
            confidence=float(w.get("confidence") or 0.0),
        )
        for w in raw_words
    ]
    meta_duration = payload.get("metadata", {}).get("duration")
    actual_duration = float(meta_duration) if meta_duration is not None else duration_sec
    rate_per_min = _COST_PER_MIN_MONO if language == "ro" else _COST_PER_MIN_MULTI
    cost_usd = round((actual_duration / 60.0) * rate_per_min, 6)

    return TranscriptResult(
        transcript=transcript,
        words=words,
        duration_sec=actual_duration,
        cost_usd=cost_usd,
        has_audio=True,
        language=language,
    )


def is_music_only(result: TranscriptResult) -> bool:
    """Return True when fewer than 5 words are transcribed (music-only fallback)."""
    return len(result.words) < 5


@dataclass(frozen=True)
class _NormToken:
    raw: str
    norm: str
    start: float
    end: float


def _tokenize_words(words: Sequence[Any], transcript: str) -> List[_NormToken]:
    tokens: List[_NormToken] = []
    if words:
        for w in words:
            if isinstance(w, dict):
                raw_text = str(w.get("punctuated_word") or w.get("word") or "")
                start = float(w.get("start") or 0.0)
                end = float(w.get("end") or start)
            else:
                raw_text = str(getattr(w, "word", "") or "")
                start = float(getattr(w, "start", 0.0) or 0.0)
                end = float(getattr(w, "end", start) or start)
            norm = _normalize(raw_text)
            for part in re.findall(r"[a-z0-9]+", norm):
                tokens.append(_NormToken(raw=raw_text.strip(), norm=part, start=start, end=end))
    if not tokens and transcript:
        for raw_piece in transcript.split():
            norm = _normalize(raw_piece)
            for part in re.findall(r"[a-z0-9]+", norm):
                tokens.append(_NormToken(raw=raw_piece.strip(), norm=part, start=0.0, end=0.0))
    return tokens


def find_spoken_matches(
    words: Sequence[Any],
    transcript: str,
    target: str,
) -> List[Dict[str, Any]]:
    """Word-aligned, diacritic-folded, space-insensitive compound + guarded fuzzy matcher."""
    target_norm = _normalize(target)
    target_tokens = [p for p in re.findall(r"[a-z0-9]+", target_norm) if p]
    if not target_tokens:
        return []
    target_joined = "".join(target_tokens)
    target_len = len(target_joined)

    tokens = _tokenize_words(words, transcript)
    if not tokens:
        return []

    min_win = max(1, len(target_tokens) - 1)
    max_win = min(len(tokens), len(target_tokens) + 2)
    max_len_diff = max(2, target_len // 4)
    fuzzy_threshold = 0.80 if (len(target_tokens) >= 2 and target_len >= 12) else 0.82

    # Candidate: (score, exact_rank, neg_span_len, -start_idx, i, j, match_dict)
    raw_candidates: List[Tuple[float, int, int, int, int, int, Dict[str, Any]]] = []
    for win_len in range(min_win, max_win + 1):
        for i in range(0, len(tokens) - win_len + 1):
            j = i + win_len - 1
            win_norms = [tok.norm for tok in tokens[i : j + 1]]
            win_joined = "".join(win_norms)
            if not win_joined:
                continue

            match_type: Optional[str] = None
            score = 0.0
            exact_rank = 0
            if win_joined == target_joined:
                score = 1.0
                if win_norms == target_tokens:
                    match_type = "exact"
                    exact_rank = 2
                else:
                    match_type = "exact_compound"
                    exact_rank = 1
            elif target_len >= 5 and abs(len(win_joined) - target_len) <= max_len_diff:
                ratio = SequenceMatcher(None, win_joined, target_joined, autojunk=False).ratio()
                if ratio >= fuzzy_threshold:
                    score = round(ratio, 4)
                    match_type = "fuzzy"

            if match_type is None:
                continue

            # Build readable snippet preserving original raw word tokens (dedup if single token was split)
            raw_parts: List[str] = []
            for tok in tokens[i : j + 1]:
                if not raw_parts or tok.raw != raw_parts[-1]:
                    raw_parts.append(tok.raw)
            matched_text = " ".join(p for p in raw_parts if p)
            raw_candidates.append(
                (
                    score,
                    exact_rank,
                    -win_len,
                    -i,
                    i,
                    j,
                    {
                        "text": matched_text,
                        "start": round(tokens[i].start, 3),
                        "end": round(max(tokens[i].end, tokens[j].end), 3),
                        "matchType": match_type,
                        "score": score,
                    },
                )
            )

    # Greedily keep highest-scoring non-overlapping token spans
    raw_candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
    accepted: List[Tuple[int, int, Dict[str, Any]]] = []
    for _, _, _, _, i, j, match_dict in raw_candidates:
        if any(not (j < ai or i > aj) for ai, aj, _ in accepted):
            continue
        accepted.append((i, j, match_dict))

    accepted.sort(key=lambda item: (item[2]["start"], item[0]))
    return [item[2] for item in accepted]


def find_phrase_match(
    result: TranscriptResult,
    phrase: str,
    threshold: float = 0.78,
) -> Optional[Tuple[str, float]]:
    """Space-insensitive, diacritic-folded, guarded fuzzy search for a required spoken phrase with timestamp."""
    matches = find_spoken_matches(result.words, result.transcript, phrase)
    if matches:
        best = max(matches, key=lambda m: (m["score"], -m["start"]))
        return best["text"], float(best["start"])
    del threshold
    return None


def find_brand_mentions(result: TranscriptResult, brand_name: str) -> List[float]:
    """Find timestamps of spoken brand mentions (compound-aware, diacritic-folded, guarded fuzzy)."""
    matches = find_spoken_matches(result.words, result.transcript, brand_name)
    return [float(m["start"]) for m in matches]


def find_spoken_disclosure(result: TranscriptResult) -> Optional[Tuple[str, float]]:
    """Detect spoken partnership/ad disclosure phrases in the transcript."""
    norm_full = _normalize(result.transcript)
    if not norm_full:
        return None
    for term in _DISCLOSURE_TERMS:
        if f" {term} " in f" {norm_full} ":
            # Try locating timestamp from words
            first_tok = term.split()[0]
            for w in result.words:
                if _normalize(w.word) == first_tok:
                    return term, w.start
            return term, (result.words[0].start if result.words else 0.0)
    return None
