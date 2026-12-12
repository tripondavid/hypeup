# HYPEUP — Live Build Status

> **RULE FOR ALL HUMANS & AI AGENTS:**
> Resolve identity via `git config user.name` before editing.
> Format every row as: `| @<git_user> | Lane | Branch | Task | Updated (HH:MM) |`
> Never overwrite another user's row.

## Team Lanes
| Git User | Lane | Folder | Local Port |
| :--- | :--- | :--- | :--- |
| @Dorian-Dumitru Pop | SWE 1 — Frontend & Demo UX | `apps/web/` | `3000` |
| @david | SWE 2 — Backend, Escrow & Scraping | `apps/api/` | `8000` |
| @Cristian Andrei Pop | SWE 3 — AI Auditor & Clip Studio | `services/ai-worker/` | `8001` |

> [2026-12-12 12:59] [@david] Lanes assigned by the team: web = Dorian, api = David, ai-worker = Cristian. Work only in your lane's folder; `contracts/` changes are agreed at the table.

## In Progress
| Git User | Lane | Branch | Task | Updated |
| :--- | :--- | :--- | :--- | :--- |
| @Cristian Andrei Pop | SWE 3 — AI Auditor & Clip Studio | `main` | [2026-12-12 15:39] [@Cristian Andrei Pop] Ready for full-stack E2E rehearsal (`scripts/dev.sh`); optionally test 1 spoken Romanian clip (`TRANSCRIPT_TARGETED`) + C7 if time allows | 2026-12-12 15:39 |
| @david | SWE 2 — Backend API | `main` | [2026-12-12 15:53] [@david] Brands can withdraw pending offers (`POST /offers/{id}/withdraw`, status `WITHDRAWN`); `GET /campaigns/{id}/footage`; 77 api tests. **Dorian:** add `WITHDRAWN` to the `OFFER` labels in `brand-event.tsx` (the lookup has no entry for it yet) and a Withdraw button on pending offers | 2026-12-12 15:53 |
| @dorianpop1512@gmail.com | SWE 1 — Web | `main` | [2026-12-12 14:48] [@dorianpop1512@gmail.com] W1–W8 built in `apps/web`, tested offline and against the real api. L2 done: **Connect a live** in the Clips tab (TikTok link or camera test, optional Romanian phrase). Next: own phone live (L1, L3), stage rehearsal (W9) | 2026-12-12 14:48 |

## Blocked / Needs Sync
| Git User | Blocker | Needs From | Updated |
| :--- | :--- | :--- | :--- |
| @david | [2026-12-12 13:59] [@david] Integration check (worker in mock mode, keys blanked): `/clips` and `/render-clip` work with the api. `/audit` crashes (500) when FFmpeg is not installed: `_extract_frame` (pipelines/audit.py:122) raises `FileNotFoundError` even with `MOCK_AI=true`; the api falls back to its offline check meanwhile. Web: nothing on `main` yet; the api, fixtures and `contracts/api.md` are ready to connect. | Cristian: make mock mode work without FFmpeg (or catch the error per rule), add `services/ai-worker/run.sh`. Dorian: start `apps/web` against `http://localhost:8000` or the fixtures. | 2026-12-12 13:59 |
| @Cristian Andrei Pop | [2026-12-12 14:29] [@Cristian Andrei Pop] Integration expectations for `apps/api` (`8000`): (1) mount repo-root `uploads/` at `/media/...` so `/media/clips/...`, `/media/audit_frames/...`, and `/media/demo/...` serve cleanly; (2) explicitly pass `sponsorLogoPath` on `/audit` and `/clips` when a campaign has a logo (worker no longer auto-injects `volt.png`; `None` runs zero-shot); (3) lower default `minLogoAreaPct` from `2.0%` to `0.5%` (or `0.2%` preset for watermarks/banners — real festival logos on `beachplease.mp4` averaged `0.23%` screen area); (4) confirm live `apps/api` -> `http://localhost:8001` integration on `/audit`, `/clips`, `/render-clip`, `/suggest-tags`. | David (`apps/api`) | 2026-12-12 14:29 |
| @Cristian Andrei Pop | [2026-12-12 14:29] [@Cristian Andrei Pop] Integration expectations for `apps/web` (`3000`): (1) render `auditedFrames` images with `w-full h-auto` (NO `object-cover`) so `box2d` `[ymin, xmin, ymax, xmax]` (`0..1000`) overlays align accurately; (2) prioritize/show frames with `detections.length > 0` first (`MUSIC_ONLY_FALLBACK` returns ~9–10 frames, several empty); (3) render the returned versioned `clipUrl` after `PATCH /clips/{id}` (re-renders in ~160ms without browser cache staleness); (4) display `ERROR` rule pills / `NEEDS_REVIEW` cleanly if an external AI provider fails. | Dorian (`apps/web`) | 2026-12-12 14:29 |
| @dorianpop1512@gmail.com | [2026-12-12 15:02] [@dorianpop1512@gmail.com] Web needs a route listing an influencer's own submissions: "My videos" only knows the ones sent from the same browser, plus paid ones | @david | 2026-12-12 15:02 |

