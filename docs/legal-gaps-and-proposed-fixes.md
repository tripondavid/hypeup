# HYPEUP — Legal & Compliance Gaps and Logic Fixes

> [2026-12-12 15:36] [@davidtripon3@gmail.com] Audit of immediate HackStage 2026 compliance gaps (`https://hackstage.ai/rules`) and production legal kill-switches that directly affect HYPEUP's product logic, plus concrete engineering/architecture fixes. Not formal legal counsel.

---

## 1. Immediate HackStage 2026 Gaps (Before Sunday 10:00 AM Cutoff)

> [2026-12-12 15:36] [@davidtripon3@gmail.com] Based on the official Regulament (`https://hackstage.ai/rules`: Art. 5.2, 5.5, 8.1, 8.2, 10.4) and current repo state (`HEAD` `25c9413`).

### Already Clean in Running Code
- **`apps/api/hypeup_api/metrics.py`:** Runs strictly on `METRICS_SOURCE=cache` (`contracts/fixtures/post-metrics.json`) — zero live Apify scraping is wired in.
- **`services/ai-worker/`:** Audits and clips run strictly on user-uploaded `.mp4` files — never downloads from TikTok, Instagram, or YouTube CDNs.
- **`README.md` & core fixtures:** Already switched primary demo brand to fictional **VOLT** at fictional **Sunwave 2026**.

### Remaining Hackathon Compliance Gaps & Exact Fixes

| # | Current Gap (Exact Files) | HackStage Rule / Risk | Fix Before Submission |
| :--- | :--- | :--- | :--- |
| **H1** | **TikTok/IG Live scraping scripts & Step 7 plan:** `scripts/live-capture/test_tiktok_live.py` (`yt-dlp`), `scripts/live-capture/test_instagram_live.py` (Apify), and Step 7 (`L1–L3`) in `docs/team-plan.md` (which also incorrectly lists "official TikTok live access" on the roadmap — no such live-download API exists). | **Art. 8.2** (ToS compliance guarantee) + **Art. 10.4** (team disqualification risk) | Do **not** run `yt-dlp` or Apify against TikTok/IG on stage. If live clipping is demoed, capture **upstream** (local webcam/phone/OBS → FFmpeg segments → `/footage` → `/clips`). Remove or clearly archive `scripts/live-capture/` out of the active product path; update `docs/team-plan.md`. |
| **H2** | **Third-party trademarks & unowned media references:** `contracts/mock-audit.json` (Red Bull, Beach, Please!), `contracts/fixtures/campaigns.json` & `example-scorecards.json` (Red Bull, Monster as `bannedCompetitors`), `services/ai-worker/scripts/verify_boxes.py` (`beachplease.mp4`, Red Bull), `docs/pillar-1/STATUS.md` (external YouTube URL + Coca-Cola artwork). | **Art. 8.1 & 8.2** (organizer publishes demo recordings/screenshots; team warrants zero third-party IP infringement) | Standardize **100%** of fixtures, tests, and demo clips onto owned fictional brands (**`VOLT`** sponsor, **`ZAP`** / **`FIZZ`** banned competitors, **`Sunwave 2026`**) and owned media (`docs/pillar-1/stage-rehearsal.zip` + self-filmed team clips at the venue). |
| **H3** | **Missing mandatory AI & open-source disclosure:** Root `README.md` does not yet list all libraries, open-source components, datasets/synthetic media, and AI tools used. | **Art. 5.2** (explicitly mandatory in project description) | Add a dedicated **"Libraries, Open-Source Licenses, Datasets & AI Tools Used"** section in root `README.md` and mirror it in the HackStage submission form before **Sunday 10:00 AM** (Art. 5.5). |
| **H4** | **Outdated scraping framing in docs:** `docs/pillar-2/metrics-and-scraping.md` and `apps/api/README.md` still mention Apify scraping as the next step for live metrics instead of official Sandbox/Dev/OAuth APIs. | **Aplicabilitate (15%)** & Art. 8.2 consistency | Update docs & pitch narrative to **Official APIs** (TikTok Display API Sandbox / Meta Graph API Dev Mode / YouTube Data API v3 for hackathon testing; full OAuth in production). |

---

## 2. Production Legal Kill-Switches & Required Logic Fixes

> [2026-12-12 15:36] [@davidtripon3@gmail.com] These 7 legal/regulatory rules directly constrain how HYPEUP's backend, AI worker, and marketplace logic must work in production.

