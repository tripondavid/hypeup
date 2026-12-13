<!-- [2026-12-12 20:30] [@dorianpop1512@gmail.com] Rewrote the README: product tour, every feature, setup, architecture, what is simulated, and the Art. 5.2 disclosure. This note covers all sections below. -->
<!-- [2026-12-12 21:09] [@Cristian Andrei Pop] Linked docs/HYPEUP-Overview.pdf in the top nav and Docs table, and clarified HypeUp supports both brand campaigns and live events. -->

<div align="center">

<a href="#-get-started"><img src="docs/images/landing.webp" alt="HypeUp landing page: Your event. Their POV." width="100%"></a>

<h1>HypeUp</h1>

<h3>Brands set the brief. Creators film it. AI checks it. The right videos get paid.</h3>

<p>
<img alt="Next.js 15" src="https://img.shields.io/badge/Next.js-15-160733?style=for-the-badge&logo=nextdotjs&logoColor=white">
<img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Python-160733?style=for-the-badge&logo=fastapi&logoColor=white">
<img alt="Gemini" src="https://img.shields.io/badge/Gemini-vision-7c1cff?style=for-the-badge&logo=googlegemini&logoColor=white">
<img alt="Deepgram" src="https://img.shields.io/badge/Deepgram-speech-7c1cff?style=for-the-badge&logo=deepgram&logoColor=white">
<img alt="FFmpeg" src="https://img.shields.io/badge/FFmpeg-video-7c1cff?style=for-the-badge&logo=ffmpeg&logoColor=white">
</p>

<p>
<a href="docs/HYPEUP-Overview.pdf">2-Page Overview (PDF)</a> ·
<a href="#-how-it-works">How it works</a> ·
<a href="#-features">Features</a> ·
<a href="#-get-started">Get started</a> ·
<a href="#-architecture">Architecture</a> ·
<a href="#-whats-real-and-whats-simulated">Real vs. simulated</a> ·
<a href="#-docs">Docs</a>
</p>

<sub>Built at HackStage 2026 in Bucharest</sub>

</div>

---

## 💜 What is HypeUp?

HypeUp is a marketplace where brands and event organizers work with creators — for both **product/brand campaigns** and **live events**.

Paying creators for brand campaigns or event content usually means watching every video by hand: is the logo visible, did they say the line, is it marked as an ad? HypeUp does that check, shows the evidence, and releases the payment when the video passes.

| | For brands and organizers | For creators |
| :---: | --- | --- |
| 🎯 | Find creators who fit the campaign or event | Find campaigns and events that match your tags |
| 🎬 | Turn brand footage or event recordings into vertical clips | Get ready-to-post clips or film your own POV |
| ✅ | See the evidence behind every check | See exactly which rule failed, then fix and resend |
| 💸 | Pay only for videos that pass | Know your take-home pay before you accept |

## 🚀 How it works

```mermaid
flowchart LR
    A["🎪 Brand creates an event<br/>brief, rules, budget"] --> B["🤝 Creators join<br/>open call or private offer"]
    B --> C["📱 Creator sends a video"]
    C --> D{"🤖 AI checks<br/>9 rules"}
    D -- passed --> E["💸 Creator is paid"]
    D -- failed --> F["✏️ Fix and resend"]
    F --> C
    D -- "could not check" --> G["👀 Brand decides"]
    D -- "needs more views" --> H["⏳ Views checked again"]
    H --> D
```

## ✨ Features

<table>
<tr>
<td width="50%"><img src="docs/images/brand-dashboard.webp" alt="Brand dashboard with held budget, video activity and performance"><br><b>Brand dashboard.</b> Budget, activity and results in one place.</td>
<td width="50%"><img src="docs/images/video-scorecard.webp" alt="A verified video with its rule checks and payout"><br><b>Video scorecard.</b> Every rule, with its evidence.</td>
</tr>
<tr>
<td><img src="docs/images/creator-matching.webp" alt="Suggested creators with match scores"><br><b>Creator matching.</b> Suggestions, with the reasons.</td>
<td><img src="docs/images/creator-events.webp" alt="Event list for a creator with take-home pay"><br><b>Creator view.</b> Matching events and take-home pay.</td>
</tr>
</table>

### 🎪 Events and creator marketplace

- **Event builder:** write the brief, upload a logo, choose the rules and set the number of videos, price and end date.
- **Tag suggestions:** HypeUp reads the description and suggests tags.
- **Creator matching:** creators are ranked by shared tags (60%), engagement (25%) and city (15%), and each suggestion says why.
- **Private offers:** offer one creator your own price for one or more videos. The money is set aside when you send it, and you can withdraw the offer until they answer.
- **Open call:** creators can also send a video to any open event at its standard price.
- **Budget controls:** top up, change the price or number of videos, extend the end date, or close the event. Unused money goes back to the brand.
- **Organic discovery** *(preview)*: see posts that already mention the brand, shortlist creators and draft an invitation. It uses sample posts today.

