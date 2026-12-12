---
name: hypeup-api-integration
description: How the web app (apps/web) and the AI worker (services/ai-worker) integrate with the HYPEUP backend api (apps/api, port 8000). Use before writing any code that calls the api or that the api calls.
---

# Integrating with the HYPEUP api

> [2026-12-12 14:33] [@david] Written from the running api (29 routes, 47 tests). Owner: David (SWE 2). Do not edit `apps/api/`; ask David for changes. Updated [2026-12-12 14:38] after the bug review. Shared types: `contracts/types.ts`, `contracts/schemas.py`; full route table: `contracts/api.md`.

## 1. Run it

```sh
scripts/dev.sh --reset   # api :8000 (+ worker :8001 and web :3000 if present), demo data restored
apps/api/run.sh          # api only, reloads on change
```

- Click-through test page: `http://localhost:8000/docs`. Get a token from `POST /auth/login`, press **Authorize** (lock icon), paste the token without "Bearer".
- Safe by default: the api never reads the Gemini, Deepgram or Apify keys. The worker makes paid calls only with `MOCK_AI=false`; ask David before running that.
- `WORKER_MODE=mock` makes the api skip the worker entirely and use its offline results.

## 2. Rules every client follows

| Topic | Rule |
| --- | --- |
| Auth | `POST /auth/login {"userId": "..."}` → `{token, user}`. Send `Authorization: Bearer <token>` on every other call. No passwords (demo accounts). |
| Demo accounts | Brand `usr_brand_volt` (owns `cmp_sunwave_volt`), brand `usr_brand_nordic` (owns nothing), influencers `usr_inf_andrei`, `usr_inf_ioana` (Instagram), `usr_inf_vlad`, `usr_inf_maria`, `usr_inf_radu` (Instagram), `usr_inf_elena`. |
| Types | Responses are the contract types (`Campaign`, `Submission`, `AuditScorecard`, ...). Import them from `contracts/`. |
| Missing fields | Optional fields that are `null` are **left out** of `Campaign`, `Submission`, `EventClip` responses. Treat absent as null. |
| Money | EUR as JSON numbers with up to 2 decimals (`90.0`, `100.5`). Format for display; never do float sums for decisions, the api decides. |
| Dates | ISO 8601 UTC ending in `Z`. |
| Errors | `{"error": {"code", "message", "details"?}}`. Show `message` to people; branch on `code`. |
| Media | URLs like `/media/demo/highlight-1.mp4` are relative to the api: prefix `http://localhost:8000`. |
| Creates | `POST /campaigns`, `/submissions`, `/offers`, `/campaigns/{id}/footage` return **201**. |
| CORS | Allowed origins: `http://localhost:3000`, `http://127.0.0.1:3000` (`API_CORS_ORIGINS`). |

Error codes: `UNAUTHORIZED` (401), `FORBIDDEN` (403, wrong role or not the owner), `NOT_FOUND` (404), `BAD_REQUEST` (400), `VALIDATION_ERROR` (422), `UNKNOWN_USER`, `EVENT_CLOSED`, `BUDGET_EXHAUSTED`, `OFFER_PENDING`, `OFFER_ANSWERED`, `OFFER_NOT_ACCEPTED`, `OFFER_COMPLETED`, `LIMIT_REACHED`, `NOT_WAITING` (409), `UNSUPPORTED_FILE`, `FILE_TOO_LARGE`, `EMPTY_FILE`, `UNREADABLE_VIDEO` (400), `WORKER_UNAVAILABLE` (503), `NOT_IN_REVIEW`, `AUDIT_IN_PROGRESS` (409), `INTERNAL` (500, unexpected; still JSON).

## 3. For the web app (Dorian)

### A minimal client

```ts
import type { Campaign, Submission, AuditScorecard } from '@contracts/types';

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000';

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: any) { super(message); }
}

export async function api<T>(path: string, token?: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (token) headers.set('Authorization', `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  const res = await fetch(`${API}${path}`, { ...init, headers });
  const body = res.status === 204 ? null : await res.json();
  if (!res.ok) throw new ApiError(res.status, body?.error?.code, body?.error?.message, body?.error?.details);
  return body as T;
}

