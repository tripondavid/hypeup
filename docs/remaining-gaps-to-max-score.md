# HYPEUP — Remaining Gaps to Max Score (HackStage 2026)

> [2026-12-12 15:56] [@davidtripon3@gmail.com] Audit of the current project state (`HEAD` `ab06340`) against the official HackStage 2026 judging rubric (`https://hackstage.ai/rules`: Art. 5.2, 5.5, 5.6, 6.2, 6.3, 7.7) and remaining work needed to reach a 4.0 / 4.0 score. Legal-specific gaps are tracked separately in [legal-gaps-and-proposed-fixes.md](legal-gaps-and-proposed-fixes.md).

---

## 1. Current Project Snapshot (15:56)

> [2026-12-12 15:56] [@davidtripon3@gmail.com] All three services are now implemented on `main`.

- **`apps/api` (Port 8000 — SWE 2):** M0–M3 complete, 16 bug-review fixes, `POST /submissions/{id}/review`, `GET /campaigns/{id}/footage`, multi-video offers (73 tests). *(5 uncommitted working-tree files for multi-video offers/contracts.)*
- **`services/ai-worker` (Port 8001 — SWE 3):** C1–C6 complete, FFmpeg-missing guard & `run.sh` landed, 12/12 tests passing. Live `MOCK_AI=false` verified: `~7.5s` / `$0.009–$0.013` per audit, `$0.002–$0.005` per clip batch, `159ms` hook re-render.
- **`apps/web` (Port 3000 — SWE 1):** W1–W8 + L2 landed: landing page with LiquidGlass hero & role switcher, Brand Event dashboard with held-funds bar, Videos + Transactions split, Suggested Influencers, Blind Offers + inline `BUDGET_EXHAUSTED` Top-Up, animated Scorecard with aligned green/red `box2d` overlays, Influencer submission flow with live caption checklist + downloadable event clips, and **Connect a live** (including **Camera test** + Romanian phrase detection).

---

## 2. Official HackStage Rubric vs. Current Estimated Score

> [2026-12-12 15:56] [@davidtripon3@gmail.com] Scale 1–4 per criterion; minimum weighted average 2.50 to qualify for prizes (Art. 7.7).

| Criterion | Weight | Tiebreaker | Current Est. | Key Gaps Blocking 4.0 / 4.0 |
| :--- | :---: | :---: | :---: | :--- |
| **Impact** | **30%** | 1st | ~3.1 / 4 | No campaign ROI KPI strip; `auditCostUsd` & `latencyMs` hidden in UI; Organic Leads not yet built |
| **Functionality** | **25%** | 2nd | ~3.2 / 4 | Full 3-service E2E rehearsal not yet run; 5 open API/UI wiring gaps |
| **Originality** | **20%** | — | ~3.4 / 4 | Need live PASS + FAIL proof back-to-back, Camera test live-clip rehearsal, and 9:16 logo-crop contrast |
| **Applicability** | **15%** | — | ~2.8 / 4 | Legal hygiene (`yt-dlp` default, lingering trademarks), pricing tiers still TBD, Q&A prep |
| **Presentation** *(+ Art. 5.2/5.5)* | **10%** | — | ~1.5 / 4 | No slides, no timed 4:00 script, no backup demo video, root `README.md` outdated & missing Art. 5.2 disclosure |

---

## 3. Detailed Gaps & Mitigations by Criterion

> [2026-12-12 15:56] [@davidtripon3@gmail.com] Exact file-level gaps and high-leverage fixes.

### A. Impact (30% — 1st Tiebreaker)
1. **No Campaign ROI / Impact Hero Strip (`apps/web/components/brand-event.tsx`):**
   - Currently shows only the held-funds bar (`€X held`).
   - **Fix:** Add a compact 4-card KPI strip on the Brand Event page: **Total EMV Generated**, **Total Verified Views**, **EMV / Spend ROI Multiple**, and **€ Protected (Blocked Non-Compliant Videos)**.
2. **Measured AI Cost & Speed Hidden (`apps/web/components/scorecard.tsx`):**
   - `services/ai-worker` already computes and returns `auditCostUsd` (`~$0.01`) and `latencyMs` (`~7.5s`), but `scorecard.tsx` never renders them.
   - **Fix:** Display *"Checked in 7.4s · $0.009"* on the scorecard header to prove instant ROI vs. manual agency review.
