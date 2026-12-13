"""Synthetic demo data: fictional brands, creators, events and checked videos, so analytics and benchmarks have
something to show to the jury. Every brand, handle and number here is invented; nothing describes a real person.

    PYTHONPATH=.:apps/api python3 -m hypeup_api.synthetic           # add (skips if already there)
    PYTHONPATH=.:apps/api python3 -m hypeup_api.synthetic --remove  # take it all out again

The api also loads it at startup when SYNTHETIC_DEMO=true. All ids start with "syn", so it can be removed cleanly.
Videos reuse the demo clips in uploads/demo/, so no new media is stored. Deterministic (fixed random seed).
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import timedelta
from decimal import Decimal

from contracts.schemas import (AuditScorecard, Campaign, CampaignRules, Influencer, PostMetrics, RuleCheckResult,
                               Submission, User, emv_eur)

from . import clock, db
from .config import FIXTURES_DIR, Settings
from .store import Store

MARK = "usr_syn_brand_lumo"  # present = already loaded
BRANDS = [
    ("usr_syn_brand_lumo", "Lumo Sparkling", "LUMO", "#3aa0ff"),
    ("usr_syn_brand_stagewear", "Stagewear Co.", "STAGEWEAR", "#f47230"),
    ("usr_syn_brand_pixelbite", "PixelBite Snacks", "PIXELBITE", "#00b894"),
]
EVENTS = [  # (id, brand, title, tags, price EUR, days ago created)
    ("cmp_syn_lumo_rooftop", 0, "Lumo Rooftop Sessions", ["music", "nightlife", "lifestyle"], 80, 27),
    ("cmp_syn_lumo_cluj", 0, "Lumo at Cluj Summer Nights", ["music", "festival", "nightlife"], 100, 20),
    ("cmp_syn_stage_fashion", 1, "Stagewear Backstage Looks", ["fashion", "concerts", "lifestyle"], 120, 24),
    ("cmp_syn_stage_fest", 1, "Stagewear Festival Fits", ["fashion", "festival", "music"], 90, 12),
    ("cmp_syn_pixel_gaming", 2, "PixelBite Gaming Night", ["gaming", "food", "students"], 60, 18),
    ("cmp_syn_pixel_food", 2, "PixelBite Street Food Tour", ["food", "travel", "students"], 70, 8),
]
CREATORS = [  # handle, platform, city, tags, followers
    ("@mara.after.dark", "TIKTOK", "Bucharest", ["music", "nightlife", "festival"], 48000),
    ("@tudor.beats", "TIKTOK", "Bucharest", ["music", "concerts", "festival"], 91000),
    ("@ilinca.daily", "INSTAGRAM", "Bucharest", ["lifestyle", "fashion", "music"], 36000),
    ("@vlad.on.tour", "TIKTOK", "Cluj-Napoca", ["festival", "travel", "music"], 120000),
    ("@sonia.styles", "INSTAGRAM", "Bucharest", ["fashion", "beauty", "lifestyle"], 64000),
    ("@robert.plays", "TIKTOK", "Cluj-Napoca", ["gaming", "students", "comedy"], 27000),
    ("@dana.eats.ro", "INSTAGRAM", "Cluj-Napoca", ["food", "travel", "lifestyle"], 52000),
    ("@alex.night.cam", "TIKTOK", "Bucharest", ["nightlife", "music", "students"], 18000),
    ("@irina.frontrow", "INSTAGRAM", "Cluj-Napoca", ["concerts", "fashion", "festival"], 74000),
    ("@cosmin.snacks", "TIKTOK", "Bucharest", ["food", "gaming", "comedy"], 33000),
    ("@bianca.wanders", "INSTAGRAM", "Bucharest", ["travel", "food", "fashion"], 58000),
    ("@paul.livesets", "TIKTOK", "Cluj-Napoca", ["music", "nightlife", "concerts"], 41000),
    ("@elena.fitfest", "INSTAGRAM", "Cluj-Napoca", ["fitness", "festival", "lifestyle"], 29000),
    ("@luca.campus", "TIKTOK", "Bucharest", ["students", "gaming", "food"], 22000),
]
FAILS = [("hashtags", "Required Hashtags", "Missing {tag}"), ("brand_mentions", "Brand Verbal Mention", "Mentioned '{brand}' 0x"),
         ("disclosure", "Campaign Disclosure", "No #ad or paid-partnership label"),
         ("logo_visibility", "Logo Visibility", "Logo on screen 0.4% of the frame (needs 1.5%)")]
CLIPS = ["/media/demo/highlight-1.mp4", "/media/demo/highlight-2.mp4", "/media/demo/highlight-3.mp4"]


def _logo(settings: Settings, name: str, color: str) -> str:
    """A plain text logo (SVG), so fictional brands don't borrow anyone's artwork."""
    folder = settings.uploads_dir / "logos"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"syn_{name.lower()}.svg"
    path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240"><rect width="240" height="240" rx="40" '
                    f'fill="{color}"/><text x="120" y="132" font-family="Arial, sans-serif" font-size="{int(300 / max(len(name), 4))}" '
                    f'font-weight="700" fill="#fff" text-anchor="middle">{name}</text></svg>', encoding="utf-8")
    return f"/media/logos/{path.name}"


def _rules(brand: str, tags: list[str]) -> CampaignRules:
    template = json.loads((FIXTURES_DIR / "campaigns.json").read_text(encoding="utf-8"))[0]["rules"]
    return CampaignRules.model_validate({**template, "targetBrandName": brand, "requiredSpokenPhrase": None,
                                         "bannedCompetitors": [], "requiredHashtags": [f"#{brand}", f"#{tags[0].capitalize()}"],
                                         "minViews": None, "minLogoAreaPct": 1.5})


def load(store: Store, settings: Settings) -> bool:
    """Adds the synthetic data once. Returns False if it was already there."""
    if store.get_user(MARK) is not None:
        return False
    rnd = random.Random(2026)
    now = clock.now()
    fee_pct = settings.platform_fee_pct

    users = [User(id=uid, role="BRAND", displayName=name) for uid, name, _, _ in BRANDS]
    logos = {uid: _logo(settings, short, color) for uid, _, short, color in BRANDS}
    influencers = []
    for n, (handle, platform, city, tags, followers) in enumerate(CREATORS, start=1):
        uid = f"usr_syn_creator_{n:02d}"
        users.append(User(id=uid, role="INFLUENCER", displayName=handle.strip("@").split(".")[0].capitalize()))
        influencers.append(Influencer(id=f"inf_syn_{n:02d}", userId=uid, handle=handle, platform=platform, zone=city,
                                      tags=tags, followers=followers, avgViews=int(followers * rnd.uniform(0.35, 0.9)),
                                      engagementRatio=round(rnd.uniform(0.04, 0.11), 3), avatarUrl="", walletBalanceEur=0))
    campaigns, ledger_rows, videos, cards = [], [], [], []
    wallets: dict[str, int] = {}
    for cid, b, title, tags, price, ago in EVENTS:
        brand_id, brand_name, short, _ = BRANDS[b]
        created = now - timedelta(days=ago, hours=rnd.randint(0, 12))
        max_videos = 14
        budget = max_videos * price * 100
        spent = 0
        candidates = [i for i in influencers if set(i.tags) & set(tags)] or influencers
        for k in range(rnd.randint(8, 12)):
            inf = rnd.choice(candidates)
            at = created + timedelta(hours=rnd.uniform(2, max(3, (ago - 1) * 24)))
            sid = f"sub_syn_{cid[8:]}_{k:02d}"
            roll = rnd.random()
            outcome = "PAID" if roll < 0.55 and spent + price * 100 <= budget else "REJECTED" if roll < 0.88 else "NEEDS_REVIEW"
            views = int(inf.followers * rnd.uniform(0.25, 1.4))
            likes, comments = int(views * rnd.uniform(0.04, 0.09)), int(views * rnd.uniform(0.002, 0.006))
            metrics = PostMetrics(views=views, likes=likes, comments=comments, durationSec=round(rnd.uniform(12, 40), 1),
                                  engagementRatio=round((likes + comments) / views, 4), fraudSuspected=False,
                                  measuredAt=at + timedelta(days=2))
            caption = f"{title}! #{short} #{tags[0].capitalize()}" + (" #ad" if outcome != "REJECTED" or rnd.random() < .5 else "")
            checks = [RuleCheckResult(ruleKey=key, label=label, result="PASSED", evidence="Synthetic demo check")
                      for key, label in [("metrics_views", "Minimum Views & Anti-Fraud Ratio"), ("spoken_phrase", "Spoken Phrase"),
                                         ("logo_visibility", "Logo Visibility"), ("brand_mentions", "Brand Verbal Mention"),
                                         ("sentiment", "Sentiment"), ("disclosure", "Campaign Disclosure"),
                                         ("brand_safety", "Brand Safety"), ("duration", "Video Duration"),
                                         ("hashtags", "Required Hashtags")]]
            if outcome == "REJECTED":
                key, label, why = rnd.choice(FAILS)
                checks = [c if c.ruleKey != key else RuleCheckResult(ruleKey=key, label=label, result="FAILED",
                          evidence=why.format(tag=f"#{short}", brand=brand_name)) for c in checks]
            if outcome == "NEEDS_REVIEW":
                checks = [c if c.ruleKey != "logo_visibility" else RuleCheckResult(
                    ruleKey="logo_visibility", label="Logo Visibility", result="ERROR", evidence="Frames couldn't be read") for c in checks]
            gross = price * 100 if outcome == "PAID" else 0
            fee = int(round(gross * fee_pct / 100))
            card = AuditScorecard(
                submissionId=sid, campaignId=cid, influencerId=inf.id, influencerHandle=inf.handle, platform=inf.platform,
                videoUrl=rnd.choice(CLIPS), caption=caption,
                status="VERIFIED" if outcome == "PAID" else outcome, pipelineMode="TRANSCRIPT_TARGETED", metrics=metrics,
                transcript=f"{brand_name} la {title.split(' ', 1)[1]}, seara asta e altfel!", sentiment="POSITIVE",
                ruleChecks=checks, auditedFrames=[], avgLogoAreaPct=round(rnd.uniform(0.4, 6.0), 2),
                emvEur=emv_eur(inf.platform, views, likes, comments), payoutGrossEur=db.eur(gross),
                feeEur=db.eur(fee), payoutReleasedEur=db.eur(gross - fee),
                auditCostUsd=round(rnd.uniform(0.0035, 0.0085), 4), latencyMs=rnd.randint(3800, 9200),
                auditedAt=at + timedelta(seconds=10))
            videos.append((Submission(id=sid, campaignId=cid, influencerId=inf.id, platform=inf.platform,
                                      videoUrl=card.videoUrl, caption=caption, submittedAt=at, status=card.status),
                           price * 100, "PAID" if outcome == "PAID" else None))
            cards.append(card)
            if outcome == "PAID":
                spent += gross
                stamp = clock.iso(at + timedelta(seconds=12))
                ledger_rows += [(f"led_{sid}_rel", cid, sid, inf.id, "RELEASE", gross - fee, stamp),
                                (f"led_{sid}_fee", cid, sid, None, "FEE", fee, stamp)]
                wallets[inf.id] = wallets.get(inf.id, 0) + gross - fee
        ledger_rows.append((f"led_{cid}_lock", cid, None, None, "LOCK", budget, clock.iso(created)))
        campaigns.append(Campaign(
            id=cid, brandId=brand_id, orgName=brand_name, logoUrl=logos[brand_id], title=title,
            description=f"Synthetic demo event by {brand_name} (fictional brand). Film the moment, tag the brand, get paid when the video passes.",
            websiteUrl="https://example.com", tags=tags, status="OPEN", budgetEur=db.eur(budget),
            escrowRemainingEur=db.eur(budget - spent), maxVideos=max_videos, maxVideosPerInfluencer=3,
            payoutPerVideoEur=Decimal(price), rules=_rules(short, tags), createdAt=created, endsAt=now + timedelta(days=14)))

    influencers = [i.model_copy(update={"walletBalanceEur": db.eur(wallets.get(i.id, 0))}) for i in influencers]
    with store.conn() as c, db.transaction(c):
        c.executemany("INSERT INTO users VALUES (?, ?, ?, ?, ?)", [(u.id, u.role, u.displayName, u.email, u.avatarUrl) for u in users])
        c.executemany("INSERT INTO influencers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      [(i.id, i.userId, i.handle, i.platform, i.zone, db.dumps(i.tags), i.followers, i.avgViews,
                        i.engagementRatio, i.avatarUrl, db.cents(i.walletBalanceEur)) for i in influencers])
        for k in campaigns:
            store._insert_campaign(c, k)
        for sub, price_cents, payout in videos:
            c.execute("INSERT INTO submissions (id, campaign_id, influencer_id, offer_id, platform, video_url, post_url, caption, "
                      "submitted_at, status, metrics_deadline, payout_status, price_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (sub.id, sub.campaignId, sub.influencerId, None, sub.platform, sub.videoUrl, None, sub.caption,
                       sub.model_dump(mode="json")["submittedAt"], sub.status, None, payout, price_cents))
        c.executemany("INSERT INTO scorecards VALUES (?, ?)", [(card.submissionId, card.model_dump_json()) for card in cards])
        c.executemany("INSERT INTO ledger_entries VALUES (?, ?, ?, ?, ?, ?, ?)", ledger_rows)
    return True


def remove(store: Store) -> int:
    """Deletes every synthetic row (ids starting with syn). Returns how many submissions were removed."""
    with store.conn() as c, db.transaction(c):
        n = c.execute("SELECT COUNT(*) FROM submissions WHERE id LIKE 'sub_syn_%'").fetchone()[0]
        c.execute("DELETE FROM scorecards WHERE submission_id LIKE 'sub_syn_%'")
        c.execute("DELETE FROM ledger_entries WHERE campaign_id LIKE 'cmp_syn_%'")
        c.execute("DELETE FROM submissions WHERE id LIKE 'sub_syn_%'")
        for table in ("offers", "clips", "footage"):
            c.execute(f"DELETE FROM {table} WHERE campaign_id LIKE 'cmp_syn_%'")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for extra in ("campaign_rules",):
            if extra in tables:
                c.execute(f"DELETE FROM {extra} WHERE campaign_id LIKE 'cmp_syn_%'")
        c.execute("DELETE FROM campaigns WHERE id LIKE 'cmp_syn_%'")
        c.execute("DELETE FROM influencers WHERE id LIKE 'inf_syn_%'")
        c.execute("DELETE FROM users WHERE id LIKE 'usr_syn_%'")
    return n


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Add or remove HypeUp's synthetic demo data.")
    parser.add_argument("--remove", action="store_true", help="delete every synthetic row")
    args = parser.parse_args()
    settings = Settings()
    store = Store(settings.database_path)
    if args.remove:
        print(f"Removed synthetic data ({remove(store)} videos).")
    else:
        print("Added synthetic demo data." if load(store, settings) else "Synthetic demo data is already there.")