export const media = (url: string) => (url.startsWith('/media/') ? `${API}${url}` : url);
```

Uploads are `multipart/form-data` with a file field plus a `data` field holding **JSON as a string**:

```ts
const form = new FormData();
form.append('logo', logoFile);                                   // png, jpg or webp, up to 5 MB
form.append('data', JSON.stringify({
  title, description, websiteUrl, targetAudience, tags,          // tags: values from TAGS only
  maxVideos: 3, maxVideosPerInfluencer: 1, payoutPerVideoEur: 100,
  endsAt: new Date(Date.now() + 7 * 864e5).toISOString(),
  rules: { targetBrandName: 'VOLT', requiredHashtags: ['#VOLT'], minViews: 5000 },
}));
const event = await api<Campaign>('/campaigns', token, { method: 'POST', body: form });
```

### Screen → calls

| Screen | Calls |
| --- | --- |
| Sign in (role switcher) | `POST /auth/login`, then `GET /me` → `{user, influencer?}` |
| Brand: my events | `GET /campaigns?mine=true` (without `mine` a brand sees every event) |
| Brand: create event | `POST /suggestions/tags {title, description, targetAudience?}` while typing → `{tags}`; `POST /campaigns` (multipart above) |
| Brand: event page | `GET /campaigns/{id}`. "€X held for payouts" = `escrowRemainingEur` of `budgetEur`; promised to offers = `committedEur`; free = `escrowRemainingEur − committedEur`. Poll every 2–3 s to show payouts live. |
| Brand: transactions table | `GET /campaigns/{id}/ledger` → `LedgerEntry[]` (`LOCK`, `RELEASE`, `FEE`, `REFUND`) |
| Brand: videos received | `GET /campaigns/{id}/submissions`; open one with `GET /submissions/{id}/scorecard` |
| Brand: suggested influencers | `GET /campaigns/{id}/suggested-influencers?limit=10` → `[{influencer, score, reasons}]` |
| Brand: send offer | `POST /offers {campaignId, influencerId, offeredPayoutEur, message, videoCount?}` (price per video; `videoCount` default 1, sets aside price × count). Show progress as `videosPaid` of `videoCount`. On `BUDGET_EXHAUSTED` show `error.message` ("€200.00 left, this needs €250.00: top up the budget or lower the price") and a **Top up** button |
| Brand: withdraw an offer | `POST /offers/{id}/withdraw` while it is `PENDING` → status `WITHDRAWN`; frees its money and pays waiting videos. Show a label for `WITHDRAWN` wherever offer statuses are listed |
| Brand: top up | `POST /campaigns/{id}/top-up {amountEur, addVideos?}` → updated `Campaign`. Without `addVideos` it adds as many videos as the amount pays for at the event's price. Videos waiting for budget get paid right away |
| Brand: change / close | `PATCH /campaigns/{id} {maxVideos?, payoutPerVideoEur?, endsAt?}` (a new price is for videos sent from now on); `POST /campaigns/{id}/close` refunds the rest after a last views check, or `409 AUDIT_IN_PROGRESS` while a video is being checked (retry shortly) |
| Brand: delete an event | `DELETE /campaigns/{id}` → `{id, deleted: true}`, only before any video is sent or offer accepted. On `409 EVENT_HAS_ACTIVITY` offer **Close event** instead |
| Brand: clips | `POST /campaigns/{id}/footage` (multipart, field `video`, `.mp4`) → `Footage` (an event can have several recordings; list them with `GET /campaigns/{id}/footage`); `POST /footage/{footageId}/clips {mode: 'HIGHLIGHTS' or 'SPONSOR'}` → `EventClip[]` (can take a while; show progress); `GET /campaigns/{id}/clips`; edit hook or trim with `PATCH /clips/{id} {hookText?, startSec?, endSec?}` (7–15 s) |
| Influencer: events | `GET /campaigns` (open events only) |
| Influencer: offers inbox | `GET /offers`; `POST /offers/{id}/accept` or `POST /offers/{id}/decline` |
| Influencer: send a video | `POST /submissions` multipart: `video` (`.mp4`, up to 100 MB, must be a playable MP4 or `400 UNREADABLE_VIDEO`) + `data` = `{campaignId, platform, caption, postUrl?, offerId?}` → `Submission` (`PENDING`). If `offerId` is left out and the influencer has an accepted, unused offer for this event, it is attached automatically |
| Influencer: result | Poll `GET /submissions/{id}` every 2 s until `status` is not `PENDING`/`AUDITING`, then `GET /submissions/{id}/scorecard` |
| Influencer: wallet | `GET /me` → `influencer.walletBalanceEur`; history `GET /influencers/me/ledger` |
| Influencer: my profile | `GET /me` → `influencer.tags` (and handle, city, followers). Show the tags read-only: influencers can't change them |
| Anywhere | `GET /health`, `GET /tags` (the predefined tag list), `GET /influencers?tag=&zone=`, `GET /influencers/{id}` |

### Statuses to label

| `Submission.status` | `payoutStatus` | Show |
| --- | --- | --- |
| `PENDING`, `AUDITING` | | "Checking your video…" |
| `VERIFIED` | `PAID` | "Approved, €X paid" (`scorecard.payoutReleasedEur`; split shown as gross, fee, net) |
| `VERIFIED` | `AWAITING_BUDGET` | Influencer: "Approved, payment pending". Brand: warning "A video passed but the budget is used up" + **Top up** |
| `VERIFIED` | `LIMIT_REACHED` | "Approved, not paid: the offer already has all its videos (or, without an offer, the influencer reached the event's limit)" |
| `AWAITING_METRICS` | | "Waiting for views until {metricsDeadline}". Brand gets a **Re-check views** button: `POST /submissions/{id}/recheck-metrics` |
| `REJECTED` | | "Rejected" + the failed rules |
| `NEEDS_REVIEW` | | "Needs review" (a check could not run, e.g. the AI worker was down). Brand gets **Approve** / **Reject**: `POST /submissions/{id}/review {approve}`; approve pays it |

Each `ruleChecks[]` item has `result` `PASSED` / `FAILED` / `SKIPPED` / `ERROR` / `WAITING` and an `evidence` sentence: show both. Logo boxes are in `auditedFrames[].detections[].box2d` as `[ymin, xmin, ymax, xmax]` on a 0–1000 scale.

### Demo posts for the views re-check

Use these as `postUrl` (numbers are cached, no scraping): `https://www.tiktok.com/@andrei.vibes/video/7400000000000000001` (1,200 → 6,400 views: waits, passes after one re-check), `https://www.instagram.com/reel/SUNWAVE01/` (likes hidden), `https://www.tiktok.com/@maria.eats/video/7400000000000000003` (stays low). Any other URL → `NEEDS_REVIEW`. No `postUrl` → the views rule is skipped.

