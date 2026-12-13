# Fixtures

> [2026-12-12 13:35] [@david] Shared demo data, valid against `contracts/schemas.py`. Demo brand: the made-up **VOLT** energy drink at the fictional **Sunwave Festival 2026** (team-plan default; no real brand or event).

Two kinds of files:

| Files | Used by | Meaning |
| --- | --- | --- |
| `users.json`, `influencers.json`, `campaigns.json`, `ledger.json` | api seed (`apps/api`), web mock | The state before the demo starts: 2 brands, 6 influencers, one open event with €300 held (`LOCK`). |
| `example-*.json` | web mock only | One example of each later state: an accepted offer, a verified and paid submission, its scorecard (€100 → €90 to the influencer, €10 fee), the ledger after the payout, footage and three clips. The api creates these during the demo; it does not seed them. |

[2026-12-12 13:54] [@david] `post-metrics.json`: cached numbers for three demo posts, read by the api's views re-check (each read returns the next snapshot). The seeded event now requires 5,000 views (`minViews`) when a public post is given; videos without a post skip that rule.

Sign in as `usr_brand_volt` (brand that owns the event), `usr_brand_nordic` (a brand without events, to test ownership) or any `usr_inf_*` influencer.

Media paths start with `/media/demo/`: unzip `docs/pillar-1/stage-rehearsal.zip` into `uploads/demo/` (the api serves `uploads/` at `/media`). Avatars and `frame-5s.jpg` do not exist yet; the web app should show a placeholder. The example clips point to the rehearsal clips, whose files may not be vertical yet.

`contracts/mock-audit.json` still uses the earlier example competitor; `example-scorecards.json` is the same scorecard rebranded to VOLT. Change both when the team confirms the demo brand.

Change a fixture: edit it, then check it loads (`PYTHONPATH=. python3 -c "..."` with the matching model in `schemas.py`), and tell the web lane.
