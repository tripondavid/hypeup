# Web app (SWE 1): Next.js on port 3000

> [2026-12-12 14:00] [@dorianpop1512@gmail.com] Tasks W1-W9 of `docs/team-plan.md`. Screens follow `contracts/api.md` and import their types from `contracts/types.ts`.

## Run

```sh
cd apps/web
npm install
npm run dev      # http://localhost:3000
```

`npm run check` type-checks, `npm test` tests the offline mode's money rules, `npm run build` builds for production.

## Main site with simulated marketplace data

[2026-12-13 09:12] [@dorianpop1512@gmail.com] HypeUp currently opens directly on the simulated marketplace. Prepare `hypeup-site.db` once with `PYTHONPATH=.:apps/api python -m hypeup_api.demo_data --out hypeup-site.db` from the repo root. Keep that database on persistent storage so site restarts preserve activity. The generator replaces its output file, so use a new filename if you want to prepare a fresh dataset without losing the current one.

[2026-12-13 09:12] [@dorianpop1512@gmail.com] Set `DATABASE_URL=sqlite:///./hypeup-site.db` for the API. Build and start the web app with `NEXT_PUBLIC_USE_MOCK=false`, `NEXT_PUBLIC_API_URL` set to the marketplace API, and `NEXT_PUBLIC_DATA_LABEL=Simulated data`. For local use, the repo-root `.env` can hold those settings. Dot reads the same marketplace as the dashboards. Configure its OpenRouter key on the server.

## Offline or real api

[2026-12-12 14:00] [@dorianpop1512@gmail.com] Set this in the repo-root `.env`, then restart the web app:

| Setting | What runs |
| --- | --- |
| `NEXT_PUBLIC_USE_MOCK=true`, or not set | Everything in the browser, no server or internet. Starts from `contracts/fixtures/`, plus a "VOLT Campus Kickoff" event with one video in each waiting state. |
| `NEXT_PUBLIC_USE_MOCK=false` | The api at `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`). |

[2026-12-12 14:00] [@dorianpop1512@gmail.com] Offline, caption and video length checks are real. Speech, logo and view results are samples, clips always come from the rehearsal video, and the screens say so. **Reset demo data** in the sidebar restores the start state. Each browser tab keeps its own sign-in, so the brand and the influencer can be open side by side.

## Where things are

| Path | What |
| --- | --- |
| `lib/api.ts` | The one client every screen uses, with the real implementation |
| `lib/mock.ts`, `lib/mock-seed.ts` | The offline implementation and its data |
| `lib/accounts.ts` | Accounts on the landing page. Ids must exist in `contracts/fixtures/users.json` |
| `components/` | Screens. `app/` only has routes |
| `public/demo/` | Offline media made from `docs/pillar-1/stage-rehearsal.zip`, with the clips cut to 9:16 |

[2026-12-12 15:09] [@dorianpop1512@gmail.com] Open points with the api: no route lists an influencer's own videos, so **My videos** remembers the ones sent from this browser plus the paid ones. The brand decides `NEEDS_REVIEW` videos on the video's page (`POST /submissions/{id}/review`). With the api, views are only known for the post links in `contracts/fixtures/post-metrics.json`.

[2026-12-12 15:04] [@dorianpop1512@gmail.com] For David and Cristian: what the web app expects from the api and the ai-worker is in [INTEGRATION.md](INTEGRATION.md).
