# HYPEUP — 4-Minute Stage Presentation Speech (Updated Draft)

> [2026-12-12 19:52] [@davidtripon3@gmail.com] Updated stage script reflecting all features shipped by 19:35 (dynamic pan-and-scan 9:16 reframing, local YAMNet + Gemini Watch with grounded reasons, Deepgram Nova-3 Romanian keyterms & anti-false-positive matching, sound/phrase live clips, rule builder with logo preview, and Brand `NEEDS_REVIEW` Approve/Reject human-in-the-loop). Timed to ~3:40 (strict 4:00 HackStage Art. 5.6 cap + 3:00 Q&A). Uncommitted local draft.

---

## Pre-Stage Setup (Do 5 Minutes Before Walking Up)

- **Browser Tab 1 (Brand — `VOLT`):** Signed in to `Sunwave 2026`, open on **Clips** tab with generated 9:16 clips visible below; **Videos** tab already has **1 pre-audited `REJECTED` clip** (and optionally 1 `NEEDS_REVIEW` clip) ready for a 5-second click.
- **Browser Tab 2 (Influencer — `@andrei.vibes`):** Signed in on `Sunwave 2026` with an accepted offer and your **PASS `.mp4`** ready on Desktop.
- **Tab 3 (Backup):** Recorded demo video paused at `0:00` in case venue Wi-Fi drops.
- **Speaker split:** **David** (Hook, Problem, Pillar III, Business Model & Legal Close) · **Dorian** (Drives UI) · **Cristian** (Narrates Live AI — Pillar I & II + Measured Costs).

---

## Spoken Script (Target: 3:40 / 4:00 Hard Limit)

### 0:00 – 0:30 · Hook & Problem (David)
**[SLIDE 1: HYPEUP — Title + Problem]**

> "Every major festival and brand campaign today has two massive leaks.
>
> First: events shoot **hours** of mainstage footage, and 95% of it never becomes vertical TikToks or Reels while the hype is alive.
>
> Second: brands pay creators tens of thousands with **zero automated proof** that the logo was visible, the phrase or `#ad` disclosure was said, or a competitor wasn't in frame. Agencies review videos manually for days — or brands pay blindly.
>
> We built **HYPEUP** to close that loop: one platform that cuts event footage into sponsor-safe 9:16 clips, audits every creator video with AI evidence, and **only releases held campaign budgets when every rule passes**."

---

### 0:30 – 1:15 · Live Demo Act 1 — Pillar I: AI Event Clip Studio (Dorian drives, Cristian narrates)
**[LIVE APP — Tab 1: Brand `VOLT` → `Sunwave 2026` → Clips Tab]**

> *(Cristian):* "Let's see it live. Here is our brand **VOLT** at **Sunwave 2026**.
>
> *(Dorian shows generated 9:16 clips in Clips tab, highlights an AI-written reason, plays one briefly, then adds/edits a hook and clicks **Save hook**.)*
>
> We upload landscape concert footage and pick **Highlights** or **Sponsor** mode. Our pipeline fuses local **YAMNet** audio detection for crowd peaks and fireworks with **Gemini actually watching the recording** — picking the best moments and writing **why** each clip works.
>
> During testing we found a static center crop cuts sponsor logos straight off the frame. So HYPEUP runs **dynamic pan-and-scan 9:16 reframing** that tracks the subject and logo across frames, then **re-verifies the logo after export**.
>
> Editing an opening hook re-renders via FFmpeg in **160 milliseconds** — and for live shows, **Connect a live** cuts vertical clips automatically whenever someone says a Romanian trigger phrase (`Said "…"`)."

---

### 1:15 – 2:25 · Live Demo Act 2 — Pillar II: Live AI Auditor, Human-in-the-Loop & Held Funds (Dorian drives, Cristian narrates)
**[LIVE APP — Tab 2: Influencer `@andrei.vibes` → Submit PASS `.mp4` → Tab 1: Brand Videos & Scorecard]**

> *(Cristian):* "Now for the core verification loop. Dorian switches to **@andrei.vibes**, who accepted VOLT's blind offer, and submits a video.
>
> *(Dorian clicks **Send for checking** — live audit runs ~7s; Cristian narrates over the wait so there is ZERO dead air!)*
>
> While it audits live, look at why it's reliable: deterministic code enforces duration, hashtags, and our anti-fraud engagement floor. **Deepgram Nova-3** transcribes Romanian and English with **dynamic keyterm prompting** and compound matching — catching `'hype up'` or `'hack stage'` while blocking false positives like `'bolt'` matching `'VOLT'`. And **Gemini** inspects sampled frames directly against the brand's **reference logo**.
>
> *(Scorecard resolves live — animated rules, green bounding box on frame, EMV, payout banner!)*
>
> Done — **about 7 seconds and 1 cent in real API cost**. Every rule shows verifiable proof: exact spoken timestamps, `#ad` disclosure, green bounding box on the VOLT logo, and **Earned Media Value**.
>
> *(Dorian switches to Tab 1 — Held-funds bar & Transactions table update live!)*
>
> In **one atomic transaction**, held funds drop **€300 to €200**, **€90** hits Andrei's wallet, and HYPEUP takes **€10** — with a unique database constraint so a video can never be paid twice.
>
> *(Dorian flashes the pre-audited **REJECTED** clip — and/or **NEEDS_REVIEW** clip — for 8 seconds!)*
>
> When a clip has a **competitor logo**, HYPEUP flags it with a **red box**, pays **€0**, and gives the creator **Fix and resubmit**. And if any external check ever errors, it routes to **Needs Review** — putting a **human in the loop** where the brand sees the exact evidence and clicks **Approve** or **Reject** right here, so AI never pays or rejects blindly."

