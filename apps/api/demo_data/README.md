# Simulated demo data

> [2026-12-13 03:45] [@dorianpop1512@gmail.com] Four months of **simulated** marketplace activity in its own database, `hypeup-demo.db`, so the brand, creator and team dashboards have something to show. The normal `hypeup.db` is never touched. No amount, creator or result here is real: never present it as market data.

## Build it and switch

> [2026-12-13 03:45] [@dorianpop1512@gmail.com] From the repo root. Dates are relative to the moment it is built, so rebuild shortly before a demo (with the demo api stopped).

```sh
PYTHONPATH=.:apps/api python3 -m hypeup_api.demo_data     # Windows: PYTHONPATH=".;apps/api"
DATABASE_URL=sqlite:///./hypeup-demo.db apps/api/run.sh   # the api on the demo data
```

> [2026-12-13 03:45] [@dorianpop1512@gmail.com] Start the web app with `NEXT_PUBLIC_DATA_LABEL="Simulated data"` to show that label on every page. Without `DATABASE_URL` the api is back on the normal database.

## What is in it

> [2026-12-13 04:12] [@dorianpop1512@gmail.com] 20 brands, 198 creators, 74 events, about 1,000 offers and 990 videos. Eight of the brands and 48 creators form a tech niche, so the price tips have something to compare with; its offers start from the published typical offer for each creator size. VOLT has six finished events and four live ones, each with one problem to notice: **Winter Opening** gets too few videos, **Campus Tour** has a spoken phrase most creators miss, **Night Run** has passed videos waiting for budget, **New Year Street Party** has offers nobody answered. The seeded Sunwave event stays fresh for the live demo.

| File | Used for | Source |
| :--- | :--- | :--- |
| `deals.csv`, `offers.csv`, `creators.csv` | which brand works with which creator, prices (USD, converted at a rough 0.9), answers | fictional tables from `sponsorship-pilot/generate.py`; creator prices start from [Cheerful's published rates](https://www.cheerful.ai/research/influencer-rates) (CC BY 4.0), changed |
| `video-baselines.json` | likes and comments per view, by video length | [KuaiRand](https://doi.org/10.5281/zenodo.10439422) (CC BY 4.0), aggregated from 1,544 vertical videos |

> [2026-12-13 03:45] [@dorianpop1512@gmail.com] Invented by `hypeup_api/demo_data.py`: names, festivals, dates, views, rule results and how often each rule fails. A pattern found in this data is a pattern we put there. Events, offers and payouts go through the api's own code, and `check()` verifies every budget, fee and wallet after each build.
