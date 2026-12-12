# Backend API (SWE 2): FastAPI + SQLite + held-funds ledger (port 8000)

> [2026-12-12 13:35] [@david] Milestone M0: scaffold, database, seed from `contracts/fixtures/`, demo login, read routes. Routes follow `contracts/api.md`; plan in `docs/team-plan.md` (tasks A1–A11).
> [2026-12-12 13:43] [@david] Milestone M1: create, edit and close events; video submissions with the audit; payout transaction; ledger routes. 27 tests.
> [2026-12-12 13:49] [@david] Milestone M2: offers with the budget check, top-up that pays waiting videos, tag and influencer suggestions, footage and clips, `scripts/dev.sh`. `AUDIT_MODE` renamed `WORKER_MODE` (covers every worker call). 39 tests.
> [2026-12-12 13:54] [@david] Milestone M3: views re-check from cached post numbers, final check at the deadline, engagement floor. 46 tests.
> [2026-12-12 14:38] [@david] Bug review fixes: non-video uploads refused, audits resume after a restart, top-up adds video slots, forgotten offers attached, whole-word caption checks, JSON 500s, SQLite WAL. 61 tests. Integration guide: `apps/api/SKILLS.md`.

## Run

From the repo root, once:

```sh
python3 -m venv apps/api/.venv
apps/api/.venv/bin/pip install -r apps/api/requirements.txt
```

Then:

```sh
apps/api/run.sh                                                   # http://localhost:8000, reloads on change
PYTHONPATH=.:apps/api apps/api/.venv/bin/python -m hypeup_api.seed --reset   # back to the demo start state
PYTHONPATH=.:apps/api apps/api/.venv/bin/python -m pytest -q apps/api/tests  # tests, no network
```

The database is `hypeup.db` at the repo root (`DATABASE_URL`); it is created and seeded on first start. Uploaded files go to `uploads/` and are served at `/media/...`. Both are git-ignored.

## Sign in (demo accounts)

`POST /auth/login` with `{"userId": "usr_brand_volt"}` returns `{token, user}`; send `Authorization: Bearer <token>` afterwards. Accounts are in `contracts/fixtures/users.json`: `usr_brand_volt` owns the seeded event, `usr_brand_nordic` owns nothing, `usr_inf_*` are influencers. There are no passwords: this is a demo build.

## Done so far

| Route | Notes |
| --- | --- |
| `GET /health` | `{"ok": true, "service": "api"}` |
| `POST /auth/login`, `GET /me`, `GET /tags` | `/me` adds the influencer profile for influencer accounts |
| `GET /campaigns` (`?mine=true` for a brand), `GET /campaigns/{id}` | Influencers see only `OPEN` events |
| `GET /influencers` (`?tag=&zone=`), `GET /influencers/{id}` | |
| `/media/...` | Static files from `uploads/` |
| `POST /campaigns` (multipart `logo` + `data` JSON) | Brand only. Budget = videos × price, held with a `LOCK` row. Logo: png, jpg or webp, up to 5 MB |
| `PATCH /campaigns/{id}` | `maxVideos`, `payoutPerVideoEur`, `endsAt`; `409 BUDGET_EXHAUSTED` if the held money doesn't cover it |
| `POST /campaigns/{id}/close` | Declines pending offers, `REFUND` of what is left, `CLOSED`. Also happens by itself after `endsAt` |
| `DELETE /campaigns/{id}` | Owner brand; only events with no videos and no accepted offer (else `409 EVENT_HAS_ACTIVITY`, close it instead). Removes its rows and its own files |
| `GET /campaigns/{id}/ledger`, `GET /campaigns/{id}/submissions` | Owner brand only |
| `POST /submissions` (multipart `video` + `data` JSON) | Influencer only, `.mp4` up to 100 MB. Returns `PENDING`; the audit runs in the background |
| `POST /submissions/{id}/recheck-metrics` | Owner brand, only while `AWAITING_METRICS`: reads the post's numbers again and pays if views reached `minViews` (demo **Re-check views** button). `409 NOT_WAITING` otherwise |
| `GET /submissions/{id}`, `GET /submissions/{id}/scorecard` | The influencer who sent it and the event's brand. Scorecard is `404` until the audit finishes |
| `GET /influencers/me/ledger` | The influencer's `RELEASE` rows (wallet history) |
| `POST /offers`, `GET /offers` (`?campaignId=`), `POST /offers/{id}/accept`, `/decline` | Sending sets the price aside (`committedEur`); `409 BUDGET_EXHAUSTED` with `freeEur`/`neededEur` if it doesn't fit, `OFFER_PENDING` if one is waiting. `videoCount` (default 1) makes one offer pay for several videos: price × count is set aside, uploads are checked in parallel, the first ones to pass are paid, then `409 OFFER_COMPLETED`. Declining frees the money |
| `POST /offers/{id}/withdraw` | Owner brand, only while `PENDING`: `WITHDRAWN`, frees the money, pays waiting videos |
| `POST /campaigns/{id}/top-up` | `{amountEur, addVideos?}`: another `LOCK`; without `addVideos` it adds as many videos as the amount pays for; then pays `AWAITING_BUDGET` videos oldest first |
| `POST /suggestions/tags` | Worker `/suggest-tags`; offline: keyword match on the predefined tags (English and Romanian words) |
| `GET /campaigns/{id}/suggested-influencers` | Shared tags (60%), a city named in the event text (15%), engagement (25%), with reasons |
| `POST /campaigns/{id}/footage` (multipart `video`) | Duration from ffprobe, or from the MP4 header if FFmpeg is missing |
| `GET /campaigns/{id}/footage` | Owner brand: the event's recordings, newest first |
| `POST /footage/{id}/clips` | `{mode, aspectRatio?, maxClips?}` → worker `/clips` (Sponsor mode also sends `brandName` and `sponsorLogoPath`). Offline: the rehearsal clips in `uploads/demo/`, titled "(offline)"; `503 WORKER_UNAVAILABLE` if none fit |
| `GET /campaigns/{id}/clips`, `PATCH /clips/{id}` | Hook or trim edit (7–15 s); re-rendered by the worker's `/render-clip`, or saved without re-rendering when it is offline |