---

### 2:25 – 2:55 · Live Demo Act 3 — Pillar III: Marketplace & Budget Guard (Dorian drives, David narrates)
**[LIVE APP — Tab 1: Influencers Tab → Send Offer triggering `BUDGET_EXHAUSTED` + inline Top-Up]**

> *(David):* "To scale campaigns, brands set rules with a **live logo-size preview**, browse matched influencers by tags, city, and engagement, and send direct **blind offers** — even multi-video offers — with one-click withdrawal if plans change.
>
> *(Dorian enters an offer above free budget → inline **Budget used up / Top up** banner appears.)*
>
> If an offer exceeds free budget, HYPEUP protects already-committed offers and lets the brand top up in one click — and unused budget is refunded in full when the event ends. Zero fee on unspent money."

---

### 2:55 – 3:40 · Business Model, Production Reality & Close (David)
**[SLIDE 2: Measured Unit Economics & Pricing · SLIDE 3: Production & Legal Path]**

> "Everything you just saw is backed by **119 automated tests** across our API and AI worker — and **real measured costs**: **1 cent per AI video audit**, under **1 cent per clip batch**, and **$5.27** to ingest a full 90-minute live concert via Cloudflare Stream.
>
> Pricing is simple: **Free Starter** with a **10% fee only on verified payouts**, plus **€299 per event Pro** for Event Clip Studio and Organic Lead Discovery. And there's **zero cold start**: a festival like *Beach, Please!* or a label like *Global Records* gets Day-1 value on their own footage and existing creators.
>
> On compliance: **zero scraping**. In production, creators keep posting natively while connecting **official OAuth** (Instagram Graph API, TikTok Display API, YouTube Data API) to get paid via **Stripe Connect or Mangopay**, with upstream RTMP ingest for live stages.
>
> **HYPEUP turns hype into verified, sponsor-safe reach — and pays creators the second they deliver.** Thank you — ready for your questions!"

---

## 3-Minute Q&A Cheat Sheet (Keep Under 20 Seconds Per Answer)

1. **"Where is the human in the loop / what if the AI gets it wrong?"**
   - *"Any inconclusive or errored check automatically routes to `NEEDS_REVIEW` — never paying or rejecting blindly — where the brand inspects frame bounding boxes and transcript evidence and clicks **Approve** or **Reject** (`POST /submissions/{id}/review`). Rejected creators get **Fix and resubmit**, and in production we add a one-click creator appeal to `NEEDS_REVIEW` for full GDPR Art. 22 compliance."*
2. **"How do you get TikTok/Instagram metrics without scraping?"**
   - *"Zero scraping in production. Creators connect Instagram Graph API, TikTok Display API, and YouTube Data API via standard official OAuth — the same model as CreatorIQ and Collabstr — because connecting is how they verify ownership and get paid. Live festivals ingest upstream RTMP/SRT directly from the stage desk."*
3. **"What if a creator uploads a clean `.mp4` to HYPEUP, then posts a different video on TikTok?"**
   - *"Creators can post natively (no forced third-party publisher) or send to TikTok Drafts / 1-click publish via official Posting APIs. For native posts, we cross-check exact duration, live API caption/hashtags, and perceptual cover-frame similarity against official `cover_image_url` (plus direct `media_url` on Instagram), backed by a 24h brand dispute window with the official embed player."*
4. **"Can a sponsor take an artist's concert clip and hand it to 50 influencers as an ad?"** *(Global Records / Music Judges)*
   - *"No — music sync and artist endorsement rights require explicit clearance. Only the rights-holder uploads footage and confirms a rights-cleared attestation before clips become visible to creators, and sponsor mode scopes to cleared activations, crowd moments, or opted-in artists."*
5. **"How do you legally hold campaign budgets without an escrow license?"**
   - *"We never hold client funds in our bank account and never call it legal escrow. Real funds move through regulated rails — Stripe Connect (bounded campaign windows) or Mangopay EU e-wallets — handling KYC, IBAN payouts, and EU DAC7 reporting."*
6. **"How do you prevent fake views or bought engagement?"**
   - *"Rule 1.1 enforces a brand-configurable anti-fraud engagement floor (`(likes + comments) / views`), handles hidden Instagram likes gracefully, and re-checks views over a 5-day window (`AWAITING_METRICS`) before releasing payout."*
7. **"Why not just use CapCut + an influencer agency?"**
   - *"CapCut doesn't do logo-aware sponsor verification tied to campaign rules, and agencies take days and 20–30% retainers to review videos manually. HYPEUP combines dynamic 9:16 clipping, 7-second AI compliance auditing at 1 cent per video, and automated pay-on-verification in one closed loop."*
