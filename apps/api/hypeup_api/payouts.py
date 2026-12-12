"""Held-funds payout (docs/pillar-2/escrow-and-payouts.md, contracts/api.md "On a finished audit").

Everything for one submission happens in one SQLite transaction. The conditional UPDATE keeps the budget from
going negative, and the unique indexes on RELEASE/FEE per submission make a second payment impossible even if
the same audit result arrives twice.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from contracts.schemas import AuditScorecard, CampaignRules, Submission, decide_status, emv_eur

from . import clock, db
from .config import Settings
from .store import Store

ZERO = Decimal("0")
FINAL = {"VERIFIED", "REJECTED", "NEEDS_REVIEW", "AWAITING_METRICS"}


@dataclass
class Payment:
    status: str | None = None  # PAID | AWAITING_BUDGET | LIMIT_REACHED, None when not VERIFIED
    gross_cents: int = 0
    fee_cents: int = 0

    @property
    def net_cents(self) -> int:
        return self.gross_cents - self.fee_cents


def _raise_unless_duplicate(error: sqlite3.IntegrityError) -> None:
    """Only a second scorecard or payout row for the same submission means "already done"; any other constraint
    failure is a real bug and must surface (the audit then marks the submission NEEDS_REVIEW instead of hanging)."""
    if "UNIQUE constraint failed" not in str(error):
        raise error


def fee_cents(gross_cents: int, fee_pct: Decimal) -> int:
    return int((Decimal(gross_cents) * fee_pct / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _pay(c: sqlite3.Connection, settings: Settings, sub: sqlite3.Row, camp: sqlite3.Row) -> Payment:
    """Moves the money for one VERIFIED submission, or says why it can't. Runs inside the caller's transaction."""
    from_offer = bool(sub["offer_id"])
    if sub["price_cents"] is not None:  # fixed when the video was sent; later price changes are for future videos
        price = sub["price_cents"]
    elif from_offer:
        price = c.execute("SELECT offered_cents FROM offers WHERE id = ?", (sub["offer_id"],)).fetchone()["offered_cents"]
    else:
        price = camp["payout_per_video_cents"]
    if from_offer:
        # Videos for one offer may be checked in parallel: the first ones to pass are paid until the offer has all its
        # videos. Every payout runs under SQLite's write lock (BEGIN IMMEDIATE), so this read-then-update can't race.
        offer = c.execute("SELECT video_count, videos_paid, status FROM offers WHERE id = ?", (sub["offer_id"],)).fetchone()
        if offer["status"] != "ACCEPTED" or offer["videos_paid"] >= offer["video_count"]:
            return Payment("LIMIT_REACHED")  # the offer is complete (or no longer valid); its money is already used
    else:
        # The per-influencer limit is for open-call videos; an offer sets its own number of videos.
        paid_by_influencer = c.execute(
            "SELECT COUNT(*) FROM ledger_entries l JOIN submissions s ON s.id = l.submission_id "
            "WHERE l.type = 'RELEASE' AND l.campaign_id = ? AND l.influencer_id = ? AND s.offer_id IS NULL",
            (camp["id"], sub["influencer_id"])).fetchone()[0]
        if paid_by_influencer >= camp["max_videos_per_influencer"]:
            return Payment("LIMIT_REACHED")

    paid_total = c.execute("SELECT COUNT(*) FROM ledger_entries WHERE type = 'RELEASE' AND campaign_id = ?",
                           (camp["id"],)).fetchone()[0]
    if paid_total >= camp["max_videos"] and not from_offer:  # an offer's money and slot were reserved when it was sent
        return Payment("AWAITING_BUDGET")

    if from_offer:  # money was set aside when the offer was sent
        moved = c.execute("UPDATE campaigns SET escrow_remaining_cents = escrow_remaining_cents - ?, "
                          "committed_cents = committed_cents - ? "
                          "WHERE id = ? AND status = 'OPEN' AND committed_cents >= ? AND escrow_remaining_cents >= ?",
                          (price, price, camp["id"], price, price)).rowcount
    else:  # open call: only money not promised to an offer
        moved = c.execute("UPDATE campaigns SET escrow_remaining_cents = escrow_remaining_cents - ? "
                          "WHERE id = ? AND status = 'OPEN' AND escrow_remaining_cents - committed_cents >= ?",
                          (price, camp["id"], price)).rowcount
    if not moved:
        return Payment("AWAITING_BUDGET")
    if from_offer:
        c.execute("UPDATE offers SET videos_paid = videos_paid + 1 WHERE id = ?", (sub["offer_id"],))

    payment = Payment("PAID", price, fee_cents(price, settings.platform_fee_pct))
    at = clock.iso(clock.now())
    if payment.net_cents > 0:
        Store._ledger(c, camp["id"], "RELEASE", payment.net_cents, at, sub["id"], sub["influencer_id"])
        c.execute("UPDATE influencers SET wallet_cents = wallet_cents + ? WHERE id = ?",
                  (payment.net_cents, sub["influencer_id"]))
    if payment.fee_cents > 0:
        Store._ledger(c, camp["id"], "FEE", payment.fee_cents, at, sub["id"])
    return payment


def _with_payment(card: AuditScorecard, payment: Payment) -> AuditScorecard:
    return AuditScorecard.model_validate({**card.model_dump(), "payoutGrossEur": db.eur(payment.gross_cents),
                                          "feeEur": db.eur(payment.fee_cents),
                                          "payoutReleasedEur": db.eur(payment.net_cents)})


def settle(store: Store, settings: Settings, card: AuditScorecard) -> Submission:
    """Stores a finished audit and moves money if it passed. Calling it twice changes nothing the second time."""
    try:
        with store.conn() as c, db.transaction(c):
            sub = c.execute("SELECT * FROM submissions WHERE id = ?", (card.submissionId,)).fetchone()
            if sub is None:
                raise ValueError(f"unknown submission {card.submissionId}")
            if sub["status"] in FINAL:
                return store._submission(sub)
            camp = c.execute("SELECT * FROM campaigns WHERE id = ?", (sub["campaign_id"],)).fetchone()

            payment, deadline = Payment(), None
            if card.status == "AWAITING_METRICS":
                limit = clock.parse(sub["submitted_at"]) + timedelta(days=settings.metrics_recheck_max_days)
                deadline = clock.iso(min(limit, clock.parse(camp["ends_at"])))
            elif card.status == "VERIFIED":
                payment = _pay(c, settings, sub, camp)

            card = _with_payment(card.model_copy(update={"payoutGrossEur": ZERO, "feeEur": ZERO, "payoutReleasedEur": ZERO}),
                                 payment)
            c.execute("INSERT INTO scorecards VALUES (?, ?)", (sub["id"], card.model_dump_json()))
            c.execute("UPDATE submissions SET status = ?, metrics_deadline = ?, payout_status = ? WHERE id = ?",
                      (card.status, deadline, payment.status, sub["id"]))
    except sqlite3.IntegrityError as error:
        _raise_unless_duplicate(error)  # a concurrent call already settled it; the stored result wins
    return store.get_submission(card.submissionId)


def pay_waiting(store: Store, settings: Settings, campaign_id: str) -> int:
    """After a top-up: pays AWAITING_BUDGET submissions, oldest first, until the money runs out. Returns how many."""
    paid = 0
    with store.conn() as c:
        waiting = [r["id"] for r in c.execute(
            "SELECT id FROM submissions WHERE campaign_id = ? AND status = 'VERIFIED' AND payout_status = 'AWAITING_BUDGET' "
            "ORDER BY submitted_at, rowid", (campaign_id,))]
    for submission_id in waiting:
        try:
            with store.conn() as c, db.transaction(c):
                sub = c.execute("SELECT * FROM submissions WHERE id = ? AND payout_status = 'AWAITING_BUDGET'",
                                (submission_id,)).fetchone()
                if sub is None:
                    continue
                camp = c.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
                payment = _pay(c, settings, sub, camp)
                if payment.status == "AWAITING_BUDGET":
                    break  # still not enough money; the rest stay waiting too
                c.execute("UPDATE submissions SET payout_status = ? WHERE id = ?", (payment.status, submission_id))
                doc = c.execute("SELECT doc FROM scorecards WHERE submission_id = ?", (submission_id,)).fetchone()
                card = _with_payment(AuditScorecard.model_validate_json(doc["doc"]), payment)
                c.execute("UPDATE scorecards SET doc = ? WHERE submission_id = ?", (card.model_dump_json(), submission_id))
                paid += payment.status == "PAID"
        except sqlite3.IntegrityError as error:
            _raise_unless_duplicate(error)  # already paid by a concurrent call
    return paid


def recheck(store: Store, settings: Settings, submission_id: str, final: bool = False) -> Submission:
    """Views re-check for an AWAITING_METRICS submission: reads the post again, then VERIFIED and paid if views reached
    minViews, REJECTED if the deadline passed (or `final`), otherwise still waiting."""
    from .metrics import fetch, metrics_rule  # metrics imports store; keep this module importable on its own

    sub = store.get_submission(submission_id)
    if sub is None or sub.status != "AWAITING_METRICS":
        return sub
    metrics = fetch(store, settings, sub.postUrl, sub.influencerId)
    if metrics is None and not (final or clock.now() >= sub.metricsDeadline):
        return sub  # numbers unavailable right now: keep waiting and try again later, don't fail the video
    try:
        with store.conn() as c, db.transaction(c):
            row = c.execute("SELECT * FROM submissions WHERE id = ? AND status = 'AWAITING_METRICS'", (submission_id,)).fetchone()
            if row is None:
                return store._submission(c.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone())
            camp = c.execute("SELECT * FROM campaigns WHERE id = ?", (row["campaign_id"],)).fetchone()
            card = AuditScorecard.model_validate_json(
                c.execute("SELECT doc FROM scorecards WHERE submission_id = ?", (submission_id,)).fetchone()["doc"])
            final = final or clock.now() >= clock.parse(row["metrics_deadline"])
            rules = CampaignRules.model_validate_json(camp["rules"])
            rule, metrics = metrics_rule(rules, metrics, row["post_url"], final=final)
            checks = [rule if check.ruleKey == "metrics_views" else check for check in card.ruleChecks]
            status = decide_status([check.result for check in checks])
            shown = metrics or card.metrics
            card = AuditScorecard.model_validate({
                **card.model_dump(), "ruleChecks": [check.model_dump() for check in checks], "status": status,
                "metrics": shown.model_dump(),
                "emvEur": emv_eur(row["platform"], shown.views, shown.likes, shown.comments), "auditedAt": clock.now()})
            payment = _pay(c, settings, row, camp) if status == "VERIFIED" else Payment()
            card = _with_payment(card, payment)
            c.execute("UPDATE scorecards SET doc = ? WHERE submission_id = ?", (card.model_dump_json(), submission_id))
            c.execute("UPDATE submissions SET status = ?, payout_status = ?, metrics_deadline = ? WHERE id = ?",
                      (status, payment.status, row["metrics_deadline"] if status == "AWAITING_METRICS" else None,
                       submission_id))
    except sqlite3.IntegrityError as error:
        _raise_unless_duplicate(error)  # paid by a concurrent call
    return store.get_submission(submission_id)


def expire_waiting(store: Store, settings: Settings) -> None:
    """Final views check for submissions whose deadline passed (runs before events close; no scheduler needed)."""
    with store.conn() as c:
        due = [r["id"] for r in c.execute("SELECT id FROM submissions WHERE status = 'AWAITING_METRICS' "
                                          "AND metrics_deadline <= ?", (clock.iso(clock.now()),))]
    for submission_id in due:
        recheck(store, settings, submission_id, final=True)


def final_checks(store: Store, settings: Settings, campaign_id: str) -> None:
    """Right before an event closes: last views check for its waiting videos, so they are paid or rejected now."""
    with store.conn() as c:
        waiting = [r["id"] for r in c.execute(
            "SELECT id FROM submissions WHERE campaign_id = ? AND status = 'AWAITING_METRICS'", (campaign_id,))]
    for submission_id in waiting:
        recheck(store, settings, submission_id, final=True)


def review(store: Store, settings: Settings, submission_id: str, approve: bool) -> Submission:
    """A person decides a NEEDS_REVIEW submission: the checks that could not run become PASSED (approve, then the
    payout runs) or FAILED (reject)."""
    verdict = "PASSED" if approve else "FAILED"
    note = f"{'Approved' if approve else 'Rejected'} by the brand after manual review"
    with store.conn() as c, db.transaction(c):
        row = c.execute("SELECT * FROM submissions WHERE id = ? AND status = 'NEEDS_REVIEW'", (submission_id,)).fetchone()
        if row is None:
            return store.get_submission(submission_id)
        camp = c.execute("SELECT * FROM campaigns WHERE id = ?", (row["campaign_id"],)).fetchone()
        doc = c.execute("SELECT doc FROM scorecards WHERE submission_id = ?", (submission_id,)).fetchone()
        if doc is None:
            c.execute("UPDATE submissions SET status = ? WHERE id = ?", ("VERIFIED" if approve else "REJECTED",
                                                                       submission_id))
            status, card = ("VERIFIED" if approve else "REJECTED"), None
        else:
            card = AuditScorecard.model_validate_json(doc["doc"])
            checks = [c2.model_copy(update={"result": verdict, "evidence": f"{note} ({c2.evidence})"})
                      if c2.result in ("ERROR", "WAITING") else c2 for c2 in card.ruleChecks]
            status = decide_status([c2.result for c2 in checks])
            card = AuditScorecard.model_validate({**card.model_dump(), "ruleChecks": [x.model_dump() for x in checks],
                                                  "status": status})
        c.execute("UPDATE submissions SET status = ?, metrics_deadline = NULL WHERE id = ?", (status, submission_id))
        payment = _pay(c, settings, row, camp) if status == "VERIFIED" else Payment()
        c.execute("UPDATE submissions SET payout_status = ? WHERE id = ?", (payment.status, submission_id))
        if card is not None:
            c.execute("UPDATE scorecards SET doc = ? WHERE submission_id = ?",
                      (_with_payment(card, payment).model_dump_json(), submission_id))
    return store.get_submission(submission_id)
