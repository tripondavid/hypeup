# API routes (initial definition)

> [2026-12-12 12:30] [@david] First definition of the routes between web (3000), api (8000) and ai-worker (8001). Types are in `types.ts` / `schemas.py`; conventions in `README.md`. Change a route here and in `DECISIONS.md` in the same commit.
> [2026-12-12 12:50] [@david] Added event end date, offer budget check with `BUDGET_EXHAUSTED`, budget top-up, views re-check while `AWAITING_METRICS`, and payout states.

**Who calls whom.** The web app calls only the api. The api calls the ai-worker. The ai-worker never touches the database or the ledger; it returns results and the api stores them and moves money.

**Common rules.**
- JSON bodies, except uploads (`multipart/form-data`).
- Auth: `Authorization: Bearer <token>` from `POST /auth/login`. Routes marked BRAND or INFLUENCER return `403` for the other role, and `403` when the caller does not own the resource (for example another brand's event).
- Errors: `{"error": {"code": "BUDGET_EXHAUSTED", "message": "..."}}` with `400` invalid input, `401` no token, `403` wrong role or owner, `404` not found, `409` conflict (state does not allow it), `422` schema validation.
- `BUDGET_EXHAUSTED` (`409`) carries `{ "freeEur": number, "neededEur": number }` in `error.details`, so the web app can show "€X left, this needs €Y: top up the budget or lower the price" with a **Top up** button.
- [2026-12-12 13:43] [@david] Error codes used by the api: `UNAUTHORIZED`, `FORBIDDEN`, `NOT_FOUND`, `BAD_REQUEST`, `VALIDATION_ERROR`, `UNKNOWN_USER`, `EVENT_CLOSED`, `BUDGET_EXHAUSTED`, `OFFER_NOT_ACCEPTED`, `OFFER_COMPLETED`, `UNSUPPORTED_FILE`, `FILE_TOO_LARGE`, `EMPTY_FILE`, `OFFER_PENDING`, `OFFER_ANSWERED`, `LIMIT_REACHED`, `UNREADABLE_VIDEO`, `WORKER_UNAVAILABLE`, `NOT_WAITING`, `NOT_IN_REVIEW`, `AUDIT_IN_PROGRESS`, `EVENT_HAS_ACTIVITY`, `INTERNAL`. Uploads: videos `.mp4` up to 100 MB, logos png/jpg/webp up to 5 MB. Responses leave out fields that are null.
- Uploaded files are served at `GET /media/...` and referenced by URL in responses (`logoUrl`, `videoUrl`, `clipUrl`).
- Mock modes: `NEXT_PUBLIC_USE_MOCK=true` makes the web app read fixtures instead of the api; `MOCK_AI=true` makes the ai-worker return deterministic results.

## api (port 8000)

### Accounts

| Method and path | Role | Body | Returns |
| --- | --- | --- | --- |
| `POST /auth/login` | any | `{ "userId": string }` (seeded accounts) | `{ "token": string, "user": User }` |
| `GET /me` | any | — | `{ "user": User, "influencer"?: Influencer }` |
| `GET /tags` | any | — | `Tag[]` |

### Events (Pillar III)

| Method and path | Role | Body | Returns | Notes |
| --- | --- | --- | --- | --- |
| `POST /suggestions/tags` | BRAND | `{ title, description, targetAudience? }` | `{ "tags": Tag[] }` | Calls ai-worker; keyword fallback offline. Used while filling the form. |
| `POST /campaigns` | BRAND | multipart: `logo` file + `data` JSON (`title, description, websiteUrl, targetAudience?, tags, maxVideos, maxVideosPerInfluencer, payoutPerVideoEur, endsAt, rules, ruleName?, extraRules?`) | `Campaign` | [2026-12-13 03:17] [@dorianpop1512@gmail.com] `extraRules`: up to 9 more `{ name, maxVideos, payoutPerVideoEur, rules }`, each with its own money; the budget is the sum over all rules. Sets `budgetEur = maxVideos × payoutPerVideoEur`, `escrowRemainingEur = budgetEur`, `committedEur = 0`, writes `LOCK`. `400` if `endsAt` is not in the future. |
| `GET /campaigns` | any | query `?mine=true` (brand's own) | `Campaign[]` | Influencers see `OPEN` events. |
| `GET /campaigns/{id}` | any | — | `Campaign` | |
| `GET /suggestions/prices` | BRAND | query `?tag=tech&tag=gaming` | `PriceGuide` | [2026-12-13 04:12] [@dorianpop1512@gmail.com] Usual prices for the first tag with at least 15 events from 5 other brands, none behind more than half; accepted offers by creator size follow the same minimums. |
| `GET /campaigns/{id}/suggested-influencers` | BRAND owner | query `?limit=10` | `SuggestedInfluencer[]` | Filter on shared tags; sort by overlap, city, engagement. |
| `POST /campaigns/{id}/rules` | BRAND owner | `{ name, maxVideos, payoutPerVideoEur, rules }` | `Campaign` (`201`) | [2026-12-13 03:17] [@dorianpop1512@gmail.com] Adds another rule and holds its budget (`LOCK`). `409 TOO_MANY_RULES` above 10 rules, `409` if `CLOSED`. |
| `POST /campaigns/{id}/cover` | BRAND owner | multipart: `cover` image (png, jpg, webp, up to 5 MB) | `Campaign` | [2026-12-13 03:17] [@dorianpop1512@gmail.com] Sets `coverUrl`, replacing the previous picture. Also on `CLOSED` events. |
| `POST /campaigns/{id}/top-up` | BRAND owner | `{ amountEur, addVideos?, ruleId? }` | `Campaign` | [2026-12-13 03:17] [@dorianpop1512@gmail.com] `ruleId`: the rule that gets the money (absent = the first; `404` if unknown). Adds to `budgetEur` and `escrowRemainingEur`, optionally raises `maxVideos`, writes another `LOCK`. Then pays `AWAITING_BUDGET` submissions, oldest first, while free budget lasts. `409` if `CLOSED`. |
| `PATCH /campaigns/{id}` | BRAND owner | `{ maxVideos?, payoutPerVideoEur?, endsAt? }` | `Campaign` | [2026-12-13 03:17] [@dorianpop1512@gmail.com] Price and videos are the first rule's. Other ways to adjust: fewer videos, a lower price for future videos, a later end. `409` if the change would need more money than is free (top up first). |
| `POST /campaigns/{id}/close` | BRAND owner | — | `Campaign` | Writes `REFUND` for `escrowRemainingEur`, sets `CLOSED`, declines pending offers. Also runs automatically at `endsAt` (the api checks on each request). |
| `DELETE /campaigns/{id}` | BRAND owner | — | `{ id, deleted: true }` | Only while nothing binding happened: no videos sent and no offer accepted. Removes the event, its pending/declined offers, held-money rows, recordings, clips and their files (shared `/media/demo/` files stay). `409 EVENT_HAS_ACTIVITY` otherwise: close the event instead, so payment and wallet records stay. |

### Influencers

| Method and path | Role | Body | Returns |
| --- | --- | --- | --- |
| `GET /influencers` | BRAND | query `?tag=&zone=` | `Influencer[]` |
| `GET /influencers/{id}` | any | — | `Influencer` |

### Blind offers (Pillar III)

| Method and path | Role | Body | Returns | Notes |
| --- | --- | --- | --- | --- |
| `POST /offers` | BRAND owner | `{ campaignId, influencerId, offeredPayoutEur, message, videoCount?, ruleId? }` (`videoCount` default 1) | `BlindOffer` | [2026-12-13 03:17] [@dorianpop1512@gmail.com] Paid from the rule `ruleId` (absent = the first; `404` if unknown) and only from that rule's free money. Sending is the brand's approval of the price per video. `409 BUDGET_EXHAUSTED` if `offeredPayoutEur × videoCount > escrowRemainingEur − committedEur`; otherwise adds that to `committedEur`. The offer's videos are not limited by `maxVideosPerInfluencer`. `409` if the event is closed or an offer to this influencer is already pending. |
| `GET /offers` | any | query `?campaignId=` (brand) | `BlindOffer[]` | Influencers get their own offers. |
| `POST /offers/{id}/accept` | INFLUENCER (recipient) | — | `BlindOffer` | `409` unless `PENDING`. |
| `POST /offers/{id}/decline` | INFLUENCER (recipient) | — | `BlindOffer` | `409` unless `PENDING`. Releases `offeredPayoutEur × videoCount` from `committedEur`. |
| `POST /offers/{id}/withdraw` | BRAND owner | — | `BlindOffer` | Only while `PENDING`: status `WITHDRAWN`, frees `offeredPayoutEur × videoCount` and pays videos waiting for budget. `409 OFFER_ANSWERED` once the influencer answered (accepted offers stay binding). |

### Submissions and verification (Pillar II)

| Method and path | Role | Body | Returns | Notes |
| --- | --- | --- | --- | --- |
| `POST /submissions` | INFLUENCER | multipart: `video` file + `data` JSON (`campaignId, platform, caption, postUrl?, offerId?, ruleId?`) | `Submission` (`PENDING`) | [2026-12-13 03:17] [@dorianpop1512@gmail.com] Checked against the rule `ruleId` (absent = the first; `404` if unknown). A video for an offer takes the offer's rule. Starts the audit in the background. `409` if the event is closed or past `endsAt`, or the offer is not this influencer's accepted offer. |
| `GET /submissions/{id}` | owner influencer or event's brand | — | `Submission` | Web polls every 2 s until it leaves `PENDING`/`AUDITING`. |
| `POST /submissions/{id}/recheck-metrics` | event's BRAND or the api's daily job | — | `Submission` | Only while `AWAITING_METRICS`: scrapes the post again (see below). For the demo, a **Re-check views** button with cached numbers. |
| `GET /submissions/{id}/scorecard` | same | — | `AuditScorecard` | `404` until the audit finishes. |
| `POST /submissions/{id}/review` | event's BRAND | `{ approve: boolean }` | `Submission` | Only `NEEDS_REVIEW`: checks that could not run become `PASSED` (then the payout runs) or `FAILED`. `409 NOT_IN_REVIEW` otherwise. |
| `GET /campaigns/{id}/submissions` | BRAND owner | — | `Submission[]` | |
| `GET /influencers/me/submissions` | INFLUENCER | — | `Submission[]` | "My videos": every video this influencer sent, to any event, newest first, on any device. `403` for brands. |
| `GET /campaigns/{id}/results` | BRAND owner | — | `EventResults` | What the event achieved and cost: videos received/paid/rejected/waiting, creators, spent/held/returned, cost per paid video, money not paid for rejected videos (`blockedEur`) and their top failed rules, average check time, views, EMV and EMV per euro (only when views are known), cost per 1,000 views, recordings and clips. Read-only, from stored data. |
| `GET /brands/me/analytics?days=&campaignId=` | BRAND | — | `BrandAnalytics` | The brand's Analytics page. `days` = 7, 30 or 90 (absent = all time; other values `422`), `campaignId` = one of the brand's events (`404` otherwise). Adds `timeline` (one `TimelinePoint` per day). Budget, held and returned stay current amounts. `totals` (an `EventResults` over all its events, no `campaignId`) and `events` (one `EventResults` per event, newest first). |
| `GET /influencers/me/analytics?days=&campaignId=` | INFLUENCER | — | `InfluencerAnalytics` | Same filters and `timeline` as the brand page. The influencer's Analytics page: earned (net), videos sent/paid/rejected/waiting, passed but waiting for budget, pass rate, average earned per paid video, top failed rules ("what to fix"), views and EMV of paid videos when known, one row per event. |
| `GET /platform/analytics?days=` | ADMIN (HypeUp team) | — | `PlatformAnalytics` | The whole marketplace: brands, creators, events, videos by outcome, pass rate, platform fees (revenue), paid to creators, held, budgets, top rejection reasons, top tags, platforms, a data inventory (accounts, videos checked, transcripts, media MB) a daily timeline (amount = fees), and leaderboards for the period: `topCreators` (by earnings), `topBrands` (by spend), `topEvents` (by paid videos), 5 each. Data-platform sections: `economics` (AI cost per check and per paid video in USD as billed, fee per paid video in EUR, checks per paid video), `funnel` (events with videos, received → passed → paid, GMV, take rate, median hours to first video) and `coverage` (verified creators, checked videos with real views or transcripts, clips with transcripts, profiles with tags, in %). Plus `benchmarks` (`BenchmarkRow` per niche tag, city and platform: creators, videos, pass rate, median price per paid video, average views, cost per 1,000 views, top rejection reason) with a privacy floor `benchmarkMinCreators` (env `BENCHMARK_MIN_CREATORS`, default 5, never below 2): smaller segments come back `hidden` with no numbers. `403` for brands and influencers. Team accounts live in `team_users`; demo: `usr_team_hypeup`. |

On a finished audit the api, in one database transaction:
1. Stores the scorecard.
2. If `AWAITING_METRICS` (content rules passed, views below `minViews`): sets `metricsDeadline = min(submittedAt + METRICS_RECHECK_MAX_DAYS, endsAt)`. A daily job (`METRICS_RECHECK_INTERVAL_HOURS`) scrapes the post again: views ≥ `minViews` → the metrics rule becomes `PASSED` and the submission `VERIFIED`; deadline reached → `FAILED`, `REJECTED`.
3. If `VERIFIED`: price = accepted offer's `offeredPayoutEur` if `offerId` (already in `committedEur`), else `payoutPerVideoEur` (must fit in `escrowRemainingEur − committedEur`).
   - Offer video: the offer already has `videosPaid = videoCount` → `payoutStatus = LIMIT_REACHED`. Several videos can be sent for one offer and checked in parallel; the first ones to pass are paid. Open-call video: the influencer already has `maxVideosPerInfluencer` paid open-call videos → `LIMIT_REACHED`. No money moves in either case.
   - Not enough budget → `payoutStatus = AWAITING_BUDGET`, no money moves, and the brand sees a warning: "A video passed but the budget is used up: top up to pay it." A top-up pays it.
   - Otherwise decrease `escrowRemainingEur` (and `committedEur` for an offer) by the price, write `RELEASE` (net) and `FEE`, add the net to the influencer's wallet, `payoutStatus = PAID`. A unique index on `RELEASE.submissionId` prevents paying twice.

### Held funds

| Method and path | Role | Returns |
| --- | --- | --- |
| `GET /campaigns/{id}/ledger` | BRAND owner | `LedgerEntry[]` |
| `GET /influencers/me/ledger` | INFLUENCER | `LedgerEntry[]` (their `RELEASE` rows) |

### Footage and clips (Pillar I)

| Method and path | Role | Body | Returns | Notes |
| --- | --- | --- | --- | --- |
| `POST /campaigns/{id}/footage` | BRAND owner | multipart: `video` file | `Footage` | |
| `GET /campaigns/{id}/footage` | BRAND owner | — | `Footage[]` | The event's recordings, newest first. An event can have several; each is clipped on its own. |
| `POST /footage/{id}/clips` | BRAND owner | `{ mode: ClipMode, aspectRatio?: AspectRatio, maxClips?: number, phrase?: string }` | `EventClip[]` | Calls ai-worker `/clips`. Sponsor mode uses the event's logo. Defaults: `9:16`, 3 clips (`maxClips` `1..6`). `phrase` (≤ 80 chars): the spoken phrase this footage was cut around; saved on each clip as `phrase`. [2026-12-12 23:52] [@Cristian Andrei Pop] Preserves existing `MANUAL` clips on the footage. |
| `POST /footage/{id}/clips/manual` | BRAND owner | `{ startSec, endSec, title?, aspectRatio?, mode?, hookText?, autoAnalyze? }` | `EventClip` (`201`) | [2026-12-12 23:52] [@Cristian Andrei Pop] Creates a `MANUAL` clip (`visibility: PRIVATE_BRAND`, `0.5–60 s`) and runs background `/analyze-clip` (or `/render-clip` if `autoAnalyze=false`). |
| `POST /clips/{id}/analyze` | BRAND owner | `{ snapToSentences?, reframeOverride? }` | `EventClip` (`202`) | [2026-12-12 23:52] [@Cristian Andrei Pop] Sets `status: ANALYZING` and re-runs ai-worker `/analyze-clip` in background (`FAILED` keeps existing `clipUrl`). |
| `GET /campaigns/{id}/clips` | BRAND owner / INFLUENCER | — | `EventClip[]` | [2026-12-12 23:52] [@Cristian Andrei Pop] Owner `BRAND` sees all clips (including `PRIVATE_BRAND` and `ANALYZING`/`FAILED`); `INFLUENCER` sees only `SHARED_WITH_CREATORS` + `READY`; other brands get `403`. |
| `GET /footage/{id}/export/xml` | BRAND owner | — | Final Cut Pro 7 XML (file) | Timeline for Premiere Pro and DaVinci Resolve: one cut of the ORIGINAL recording per READY clip (in/out from `startSec`/`endSec`), video + stereo audio, a marker with the clip's label and reason. Frame rate from ffprobe (30 if unknown). `409 NO_CLIPS` without clips. |
| `GET /footage/{id}/export/edl` | BRAND owner | — | CMX 3600 EDL (text file) | Same cuts as an edit list for any editor (Premiere, Resolve, VEGAS). Record timeline starts at 01:00:00:00, non-drop-frame, ASCII comments. |
| `GET /footage/{id}/export/zip` | BRAND owner | — | ZIP | `recording/` (original), `clips/` (finished clips + `.srt` when the clip has speech), the XML and EDL, and `HOW-TO-IMPORT.txt`. |
| `GET /clips/{id}/export/srt` | BRAND owner, or INFLUENCER when the clip is shared | — | SRT | Subtitles from `transcriptWords` (times relative to the clip). `404 NO_TRANSCRIPT` without speech. |
| `PATCH /clips/{id}` | BRAND owner | `{ title?, reason?, hookText?, startSec?, endSec?, aspectRatio?, reframe?, reanalyze? }` | `EventClip` | [2026-12-12 23:52] [@Cristian Andrei Pop] Length `0.5–60 s`. Routes metadata-only to instant DB save, `hookText`/aspect/`reanalyze=false` to `/render-clip`, and trim shifts (`reanalyze!=false`) to background `/analyze-clip`. |
| `PATCH /clips/{id}/visibility` | BRAND owner | `{ visibility: ClipVisibility }` | `EventClip` | [2026-12-12 23:52] [@Cristian Andrei Pop] Toggles `PRIVATE_BRAND` vs `SHARED_WITH_CREATORS`. |
| `DELETE /clips/{id}` | BRAND owner | — | `204 No Content` | [2026-12-12 20:10] [@dorianpop1512@gmail.com] Removes a clip from the event library. [2026-12-12 23:52] [@Cristian Andrei Pop] Also deletes `{clip_id}` render/clean/meta files under `uploads/clips/`. |

### Popular clips check (Pillar II, Pro)

| Method and path | Role | Returns | Notes |
| --- | --- | --- | --- |
| `GET /campaigns/{id}/organic-leads` | BRAND owner | `OrganicLead[]` | Cached scraped posts for the demo. Plan limits: to be defined. |

## ai-worker (port 8001, called only by the api)

| Method and path | Body | Returns | Notes |
| --- | --- | --- | --- |
| `GET /health` | — | `{ "ok": true, "mockAi": boolean }` | |
| `POST /audit` | `{ submission: Submission, rules: CampaignRules, videoPath: string, metrics?: PostMetrics, influencerHandle?: string, sponsorLogoPath?: string }` | `AuditScorecard` with payout fields 0 | The api fills payout fields after the ledger step. `MOCK_AI=true` returns `mock-audit.json`-shaped results. |
| `POST /clips` | `{ footage: Footage, footagePath: string, mode: ClipMode, aspectRatio: AspectRatio, maxClips: number, sponsorLogoPath?: string, brandName?: string }` | `EventClip[]` | Renders clips to disk and returns their paths as `clipUrl` (plus `trackedBoxes`, `reframeGeometry`, `transcriptWords`, `transcriptSnippet`). |
| `POST /analyze-clip` | `{ clip: EventClip, footagePath: string, targetBrandName?, sponsorLogoPath?, bannedCompetitors, requiredSpokenPhrase?, reframeOverride?, snapToSentences? }` | `EventClip` | [2026-12-12 23:52] [@Cristian Andrei Pop] Analyzes and reframes a single manual or trimmed `[startSec, endSec]` window (`0.5–60 s`). |
| `POST /render-clip` | `{ clip: EventClip, footagePath: string }` | `EventClip` | Re-renders after a hook, aspect, or trim edit. |
| `POST /suggest-tags` | `{ title, description, targetAudience? }` | `{ "tags": Tag[] }` | Only values from `TAGS`. |

`videoPath`, `footagePath` and `sponsorLogoPath` are paths on the shared local disk (`uploads/`), since both services run on the same machine for the demo.

## Open

- Pagination is not defined; lists are small for the demo.
- Brand subscription plans and the Pro limit for organic leads have no data yet.
- At `endsAt`, submissions still `AWAITING_BUDGET` stay unpaid; the brand is warned before the end date.

> [2026-12-12 13:59] [@david] `/audit` also takes `influencerHandle` and `sponsorLogoPath` (the event logo, as a reference image), as the worker already accepts. The api decides rule 1.1 (`metrics_views`) itself from the numbers it read, and recomputes the status, so a video with an unreadable post is never paid by mistake.

> [2026-12-12 14:45] [@david] Bug review: a video keeps the price it was sent at (offer price or the event's price then); one live video per offer; closing runs the final views check first and waits (`409 AUDIT_IN_PROGRESS`) while a video is being checked; an earlier `endsAt` moves views deadlines with it; edits are checked against free money; declines, edits and limit releases pay videos waiting for budget; top-up without `addVideos` adds the slots the amount pays for; if the worker fails in `WORKER_MODE=worker`, checks that need the video are `ERROR` → `NEEDS_REVIEW` (new review route) instead of being paid on the caption alone.

> [2026-12-12 15:26] [@david] Offers can pay for several videos (`videoCount`, progress in `videosPaid`; status stays `ACCEPTED`). Uploads for an offer are checked in parallel and the first ones to pass are paid; `409 OFFER_COMPLETED` once all its videos are paid (replaces `OFFER_USED`).

> [2026-12-12 15:28] [@david] Added `GET /campaigns/{id}/footage` (owner brand) to list an event's recordings.

> [2026-12-12 15:53] [@david] Brands can withdraw a pending offer (`POST /offers/{id}/withdraw`, new status `WITHDRAWN`).

> [2026-12-12 16:16] [@dorianpop1512@gmail.com] `EventClip` has an optional `reason`: one sentence telling the user why the moment was picked. `POST /footage/{id}/clips` may return `[]` when nothing stands out.

> [2026-12-12 16:41] [@david] Added `DELETE /campaigns/{id}` (owner brand; only events without videos or accepted offers).

> [2026-12-12 23:52] [@Cristian Andrei Pop] Wired lean Clip Studio routes in `apps/api`: `POST /footage/{id}/clips/manual` (`201`, `PRIVATE_BRAND`, background `/analyze-clip`), `POST /clips/{id}/analyze` (`202`), `PATCH /clips/{id}/visibility`, smart routing on `PATCH /clips/{id}` (`title`/`reason` -> instant save, `hookText`/`aspectRatio`/`reanalyze=false` -> `/render-clip`, trim -> background `/analyze-clip`), role/visibility filtering on `GET /campaigns/{id}/clips`, disk file cleanup on `DELETE /clips/{id}`, and `Accept-Ranges`/`Content-Range`/`Content-Length` CORS exposure for browser video scrubbing.

> [2026-12-12 16:42] [@david] Influencer tags are read-only: shown to the influencer (`GET /me` → `influencer.tags`) but not editable by them, so `PATCH /influencers/me` was removed. Tags come from HypeUp's profiling (seed data for now).
