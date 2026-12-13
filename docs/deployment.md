# Deployment and TikTok sign-in (fork experiment)

> [2026-12-12 15:35] [@david] Lives only in the fork `tripondavid/hypeup`; the team's `main` (cristi-an-pop/hypeup) is unchanged. Pull `upstream/main` into the fork to stay current. Legal questions (platform terms, footage and brand rights, personal data) are tracked separately and are not covered here.

## Target

| Part | Where | Address |
| --- | --- | --- |
| Web (`apps/web`) | Vercel | `https://<project>.vercel.app` |
| api + AI worker | Railway, **one service** | `https://<service>.up.railway.app` (api on `$PORT`; worker only on `127.0.0.1:8001` inside the container) |
| Database + uploaded videos | Railway volume mounted at `/data` | `/data/hypeup.db`, `/data/uploads` |

**Why one Railway service:** Railway volumes belong to a single service and can't be shared, but the api and the worker both read and write the same uploaded videos (`uploads/`). Running both in one container with one volume keeps today's code unchanged. Object storage (Railway buckets or S3) is the later alternative.

## Files

| File | Purpose |
| --- | --- |
| `deploy/backend.Dockerfile` | Python 3.13 + FFmpeg (apt, so the worker's `static-ffmpeg` never downloads binaries), both requirement files, contracts, api, worker, the rehearsal zip |
| `deploy/start-backend.sh` | Links `uploads/` to the volume, unzips demo media once, sets `DATABASE_URL` to the volume, starts the worker then the api; exits if either stops so Railway restarts it |
| `railway.json` | Dockerfile build, watch paths, health check `/health`, restart on failure |
| `.dockerignore` | Keeps `.env`, databases, uploads, virtualenvs and the web app out of the image |

## Settings

Railway service variables (never in git):

| Variable | Value |
| --- | --- |
| `MOCK_AI` | [2026-12-13 07:00] [@david] **`false` on Railway since 2026-12-13 06:28 UTC** (real Gemini and Deepgram calls for the jury demo; the keys below are set). The Dockerfile default stays `true`, so a deploy without keys never makes paid calls. Back to free mode: set `MOCK_AI=true` (one-minute restart). |
| `GEMINI_API_KEY`, `GEMINI_MODEL`, `DEEPGRAM_API_KEY` | Only when `MOCK_AI=false` |
| `PLATFORM_FEE_PCT` | `10` |
| `API_TOKEN_SECRET` | A long random string (demo logins on a public URL must not use the default) |
| `API_CORS_ORIGINS` | `https://<project>.vercel.app` (plus preview URLs if used) |
| `WEB_APP_URL` | `https://<project>.vercel.app` (where TikTok sign-in returns) |
| `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` | From the TikTok developer app |
| `TIKTOK_REDIRECT_URI` | `https://<service>.up.railway.app/oauth/tiktok/callback` (registered in the TikTok app exactly like this) |
| `METRICS_SOURCE` | `cache` (demo numbers) or `tiktok` (real views through connected accounts, falling back to the cache) |

Volume: mount path `/data`. Domain: Settings → Networking → Generate Domain.

Vercel project: Root Directory `apps/web`, keep "include files outside the root directory" on (the app imports `../../contracts`). Variables: `NEXT_PUBLIC_API_URL=https://<service>.up.railway.app`, `NEXT_PUBLIC_USE_MOCK=false` (the app uses fixtures unless this is exactly `false`). `NEXT_PUBLIC_*` values are baked in at build time: redeploy after changing them.

## Live (test deployment)

> [2026-12-12 16:13] [@david] Backend deployed on Railway (Trial plan, no card: it stops when the $5 trial credit runs out, nothing is charged): `https://backend-production-a404a971.up.railway.app` (`/health`, `/docs`). Project `hypeup-fork`, service `backend`, volume at `/data`, `MOCK_AI=true`. Checked end to end: demo login, seeded event, a video checked by the worker in mock mode and paid, FFmpeg duration, demo media. Web on Vercel: `https://hypeup-woad.vercel.app` (David's Vercel account, Hobby, imported from GitHub with Root Directory `apps/web`; redeploys on every push to the fork). *([2026-12-12 16:37] [@david] Railway `API_CORS_ORIGINS` and `WEB_APP_URL` set to this address; the first load failed with "Can't reach the HypeUp server" until then, because the browser's CORS check was refused.)*

**Railway gotchas found:** `railway.json` was ignored by `railway up` (Railway fell back to its automatic builder and failed), so the service has `RAILWAY_DOCKERFILE_PATH=deploy/backend.Dockerfile` and the health check set directly. The Railway CLI rejects workspace tokens for most commands; the project was created through Railway's GraphQL API and code is uploaded with a project token (`RAILWAY_TOKEN=<project token> railway up --service <id> --ci`).

## Steps

1. **Local image check (optional):** start Docker Desktop, then from the fork's root: `docker build -f deploy/backend.Dockerfile -t hypeup-backend .` and `docker run --rm -p 8000:8000 -e PORT=8000 -v hypeup-data:/data hypeup-backend`; open `http://localhost:8000/docs`.
2. **Railway:** new project from the GitHub repo `tripondavid/hypeup` → it finds `railway.json` → add the volume at `/data` → set the variables → generate the domain → check `https://<service>.up.railway.app/health`.
3. **Vercel:** import `tripondavid/hypeup`, Root Directory `apps/web`, set the two variables, deploy.
4. **Connect them:** put the Vercel URL into `API_CORS_ORIGINS` and `WEB_APP_URL` on Railway.
5. **TikTok app** (developers.tiktok.com, done by the account owner): create an app, add Login Kit, register the redirect URI from the table above, add the scopes `user.info.basic`, `user.info.profile`, `user.info.stats`, `video.list`, and add our own TikTok accounts as test users while the app is unreviewed. Put the client key and secret into Railway.
6. **First real login:** sign in as `usr_inf_andrei`, call `GET /oauth/tiktok/start`, open the returned URL, approve, and check `GET /oauth/tiktok/status`.

Each step that uses the Railway, Vercel or TikTok credentials is done by, or with the explicit OK of, the account owner.

## TikTok sign-in (in the api)

| Route | Who | What |
| --- | --- | --- |
| `GET /oauth/tiktok/start` | Influencer | `{authorizeUrl}`; stores a one-time `state` (10 minutes). `503 OAUTH_NOT_CONFIGURED` without the TikTok variables |
| `GET /oauth/tiktok/callback` | Browser, from TikTok | Checks the state, exchanges the code on the server, reads the profile, stores the tokens, updates the influencer's handle and followers, redirects to `WEB_APP_URL/influencer?tiktok=connected` or `?tiktok=error&reason=...` |
| `GET /oauth/tiktok/status` | Influencer | Username, followers, likes, video count, connected time. Never returns tokens |
| `DELETE /oauth/tiktok` | Influencer | Forgets the connection and its tokens |

With `METRICS_SOURCE=tiktok`, the views rule reads the post's real views through the influencer's connected account (access tokens are refreshed automatically; TikTok rotates the refresh token every time, and the new one is stored).

[2026-12-12 15:58] [@david] Built in the fork's web app: a **TikTok account** panel on the influencer's Events page (TikTok profiles only) with Connect / Disconnect, the connected username and followers, and messages for every `?tiktok=` result (connected, cancelled, expired link, already connected elsewhere, TikTok error). Offline mode says connecting needs the live server. Tested locally with a fake connection; a real one needs the TikTok app keys and the deployed https callback. On `main` this belongs to Dorian's lane.

**To verify on the first real login** (TikTok's docs blocked automated reading of these pages): the token endpoint URL and form fields (`tiktok.TOKEN_URL`), whether PKCE is required for web, and whether `video/list` returns `view_count`, `like_count`, `comment_count` (`tiktok.VIDEO_FIELDS`). All are in one file, `apps/api/hypeup_api/tiktok.py`.

## Known limits

- Tokens are stored unencrypted in SQLite on the volume. Before real users: encrypt them, or move to a managed database.
- One container means no horizontal scaling; fine for the demo.
- A Railway redeploy briefly stops the service, because only one deployment can mount the volume at a time.
- Railway marks config-as-code (`railway.json`) as deprecated from 2027-01-01; it works until then.
- Demo logins (no passwords) on a public URL let anyone act as any seeded account. Acceptable for a judged demo with fake data only; real sign-in comes before real users.

## Sign-in with Clerk

> [2026-12-12 16:54] [@david] Built in the fork: brands and influencers create accounts and sign in with Clerk (email + password; Google and TikTok can be switched on in Clerk). One-click demo accounts stay for localhost and offline mode only, once Clerk is configured.

**Live** [2026-12-12 17:24] [@david]: Clerk development instance `equipped-spaniel-2324` on `https://hypeup-woad.vercel.app` (keys in Vercel); Railway backend has `CLERK_PUBLISHABLE_KEY` and `DEMO_LOGIN=false` (`/auth/config` → `{"clerk": true, "demoLogin": false}`; demo logins and forged tokens refused). Clerk Core 3 note: use `<Show when="signed-in|signed-out">`; `<SignedIn>`/`<SignedOut>` throw at build time.

**How it works.** The web app shows Clerk's sign-up / sign-in windows. After the first sign-in the person picks brand or influencer once (or it's taken from the card they signed up from), and the api creates their HypeUp account (`POST /auth/onboard`); influencers start with an empty profile (handle and numbers from connecting TikTok, tags from HypeUp). Every api call carries Clerk's short-lived session token; the api checks it against Clerk's public keys (no Clerk secret on the backend). `GET /auth/config` says what's available.

**Setup (account owner):** create a free Clerk application (Hobby, no card) with **Email + password** on; optionally Google and TikTok (TikTok needs our TikTok app's key and secret). Then:

| Where | Variable | Value |
| --- | --- | --- |
| Vercel | `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | `pk_test_...` from Clerk → API keys |
| Vercel | `CLERK_SECRET_KEY` | `sk_test_...` (server side only; never in the browser or git) |
| Railway | `CLERK_PUBLISHABLE_KEY` | same `pk_test_...` |
| Railway | `DEMO_LOGIN` | `false` (no one-click accounts on the public site) |
| Railway | `CLERK_AUTHORIZED_PARTIES` | optional; defaults to `API_CORS_ORIGINS` |

Locally: put `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` and `CLERK_SECRET_KEY` in the fork's `.env` to try Clerk next to the demo accounts.

**Limits:** Clerk's free plan allows up to 3 social sign-in methods and 50,000 monthly retained users. TikTok does not give apps the user's email, and TikTok sign-in doesn't work on localhost.

## Hardening (public deployment)

> [2026-12-12 17:43] [@david] Added after a security review of the public setup.

| Setting (Railway) | Value | Effect |
| --- | --- | --- |
| `DEMO_LOGIN` | `false` | No one-click demo accounts; old demo tokens refused |
| `PUBLIC_DOCS` | unset | `/docs`, `/redoc`, `/openapi.json` hidden whenever demo login is off (`true` to show them) |
| `MAX_VIDEO_MB` | `30` | Largest video or footage upload |
| `MAX_STORAGE_MB` | `400` | All uploads together (the trial volume is 0.5 GB); beyond it uploads get `507 STORAGE_FULL` |
| `UPLOADS_PER_DAY` | `20` | Videos + footage per account per 24 h (`429 RATE_LIMITED`) |
| `EVENTS_PER_DAY` | `5` | New events per brand per 24 h |

**Also needed (account owner):** in Clerk → Configure → Restrictions, make sign-up **invitation-only** or allowlist the team's emails, so strangers can't create accounts. **Still open before real users:** encrypted TikTok tokens, real rate limiting, an account-deletion route, private storage with expiring links for uploads.

> [2026-12-13 07:00] [@david] **Public demo for the jury (2026-12-13):** `DEMO_LOGIN=true` (one-click demo accounts and a "Judging HypeUp?" guide on the landing page), `SYNTHETIC_DEMO=true` (fictional brands and creators, ids starting with `syn`), `PUBLIC_DOCS=false`, `MOCK_AI=false`. Risk: anyone with the link can trigger paid AI calls through the demo accounts (20 uploads a day per account, no overall cap yet). Afterwards: `DEMO_LOGIN=false`, and rotate the Gemini and Deepgram keys (they are readable by anyone with access to the Railway workspace). TikTok and YouTube connections only work for sandbox target users / Google test users.