## Done
| Git User | Lane | Summary | Commit / Tag | Completed |
| :--- | :--- | :--- | :--- | :--- |
| @Cristian Andrei Pop | Setup | Added `AGENTS.md`, `STATUS.md`, `DECISIONS.md`, `contracts/`, and attribution hook | bootstrap | 2026-12-12 10:23 |
| @Cristian Andrei Pop | Docs / Pillar I | Audited Pillar I docs, cut deprecated/unverified claims, and aligned repo configs | working-tree | 2026-12-12 10:37 |
| @dorianpop1512@gmail.com | P1 demo | [2026-12-12 10:54] [@dorianpop1512@gmail.com] Paused by request. Saved the [rehearsal handoff](docs/pillar-1/STATUS.md) and generated fallback media. Coca-Cola footage validation is pending. | feat/pillar-1-demo-audit | 2026-12-12 10:54 |
| @david | Docs / Pillars II–III + contracts | [2026-12-12 12:53] [@david] P2 and P3 requirements and research folders; held-funds ledger (fee per paid video, top-up, end date); contracts reworked with validators and API routes (`contracts/api.md`); P1 reframing restored as priority; attribution script fixed | `95e7576`…`f5b5725` | 2026-12-12 12:53 |
| @dorianpop1512@gmail.com | Live capture tests | [2026-12-12 13:06] [@dorianpop1512@gmail.com] TikTok Live capture works on one live; Instagram Live unproven. See [results](scripts/live-capture/README.md) | `feat/live-capture-tests` | 2026-12-12 13:06 |
| @Cristian Andrei Pop | SWE 3 — AI Worker (Agent A) | [2026-12-12 13:47] [@Cristian Andrei Pop] Built `services/ai-worker` (port 8001): `config.py`, `main.py`, `pipelines/audit.py`, `pipelines/suggest_tags.py`, `adapters/deepgram_adapter.py`, `adapters/gemini_adapter.py`, `tests/test_worker.py` (7/7 passed); verified `/audit` on `uploads/demo/festival-fixture.mp4` (`MOCK_AI=true` & `MOCK_AI=false`, `$0.012655`, `7642ms`) | working-tree | 2026-12-12 13:47 |
| @Cristian Andrei Pop | SWE 3 — AI Worker (Agent B / Pillar I) | [2026-12-12 14:00] [@Cristian Andrei Pop] Built `pipelines/clips.py`, `pipelines/reframe.py`, `pipelines/render.py`, `assets/font.ttf`, `tests/test_clips.py` (10/10 pytest passed); verified `MOCK_AI=false` `/clips` (`HIGHLIGHTS` 2987ms & `SPONSOR` 6022ms with `LOGO_AWARE_CROP` + export logo re-check) & `/render-clip` Romanian hook on `uploads/demo/festival-fixture.mp4` (all 720x1280, 10.0s, H.264/AAC) | working-tree | 2026-12-12 14:00 |
| @Cristian Andrei Pop | SWE 3 — AI Worker (C1–C6 + Audit) | [2026-12-12 14:29] [@Cristian Andrei Pop] C1–C6 complete (`GET /health`, `POST /audit`, `POST /clips`, `POST /render-clip`, `POST /suggest-tags`), 10/10 pytest passing; anti-hardcoding audit complete (removed `"volt"` auto-injection & silent mock fallback); verified live (`MOCK_AI=false`) on `festival-fixture.mp4` (7.64s, `$0.0127/audit`, VOLT 0.99 conf) and real `beachplease.mp4` (7.45s, `$0.0094/audit`, zero-shot logo + negative `Tesla` rejection + 3 real 9:16 clips, 159ms hook re-render); visual boxes verified in `uploads/debug_boxes/` | working-tree | 2026-12-12 14:29 |
| @Cristian Andrei Pop | SWE 3 — Integration Blocker Fixes | [2026-12-12 15:39] [@Cristian Andrei Pop] Fixed Blocker #1 (`_extract_frame` catches missing FFmpeg, no HTTP 500) & Blocker #4 (`maxClips=1` preserves full 7–15s live phrase cuts), added executable `services/ai-worker/run.sh`, added Gemini telemetry (`thoughts_token_count` included) + measured `MOCK_AI=false` `/clips` on `beachplease.mp4` (`HIGHLIGHTS` 5974ms / `$0.001989`, `SPONSOR` 10031ms / `$0.005379`); 12/12 pytest passed | working-tree | 2026-12-12 15:39 |
