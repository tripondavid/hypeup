"""Reads and writes contract objects. Every method opens its own connection, so it is safe across threads."""
from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from contracts.schemas import (AuditScorecard, BlindOffer, Campaign, EventClip, Footage, Influencer, LedgerEntry,
                               Submission, User)

from . import clock, db


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.sweepers: list = []  # run on each sweep before events close (e.g. expired views checks); set by the app
        self.before_close: list = []  # called with a campaign id right before it closes (final views checks)
        db.init(path)

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.path)
        try:
            yield conn
        finally:
            conn.close()

    # ---- users and influencers
    @staticmethod
    def _user(r: sqlite3.Row) -> User:
        return User(id=r["id"], role=r["role"], displayName=r["display_name"], email=r["email"], avatarUrl=r["avatar_url"])

    def create_account(self, user: User, influencer: Influencer | None) -> None:
        """A signed-up account (Clerk): the user row and, for influencers, an empty profile HypeUp fills in later."""
        with self.conn() as c, db.transaction(c):
            c.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?)",
                      (user.id, user.role, user.displayName, user.email, user.avatarUrl))
            if influencer is not None:
                i = influencer
                c.execute("INSERT INTO influencers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (i.id, i.userId, i.handle, i.platform, i.zone, db.dumps(i.tags), i.followers, i.avgViews,
                           i.engagementRatio, i.avatarUrl, 0))

    def get_user(self, user_id: str) -> User | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._user(r) if r else None

    @staticmethod
    def _influencer(r: sqlite3.Row) -> Influencer:
        return Influencer(id=r["id"], userId=r["user_id"], handle=r["handle"], platform=r["platform"], zone=r["zone"],
                          tags=json.loads(r["tags"]), followers=r["followers"], avgViews=r["avg_views"],
                          engagementRatio=r["engagement_ratio"], avatarUrl=r["avatar_url"],
                          walletBalanceEur=db.eur(r["wallet_cents"]))

    def list_influencers(self, tag: str | None = None, zone: str | None = None) -> list[Influencer]:
        with self.conn() as c:
            found = [self._influencer(r) for r in c.execute("SELECT * FROM influencers ORDER BY followers DESC")]
        return [i for i in found if (not tag or tag in i.tags) and (not zone or i.zone.lower() == zone.lower())]

    def get_influencer(self, influencer_id: str) -> Influencer | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM influencers WHERE id = ?", (influencer_id,)).fetchone()
        return self._influencer(r) if r else None

    def influencers_of_user(self, user_id: str) -> list[Influencer]:
        with self.conn() as c:
            return [self._influencer(r) for r in c.execute("SELECT * FROM influencers WHERE user_id = ?", (user_id,))]

    # ---- campaigns ("events" in the UI)
    @staticmethod
    def _campaign(r: sqlite3.Row) -> Campaign:
        return Campaign(id=r["id"], brandId=r["brand_id"], orgName=r["org_name"], logoUrl=r["logo_url"], title=r["title"],
                        description=r["description"], websiteUrl=r["website_url"], targetAudience=r["target_audience"],
                        tags=json.loads(r["tags"]), status=r["status"], budgetEur=db.eur(r["budget_cents"]),
                        escrowRemainingEur=db.eur(r["escrow_remaining_cents"]), committedEur=db.eur(r["committed_cents"]),
                        maxVideos=r["max_videos"], maxVideosPerInfluencer=r["max_videos_per_influencer"],
                        payoutPerVideoEur=db.eur(r["payout_per_video_cents"]), rules=json.loads(r["rules"]),
                        createdAt=r["created_at"], endsAt=r["ends_at"])

    def list_campaigns(self, brand_id: str | None = None, status: str | None = None) -> list[Campaign]:
        sql, args = "SELECT * FROM campaigns WHERE 1=1", []
        if brand_id:
            sql, args = sql + " AND brand_id = ?", args + [brand_id]
        if status:
            sql, args = sql + " AND status = ?", args + [status]
        with self.conn() as c:
            return [self._campaign(r) for r in c.execute(sql + " ORDER BY created_at DESC", args)]

    def get_campaign(self, campaign_id: str) -> Campaign | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
        return self._campaign(r) if r else None

    def insert_campaign(self, k: Campaign) -> None:
        """New event and its LOCK row in one transaction."""
        j = k.model_dump(mode="json")
        with self.conn() as c, db.transaction(c):
            c.execute("INSERT INTO campaigns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (k.id, k.brandId, k.orgName, k.logoUrl, k.title, k.description, k.websiteUrl, k.targetAudience,
                       db.dumps(k.tags), k.status, db.cents(k.budgetEur), db.cents(k.escrowRemainingEur),
                       db.cents(k.committedEur), k.maxVideos, k.maxVideosPerInfluencer,
                       db.cents(k.payoutPerVideoEur), k.rules.model_dump_json(), j["createdAt"], j["endsAt"]))
            self._ledger(c, k.id, "LOCK", db.cents(k.budgetEur), j["createdAt"])

    def update_campaign_terms(self, campaign_id: str, max_videos: int, payout_cents: int, ends_at: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE campaigns SET max_videos = ?, payout_per_video_cents = ?, ends_at = ? WHERE id = ?",
                      (max_videos, payout_cents, ends_at, campaign_id))

    def close_campaign(self, campaign_id: str) -> str:
        """Final views checks, then declines pending offers, releases commitments, refunds what is left, sets CLOSED.
        Returns CLOSED, ALREADY_CLOSED, or BUSY when a video sent in time is still being checked (closes later)."""
        for hook in self.before_close:
            hook(campaign_id)
        with self.conn() as c, db.transaction(c):
            r = c.execute("SELECT status, escrow_remaining_cents FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
            if r is None or r["status"] == "CLOSED":
                return "ALREADY_CLOSED"
            if c.execute("SELECT 1 FROM submissions WHERE campaign_id = ? AND status IN ('PENDING', 'AUDITING')",
                         (campaign_id,)).fetchone():
                return "BUSY"
            c.execute("UPDATE offers SET status = 'DECLINED' WHERE campaign_id = ? AND status = 'PENDING'", (campaign_id,))
            c.execute("UPDATE campaigns SET committed_cents = 0, escrow_remaining_cents = 0, status = 'CLOSED' "
                      "WHERE id = ?", (campaign_id,))
            if r["escrow_remaining_cents"] > 0:
                self._ledger(c, campaign_id, "REFUND", r["escrow_remaining_cents"], clock.iso(clock.now()))
            return "CLOSED"

    def delete_campaign(self, campaign_id: str) -> tuple[str, list[str]]:
        """Removes an event and everything that belongs only to it, if nothing binding happened yet.
        Returns ("DELETED", media URLs of its files) or ("HAS_ACTIVITY", []) when videos were sent or an offer was
        accepted: those keep payment and wallet records, so the event must be closed instead."""
        with self.conn() as c, db.transaction(c):
            if c.execute("SELECT 1 FROM submissions WHERE campaign_id = ? UNION "
                         "SELECT 1 FROM offers WHERE campaign_id = ? AND status = 'ACCEPTED' UNION "
                         "SELECT 1 FROM ledger_entries WHERE campaign_id = ? AND type IN ('RELEASE', 'FEE')",
                         (campaign_id, campaign_id, campaign_id)).fetchone():
                return "HAS_ACTIVITY", []
            urls = [c.execute("SELECT logo_url FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()[0]]
            urls += [r["video_url"] for r in c.execute("SELECT video_url FROM footage WHERE campaign_id = ?", (campaign_id,))]
            urls += [json.loads(r["doc"])["clipUrl"] for r in c.execute("SELECT doc FROM clips WHERE campaign_id = ?", (campaign_id,))]
            clip_ids = [r["id"] for r in c.execute("SELECT id FROM clips WHERE campaign_id = ?", (campaign_id,))]
            footage_ids = [r["id"] for r in c.execute("SELECT id FROM footage WHERE campaign_id = ?", (campaign_id,))]
            for table in ("clips", "footage", "offers", "ledger_entries"):
                c.execute(f"DELETE FROM {table} WHERE campaign_id = ?", (campaign_id,))
            c.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))
        return "DELETED", urls + [f"clip:{i}" for i in clip_ids] + [f"footage:{i}" for i in footage_ids]

    def close_expired(self) -> None:
        """Events past endsAt close on the next request (no scheduler in the hackathon build)."""
        for sweep in self.sweepers:
            sweep()
        with self.conn() as c:
            due = [r["id"] for r in c.execute("SELECT id FROM campaigns WHERE status = 'OPEN' AND ends_at <= ?",
                                              (clock.iso(clock.now()),))]
        for campaign_id in due:
            self.close_campaign(campaign_id)

    # ---- ledger
    @staticmethod
    def _ledger(c: sqlite3.Connection, campaign_id: str, type_: str, amount_cents: int, at: str,
                submission_id: str | None = None, influencer_id: str | None = None) -> None:
        c.execute("INSERT INTO ledger_entries VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (new_id("led"), campaign_id, submission_id, influencer_id, type_, amount_cents, at))

    @staticmethod
    def _entry(r: sqlite3.Row) -> LedgerEntry:
        return LedgerEntry(id=r["id"], campaignId=r["campaign_id"], submissionId=r["submission_id"],
                           influencerId=r["influencer_id"], type=r["type"], amountEur=db.eur(r["amount_cents"]),
                           createdAt=r["created_at"])

    def campaign_ledger(self, campaign_id: str) -> list[LedgerEntry]:
        with self.conn() as c:
            return [self._entry(r) for r in c.execute(
                "SELECT * FROM ledger_entries WHERE campaign_id = ? ORDER BY created_at, rowid", (campaign_id,))]

    def influencer_releases(self, influencer_ids: list[str]) -> list[LedgerEntry]:
        if not influencer_ids:
            return []
        marks = ",".join("?" * len(influencer_ids))
        with self.conn() as c:
            return [self._entry(r) for r in c.execute(
                f"SELECT * FROM ledger_entries WHERE type = 'RELEASE' AND influencer_id IN ({marks}) "
                "ORDER BY created_at DESC, rowid DESC", influencer_ids)]

    # ---- offers (sending them comes with M2; submissions need to read them now)
    @staticmethod
    def _offer(r: sqlite3.Row) -> BlindOffer:
        return BlindOffer(id=r["id"], campaignId=r["campaign_id"], influencerId=r["influencer_id"],
                          influencerHandle=r["handle"], offeredPayoutEur=db.eur(r["offered_cents"]),
                          message=r["message"], status=r["status"], createdAt=r["created_at"],
                          videoCount=r["video_count"], videosPaid=r["videos_paid"])

    def get_offer(self, offer_id: str) -> BlindOffer | None:
        with self.conn() as c:
            r = c.execute("SELECT o.*, i.handle FROM offers o JOIN influencers i ON i.id = o.influencer_id "
                          "WHERE o.id = ?", (offer_id,)).fetchone()
        return self._offer(r) if r else None

    def list_offers(self, campaign_ids: list[str] | None = None, influencer_ids: list[str] | None = None) -> list[BlindOffer]:
        sql, args = "SELECT o.*, i.handle FROM offers o JOIN influencers i ON i.id = o.influencer_id WHERE 1=1", []
        for column, values in (("o.campaign_id", campaign_ids), ("o.influencer_id", influencer_ids)):
            if values is not None:
                if not values:
                    return []
                sql += f" AND {column} IN ({','.join('?' * len(values))})"
                args += values
        with self.conn() as c:
            return [self._offer(r) for r in c.execute(sql + " ORDER BY o.created_at DESC", args)]

    def open_accepted_offer(self, campaign_id: str, influencer_id: str) -> str | None:
        """An accepted offer of this influencer for this event that still has unpaid videos (oldest first)."""
        with self.conn() as c:
            r = c.execute("SELECT id FROM offers WHERE campaign_id = ? AND influencer_id = ? AND status = 'ACCEPTED' "
                          "AND videos_paid < video_count ORDER BY created_at LIMIT 1", (campaign_id, influencer_id)).fetchone()
        return r["id"] if r else None

    # ---- submissions and scorecards
    @staticmethod
    def _submission(r: sqlite3.Row) -> Submission:
        return Submission(id=r["id"], campaignId=r["campaign_id"], influencerId=r["influencer_id"], offerId=r["offer_id"],
                          platform=r["platform"], videoUrl=r["video_url"], postUrl=r["post_url"], caption=r["caption"],
                          submittedAt=r["submitted_at"], status=r["status"], metricsDeadline=r["metrics_deadline"],
                          payoutStatus=r["payout_status"])

    def insert_submission(self, s: Submission, price_cents: int) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO submissions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (s.id, s.campaignId, s.influencerId, s.offerId, s.platform, s.videoUrl, s.postUrl, s.caption,
                       s.model_dump(mode="json")["submittedAt"], s.status, None, None, price_cents))

    def get_submission(self, submission_id: str) -> Submission | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
        return self._submission(r) if r else None

    def campaign_submissions(self, campaign_id: str) -> list[Submission]:
        with self.conn() as c:
            return [self._submission(r) for r in c.execute(
                "SELECT * FROM submissions WHERE campaign_id = ? ORDER BY submitted_at DESC", (campaign_id,))]

    def influencer_submissions(self, influencer_ids: list[str]) -> list[Submission]:
        if not influencer_ids:
            return []
        marks = ",".join("?" * len(influencer_ids))
        with self.conn() as c:
            return [self._submission(r) for r in c.execute(
                f"SELECT * FROM submissions WHERE influencer_id IN ({marks}) ORDER BY submitted_at DESC, rowid DESC",
                influencer_ids)]

    def set_submission_status(self, submission_id: str, status: str, only_from: tuple[str, ...] | None = None) -> bool:
        """Changes the status; with only_from, only if the current status is one of those. Returns whether it changed."""
        sql, args = "UPDATE submissions SET status = ? WHERE id = ?", [status, submission_id]
        if only_from:
            sql += f" AND status IN ({','.join('?' * len(only_from))})"
            args += list(only_from)
        with self.conn() as c:
            return c.execute(sql, args).rowcount == 1

    def get_scorecard(self, submission_id: str) -> AuditScorecard | None:
        with self.conn() as c:
            r = c.execute("SELECT doc FROM scorecards WHERE submission_id = ?", (submission_id,)).fetchone()
        return AuditScorecard.model_validate_json(r["doc"]) if r else None

    # ---- footage and clips (Pillar I)
    def insert_footage(self, f: Footage) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO footage (id, campaign_id, video_url, duration_sec, uploaded_at) VALUES (?, ?, ?, ?, ?)",
                      (f.id, f.campaignId, f.videoUrl, f.durationSec, f.model_dump(mode="json")["uploadedAt"]))

    def get_footage(self, footage_id: str) -> Footage | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM footage WHERE id = ?", (footage_id,)).fetchone()
        return Footage(id=r["id"], campaignId=r["campaign_id"], videoUrl=r["video_url"], durationSec=r["duration_sec"],
                       uploadedAt=r["uploaded_at"]) if r else None

    def campaign_footage(self, campaign_id: str) -> list[Footage]:
        with self.conn() as c:
            return [Footage(id=r["id"], campaignId=r["campaign_id"], videoUrl=r["video_url"], durationSec=r["duration_sec"],
                            uploadedAt=r["uploaded_at"]) for r in
                    c.execute("SELECT * FROM footage WHERE campaign_id = ? ORDER BY uploaded_at DESC, rowid DESC",
                              (campaign_id,))]

    def replace_clips(self, footage_id: str, mode: str, clips: list[EventClip]) -> None:
        """New clips for one footage and mode replace the previous ones."""
        with self.conn() as c, db.transaction(c):
            for r in c.execute("SELECT id, doc FROM clips WHERE footage_id = ?", (footage_id,)).fetchall():
                if json.loads(r["doc"])["mode"] == mode:
                    c.execute("DELETE FROM clips WHERE id = ?", (r["id"],))
            c.executemany("INSERT INTO clips VALUES (?, ?, ?, ?)",
                          [(k.id, k.campaignId, k.footageId, k.model_dump_json()) for k in clips])

    def save_clip(self, clip: EventClip) -> None:
        with self.conn() as c:
            c.execute("UPDATE clips SET doc = ? WHERE id = ?", (clip.model_dump_json(), clip.id))

    def delete_clip(self, clip_id: str, campaign_id: str) -> bool:
        with self.conn() as c:
            return c.execute("DELETE FROM clips WHERE id = ? AND campaign_id = ?", (clip_id, campaign_id)).rowcount == 1

    def get_clip(self, clip_id: str) -> EventClip | None:
        with self.conn() as c:
            r = c.execute("SELECT doc FROM clips WHERE id = ?", (clip_id,)).fetchone()
        return EventClip.model_validate_json(r["doc"]) if r else None

    def campaign_clips(self, campaign_id: str) -> list[EventClip]:
        with self.conn() as c:
            return [EventClip.model_validate_json(r["doc"]) for r in
                    c.execute("SELECT doc FROM clips WHERE campaign_id = ? ORDER BY rowid", (campaign_id,))]

    # ---- seeding
    def is_empty(self) -> bool:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    def reset(self) -> None:
        with self.conn() as c, db.transaction(c):
            for table in ("oauth_states", "social_accounts", "metric_reads", "clips", "footage", "ledger_entries", "scorecards", "submissions", "offers",
                          "campaigns", "influencers", "users"):
                c.execute(f"DELETE FROM {table}")

    def seed(self, users: list[User], influencers: list[Influencer], campaigns: list[Campaign],
             ledger: list[LedgerEntry]) -> None:
        with self.conn() as c, db.transaction(c):
            c.executemany("INSERT INTO users VALUES (?, ?, ?, ?, ?)",
                          [(u.id, u.role, u.displayName, u.email, u.avatarUrl) for u in users])
            c.executemany("INSERT INTO influencers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          [(i.id, i.userId, i.handle, i.platform, i.zone, db.dumps(i.tags), i.followers, i.avgViews,
                            i.engagementRatio, i.avatarUrl, db.cents(i.walletBalanceEur)) for i in influencers])
            c.executemany(
                "INSERT INTO campaigns VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(k.id, k.brandId, k.orgName, k.logoUrl, k.title, k.description, k.websiteUrl, k.targetAudience,
                  db.dumps(k.tags), k.status, db.cents(k.budgetEur), db.cents(k.escrowRemainingEur),
                  db.cents(k.committedEur), k.maxVideos, k.maxVideosPerInfluencer, db.cents(k.payoutPerVideoEur),
                  k.rules.model_dump_json(), k.model_dump(mode="json")["createdAt"], k.model_dump(mode="json")["endsAt"])
                 for k in campaigns])
            c.executemany("INSERT INTO ledger_entries VALUES (?, ?, ?, ?, ?, ?, ?)",
                          [(e.id, e.campaignId, e.submissionId, e.influencerId, e.type, db.cents(e.amountEur),
                            e.model_dump(mode="json")["createdAt"]) for e in ledger])