### Mock mode

With `NEXT_PUBLIC_USE_MOCK=true` read `contracts/fixtures/*.json` instead: `users`, `influencers`, `campaigns`, `ledger` are the start state; `example-*.json` show one of each later state. See `contracts/fixtures/README.md`.

## 4. For the AI worker (Cristian)

The api calls the worker at `AI_WORKER_URL` (default `http://localhost:8001`). If `/audit` fails (error, timeout, invalid answer), the api still checks the caption but marks the checks that need the video `ERROR`, so the video goes to `NEEDS_REVIEW` and is not paid; clips fall back to the cached rehearsal clips. Check `apps/api` logs for "ai-worker ... failed" to see why.

| Call | Body the api sends | What the api does with the answer | Timeout |
| --- | --- | --- | --- |
| `POST /audit` | `{submission, rules, videoPath, influencerHandle, metrics?, sponsorLogoPath?}` | Validates `AuditScorecard`; `submissionId` and `campaignId` must match. **Replaces rule `metrics_views`** with its own result from the post numbers and recomputes `status`. Ignores payout fields and sets them after the payout. | 180 s (`AUDIT_TIMEOUT_SEC`) |
| `POST /clips` | `{footage, footagePath, mode, aspectRatio, maxClips}` + `brandName` and `sponsorLogoPath` in `SPONSOR` mode | Validates each `EventClip`; `footageId`/`campaignId` must match and `endSec` ≤ footage length. **Keeps your clip ids** unless another footage or mode already uses them. A disk path under `uploads/` in `clipUrl` is turned into `/media/...`. Replaces earlier clips of the same footage and mode. | 300 s (`CLIPS_TIMEOUT_SEC`) |
| `POST /render-clip` | `{clip, footagePath}` after a hook or trim edit | Takes `clipUrl` and `reframe` from your answer. If it fails, the edit is saved without re-rendering. | 300 s |
| `POST /suggest-tags` | `{title, description, targetAudience?}` (`description` may be `""`) | Keeps only values from `TAGS`, at most 5, no duplicates. Invalid answer → keyword fallback. | 20 s |

- Paths (`videoPath`, `footagePath`, `sponsorLogoPath`) are absolute paths inside the repo's `uploads/` folder, on the same machine.
- Write rendered files under `uploads/clips/` (served at `/media/clips/...`).
- `metrics` comes from the api (`PostMetrics`, with `measuredAt`); likes `null` means hidden. Without `postUrl` it is absent.
- Return payout fields as 0.

## 5. Changing something

- Need a new route, field or behaviour? Tell David at the table. Contract changes go into `contracts/types.ts` and `contracts/schemas.py` together, plus a `DECISIONS.md` line.
- Test the api: `PYTHONPATH=.:apps/api apps/api/.venv/bin/python -m pytest -q apps/api/tests` (no network).
- Restore demo data: `PYTHONPATH=.:apps/api apps/api/.venv/bin/python -m hypeup_api.seed --reset`.
