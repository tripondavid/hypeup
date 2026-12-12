"""Record a TikTok Live and turn it into clips in a HypeUp event while it is still running.

    python scripts/live-capture/live_to_event.py https://www.tiktok.com/@USERNAME/live --event cmp_sunwave_volt --minutes 3
    python scripts/live-capture/live_to_event.py --rehearse uploads/demo/festival-fixture.mp4 --event cmp_sunwave_volt --minutes 1

Use it only on our own account or with the streamer's consent. Needs FFmpeg, yt-dlp and the api on port 8000.
--rehearse plays a local video at normal speed instead of a live. The web app starts this script with --status. Output goes to tmp/live-capture/, which Git ignores.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
import urllib.request
import uuid

from phrase import phrase_clips, plain
from test_instagram_live import SEGMENT_SECONDS, capture, duration, finish
from test_tiktok_live import LIVE_LINK, OUTPUT, find_stream

SHORTEST_CLIP = 7  # seconds, from contracts/types.ts


class Api:
    def __init__(self, base, user_id):
        self.base, self.token = base.rstrip("/"), None
        self.token = self.call("POST", "/auth/login", {"userId": user_id})["token"]

    def call(self, method, path, body=None, video=None, timeout=30):
        headers, data = {}, None
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if video:
            mark = uuid.uuid4().hex
            headers["Content-Type"] = f"multipart/form-data; boundary={mark}"
            data = (f'--{mark}\r\nContent-Disposition: form-data; name="video"; filename="{video.name}"\r\n'
                    "Content-Type: video/mp4\r\n\r\n").encode() + video.read_bytes() + f"\r\n--{mark}--\r\n".encode()
        elif body is not None:
            headers["Content-Type"], data = "application/json", json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError(f"{path}: HTTP {error.code} {error.read(400).decode('utf-8', 'replace')}") from None
        except URLError as error:
            raise RuntimeError(f"Can't reach the api at {self.base}: {error.reason}") from None


class Status:
    """What the web app shows while this runs: one small JSON file, replaced whole on every change."""

    def __init__(self, path):
        self.path, self.values, self.lock = path, {}, threading.Lock()

    def set(self, **values):
        with self.lock:
            self.values.update(values)
            if not self.path:
                return
            draft = self.path.with_suffix(".tmp")
            draft.write_text(json.dumps(self.values), encoding="utf-8")
            for _ in range(20):
                try:
                    os.replace(draft, self.path)
                    return
                except PermissionError:  # Windows, while the web app is reading it
                    time.sleep(0.05)


def shows_logo(clip):
    """Sponsor mode fills up with ordinary moments when the logo isn't on screen. The worker centres only those."""
    return clip["mode"] != "SPONSOR" or clip["reframe"] != "CENTER_CROP"


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def stop_on_stdin(stop):
    """The web app writes a line to stop. If the web app goes away, the pipe closes and the recording stops too."""
    try:
        os.read(0, 1)  # not sys.stdin: a thread blocked on its lock breaks a normal exit
    except OSError:
        pass
    stop.set()


def join(segments, target):
    if len(segments) == 1:
        return segments[0]
    listing = target.with_suffix(".txt")
    listing.write_text("".join(f"file '{path.name}'\n" for path in segments), encoding="utf-8")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
                    "-c", "copy", "-movflags", "+faststart", str(target)], stdin=subprocess.DEVNULL, check=True, timeout=60)
    return target


