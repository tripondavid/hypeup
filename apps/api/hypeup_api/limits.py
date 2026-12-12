"""Per-account daily caps for a public deployment (UPLOADS_PER_DAY, EVENTS_PER_DAY; 0 = no limit)."""
from __future__ import annotations

from datetime import timedelta

from contracts.schemas import User

from . import clock
from .config import Settings
from .errors import ApiError
from .store import Store


def _since() -> str:
    return clock.iso(clock.now() - timedelta(days=1))


def check_uploads(store: Store, settings: Settings, user: User) -> None:
    """Videos sent (influencer) plus footage uploaded (brand) in the last 24 hours."""
    if not settings.uploads_per_day:
        return
    with store.conn() as c:
        sent = c.execute("SELECT COUNT(*) FROM submissions s JOIN influencers i ON i.id = s.influencer_id "
                         "WHERE i.user_id = ? AND s.submitted_at >= ?", (user.id, _since())).fetchone()[0]
        footage = c.execute("SELECT COUNT(*) FROM footage f JOIN campaigns k ON k.id = f.campaign_id "
                            "WHERE k.brand_id = ? AND f.uploaded_at >= ?", (user.id, _since())).fetchone()[0]
    if sent + footage >= settings.uploads_per_day:
        raise ApiError(429, "RATE_LIMITED", f"Daily upload limit reached ({settings.uploads_per_day} a day). Try again tomorrow.")


def check_events(store: Store, settings: Settings, user: User) -> None:
    if not settings.events_per_day:
        return
    with store.conn() as c:
        made = c.execute("SELECT COUNT(*) FROM campaigns WHERE brand_id = ? AND created_at >= ?",
                         (user.id, _since())).fetchone()[0]
    if made >= settings.events_per_day:
        raise ApiError(429, "RATE_LIMITED", f"Daily limit of {settings.events_per_day} new events reached. Try again tomorrow.")
