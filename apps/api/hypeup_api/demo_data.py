"""Build hypeup-demo.db: four months of SIMULATED marketplace activity, so every dashboard has something to show.

From the repo root:  PYTHONPATH=.:apps/api python3 -m hypeup_api.demo_data
Then start the api with DATABASE_URL=sqlite:///./hypeup-demo.db (apps/api/demo_data/README.md).

It replays events, offers, videos and payouts in time order through the api's own code (send_offer, settle,
close_campaign), so budgets, fees and wallets follow the real rules. Prices, answers and creators come from
apps/api/demo_data/*.csv; likes and comments follow the KuaiRand ranges. Dates, names, rule results and views are
invented. Nothing here describes a real brand, creator or market.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from contracts.schemas import (AuditedFrame, AuditScorecard, Campaign, CampaignRules, EventClip, Footage, Influencer,
                               LogoDetection, PostMetrics, RuleCheckResult, Submission, User, decide_status, emv_eur)

from . import clock, db, offers, payouts, store as store_module
from .config import FIXTURES_DIR, REPO_ROOT, Settings
from .errors import ApiError
from .metrics import metrics_rule
from .prices import MARKET
from .seed import seed
from .store import Store

DATA = REPO_ROOT / "apps" / "api" / "demo_data"
PILOT = REPO_ROOT.parent / "creative-pilot"  # VOLT demo clips, next to the repo; optional
MARKER = 20261213  # PRAGMA user_version of a database this script made: it never overwrites any other file
EUR_PER_USD = 0.9  # rough fixed rate, only to give the dataset's dollar prices a euro scale
DAYS = 116  # the analytics timeline shows at most 120 days

# dataset sponsor -> (account id, name, event tags, colour). All names are made up, except the two seeded demo brands.
BRANDS = {
    "sim-beverages-5": ("usr_brand_volt", "VOLT Energy", ["music", "festival", "nightlife"], "#e2c400"),
    "sim-beverages-6": ("usr_brand_volt", "VOLT Energy", ["music", "festival", "nightlife"], "#e2c400"),
    "sim-food-7": ("usr_brand_nordic", "Nordic Brew Coffee", ["food", "lifestyle", "festival"], "#6b4a35"),
    "sim-telecom-3": ("usr_brand_sim_zorelo", "Zorelo Mobile", ["tech", "music", "students"], "#4b4fd8"),
    "sim-mobility-1": ("usr_brand_sim_vireli", "Vireli Rides", ["nightlife", "concerts", "travel"], "#0c8f7a"),
    "sim-mobility-6": ("usr_brand_sim_kivano", "Kivano Bikes", ["fitness", "lifestyle", "festival"], "#d2622a"),
    "sim-fashion-5": ("usr_brand_sim_mirato", "Mirato Wear", ["fashion", "lifestyle", "music"], "#b23a6f"),
    "sim-fashion-7": ("usr_brand_sim_brunari", "Casa Brunari", ["fashion", "beauty", "nightlife"], "#7d3fa8"),
    "sim-fashion-1": ("usr_brand_sim_talvo", "Talvo Denim", ["fashion", "concerts", "students"], "#2d5f93"),
    "sim-payments-3": ("usr_brand_sim_paylumo", "Paylumo", ["festival", "tech", "food"], "#157a4a"),
    "sim-payments-0": ("usr_brand_sim_orbela", "Orbela Pay", ["tech", "travel", "concerts"], "#1f7fb5"),
    "sim-payments-4": ("usr_brand_sim_kesto", "Kesto Card", ["students", "comedy", "gaming"], "#a8432f"),
    "sim-food-5": ("usr_brand_sim_tostello", "Tostello Snacks", ["food", "comedy", "festival"], "#c98a12"),
}
# The tech niche: made-up brands that only run tech events, so niche prices have something to average. sponsor ->
# (account id, name, event tags, colour), and how much each pays compared with the usual offer.
TECH_BRANDS = {
    "tech-0": (("usr_brand_sim_lumaro", "Lumaro Phones", ["tech", "lifestyle"], "#3557d6"), 1.25),
    "tech-1": (("usr_brand_sim_kubrilo", "Kubrilo Laptops", ["tech", "students"], "#55606e"), 1.1),
    "tech-2": (("usr_brand_sim_sonaro", "Sonaro Audio", ["tech", "music"], "#c2447a"), 1.0),
    "tech-3": (("usr_brand_sim_piksaro", "Piksaro Games", ["tech", "gaming"], "#6a3fc4"), .9),
    "tech-4": (("usr_brand_sim_orbitelo", "Orbitelo Watches", ["tech", "fitness"], "#1c8c8c"), 1.05),
    "tech-5": (("usr_brand_sim_nuvaro", "Nuvaro Cloud", ["tech", "students"], "#2a86c9"), .8),
    "tech-6": (("usr_brand_sim_clipsora", "Clipsora App", ["tech", "comedy"], "#d9632b"), .85),
    "tech-7": (("usr_brand_sim_drovelo", "Drovelo Drones", ["tech", "travel"], "#4d7a2f"), 1.15),
}
TECH_PLACES = [("Circuit Fair", "Bucharest"), ("Nodul Digital", "Cluj-Napoca"), ("Pixel Arena", "Iași"),
               ("Byte Garden", "Timișoara"), ("Noaptea Roboților", "Brașov")]
TECH_EVENTS, TECH_CREATORS = 4, 48  # events per brand; creators in all
# Share of creators per size, with the published quarter, middle and three-quarter asks, in dollars (prices.MARKET has the offers).
TECH_SIZES = [(38, 250, 450, 850), (38, 350, 500, 1300), (19, 500, 1500, 3000), (5, 2375, 4250, 10125)]
FESTIVALS = [("Valea Luminii", "Brașov"), ("Cobalt Nights", "Bucharest"), ("Turnul Vechi Live", "Sibiu"),
             ("Delta Echo Weekend", "Tulcea"), ("Pod de Piatră Sessions", "Iași"), ("Arcada Urban Fest", "Timișoara"),
             ("Faleza Sound", "Constanța"), ("Fabrica Neon", "Cluj-Napoca"), ("Câmpia Beats", "Arad"),
             ("Stradal 27", "Oradea")]
NICHES = {"food": ["food", "lifestyle"], "comedy": ["comedy", "students"], "music": ["music", "concerts"],
          "lifestyle": ["lifestyle", "fashion"], "dance": ["nightlife", "music"]}
EXTRA_TAGS = ["festival", "travel", "tech", "gaming", "beauty", "fitness", "nightlife", "family"]
WORDS = {"food": "pofta", "comedy": "glume", "music": "acorduri", "lifestyle": "zileleamele", "dance": "pasidenoapte"}
FIRST = ("Ilinca Matei Sorina Tudor Daria Horia Anca Rares Bianca Luca Mira Dragos Teodora Victor Ioana Petru Crina Sebi Alma "
         "Codrin Nora Silviu Iris Emil Larisa Paul Delia Mihnea Oana Filip Sabina Toma Ruxandra Vlad Irina Cezar Adela Mircea "
         "Simona Radu").split()
# What usually goes wrong with a rejected video. Invented weights: caption slips are common, unsafe content is rare.
FAILS = {"hashtags": 36, "disclosure": 20, "spoken_phrase": 18, "logo_visibility": 14, "duration": 6, "sentiment": 4,
         "brand_safety": 2}
LABELS = {"spoken_phrase": "Required Spoken Phrase", "logo_visibility": "Logo / Product Placement",
          "brand_mentions": "Brand Verbal Mention", "sentiment": "No Negative Sentiment", "disclosure": "Campaign Disclosure",
          "brand_safety": "No Competitors / Hate Speech", "duration": "Clip Duration", "hashtags": "Required Hashtags"}

# The four live VOLT events, each with one problem a brand should notice. Days are relative to today.
STORIES = [
    dict(title="VOLT Winter Opening", city="Brașov", start=-12, end=5, story="behind", max_videos=24, price=90, offers=4, open_calls=2),
    dict(title="VOLT Campus Tour", city="Iași", start=-16, end=8, story="strict_rule", max_videos=30, price=80, offers=7, open_calls=13),
    dict(title="VOLT Night Run", city="Bucharest", start=-14, end=9, story="out_of_budget", max_videos=8, price=70, offers=0, open_calls=12),
    dict(title="VOLT New Year Street Party", city="Cluj-Napoca", start=-7, end=18, story="unanswered", max_videos=30, price=100, offers=8, open_calls=3),
]


def _rows(name: str) -> list[dict]:
    with (DATA / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _round5(value: float) -> int:
    return max(5, 5 * round(value / 5))


class Demo:
    def __init__(self, store: Store, settings: Settings, now: datetime, rng: random.Random, clips: list[dict]):
        self.store, self.settings, self.now, self.rng = store, settings, now, rng
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))
        self.volt_clips = clips
        self.baselines = json.loads((DATA / "video-baselines.json").read_text(encoding="utf-8"))
        self.actions: list = []  # (when, order, function); run in time order, and nothing after `now` happens
        self.people: dict[str, Influencer] = {}
        self.skipped = Counter()

    def at(self, when: datetime, action) -> None:
        self.actions.append((when.replace(microsecond=0), len(self.actions), action))

    def run(self) -> None:
        for when, _, action in sorted(self.actions, key=lambda a: a[:2]):
            if when > self.now:
                break
            clock.now = lambda when=when: when
            action()

    # ---- accounts
    def accounts(self, rows: list[dict], volt_creators: list[str]) -> None:
        """The six seeded creators take the place of the dataset creators who worked with VOLT most, so signing in as
        Andrei or Ioana shows a history too. Everyone else gets a new account."""
        rng, seeded = self.rng, {i.id: i for i in self.store.list_influencers()}
        order = ["inf_andrei_tiktok", "inf_ioana_instagram", "inf_maria_tiktok", "inf_radu_instagram", "inf_vlad_tiktok",
                 "inf_elena_tiktok"]
        users, profiles = [], []
        for creator, key in zip(volt_creators, order):
            self.people[creator] = seeded[key]
        platforms = {}
        for o in _rows("offers.csv"):
            platforms.setdefault(o["creatorId"], Counter())[o["platform"]] += 1
        names = {niche: rng.sample(FIRST, len(FIRST)) for niche in WORDS}  # at most 40 creators per niche
        for row in rows:
            cid = row["creatorId"]
            if cid in self.people:
                continue
            first = names[row["niche"]].pop()
            handle = f"@{first.lower()}.{WORDS[row['niche']]}"
            followers = int(row["followers"])
            key = cid.replace("-", "_")
            users.append(User(id=f"usr_inf_{key}", role="INFLUENCER", displayName=first))
            person = Influencer(
                id=f"inf_{key}", userId=f"usr_inf_{key}", handle=handle,
                platform=platforms[cid].most_common(1)[0][0], zone=rng.choice(FESTIVALS)[1],
                tags=list(dict.fromkeys(NICHES[row["niche"]] + rng.sample(EXTRA_TAGS, 1))), followers=followers,
                avgViews=round(followers * rng.lognormvariate(math.log(0.6), 0.4)),
                engagementRatio=round(min(0.12, rng.lognormvariate(math.log(0.04), 0.45)), 3), avatarUrl="")
            profiles.append(person)
            self.people[cid] = person
        existing = {"usr_brand_volt", "usr_brand_nordic"}
        for user_id, name, _, _ in BRANDS.values():
            if user_id not in existing:
                existing.add(user_id)
                users.append(User(id=user_id, role="BRAND", displayName=name))
        self.store.seed(users, profiles, [], [])

    def tech(self, number: int) -> None:
        """The tech niche: more brands, creators, events and offers. Offers start from the published typical offer for the
        creator's size; a creator says yes when the offer reaches about two thirds of what they would ask, which is where
        published deals settle."""
        rng, users, profiles, asks = self.rng, [], [], {}
        users += [User(id=user_id, role="BRAND", displayName=name) for (user_id, name, _, _), _ in TECH_BRANDS.values()]
        sizes = rng.choices(range(len(TECH_SIZES)), [size[0] for size in TECH_SIZES], k=TECH_CREATORS)
        for i, size in enumerate(sizes):
            low, high, _, _ = MARKET[size]
            first, number_ = FIRST[i % len(FIRST)], i // len(FIRST)
            followers = round(math.exp(rng.uniform(math.log(low), math.log(high or 600_000))))
            person = Influencer(
                id=f"inf_sim_tech{i:02}", userId=f"usr_inf_sim_tech{i:02}", handle=f"@{first.lower()}.gadgeturi{number_ + 1 if number_ else ''}",
                platform=rng.choice(["TIKTOK", "TIKTOK", "INSTAGRAM"]), zone=rng.choice(TECH_PLACES)[1],
                tags=["tech", rng.choice(["gaming", "students", "lifestyle", "music", "travel", "fitness", "comedy"])], followers=followers,
                avgViews=round(followers * rng.lognormvariate(math.log(0.6), 0.4)),
                engagementRatio=round(min(0.12, rng.lognormvariate(math.log(0.04), 0.45)), 3), avatarUrl="")
            users.append(User(id=person.userId, role="INFLUENCER", displayName=first))
            profiles.append(person)
            self.people[person.id] = person
            asks[person.id] = size
        self.store.seed(users, profiles, [], [])

        for b, (sponsor, ((_, name, _, _), level)) in enumerate(TECH_BRANDS.items()):
            for i in range(TECH_EVENTS):
                number += 1
                place, city = TECH_PLACES[(b + i) % len(TECH_PLACES)]
                start = self.now + timedelta(days=-DAYS + 108 * (i + rng.uniform(.05, .95)) / TECH_EVENTS)
                end = start + timedelta(days=rng.randint(16, 28))
                if self.now - timedelta(hours=12) < end < self.now + timedelta(days=4):
                    end = self.now + timedelta(days=rng.randint(4, 9))
                rows = []
                for person in rng.sample(profiles, rng.randint(9, 14)):
                    size = asks[person.id]
                    usual = MARKET[size][2]
                    _, low, middle, high = TECH_SIZES[size]
                    offer = usual * level * rng.lognormvariate(0, .22)
                    z = rng.gauss(0, 1)
                    ask = middle * math.exp(max(-1.6, min(1.6, z)) * math.log(high / middle if z > 0 else middle / low) / .6745)
                    # Most accept around the typical offer; someone who usually asks for much more is likelier to say no.
                    yes = rng.random() < min(.95, max(.08, .7 * (offer / (.66 * ask)) ** .6))
                    status = rng.choices(["paid", "rejected", "awaiting_delivery"], [80, 12, 8])[0] if yes else "declined"
                    rows.append(dict(creatorId=person.id, brandOfferUsd=offer, agreedUsd="", status=status, videos=1))
                self.event(number, {"sponsorId": sponsor}, rows, start, end, None, f"{name.split()[0]} at {place}", city)

    # ---- one event and everything that happens in it
    def event(self, number: int, deal: dict, rows: list[dict], start: datetime, end: datetime, story: dict | None, title: str,
              city: str) -> None:
        rng = self.rng
        user_id, brand, tags, _ = BRANDS.get(deal["sponsorId"]) or TECH_BRANDS[deal["sponsorId"]][0]
        volt = user_id == "usr_brand_volt"
        word = "VOLT" if volt else brand.split()[0] if brand != "Casa Brunari" else "Brunari"
        place = title.removeprefix(f"{word} ").removeprefix("at ")
        tag = "#" + "".join(p.capitalize() for p in place.split(" · ")[0].replace("-", " ").split())
        kind = story and story["story"]
        rules = CampaignRules(
            targetBrandName=word, requiredHashtags=[f"#{word}", tag], minLogoAreaPct=1.0,
            requiredSpokenPhrase="energie fără pauză, de la primul curs până la ultimul beat" if kind == "strict_rule"
            else f"trăiește momentul cu {word}" if volt or rng.random() < .6 else None,
            minViews=rng.choice([None, None, 1000]) if not story else None, bannedCompetitors=[], minDurationSec=7, maxDurationSec=60)

        # Offers: the dataset's price and answer. It has one amount per deal; HypeUp pays per video, so bigger deals become
        # two or three videos.
        planned = []
        for row in rows[:story["offers"]] if story else rows:
            total = float(row["agreedUsd"] or row["brandOfferUsd"]) * EUR_PER_USD
            videos = row.get("videos") or (1 if total < 250 else 2 if total < 550 else 3)
            planned.append((row, _round5(total / videos), videos))
        accepted = [p for p in planned if p[0]["status"] not in ("declined", "withdrawn")]
        refused = [p for p in planned if p not in accepted]
        average = sum(p * n for _, p, n in accepted) / max(1, sum(n for _, _, n in accepted))
        price = story["price"] if story else max(40, _round5(average * rng.uniform(.45, .75)))  # an open call pays less
        open_calls = story["open_calls"] if story else rng.randint(2, 6)
        needed = sum(p * n for _, p, n in accepted) + .5 * sum(p * n for _, p, n in refused) + open_calls * price
        max_videos = story["max_videos"] if story else math.ceil(needed * rng.uniform(1.02, 1.2) / price)
        campaign = Campaign(
            id=f"cmp_sim_{number:02}", brandId=user_id, orgName=brand,
            logoUrl="/media/demo/volt.png" if volt else f"/media/demo/simulated/{user_id}.svg", title=title,
            description=f"Simulated demo event in {city}. Film your best moment with {word} in frame and tag us.",
            websiteUrl="https://example.com/simulated", targetAudience="18-30, Romania", tags=tags, status="OPEN",
            budgetEur=Decimal(max_videos * price), escrowRemainingEur=Decimal(max_videos * price), maxVideos=max_videos,
            maxVideosPerInfluencer=min(2, max_videos), payoutPerVideoEur=Decimal(price), rules=rules, createdAt=start, endsAt=end)
        self.at(start, lambda: self.store.insert_campaign(campaign))
        self.at(end, lambda: self.store.close_campaign(campaign.id))
        if volt or number % 2:
            self.at(start + (min(end, self.now) - start) * .3, lambda: self.recording(campaign))

        length = (end - start).total_seconds()
        latest = end - timedelta(hours=2)
        owner = User(id=user_id, role="BRAND", displayName=brand)
        for i, (row, per_video, videos) in enumerate(planned):
            person, sent = self.people[row["creatorId"]], {}
            send_at = start + timedelta(seconds=length * rng.uniform(.01, .22))
            answer_at = send_at + timedelta(hours=rng.triangular(2, 96, 14))

            def send(person=person, per_video=per_video, videos=videos, sent=sent):
                try:
                    sent["offer"] = offers.send_offer(offers.NewOffer(
                        campaignId=campaign.id, influencerId=person.id, offeredPayoutEur=Decimal(per_video), videoCount=videos,
                        message=f"Hi {person.handle}, we would love to have you at {place}."), owner, self.store).id
                except ApiError as error:
                    if error.code != "BUDGET_EXHAUSTED":
                        raise
                    self.skipped["offers over budget"] += 1

            def answer(status, person=person, sent=sent):
                if "offer" not in sent:
                    return
                creator = User(id=person.userId, role="INFLUENCER", displayName=person.handle)
                if status == "declined":
                    offers.decline_offer(sent["offer"], self.request, creator, self.store)
                elif status == "withdrawn":
                    offers.withdraw_offer(sent["offer"], self.request, owner, self.store)
                else:
                    offers.accept_offer(sent["offer"], creator, self.store)

            self.at(send_at, send)
            if (kind == "unanswered" and i >= 2) or (not story and rng.random() < .05):
                continue  # this creator never replies: the money stays reserved until the event ends
            if answer_at >= latest:
                continue
            status = row["status"] if not story else "paid"
            self.at(answer_at, lambda status=status, answer=answer: answer(status))
            if status in ("declined", "withdrawn", "awaiting_delivery"):
                continue
            for _ in range(videos):
                film_at = answer_at + timedelta(seconds=(latest - answer_at).total_seconds() * rng.uniform(.05, .85))
                fails = status == "rejected" or rng.random() < (.6 if kind == "strict_rule" else .16)
                self.video(campaign, person, film_at, fails, kind, sent)
                if fails and status != "rejected" and rng.random() < .8:  # fixes it and sends it again
                    self.video(campaign, person, film_at + timedelta(hours=rng.uniform(3, 30)), False, kind, sent)

        # Open call: creators who share a topic with the event and have no offer in it.
        busy = {self.people[row["creatorId"]].id for row, _, _ in planned}
        fitting = [p for p in self.people.values() if p.id not in busy and set(p.tags) & set(tags)]
        for i, person in enumerate(rng.sample(fitting, open_calls)):
            until = min(latest, self.now) if story else latest
            when = start + (until - start) * rng.uniform(.12, .97)
            fails = rng.random() < {"strict_rule": .6, "out_of_budget": 0, None: .34}.get(kind, .3)
            status = "NEEDS_REVIEW" if i == 0 and end > self.now and kind in (None, "behind") else None
            self.video(campaign, person, when, fails, kind, None, status)

    def recording(self, campaign: Campaign) -> None:
        """The demo recording and its three highlight clips (contracts/fixtures), attached to this event."""
        source = json.loads((FIXTURES_DIR / "example-footage.json").read_text(encoding="utf-8"))[0]
        footage = Footage.model_validate({**source, "id": f"ftg_{campaign.id}", "campaignId": campaign.id,
                                          "uploadedAt": clock.iso(clock.now())})
        self.store.insert_footage(footage)
        for n, clip in enumerate(json.loads((FIXTURES_DIR / "example-clips.json").read_text(encoding="utf-8")), 1):
            self.store.insert_clip(EventClip.model_validate({**clip, "id": f"clp_{campaign.id}_{n}", "campaignId": campaign.id,
                                                             "footageId": footage.id}))

    # ---- one video: sent, checked and (if it passed) paid
    def video(self, campaign: Campaign, person: Influencer, when: datetime, fails: bool, kind: str | None, sent: dict | None,
              status: str | None = None) -> None:
        rng, rules = self.rng, campaign.rules
        if when >= campaign.endsAt:
            return
        volt = campaign.brandId == "usr_brand_volt" and bool(self.volt_clips)
        bad = None
        if fails:
            weights = {k: w for k, w in FAILS.items() if (k != "spoken_phrase" or rules.requiredSpokenPhrase) and (k != "duration" or volt)}
            bad = "spoken_phrase" if kind == "strict_rule" and rng.random() < .85 else rng.choices(list(weights), list(weights.values()))[0]
        if volt:  # the 5-second scene is the only clip below the 7-second minimum
            clip = rng.choice([c for c in self.volt_clips if (c["durationSec"] < rules.minDurationSec) == (bad == "duration")])
        else:
            clip = {"url": f"/media/demo/highlight-{rng.randint(1, 3)}.mp4", "durationSec": 12.0}
        number = len(self.actions)
        post = f"https://example.com/simulated-post/{number}" if rng.random() < .8 or rules.minViews else None
        metrics = self.metrics(person, clip["durationSec"], when) if post else PostMetrics(durationSec=clip["durationSec"], fraudSuspected=False)
        if rules.minViews and metrics.views < rules.minViews and rng.random() < .7:  # most creators who apply do reach it
            metrics = self.metrics(person, clip["durationSec"], when, floor=rules.minViews)
        caption = " ".join(filter(None, [
            rng.choice(["Ce seară!", "Nu mai vreau acasă.", "Încă o dată, vă rog.", "Asta da atmosferă.", "Cine mai vine?"]),
            rules.requiredHashtags[0], rules.requiredHashtags[1] if bad != "hashtags" else "",
            "#ad" if bad != "disclosure" else ""]))
        logo_pct = round(rng.uniform(.2, .8) if bad == "logo_visibility" else clip.get("logoPct") or rng.uniform(1.5, 9), 1)
        second, latency = rng.uniform(1, clip["durationSec"] - 1), rng.randint(4200, 14500)

        def submit() -> None:
            offer = sent.get("offer") if sent is not None else None
            if sent is not None and offer is None:
                return  # the offer did not fit the budget, so nobody filmed for it
            terms = self.store.get_offer(offer) if offer else None
            sub = Submission(id=f"sub_sim_{number:05}", campaignId=campaign.id, influencerId=person.id, offerId=offer,
                             platform=person.platform, videoUrl=clip["url"], postUrl=post, caption=caption, submittedAt=when,
                             status="PENDING")
            self.store.insert_submission(sub, db.cents(terms.offeredPayoutEur if terms else campaign.payoutPerVideoEur))
            views, shown = metrics_rule(rules, metrics if post else None, post, final=True)
            checks = [views] + self.checks(rules, caption, clip["durationSec"], bad, second, logo_pct, status == "NEEDS_REVIEW")
            frames = []
            if "frame" in clip and bad != "logo_visibility":
                frames = [AuditedFrame(timestampSec=clip["frameSec"], imageUrl=clip["frame"], detections=[LogoDetection(
                    label=rules.targetBrandName, isCompetitor=False, confidence=.95, box2d=clip["box2d"], screenAreaPct=clip["logoPct"])])]
            shown = shown or metrics
            phrase = rules.requiredSpokenPhrase if bad != "spoken_phrase" else None
            payouts.settle(self.store, self.settings, AuditScorecard(
                submissionId=sub.id, campaignId=campaign.id, influencerId=person.id, influencerHandle=person.handle,
                platform=person.platform, videoUrl=sub.videoUrl, caption=caption, status=decide_status([c.result for c in checks]),
                pipelineMode="TRANSCRIPT_TARGETED", metrics=shown,
                transcript=f"(simulated) Suntem la eveniment cu {rules.targetBrandName}!" + (f" {phrase}!" if phrase else ""),
                sentiment="NEGATIVE" if bad == "sentiment" else "POSITIVE", ruleChecks=checks, auditedFrames=frames,
                avgLogoAreaPct=logo_pct, emvEur=emv_eur(person.platform, shown.views, shown.likes, shown.comments),
                payoutGrossEur=0, feeEur=0, payoutReleasedEur=0, auditCostUsd=0, latencyMs=latency, auditedAt=when))

        self.at(when, submit)

    def metrics(self, person: Influencer, seconds: float, when: datetime, floor: int = 0) -> PostMetrics:
        """Views around the creator's usual number; likes and comments from KuaiRand's ranges for this video length."""
        rng = self.rng
        band = next(b for b in self.baselines if b["minSeconds"] <= seconds < b["maxSecondsExclusive"])
        views = max(int(floor * rng.uniform(1.05, 1.8)), round(person.avgViews * rng.lognormvariate(0, .5)), 50)

        def rate(quantiles: list[float]) -> float:  # 10th, 50th and 90th percentile
            z = max(-2, min(2, rng.gauss(0, 1)))
            low, mid, high = map(math.log, quantiles)
            return math.exp(mid + z * ((high - mid) if z > 0 else (mid - low)) / 1.28155)

        likes, comments = round(views * rate(band["likesPerPlay"])), round(views * rate(band["commentsPerPlay"]))
        return PostMetrics(views=views, likes=likes, comments=comments, durationSec=seconds,
                           engagementRatio=round((likes + comments) / views, 4), fraudSuspected=False, measuredAt=when)

    @staticmethod
    def checks(rules: CampaignRules, caption: str, seconds: float, bad: str | None, second: float, logo_pct: float,
               unreadable: bool) -> list[RuleCheckResult]:
        brand, phrase = rules.targetBrandName, rules.requiredSpokenPhrase
        stamp = f"00:{second:04.1f}"
        evidence = {  # rule -> (evidence when it passed, evidence when it failed)
            "spoken_phrase": (f"Said '{phrase}' at {stamp}", f"'{phrase}' was not said"),
            "logo_visibility": (f"{brand} visible at {stamp}, {logo_pct}% of the screen",
                                f"{brand} covers {logo_pct}% of the screen, needs {rules.minLogoAreaPct}%"),
            "brand_mentions": (f"'{brand}' 1x in caption + 1x in transcript", ""),
            "sentiment": ("Positive tone", "Complains about the event and the queue"),
            "disclosure": ("Caption contains '#ad'", "No #ad or partnership disclosure in the caption"),
            "brand_safety": ("No banned competitors or unsafe content", "Offensive language in the video"),
            "duration": (f"{seconds:.1f} s (allowed {rules.minDurationSec}-{rules.maxDurationSec} s)",) * 2,
            "hashtags": (f"Caption contains {', '.join(rules.requiredHashtags)}", f"Missing {rules.requiredHashtags[1]}"),
        }
        results = []
        for key, (passed, failed) in evidence.items():
            if key == "spoken_phrase" and not phrase:
                result, text = "SKIPPED", "Not required by the brand"
            elif key == bad:
                result, text = "FAILED", failed
            elif key == "logo_visibility" and unreadable:
                result, text = "ERROR", "Could not check the logo; a person needs to look"
            else:
                result, text = "PASSED", passed
            results.append(RuleCheckResult(ruleKey=key, label=LABELS[key], result=result, evidence=text))
        return results


def media(uploads: Path) -> list[dict]:
    """Copies the VOLT pilot clips and one frame each into uploads/demo/simulated, and draws a logo per made-up brand.
    Without the pilot folder next to the repo, VOLT videos use the demo highlights too."""
    folder = uploads / "demo" / "simulated"
    folder.mkdir(parents=True, exist_ok=True)
    for user_id, name, _, colour in [*BRANDS.values(), *(brand for brand, _ in TECH_BRANDS.values())]:
        (folder / f"{user_id}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="20" fill="{colour}"/>'
            f'<text x="50" y="69" font-family="Arial,sans-serif" font-size="54" font-weight="700" text-anchor="middle" '
            f'fill="#fff">{name[0]}</text></svg>', encoding="utf-8")
    if not (PILOT / "videos.json").is_file():
        return []
    clips = []
    for v in json.loads((PILOT / "videos.json").read_text(encoding="utf-8")):
        name, (x, y, w, h) = v["videoId"], v["logoBoxXYWH"]
        shutil.copyfile(PILOT / v["file"], folder / f"{name}.mp4")
        clip = {"url": f"/media/demo/simulated/{name}.mp4", "durationSec": round(v["durationSec"], 1),
                "logoPct": round(100 * w * h / (480 * 854), 1)}
        frame, second = folder / f"{name}.jpg", v["logoStartSec"] + 1
        if not frame.is_file() and shutil.which("ffmpeg"):
            subprocess.run(["ffmpeg", "-v", "error", "-ss", str(second), "-i", str(PILOT / v["file"]), "-frames:v", "1",
                            str(frame)], check=True)
        if frame.is_file():
            clip.update(frame=f"/media/demo/simulated/{name}.jpg", frameSec=round(second, 1), box2d=(
                round(1000 * y / 854), round(1000 * x / 480), round(1000 * (y + h) / 854), round(1000 * (x + w) / 480)))
        clips.append(clip)
    return clips


def check(store: Store) -> dict:
    """Every record must load through the contracts and every cent must be accounted for. Raises on the first problem."""
    campaigns = {k.id: k for k in store.list_campaigns()}
    with store.conn() as c:
        money, fees, nets = Counter(), {}, {}
        wallets = Counter()
        for r in c.execute("SELECT * FROM ledger_entries"):
            money[r["campaign_id"], r["type"]] += r["amount_cents"]
            if r["type"] == "RELEASE":
                nets[r["submission_id"]] = r["amount_cents"]
                wallets[r["influencer_id"]] += r["amount_cents"]
            elif r["type"] == "FEE":
                fees[r["submission_id"]] = r["amount_cents"]
        subs = {r["id"]: r for r in c.execute("SELECT * FROM submissions")}
        cards = {r[0]: AuditScorecard.model_validate_json(r[1]) for r in c.execute("SELECT * FROM scorecards")}
        owed = Counter()
        for o in c.execute("SELECT o.*, (SELECT COUNT(*) FROM submissions s WHERE s.offer_id = o.id AND s.payout_status = 'PAID') "
                           "AS really_paid FROM offers o"):
            assert o["videos_paid"] == o["really_paid"], f"{o['id']}: paid videos do not match"
            if o["status"] in ("PENDING", "ACCEPTED") and campaigns[o["campaign_id"]].status == "OPEN":
                owed[o["campaign_id"]] += o["offered_cents"] * (o["video_count"] - o["videos_paid"])
        saved = {r[0]: r[1] for r in c.execute("SELECT id, wallet_cents FROM influencers")}
    for k in campaigns.values():
        left = money[k.id, "LOCK"] - money[k.id, "RELEASE"] - money[k.id, "FEE"] - money[k.id, "REFUND"]
        assert left == db.cents(k.escrowRemainingEur), f"{k.id}: the ledger does not match the money held"
        assert money[k.id, "LOCK"] == db.cents(k.budgetEur), f"{k.id}: the ledger does not match the budget"
        assert owed[k.id] == db.cents(k.committedEur), f"{k.id}: open offers do not match the money set aside"
    assert all(saved[i] == wallets[i] for i in saved), "a creator's wallet does not match their payouts"
    assert nets.keys() == fees.keys() == {s for s, r in subs.items() if r["payout_status"] == "PAID"}, "paid videos and payouts differ"
    for s, net in nets.items():
        assert net + fees[s] == subs[s]["price_cents"] and fees[s] == payouts.fee_cents(net + fees[s], Decimal(10)), f"{s}: wrong fee"
    assert cards.keys() == subs.keys() and all(cards[s].status == subs[s]["status"] for s in subs), "a video has no matching scorecard"
    return {"brands": len({k.brandId for k in campaigns.values()}), "creators": len(saved), "events": len(campaigns),
            "open events": sum(k.status == "OPEN" for k in campaigns.values()), "videos": len(subs),
            "video results": dict(Counter(r["payout_status"] or r["status"] for r in subs.values())),
            "paid out (EUR)": (sum(nets.values()) + sum(fees.values())) / 100, "platform fees (EUR)": sum(fees.values()) / 100}


def build(path: Path, settings: Settings, now: datetime | None = None, random_seed: int = 7, with_media: bool = True) -> dict:
    real_now, real_id, real_connect = clock.now, store_module.new_id, db.connect

    def quick_connect(file: Path) -> sqlite3.Connection:
        conn = real_connect(file)
        conn.execute("PRAGMA synchronous = OFF")  # a new file nobody uses yet: no need to wait for the disk each time
        return conn

    now = now or real_now()
    rng, counter = random.Random(random_seed), iter(range(1, 10**6))
    clips = media(settings.uploads_dir) if with_media else []
    store = Store(path)
    seed(store)  # the usual demo accounts and the fresh Sunwave event stay as they are
    demo = Demo(store, settings, now, rng, clips)
    db.connect = quick_connect
    store_module.new_id = offers.new_id = lambda prefix: f"{prefix}_sim{next(counter):05}"
    try:
        deals, by_deal = _rows("deals.csv"), {}
        for row in _rows("offers.csv"):
            by_deal.setdefault(row["sponsorshipId"], []).append(row)
        live = [d for d in deals if d["sponsorId"] == "sim-beverages-6"]
        past = [d for d in deals if d not in live]
        volt = Counter(o["creatorId"] for d in past if BRANDS[d["sponsorId"]][0] == "usr_brand_volt" for o in by_deal[d["sponsorshipId"]]
                       if o["status"] == "paid")
        demo.accounts(_rows("creators.csv"), [c for c, _ in volt.most_common(6)])
        titles, number = Counter(), 0
        starts = {}  # spread each brand's events over the period, in order, so "Round 2" comes after the first
        for sponsor, count in Counter(BRANDS[d["sponsorId"]][0] for d in past).items():
            span = DAYS - (34 if sponsor == "usr_brand_volt" else 8)  # VOLT's earlier events have all ended
            starts[sponsor] = iter([-DAYS + span * (i + rng.uniform(.05, .95)) / count for i in range(count)])
        for deal in past:
            number += 1
            place, city = FESTIVALS[int(deal["festivalId"][-2:])]
            brand = BRANDS[deal["sponsorId"]][1].split()[-1 if "Brunari" in BRANDS[deal["sponsorId"]][1] else 0]
            titles[brand, place] += 1
            round_ = titles[brand, place]
            start = now + timedelta(days=next(starts[BRANDS[deal["sponsorId"]][0]]))
            end = start + timedelta(days=rng.randint(16, 30))
            if now - timedelta(hours=12) < end < now + timedelta(days=4):  # don't let an event end during a demo
                end = now + timedelta(days=rng.randint(4, 9))
            demo.event(number, deal, by_deal[deal["sponsorshipId"]], start, end, None,
                       f"{brand} at {place}" + (f" · Round {round_}" if round_ > 1 else ""), city)
        for story, deal in zip(STORIES, live):
            number += 1
            rows = [r for r in by_deal[deal["sponsorshipId"]] if float(r["agreedUsd"] or r["brandOfferUsd"]) <= 320]
            demo.event(number, deal, rows, now + timedelta(days=story["start"]), now + timedelta(days=story["end"]), story,
                       story["title"], story["city"])
        demo.tech(number)
        demo.run()
    finally:
        clock.now, store_module.new_id, offers.new_id, db.connect = real_now, real_id, real_id, real_connect
    with store.conn() as c:
        c.execute("UPDATE team_users SET display_name = 'HypeUp team · simulated data'")
        c.execute(f"PRAGMA user_version = {MARKER}")
    summary = check(store)
    with store.conn() as c:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return {**summary, **demo.skipped}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the simulated demo database.")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "hypeup-demo.db")
    out = parser.parse_args().out.resolve()
    if out.exists():
        with sqlite3.connect(out) as c:
            made_here = c.execute("PRAGMA user_version").fetchone()[0] == MARKER
        c.close()
        if not made_here:
            raise SystemExit(f"{out} was not made by this script, so it stays as it is. Choose another --out.")
    building = out.with_suffix(".building.db")
    for suffix in ("", "-wal", "-shm"):
        Path(f"{building}{suffix}").unlink(missing_ok=True)
    summary = build(building, Settings())
    try:
        for suffix in ("-wal", "-shm"):
            Path(f"{out}{suffix}").unlink(missing_ok=True)
        os.replace(building, out)
    except PermissionError:
        raise SystemExit(f"{out} is in use. Stop the api that uses it and run this again.")
    print(f"Simulated demo data: {out}")
    for name, value in summary.items():
        print(f"  {name}: {value}")


if __name__ == "__main__":
    main()