3. **Organic Leads Not Implemented (`GET /campaigns/{id}/organic-leads`):**
   - Defined in `contracts/` and `contracts/api.md`, but absent from `apps/api` and `apps/web`.
   - **Fix:** Add a lightweight seeded/cached **Organic Leads** tab on Brand Event (3–4 pre-qualified leads with `estimatedMissedEur`, stage-1 checks `PASSED` / visual checks `SKIPPED`, and a 1-click **"Send offer"** button wired to `OfferDialog`).

### B. Functionality (25% — 2nd Tiebreaker)
1. **No Full 3-Service E2E Rehearsal Yet:**
   - **Fix:** Run `scripts/dev.sh --reset` with `NEXT_PUBLIC_USE_MOCK=false` and test the entire loop end-to-end **twice**: once online (`MOCK_AI=false`) and once offline with Wi-Fi off (`MOCK_AI=true`).
2. **`NEEDS_REVIEW` Approve / Reject Buttons Unwired (`apps/web/components/scorecard.tsx`):**
   - `apps/api` already implements `POST /submissions/{id}/review`, but `apps/web` does not call it yet (also noted in `apps/web/INTEGRATION.md`).
   - **Fix:** Add **Approve & Pay** / **Reject** buttons for `BRAND` viewers when `submission.status === "NEEDS_REVIEW"` (also proves GDPR Art. 22 human override live).
3. **Missing `GET /influencers/me/submissions` Route (`apps/api`):**
   - Flagged in `STATUS.md`: "My videos" currently relies on browser `localStorage` and misses videos sent from another tab/device.
   - **Fix:** Add `GET /influencers/me/submissions` in `apps/api` and wire `MyVideos` in `apps/web/components/influencer.tsx`.
4. **No Live Spoken-Romanian (`TRANSCRIPT_TARGETED`) Audit Tested Yet:**
   - Flagged in `STATUS.md`: live AI tests so far mostly hit `MUSIC_ONLY_FALLBACK`.
   - **Fix:** Record **two 15-second Romanian clips** at the venue — **1 PASS** (owned VOLT logo + required phrase + `#ad`) and **1 FAIL** (fictional competitor `ZAP` or missing disclosure) — and verify live Deepgram + Gemini results on both.
5. **Empty Frames Dilute Bounding-Box Evidence (`apps/web/components/scorecard.tsx`):**
   - `MUSIC_ONLY_FALLBACK` returns 9–10 frames, several with no detections.
   - **Fix:** Sort `auditedFrames` so frames with `detections.length > 0` render first (making green/red `box2d` overlays immediately visible).
6. **Uncommitted Working-Tree Changes & `minLogoAreaPct` Default:**
   - Commit/sync the 5 modified files in `apps/api/` + `contracts/`.
   - Lower default `minLogoAreaPct` from `2.0%` to `0.5%` (real festival logos averaged `0.23%` in worker tests).

### C. Originality (20%)
1. **Demo Both FAIL and PASS Back-to-Back:**
   - Showing a **REJECTED** clip (red competitor bounding box → **€0 released**) right before a **VERIFIED** clip (green box → **€90 released + €10 fee**) proves live AI enforcement to technical judges.
2. **Rehearse the Already-Built `Camera test` Live Clipping (`apps/web/components/live.tsx`):**
   - Local camera + mic + Romanian Deepgram phrase detection already works without TikTok `yt-dlp`, giving a live "wow" moment with zero ToS or Wi-Fi risk.