class Uploader(threading.Thread):
    """Sends every finished stretch of the recording to the event, in order, while the capture goes on."""

    def __init__(self, api, event, folder, window, status, modes, phrase=None):
        super().__init__()
        self.status, self.modes, self.phrase = status, modes, phrase
        self.api, self.event, self.folder, self.window = api, event, folder, window
        self.started, self.finished = time.monotonic(), threading.Event()
        self.clips, self.delays, self.offline, self.failures = 0, [], 0, 0

    def run(self):
        taken, recorded, pending, number = 0, 0.0, [], 0
        before = []  # last piece already sent, repeated so a phrase said across two windows is heard whole
        while True:
            over = self.finished.is_set()
            found = sorted(self.folder.glob("segment-*.mp4"))
            # FFmpeg is still writing the newest segment until the next one opens.
            ready = found if over else found[:-1]
            if found and not over:
                self.status.set(state="recording")
            for path in ready[taken:]:
                taken += 1
                try:
                    length = duration(path)[0]
                except (ValueError, subprocess.SubprocessError):
                    length = 0
                if length:
                    pending.append((path, length))
                if sum(seconds for _, seconds in pending) >= self.window - 1:
                    recorded, number = self.send(pending, recorded, number, before), number + 1
                    before = pending[-1:] if self.phrase else []
                    pending = []
            if over:
                if sum(seconds for _, seconds in pending) >= SHORTEST_CLIP:
                    self.send(pending, recorded, number, before)
                return
            time.sleep(0.5)

    def send(self, pending, offset, number, before=()):
        length = sum(seconds for _, seconds in pending)
        repeated = sum(seconds for _, seconds in before)
        label = f"  window {number + 1} ({offset:.0f}-{offset + length:.0f}s)"
        clips = []
        self.status.set(processing=f"{clock(offset)}–{clock(offset + length)}")
        try:
            if self.modes:
                video = join([path for path, _ in pending], self.folder / f"window-{number:03d}.mp4")
                footage = self.api.call("POST", f"/campaigns/{self.event}/footage", video=video, timeout=120)
                for mode in self.modes:
                    made = self.api.call("POST", f"/footage/{footage['id']}/clips", {"mode": mode}, timeout=330)
                    clips += [clip for clip in made if shows_logo(clip)]
            if self.phrase:
                video = join([path for path, _ in [*before, *pending]], self.folder / f"speech-{number:03d}.mp4")
                found = phrase_clips(self.api, self.event, video, self.phrase, self.folder, repeated)
                clips += [{**clip, "startSec": begin - repeated + clip["startSec"]} for clip, begin in found]
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            self.failures += 1
            self.status.set(failures=self.failures, problem=str(error)[:300])
            print(f"{label}: failed, {error}", flush=True)
        now = time.monotonic() - self.started
        # Ready-made rehearsal clips come back when the ai-worker is missing or can't cut yet. They are not from this live.
        real = [clip for clip in clips if not clip["clipUrl"].startswith("/media/demo/")]
        self.offline += len(clips) - len(real)
        self.clips += len(real)
        self.status.set(clips=self.clips, samples=self.offline, processing=None)
        self.delays += [now - (offset + clip["startSec"]) for clip in real]
        print(f"{label}: {len(real)} clips ready at {now:.0f}s" + (f", {len(clips) - len(real)} rehearsal clips" if len(real) < len(clips) else ""), flush=True)
        for clip in real:
            print(f"    {clip['reasonTag']}: {clip['title']}, {now - (offset + clip['startSec']):.0f}s after it happened", flush=True)
        return offset + length