**Run everything.** `scripts/dev.sh` starts the api, plus the worker and the web app once they have `services/ai-worker/run.sh` and `apps/web/package.json`; `scripts/dev.sh --reset` restores the demo start state first. It unzips the rehearsal media into `uploads/demo/` the first time.

**Audit.** With `WORKER_MODE=worker` (default) the api sends `{submission, rules, videoPath, influencerHandle, metrics?, sponsorLogoPath?}` to `AI_WORKER_URL/audit`. If the worker is down, slow (`AUDIT_TIMEOUT_SEC`, default 180) or answers with an invalid scorecard, the api checks the caption itself and marks the checks that need the video `ERROR`: the video goes to `NEEDS_REVIEW` (decided with `POST /submissions/{id}/review`) and nothing is paid. `WORKER_MODE=mock` never calls the worker and lets the offline check approve videos (development and offline demos). The offline check reads only the caption: missing hashtags, no `#ad`/partnership disclosure or a banned competitor fail; the rest is marked "offline check" in the evidence. It calls no external service.

**Views (rule 1.1).** If the video has a public `postUrl`, the api reads the post's numbers before the audit and sends them to the worker as `metrics`. Below `minViews` the rule is `WAITING` and the submission `AWAITING_METRICS` until `min(submittedAt + METRICS_RECHECK_MAX_DAYS, endsAt)`; any request after that deadline runs a final check (no scheduler). Below `minEngagementRatio` the rule fails as possible bought views. Numbers come only from `contracts/fixtures/post-metrics.json` (`METRICS_SOURCE=cache`): each read returns the next snapshot, so views grow during the demo. Demo posts: `https://www.tiktok.com/@andrei.vibes/video/7400000000000000001` (1,200 → 6,400 views, passes on the first re-check), `https://www.instagram.com/reel/SUNWAVE01/` (likes hidden), `https://www.tiktok.com/@maria.eats/video/7400000000000000003` (stays below, rejected at the deadline). An unknown post gives `ERROR` → `NEEDS_REVIEW`. Scraping real posts (Apify) is not built: it needs a paid key and the team's approval.

**Payout.** When a video passes, one database transaction takes its price from the held budget (an accepted offer's price, or the event's price per video), pays the influencer the price minus `PLATFORM_FEE_PCT` (`RELEASE`) and records the fee (`FEE`). If the influencer reached `maxVideosPerInfluencer` the result is `LIMIT_REACHED`; if the money or the number of videos is used up, `AWAITING_BUDGET`. A second payment for the same submission is impossible (unique index).

Errors use `{"error": {"code", "message", "details"?}}`. Codes so far: `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `BAD_REQUEST`, `VALIDATION_ERROR`, `UNKNOWN_USER`, `EVENT_CLOSED`, `BUDGET_EXHAUSTED`, `OFFER_NOT_ACCEPTED`, `OFFER_COMPLETED`, `UNSUPPORTED_FILE`, `FILE_TOO_LARGE`, `EMPTY_FILE`, `OFFER_PENDING`, `OFFER_ANSWERED`, `LIMIT_REACHED`, `UNREADABLE_VIDEO`, `WORKER_UNAVAILABLE`, `NOT_WAITING`. Money is stored in integer cents and returned as EUR numbers; dates are ISO 8601 UTC.

## Settings

Read from the environment or the repo-root `.env`: `DATABASE_URL`, `AI_WORKER_URL`, `WORKER_MODE`, `AUDIT_TIMEOUT_SEC`, `CLIPS_TIMEOUT_SEC`, `METRICS_SOURCE`, `PLATFORM_FEE_PCT`, `METRICS_RECHECK_MAX_DAYS`, `METRICS_RECHECK_INTERVAL_HOURS`, and optionally `API_TOKEN_SECRET` (signs demo tokens), `API_CORS_ORIGINS` (default `http://localhost:3000`), `API_PORT` (default 8000). The api never reads the Gemini, Deepgram or Apify keys.