3. **Show the `LOGO_AWARE_CROP` Contrast:**
   - Include a 5-second visual comparison on a slide or in the demo (*standard center crop loses the sponsor logo; HYPEUP's logo-aware 9:16 crop preserves and re-verifies it on export*).

### D. Applicability (15%) & Compliance Hygiene
*(Full details in [legal-gaps-and-proposed-fixes.md](legal-gaps-and-proposed-fixes.md).)*
1. **Default `LivePanel` (`apps/web/components/live.tsx`) to `CAMERA` instead of `TIKTOK` (`yt-dlp`)** so no ToS-violating scraping is demoed on stage (Art. 8.2).
2. **Clean remaining third-party trademarks:** Replace `Red Bull`, `Monster`, and `Beach, Please!` in `contracts/mock-audit.json`, `contracts/fixtures/campaigns.json`, and `contracts/fixtures/example-scorecards.json` with owned `VOLT` / `ZAP` / `FIZZ`.
3. **Lock concrete pricing tiers (remove "TBD"):** Define explicit slide numbers — e.g., **Starter (Free + 10% fee on verified payouts)** and **Festival / Pro (€299/event + 10% fee)** alongside measured AI unit costs (`~$0.01/audit`, `~$0.005/clip batch`).
4. **Rehearse 3-Minute Q&A Armor:** Crisp 1-sentence answers ready for Stripe Connect / Mangopay (≤60-day held funds), official OAuth + 3 creator posting modes (native always supported), 2-stage Organic Leads → Spark Ads, music sync rights attestation, and GDPR Art. 22 human override.

### E. Presentation (10%) & Mandatory Submission Deliverables (Art. 5.2, 5.5, 5.6)
1. **Update Root `README.md` + Add Mandatory Art. 5.2 Disclosure:**
   - Update service status table (`AI worker` and `Web app` are still marked *"In progress"*).
   - Add the mandatory **Art. 5.2** section listing every library, open-source component, dataset/synthetic media, and AI tool used (Next.js, React, Phosphor Icons, `@ybouane/liquidglass`, FastAPI, Pydantic, SQLite, FFmpeg, Gemini API, Deepgram Nova-3, owned `VOLT`/`Sunwave` media, and AI coding assistants).
2. **Create 4–5 Pitch Slides:** Problem (tailored to festivals/brands), Architecture & Live Demo cue, Measured Unit Economics + Pricing, Production Legal & Scale Roadmap.
3. **Choreograph & Time the Strict 4:00 Stage Script (Art. 5.6 = 4 min pitch + 3 min Q&A):**
   - Pre-open Brand & Influencer tabs side-by-side (`sessionStorage` already supports dual sessions) on a pre-seeded campaign — zero time wasted typing forms or switching accounts.
4. **Record Backup Demo Video & Submit Before Sunday 10:00 AM Sharp (Art. 5.5):**
   - Hard feature freeze at **07:00 AM Sunday**; record backup video & finalize slides/README by **08:30 AM**; rehearse 4:00 pitch 3× by **09:15 AM**; submit repo (verify read access), prototype, slides, and video by **09:30 AM**.

---

## 4. Prioritized Execution Checklist

> [2026-12-12 15:56] [@davidtripon3@gmail.com] Split into tonight's Top-11 selection gate (19:00 freeze) and tomorrow's final polish (07:00 freeze).

### Phase 1 — Before 19:00 Tonight (Win Intermediate Selection — Art. 5.6)
- [ ] Commit/sync the 5 modified `apps/api/` + `contracts/` files, add `GET /influencers/me/submissions`, and lower default `minLogoAreaPct` to `0.5%`.
- [ ] Wire `NEEDS_REVIEW` Approve/Reject buttons, sort detected frames first, display `latencyMs` + `auditCostUsd` on `scorecard.tsx`, and default `LivePanel` to `CAMERA`.
- [ ] Record 2 owned 15s Romanian clips (VOLT PASS + ZAP FAIL) and run full 3-service E2E rehearsal via `scripts/dev.sh --reset` both online (`MOCK_AI=false`) and offline (`MOCK_AI=true`).

### Phase 2 — Tonight Post-Draft / Tomorrow Before 07:00 Freeze (Push to 4.0 / 4.0)
- [ ] Add Campaign ROI KPI strip + lightweight cached **Organic Leads** tab on Brand Event (`brand-event.tsx`).
- [ ] Clean lingering `Red Bull` / `Monster` / `Beach, Please!` strings from `mock-audit.json` and fixtures.
- [ ] Update root `README.md` with accurate statuses and mandatory **Art. 5.2** AI/OSS disclosure.
- [ ] Build 4–5 pitch slides, record backup video demo, rehearse 4:00 pitch + 3:00 Q&A 3 times, and submit by **09:30 AM Sunday** (30-min buffer ahead of the **10:00 AM** cutoff).