### 🎬 Clip Studio

Upload an event recording and get vertical **9:16** clips of **7 to 15 seconds**.

| Mode | What it finds |
| --- | --- |
| **Highlights** | Crowd peaks, drops, fireworks, the artist talking to the crowd, emotional or funny moments |
| **Sponsor** | Moments where the sponsor's logo is on screen |
| **Phrase** *(live only)* | Moments where someone says a phrase you choose, in Romanian |

- **A reason for each pick:** clips come with a short explanation of why the moment stood out.
- **Smart reframing:** the vertical crop follows the subject or keeps the logo in frame. If neither fits, the full picture is kept over a blurred background.
- **Opening hook:** add or edit the text shown in the first seconds, and the clip is rendered again.
- **Live capture** *(experimental)*: connect a camera or a TikTok Live you have permission to record, and clips appear while it is still running.
- **Ready to share:** download a clip, or let creators pick it up from the event page.

### ✅ AI video checks

Brands turn on the rules they need. Every result comes with evidence, such as the frames with the logo marked or the words that were said.

| Rule | What is checked |
| --- | --- |
| 👁️ **Views and engagement** | Minimum views, plus an engagement floor that flags views that may be bought |
| 🗣️ **Required phrase** | The phrase is said in the video |
| 🏷️ **Logo visible** | The logo or product is on screen and large enough |
| 📣 **Brand mentions** | The brand is named often enough, in speech or caption |
| 🙂 **Tone** | Nothing negative about the brand |
| 📢 **Ad disclosure** | The video says it is an ad or made for the campaign |
| 🛡️ **Brand safety** | No hate speech and no banned competitors |
| ⏱️ **Length** | The video is within the allowed duration |
| #️⃣ **Hashtags** | The caption has every required hashtag |

Each video then gets one clear result:

| Result | Meaning | Next step |
| --- | --- | --- |
| 🟢 **Verified** | Every required rule passed | The creator is paid |
| 🔴 **Rejected** | At least one rule failed | The creator can fix it and resend |
| 🟡 **Needs review** | A check could not run | The brand approves or rejects |
| ⏳ **Waiting for views** | The content passed, views are still low | Checked again until the deadline |

### 💸 Held budget and payouts

- **Money first:** the event's full budget is held before creators start filming.
- **Pay for results:** the 10% platform fee is taken only from videos that pass. A €100 video pays the creator €90.
- **No double payments:** a video can be paid only once.
- **No lost videos:** if a video passes but the budget is used up, it waits and is paid after a top-up.
- **Clear history:** brands see every transaction, and creators see every payout in their wallet.
- **Results in numbers:** views, engagement, cost per view and estimated media value.

## 🏁 Get started

### Option 1: web app only