def rehearse(video, folder, seconds, stop):
    process = subprocess.Popen([
        "ffmpeg", "-v", "warning", "-y", "-re", "-stream_loop", "-1", "-i", str(video), "-t", str(seconds),
        "-c:v", "libx264", "-preset", "veryfast", "-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT_SECONDS})", "-c:a", "aac",
        "-f", "segment", "-segment_time", str(SEGMENT_SECONDS), "-reset_timestamps", "1", str(folder / "segment-%03d.mp4"),
    ], stdin=subprocess.PIPE)
    try:
        while process.poll() is None:
            if stop.is_set():
                finish(process)
                return "stopped"
            time.sleep(0.5)
        return "finished" if process.returncode == 0 else f"FFmpeg exited with code {process.returncode}"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description="Turn a running TikTok Live into clips in a HypeUp event.")
    parser.add_argument("link", nargs="?", help="https://www.tiktok.com/@USERNAME/live")
    parser.add_argument("--rehearse", type=Path, metavar="VIDEO", help="local video played as if it were live")
    parser.add_argument("--event", required=True, help="event id, the last part of its address in the web app")
    parser.add_argument("--user", default="usr_brand_volt", help="brand account that owns the event")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--minutes", type=float, default=3)
    parser.add_argument("--window", type=float, default=30, help="seconds of live per upload")
    parser.add_argument("--modes", help="HIGHLIGHTS, SPONSOR (the event's logo is on screen) or both with a comma. Default: HIGHLIGHTS, or none with --phrase")
    parser.add_argument("--phrase", help="clip the moments where someone says this, in Romanian")
    parser.add_argument("--status", type=Path, help="write progress to this file, and stop when a line arrives on stdin")
    args = parser.parse_args()
    if bool(args.link) == bool(args.rehearse):
        parser.error("Give a TikTok Live link or --rehearse VIDEO.")
    match = args.link and LIVE_LINK.fullmatch(args.link)
    if args.link and not match:
        parser.error("Give a link like https://www.tiktok.com/@USERNAME/live")
    if args.rehearse and not args.rehearse.is_file():
        parser.error(f"{args.rehearse} does not exist.")
    if not 0 < args.minutes <= 30 or not 10 <= args.window <= 120:
        parser.error("Capture up to 30 minutes, in windows of 10 to 120 seconds.")

    args.modes = [mode for mode in (args.modes or ("" if args.phrase else "HIGHLIGHTS")).split(",") if mode]
    if set(args.modes) - {"HIGHLIGHTS", "SPONSOR"}:
        parser.error("--modes takes HIGHLIGHTS, SPONSOR or HIGHLIGHTS,SPONSOR.")
    if args.phrase and len("".join(plain(args.phrase))) < 3:
        parser.error("Use a longer phrase.")

    status, stop = Status(args.status), threading.Event()
    if args.status:
        threading.Thread(target=stop_on_stdin, args=(stop,), daemon=True).start()
    try:
        return run(args, match, status, stop)
    except SystemExit as problem:
        status.set(state="failed", problem=str(problem))
        raise
    except subprocess.TimeoutExpired:
        status.set(state="failed", problem="TikTok didn't answer in time. Try again.")
        raise
    except Exception as problem:
        status.set(state="failed", problem=str(problem)[:300])
        raise


def run(args, match, status, stop):
    status.set(state="connecting", clips=0, samples=0, failures=0)
    try:
        api = Api(args.api, args.user)
        event = api.call("GET", f"/campaigns/{args.event}")
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    url = find_stream(match.group(1)) if match else None
    folder = OUTPUT.parent / ("tiktok" if match else "rehearsal") / f"{datetime.now():%Y%m%d-%H%M%S}"
    folder.mkdir(parents=True)
    print(f"Sending {args.minutes:g} min to \"{event['title']}\" in {args.window:g}s windows")

    uploader = Uploader(api, args.event, folder, args.window, status, args.modes, args.phrase)
    uploader.start()
    reason = "stopped"
    try:
        seconds = args.minutes * 60
        reason = capture(url, folder, seconds, stop)[1] if url else rehearse(args.rehearse, folder, seconds, stop)
    except KeyboardInterrupt:
        print("Stopping. Sending what was recorded.")
    finally:
        status.set(state="finishing")
        uploader.finished.set()
    uploader.join()
    recorded = any(folder.glob("segment-*.mp4"))
    status.set(state="done" if recorded else "failed", **({} if recorded else {"problem": f"No video arrived from the live ({reason})."}))

    passed = uploader.clips > 0 and not uploader.failures and reason in ("finished", "stopped")
    print(f"\n{'PASS' if passed else 'FAIL'}: {uploader.clips} clips from the live, {uploader.failures} failed windows, capture {reason}")
    if uploader.offline:
        print(f"{uploader.offline} clips are ready-made rehearsal clips, not from this live. The ai-worker is off or can't cut clips yet.")
    if uploader.delays:
        ordered = sorted(uploader.delays)
        print(f"From the moment to a playable clip: {ordered[0]:.0f}-{ordered[-1]:.0f}s, median {ordered[len(ordered) // 2]:.0f}s")
    print(f"Files: {folder}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