### 1. Platform ToS & Raw Video Downloading (App-Ban + Copyright Killer)
- **Legal issue:** TikTok and YouTube Terms of Service forbid automated scraping and downloading raw `.mp4` video files via third-party tools (`yt-dlp`, Apify, reverse-engineered wrappers). Downloading videos containing licensed commercial audio (Universal, Sony, Warner, Global Records) onto HYPEUP servers creates direct copyright liability and gets Developer Apps permanently banned.
- **Logic fix:**
  - **Never download raw videos from TikTok or YouTube CDNs.**
  - **Pillar II submissions:** Creator uploads their own original `.mp4` directly to HYPEUP (or Instagram Graph API `media_url` for the authenticated creator's own media). Support 3 creator-friendly posting paths so HYPEUP is never a single point of failure:
    1. **Native posting (default):** Creator posts natively in TikTok/IG/YouTube, uploads camera-roll `.mp4`, links live post via official OAuth. Prevent bait-and-switch via **duration (±1s)** + **perceptual cover-frame matching (`pHash`/embeddings against official `cover_image_url`)** + **live API caption/hashtags** + **24h brand dispute window** with side-by-side official `embed_link`.
    2. **Send to TikTok Drafts (`SEND_TO_INBOX`):** Official TikTok Content Posting API uploads the pre-audited `.mp4` to the creator's TikTok app inbox so they can add native music/stickers and post natively.
    3. **Optional 1-click direct publish:** Official Posting APIs upload the exact audited `.mp4` directly → unlocks instant payout with zero bait-and-switch possibility.
  - **Pillar I live clipping:** Ingest **upstream** (venue RTMP/SRT broadcast feed via MediaMTX / Cloudflare Stream / Mux, or creator OBS/multistream/companion capture) — never pull streams down from TikTok/IG.

### 2. Platform Developer Terms — AI Non-Training & Data Retention Limits
- **Legal issue:** TikTok, Meta, and YouTube Developer Terms prohibit feeding platform data into AI models that train on user inputs, and cap how long platform metadata can be cached (e.g., YouTube API Services Terms cap metadata caching at **30 days**). Free AI API tiers often log and train on inputs.
- **Logic fix:**
  - Use **paid/enterprise zero-data-retention AI endpoints** (Gemini API Paid Tier / Vertex AI, Deepgram with model-training opt-out).
  - Implement automatic **TTL deletion** (e.g., 7–30 days post-audit) for raw uploaded `.mp4` files and temporary extracted frames; persist only the derived `AuditScorecard` verdict and accounting ledger entries.
  - Honor creator OAuth revocation / post-deletion events by purging cached social metadata promptly.

### 3. EU PSD2 / Unlicensed Escrow & Stripe Holding Limits (Breaks "Held Funds" Logic)
- **Legal issue:** Holding brand campaign budgets in HYPEUP's own bank account violates **EU PSD2 / Romanian Law 209/2019 (BNR)** (operating as an unlicensed payment institution). Even with **Stripe Connect**, Stripe explicitly prohibits marketing or using Stripe as indefinite "escrow" and caps how long Separate Charges & Transfers funds can sit untransferred (typically **≤ 90 days** in the EU).
- **Logic fix:**
  - Route 100% of real money through **Mangopay** (licensed EU marketplace e-wallets purpose-built for milestone payouts) **OR** **Stripe Connect** (Separate Charges & Transfers / Express accounts).
  - Enforce a hard campaign duration cap in backend validation (e.g., `Campaign.endsAt <= createdAt + 60 days` on Stripe Connect) so automatic refunds at `endsAt` always settle within payment-rail limits.
  - Never call the feature "escrow" in UI, contracts, or marketing — always **"Held Campaign Budget / Pay-on-Verification"**.
  - Handle **KYC/AML**, **EU DAC7** creator tax reporting, and Romanian **e-Factura / VAT** via payment provider + billing integration.

### 4. Mandatory Ad Disclosure Law — EU UCPD, DSA, Romanian ANPC & CNA (Breaks Rule 1.6 & Organic Leads)
- **Legal issue:** Paid influencer marketing without clear commercial disclosure (`#ad`, `#publicitate`, Paid Partnership label) is illegal across the EU. Currently `CampaignRules.requireCampaignDisclosure` can be toggled to `false`, and retroactively paying an unlabeled organic post (`OrganicLead`) facilitates hidden advertising.
- **Logic fix:**
  - **Lock Rule 1.6 (`requireCampaignDisclosure`) to `true`** on all paid campaigns (brands cannot disable legally mandatory ad disclosure).
  - For **Organic Leads**, prohibit paying retroactively for undisclosed organic posts as "sponsored posts" — convert opted-in organic creators into either **(a) licensed Spark Ads / Partnership Ads** (which apply official platform ad labels) or **(b) a Blind Offer for a new, properly disclosed campaign video**.

### 5. Music Sync & Artist Endorsement Rights on Pillar I Event Clips
- **Legal issue:** Slicing live concert footage containing copyrighted songs and artist performances and handing those clips to influencers to promote a **third-party commercial sponsor** triggers **music synchronization (sync) rights** and **artist personality/endorsement rights**. Standard festival promotional filming terms do *not* cover third-party sponsor ads.
- **Logic fix:**
  - Add a mandatory **"Rights Cleared for Creator & Sponsor Distribution"** attestation on footage upload (`POST /campaigns/{id}/footage`) before any generated `EventClip` is exposed to influencers (`GET /campaigns/{id}/clips`).
  - Scope sponsor-branded clips to cleared festival activations, crowd moments, or artists contractually opted into the sponsorship; support swapping uncleared live audio with cleared festival/brand soundpacks.

### 6. GDPR Art. 22 — Right to Human Review on Automated Financial Decisions
- **Legal issue:** Under **GDPR Art. 22**, an AI system cannot make a solely automated binding decision with financial/contractual impact (rejecting a creator's payout) without providing a right to human review and contestation. Currently `REJECTED` has no appeal/override flow.
- **Logic fix:**
  - Add an **"Appeal / Request Human Review"** state transition (`REJECTED → NEEDS_REVIEW`) on submissions.
  - Add a **Brand/Admin manual override endpoint** (`NEEDS_REVIEW → VERIFIED` or final `REJECTED`, triggering payout on override) with an immutable audit log recording who overrode the verdict and why.

### 7. GDPR Biometric Data (Art. 9) & Unconsented Crowd / Creator Profiles
- **Legal issue:**
  - Identifying specific people/artists via **facial recognition** in concert crowds processes **GDPR Art. 9 special-category biometric data**, requiring explicit consent (impossible for festival attendees).
  - Scraping and storing profiles/contact details of EU creators who never joined HYPEUP violates GDPR lawful-basis and transparency rules (Art. 6, 14).
- **Logic fix:**
  - **Strictly prohibit facial recognition / biometric identity matching** in `services/ai-worker/` — restrict vision pipelines to generic person/subject framing (`SUBJECT_CROP`) and brand/competitor logo detection.
  - Require Event Organizers (in Brand ToS) to warrant attendee filming/publicity consent (standard on festival tickets).
  - For **Organic Leads**, use a **2-Stage Funnel**: Stage 1 stores only minimal public Business/Creator metadata from official APIs (IG `@mentions`/tags, IG Hashtag API, YouTube `search.list`, or TikTok Creator Marketplace / licensed partners) with visual rules `SKIPPED` and short retention TTL + 1-click opt-out; Stage 2 runs full AI video auditing only after the creator clicks the invite and consents via OAuth.

---

## 3. Hard Legal Blockers Verdict — What Can NEVER Work vs. What Works Cleanly

> [2026-12-12 15:36] [@davidtripon3@gmail.com] Honest assessment of whether any HYPEUP feature is permanently killed by legal/platform rules.

### Features That Are True Hard Blockers (Cannot Ever Work as Originally Framed)

| Feature as Originally Imagined | Why It Is a Permanent Hard Blocker | Legal Replacement That Actually Works |
| :--- | :--- | :--- |
| **"Paste any TikTok Live / IG Live URL to record & clip it"** (`yt-dlp` / Apify) | No official Live video download API exists on TikTok or Instagram, and scraping/recording streams breaches platform ToS + copyright. App Review cannot grant an API that does not exist. | **Upstream live ingest:** Festival RTMP/SRT stage feed (MediaMTX / Cloudflare Stream) or creator OBS/multistream/companion capture. |
| **"Automatically download & run full video AI on strangers' TikTok/YouTube posts before they sign up"** (1-stage Organic Leads) | TikTok and YouTube prohibit third-party raw `.mp4` downloads (ToS + record-label music licensing). | **2-Stage Organic Leads:** Pre-qualify legally on official public metadata/captions/thumbnails (`logo_visibility` = `SKIPPED`), then run full video AI only after the creator accepts the invite and opts in. |
| **"Let brands disable `#ad` disclosure or secretly pay unlabeled organic posts"** | Directly illegal under EU UCPD / DSA / ANPC / CNA hidden-advertising law. | Lock Rule 1.6 mandatory on paid campaigns; convert organic leads into **Spark Ads / Partnership Ads** or new disclosed posts. |
| **"Auto-hand any artist's concert clip to influencers as a third-party sponsor ad"** | Violates music sync rights and artist endorsement rights without label/artist clearance. | Rights-holder upload attestation + sponsor-cleared moments/audio packs. |
| **"Identify specific faces/people in festival crowds via AI"** | Violates GDPR Art. 9 biometric data consent rules. | Generic subject-crop framing + brand logo detection only. |

### Bottom Line: Is HYPEUP Blocked as a Product?
**No.** None of the hard blockers breaks HYPEUP's core business or its 3 pillars:
- **Pillar I (Event & Live Clipping):** Works 100% legally via organizer-uploaded `.mp4`s (with rights attestation) and upstream RTMP/SRT live stage ingest.
- **Pillar II (AI Brand Verification + Held-Funds Payouts):** Works 100% legally via creator `.mp4` upload + official OAuth metrics + mandatory `#ad` + Stripe Connect / Mangopay + human appeal override.
- **Pillar III (Marketplace + Blind Offers + 2-Stage Organic Leads):** Works 100% legally via official OAuth onboarding + 2-stage organic lead discovery → Spark Ads / Blind Offers.
