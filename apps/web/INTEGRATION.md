# Integrating with the web app

> [2026-12-12 15:04] [@dorianpop1512@gmail.com] What the web app (`apps/web`, port 3000) expects from David's api and Cristian's ai-worker, and what is still open. Written against `main` with the api bug review (`2e3b7b7`). Routes: `contracts/api.md`. Api details: `apps/api/SKILLS.md`. Owner: Dorian.

## Run all three together

[2026-12-12 15:04] [@dorianpop1512@gmail.com] Set `NEXT_PUBLIC_USE_MOCK=false` in the root `.env`, or the web app stays in its offline mode and never calls you. Unzip `docs/pillar-1/stage-rehearsal.zip` into `uploads/demo/`.

```sh
scripts/dev.sh              # Mac/Linux: api 8000, worker 8001, web 3000
cd apps/web && npm install  # once
```

[2026-12-12 15:04] [@dorianpop1512@gmail.com] On Windows, `dev.sh` doesn't find the Python environments. From the repo root in PowerShell, one terminal each, using a Python with both `requirements.txt` installed:

```powershell
$env:PYTHONPATH=".;apps/api"; python -m uvicorn --factory hypeup_api.main:create_app --port 8000
$env:MOCK_AI="true"; python -m uvicorn --app-dir services/ai-worker main:app --port 8001
npm --prefix apps/web run dev
```

## How it fits together

| From | To | For |
| --- | --- | --- |
| Browser | api 8000 | Everything in `contracts/api.md`. All calls are in `lib/api.ts` |
| Browser | web server 3000, `/live` and `/live/phrase` | Start, stop and follow a live; find a phrase in a camera part |
| Web server | `scripts/live-capture/` | Records TikTok (yt-dlp, FFmpeg) and listens for the phrase (Deepgram, paid) |
| Those scripts | api 8000 | Normal footage and clip routes, as the brand |
| api | ai-worker 8001 | Audits and clips. The web app never calls the worker directly |

## David: what the web app relies on

[2026-12-12 15:04] [@dorianpop1512@gmail.com] Please tell me before changing any of these:

| Where | What |
| --- | --- |
| Errors | `error.message` is shown to people as it is. The web app branches on `BUDGET_EXHAUSTED` (with `details.freeEur` and `details.neededEur`) and on status 401 and 404 |
| `POST /submissions/{id}/review` | [2026-12-12 15:09] [@dorianpop1512@gmail.com] Approve and Reject on the video's page, shown to the brand only while the status is `NEEDS_REVIEW` |
| `GET /submissions/{id}/scorecard` | 404 means "not ready yet" |
| `GET /campaigns/{id}/clips` | Oldest first. The web app puts the newest footage on top, so live clips appear first |
| Fallback clips | Their `clipUrl` starts with `/media/demo/`. That is how the live box knows they are samples and says so |
| Polling | Event page and clips every 2.5-3 s, wallet 3 s, offers 4 s |
| Accounts on the landing page | `usr_brand_volt`, `usr_inf_andrei`, `usr_inf_ioana` |
| Live clips | [2026-12-12 15:26] [@dorianpop1512@gmail.com] Each 30 s window is one `POST /campaigns/{id}/footage`, then one `POST /footage/{id}/clips` per mode (`HIGHLIGHTS`, `SPONSOR`). With a phrase: one 10 s footage per time it was said, `maxClips: 1`, then `PATCH /clips/{id}` to set the hook |

[2026-12-12 15:04] [@dorianpop1512@gmail.com] Needed from the api:

1. **A route that lists an influencer's own submissions**, for example `GET /influencers/me/submissions` → `Submission[]`. "My videos" now only knows videos sent from the same browser, plus paid ones.
2. `test_clips_from_worker_and_hook_edit` fails on Windows: it expects `demo/volt.png`, but the path has a backslash. Only the test is wrong.

## Cristian: what the web app relies on

| Route | What |
| --- | --- |
| `/clips` | Must accept short footage: 30 s windows, a last window from 7 s, and 10 s phrase cuts. For a 10 s cut, return **one clip with the whole cut**, or the phrase can be lost |
| `/clips` | Real clips go under `uploads/clips/`, never `uploads/demo/`, or the web app labels them as samples |
| `/clips` | `title`, `reasonTag` and `hookText` are shown as they are. `reasonTag` must be one from `contracts/types.ts` |
| `/clips`, `SPONSOR` | [2026-12-12 15:26] [@dorianpop1512@gmail.com] Now also used on lives. The worker fills up to `maxClips` with moments without the logo; the web app hides those, recognising them by `reframe: CENTER_CROP`. Better: return only moments where the logo was found, even if that is an empty list |
| `/render-clip` | Runs right after `/clips` for every phrase clip, so its time adds to the wait. Give the new file a new name, as you do now |
| `/audit` | Every `ruleChecks[].evidence` is shown to people, so keep it a short sentence. `auditedFrames[].imageUrl` must be a file under `/media/`; boxes are `[ymin, xmin, ymax, xmax]` on 0-1000. A missing image shows a placeholder |

[2026-12-12 15:04] [@dorianpop1512@gmail.com] Good to know:

1. **Phrase detection already exists** in `scripts/live-capture/phrase.py` (Deepgram nova-3, `ro`, tolerant of small mistakes and missing diacritics). If you build phrase clips from the transcript in the worker, let's use one of the two. The worker is the better place in the long run, but `/clips` would need a `phrase` field agreed in `contracts/`.
2. With `MOCK_AI=true`, clips are really cut, but tags and titles are generic, for example "Fireworks" on a webcam video. Run one live with `MOCK_AI=false` before the demo. It makes paid calls, so agree on it first.

### Changed in your code: hooks and labels

[2026-12-12 15:46] [@dorianpop1512@gmail.com] Dorian asked for this fix in `services/ai-worker`. Please look it over:

| File | Change |
| --- | --- |
| `pipelines/clips.py` | The fixed hooks ("Wait for the crowd drop") are gone. Without AI a clip has **no hook**, and its title says only what was measured: "Loud moment at 0:12", "Scene change at 0:20", "Moment at 0:05" |
| `pipelines/clips.py` | Labels no longer alternate between `CROWD_PEAK`, `CHORUS_DROP` and `FIREWORKS`. The contract needs a `reasonTag`, so untagged clips keep `CROWD_PEAK` as a placeholder and the web app hides the badge for those titles |
| `pipelines/clips.py` | With `MOCK_AI=false`, the footage is transcribed once with your Deepgram adapter and every candidate gets the words spoken in it. Highlights and Sponsor on the same footage share that transcript. If it fails, hooks use the picture only |
| `adapters/gemini_adapter.py` | The prompt says to use only what the images and transcript show, in the transcript's language, and to return an empty hook if nothing fits |
| `tests/test_clips.py` | Two new tests, no paid calls |

[2026-12-12 15:55] [@dorianpop1512@gmail.com] Not tried yet with the real Gemini.

### Changed in your code: sounds

[2026-12-12 15:55] [@dorianpop1512@gmail.com] `pipelines/sound.py` is new. It scores every half second with YAMNet, about 0.1 s of work per 30 s of video:

- [2026-12-12 15:55] [@dorianpop1512@gmail.com] Titles name the sound: "Cheering at 0:12", "Talking at 0:20", "Music at 0:31". Cheering, applause, fireworks, laughter, singing and shouting rank above talking, music and plain volume in Highlights.
- [2026-12-12 15:55] [@dorianpop1512@gmail.com] Gemini gets the recognised sound with each candidate.
- [2026-12-12 15:55] [@dorianpop1512@gmail.com] Run `pip install -r services/ai-worker/requirements.txt` again. Without the package or the model, clips still work and use loudness only.
- [2026-12-12 15:55] [@dorianpop1512@gmail.com] **Bug fixed:** `detect_loudness_peaks_sync` always returned nothing, because `framelog=verbose` hides FFmpeg's readings. Clips were evenly spaced instead of following the sound. It is now `framelog=info`.
- [2026-12-12 15:55] [@dorianpop1512@gmail.com] Checked on speech and on the festival fixture's music. **Cheering and applause are not checked on a real recording yet.**

### Changed in your code: Gemini picks the highlights

- [2026-12-12 16:16] [@dorianpop1512@gmail.com] `gemini_adapter.find_moments` gets a small copy of the recording (2 fps, 360p) and returns moments with times, title, hook and `reason`. `clips._watch` cuts them between sentences, using Deepgram only on the sound around each clip.
- [2026-12-12 16:16] [@dorianpop1512@gmail.com] `/clips` returns `[]` when nothing stands out. Sponsor, and one clip from a recording of 15 s or less (a phrase), work as before.
- [2026-12-12 16:16] [@dorianpop1512@gmail.com] Recordings whose small copy is over 18 MB (very long ones) fall back to sound and scene changes.
- [2026-12-12 16:16] [@dorianpop1512@gmail.com] Sponsor no longer pays for a transcript and hooks when the logo isn't found.
- [2026-12-12 16:16] [@dorianpop1512@gmail.com] Not handled yet: a moment that crosses two 30 s parts of a live is cut at the border.
- [2026-12-12 16:34] [@dorianpop1512@gmail.com] No AI hooks any more: `find_moments` and `classify_clip_candidates` return no `hookText`. Text is only burned in by `/render-clip`.
- [2026-12-12 16:34] [@dorianpop1512@gmail.com] `find_moments` describes the best moments first, then marks each `SHARE` or `ORDINARY`. Only `SHARE` becomes a clip.
- [2026-12-12 16:34] [@dorianpop1512@gmail.com] Sponsor no longer uses Deepgram or `classify_clip_candidates`; its clips are named after the logo.
- [2026-12-12 16:36] [@dorianpop1512@gmail.com] **Cristian:** merge `8a5f196` left `clips.py` with a syntax error (docstring, then 3 and 4 value `raw_points`). Repaired. `sound.py` and your `yamnet_adapter.py` now both run the same model; we should keep one.

### For David

- [2026-12-12 16:16] [@dorianpop1512@gmail.com] `EventClip.reason` is optional and needed no change in `apps/api`: clips are stored whole.

## Web side, still open

- [2026-12-12 15:04] [@dorianpop1512@gmail.com] A real TikTok Live from our own phone (L1, L3). So far only a recorded video and a simulated camera have gone through.

## Check it works together

[2026-12-12 15:04] [@dorianpop1512@gmail.com] Sign in as VOLT, create an event, send Andrei an offer. In a second tab, accept as Andrei and send the sample video with `#VOLT #ad`: it should end in "Verified and paid" with €90. Then, in the event's Clips tab, run **Camera test** for 10 seconds and get one clip.