The quickest way to look around. Everything runs in your browser with demo data, so you need no keys and no server. You need [Node.js 20+](https://nodejs.org).

```sh
cd apps/web
npm install
npm run dev
```

Open **http://localhost:3000** and choose a side. To start over, use **Reset demo data** in the top bar.

> If you already have a `.env` at the repo root, make sure it says `NEXT_PUBLIC_USE_MOCK=true`.

### Option 2: full stack

You need Python 3.11+, Node.js 20+ and FFmpeg. The script runs on macOS, Linux and WSL.

```sh
# 1. Settings
cp .env.example .env

# 2. Install the AI worker and the web app (the API installs itself on first run)
python3 -m venv services/ai-worker/.venv
services/ai-worker/.venv/bin/pip install -r services/ai-worker/requirements.txt
(cd apps/web && npm install)
```

In `.env`, set `NEXT_PUBLIC_USE_MOCK=false` so the web app uses the API. Then start everything:

```sh
scripts/dev.sh --reset
```

| Service | Address |
| --- | --- |
| Web app | http://localhost:3000 |
| API, with interactive docs | http://localhost:8000/docs |
| AI worker | http://localhost:8001/health |

`--reset` restores the demo data. Leave it out to keep your changes.

### Turn on real AI

By default the AI worker returns sample results and makes no paid calls. For real analysis, change these in `.env`:

```ini
MOCK_AI=false
GEMINI_API_KEY=your-key
DEEPGRAM_API_KEY=your-key
```

These are paid services. Checking one video cost about $0.01 in our tests.

### Try the demo

1. Continue as **VOLT Energy** and open **VOLT at Sunwave Festival 2026**.
2. In **Influencers**, send an offer to **@andrei.vibes**.
3. In a second tab, continue as **Andrei**, accept the offer and send a video. **Use the sample festival video** and **Add missing tags** fill in most of the form.
4. Watch the checks finish, then look at the scorecard and Andrei's wallet.
5. Back as VOLT, open **Clip Studio** and cut the sample festival recording into clips.

Each tab keeps its own sign-in, so both sides can stay open next to each other.

## 🏗 Architecture

```mermaid
flowchart LR
    W["🖥️ Web app<br/>Next.js · :3000"] --> A["⚙️ API<br/>FastAPI · :8000"]
    A --> D[("SQLite<br/>data and payments")]
    A --> K["🤖 AI worker<br/>FastAPI · :8001"]
    A --> M[("uploads/")]
    K --> M
    K --> G["Gemini<br/>logos, tone, moments"]
    K --> S["Deepgram<br/>speech"]
    K --> F["FFmpeg and YAMNet<br/>video and crowd sound"]
```

- **The web app** gets its data from the API.
- **The API** owns the data, the rules around money and the final status of each video.
- **The AI worker** analyzes videos and cuts clips. It never touches the database or the payments.
- **If the worker fails,** the API still checks the caption and sends the video to the brand for review. It never pays on a guess.

<details>
<summary><b>Project structure</b></summary>

```text
apps/
  web/            Next.js app for brands and creators
  api/            events, offers, submissions, payouts
services/
  ai-worker/      video checks, clips, reframing, tag suggestions
contracts/        shared types, API routes and demo data
scripts/          start script and live capture
docs/             requirements, research and plans
```

</details>

<details>
<summary><b>Run the tests</b></summary>

The API environment is created the first time you run `scripts/dev.sh`.

```sh
# API
PYTHONPATH=.:apps/api apps/api/.venv/bin/python -m pytest -q apps/api/tests

# AI worker
PYTHONPATH=.:services/ai-worker services/ai-worker/.venv/bin/python -m pytest -q services/ai-worker/tests

# Web app
cd apps/web && npm run check && npm test
```

</details>

## 🔍 What's real and what's simulated

This is a hackathon build. The demo uses a fictional brand, **VOLT**, at a fictional festival, **Sunwave 2026**.

| Part | Today |
| --- | --- |
| Events, offers, budget and payout rules | ✅ Working |
| Logo, speech, tone and caption checks | ✅ Working with AI keys; sample results without them |
| Clips, reframing and hooks | ✅ Working; smart moment selection needs AI keys |
| Live capture | 🧪 Experimental, runs on a local machine only |
| Payments | 🎭 Simulated. No real money moves |
| Views, likes and comments | 🎭 Demo numbers, not read from TikTok or Instagram |
| Organic discovery | 🎭 Preview with sample posts. Invitations are not sent |
| Sign-in | 🎭 Demo accounts without passwords |

Going live needs a licensed payment provider, official platform APIs and real accounts. The [legal and compliance notes](docs/legal-gaps-and-proposed-fixes.md) cover this in detail.

## 🧰 Libraries, AI and media

| Area | Used in HypeUp |
| --- | --- |
| **Web** | [Next.js](https://nextjs.org), [React](https://react.dev), [Tailwind CSS](https://tailwindcss.com), [TypeScript](https://www.typescriptlang.org), [Phosphor Icons](https://phosphoricons.com), DM Sans and Anton via [Fontsource](https://fontsource.org) |
| **API** | [FastAPI](https://fastapi.tiangolo.com), [Pydantic](https://docs.pydantic.dev), [Uvicorn](https://www.uvicorn.org), [HTTPX](https://www.python-httpx.org), [SQLite](https://sqlite.org) |
| **Video and sound** | [FFmpeg](https://ffmpeg.org), static-ffmpeg, [Pillow](https://python-pillow.org), [NumPy](https://numpy.org), [MediaPipe](https://ai.google.dev/edge/mediapipe), LiteRT, [yt-dlp](https://github.com/yt-dlp/yt-dlp) for the live capture experiment |
| **AI models** | Gemini 3.5 Flash-Lite, Deepgram Nova-3, YAMNet (runs locally) |
| **AI coding assistants** | Claude Code: most of the code was written with its assistance and reviewed by the team |
| **AI-generated content** | In the product, clip titles, reasons and hook text, tag suggestions and rule-check evidence are AI-generated (Gemini, Deepgram) and marked as AI |
| **Demo media** | Synthetic festival recording and fictional VOLT artwork, in [`stage-rehearsal.zip`](docs/pillar-1/stage-rehearsal.zip). Creator profiles and numbers are made up |

## 📚 Docs

| Topic | Where |
| --- | --- |
| Project overview | [**2-Page Overview (PDF)**](docs/HYPEUP-Overview.pdf) — product tour, architecture, measured costs & roadmap |
| Requirements | [Event clips](docs/pillar-1-event-clipping.md) · [Checks and payouts](docs/pillar-2-verification-escrow.md) · [Marketplace](docs/pillar-3-marketplace.md) |
| API routes and shared types | [contracts/api.md](contracts/api.md) · [contracts/README.md](contracts/README.md) |
| Each service | [Web](apps/web/README.md) · [API](apps/api/README.md) · [Live capture](scripts/live-capture/README.md) |
| Project | [Team plan](docs/team-plan.md) · [Decisions](DECISIONS.md) · [Status](STATUS.md) |

<div align="center">
<br>
<b>Your event. Their POV.</b> 💜
</div>
