"""Find a phrase someone says in Romanian, and turn the 10 seconds around it into a clip in a HypeUp event.

    python scripts/live-capture/phrase.py VIDEO.mp4 --phrase "energie toată noaptea" --event cmp_sunwave_volt

The web app runs this for every part it films with the camera. live_to_event.py uses the same functions.
Needs FFmpeg, the api on port 8000, and DEEPGRAM_API_KEY in the environment or the root .env. Deepgram is a paid call.
"""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
from urllib.error import HTTPError, URLError
import urllib.request

from test_instagram_live import duration, setting

CLIP_SECONDS = 10  # the length the ai-worker cuts, so it keeps the whole moment
BEFORE_SECONDS = 4
CLOSE_ENOUGH = 0.8  # transcripts get a letter or an ending wrong now and then


def plain(text):
    """Lower case, no diacritics or punctuation: "Toată noaptea!" and "toata noaptea" are the same phrase."""
    text = unicodedata.normalize("NFKD", text.lower())
    return re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)))


def transcribe(video):
    """[(word, start, end)]"""
    audio = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", "-"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=True).stdout
    request = urllib.request.Request("https://api.deepgram.com/v1/listen?model=nova-3&language=ro", data=audio, headers={
        "Authorization": f"Token {setting('DEEPGRAM_API_KEY')}", "Content-Type": "audio/wav"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Deepgram answered with HTTP {error.code}") from None
    except URLError as error:
        raise RuntimeError(f"Can't reach Deepgram: {error.reason}") from None
    return [(word["word"], word["start"], word["end"]) for word in result["results"]["channels"][0]["alternatives"][0]["words"]]


def find(words, phrase):
    """[(start, end)] for every time the phrase was said."""
    wanted = plain(phrase)
    target = "".join(wanted)
    spoken = [(part, start, end) for word, start, end in words for part in plain(word)]
    matches = []
    # One word more or less, because a transcript can split or join words.
    for size in {max(1, len(wanted) - 1), len(wanted), len(wanted) + 1}:
        for i in range(len(spoken) - size + 1):
            group = spoken[i:i + size]
            score = SequenceMatcher(None, "".join(part for part, _, _ in group), target, autojunk=False).ratio()
            if score >= CLOSE_ENOUGH:
                matches.append((score, group[0][1], group[-1][2]))
    said = []
    for _, start, end in sorted(matches, reverse=True):
        # One clip covers everything said within it.
        if all(abs(start - other) >= CLIP_SECONDS - BEFORE_SECONDS for other, _ in said):
            said.append((start, end))
    return sorted(said)


def cut(video, start, end, length, target):
    lead = BEFORE_SECONDS if end - start <= CLIP_SECONDS - BEFORE_SECONDS else 0.5
    begin = max(0.0, min(start - lead, length - CLIP_SECONDS))
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{begin:.2f}", "-i", str(video), "-t", str(CLIP_SECONDS),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-movflags", "+faststart", str(target)], stdin=subprocess.DEVNULL, check=True, timeout=90)
    return begin


def phrase_clips(api, event, video, phrase, folder, repeated=0.0):
    """Makes a clip for every time the phrase is said. `repeated`: seconds at the start that the previous part already had.

    Returns [(clip, second in the video where the clip starts)].
    """
    length = duration(video)[0]
    made = []
    for number, (start, end) in enumerate(find(transcribe(video), phrase)):
        if end <= repeated:
            continue
        moment = folder / f"{video.stem}-phrase-{number}.mp4"
        begin = cut(video, start, end, length, moment)
        footage = api.call("POST", f"/campaigns/{event}/footage", video=moment, timeout=120)
        for clip in api.call("POST", f"/footage/{footage['id']}/clips", {"mode": "HIGHLIGHTS", "maxClips": 1, "phrase": phrase[:80]}, timeout=330):
            made.append((clip, begin))
    return made


def main():
    from live_to_event import Api
    parser = argparse.ArgumentParser(description="Clip the moments where a phrase is said.")
    parser.add_argument("video", type=Path)
    parser.add_argument("--phrase", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("--user", default="usr_brand_volt")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--repeated", type=float, default=0.0, help="seconds at the start that an earlier part already had")
    args = parser.parse_args()
    if len("".join(plain(args.phrase))) < 3:
        raise SystemExit("Use a longer phrase.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            made = phrase_clips(Api(args.api, args.user), args.event, args.video, args.phrase, Path(folder), args.repeated)
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    samples = sum(clip["clipUrl"].startswith("/media/demo/") for clip, _ in made)
    print(json.dumps({"clips": len(made) - samples, "samples": samples}))


if __name__ == "__main__":
    sys.exit(main())
