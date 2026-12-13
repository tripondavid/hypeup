"""SQLite storage. Money is stored as integer cents; contract objects use Decimal EUR."""
from __future__ import annotations

import json
import re
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  role TEXT NOT NULL CHECK (role IN ('BRAND', 'INFLUENCER')),
  display_name TEXT NOT NULL,
  email TEXT,
  avatar_url TEXT
);
-- HypeUp team accounts (role ADMIN): their own table, so the users role CHECK stays as it is on existing databases.
CREATE TABLE IF NOT EXISTS team_users (
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL
);
INSERT OR IGNORE INTO team_users VALUES ('usr_team_hypeup', 'HypeUp team');
CREATE TABLE IF NOT EXISTS influencers (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  handle TEXT NOT NULL,
  platform TEXT NOT NULL,
  zone TEXT NOT NULL,
  tags TEXT NOT NULL,                  -- JSON list
  followers INTEGER NOT NULL,
  avg_views INTEGER NOT NULL,
  engagement_ratio REAL NOT NULL,
  avatar_url TEXT NOT NULL,
  wallet_cents INTEGER NOT NULL DEFAULT 0 CHECK (wallet_cents >= 0),
  UNIQUE (platform, handle)
);
CREATE TABLE IF NOT EXISTS campaigns (
  id TEXT PRIMARY KEY,
  brand_id TEXT NOT NULL REFERENCES users(id),
  org_name TEXT NOT NULL,
  logo_url TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  website_url TEXT NOT NULL,
  target_audience TEXT,
  tags TEXT NOT NULL,                  -- JSON list
  status TEXT NOT NULL CHECK (status IN ('OPEN', 'CLOSED')),
  budget_cents INTEGER NOT NULL,
  escrow_remaining_cents INTEGER NOT NULL,
  committed_cents INTEGER NOT NULL DEFAULT 0,
  max_videos INTEGER NOT NULL,
  max_videos_per_influencer INTEGER NOT NULL,
  payout_per_video_cents INTEGER NOT NULL,
  rules TEXT NOT NULL,                 -- JSON CampaignRules
  created_at TEXT NOT NULL,
  ends_at TEXT NOT NULL,
  rule_name TEXT,                      -- max_videos, payout_per_video_cents and rules are the first rule's; its name
  cover_url TEXT,
  CHECK (escrow_remaining_cents BETWEEN 0 AND budget_cents),
  CHECK (committed_cents BETWEEN 0 AND escrow_remaining_cents)
);
-- An event's other rules, each with its own money. The campaigns row holds the totals over all rules, so the first
-- rule's money is the event's minus these.
CREATE TABLE IF NOT EXISTS campaign_rules (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id),
  name TEXT NOT NULL,
  max_videos INTEGER NOT NULL,
  payout_per_video_cents INTEGER NOT NULL,
  rules TEXT NOT NULL,                 -- JSON CampaignRules
  budget_cents INTEGER NOT NULL,
  escrow_remaining_cents INTEGER NOT NULL,
  committed_cents INTEGER NOT NULL DEFAULT 0,
  CHECK (escrow_remaining_cents BETWEEN 0 AND budget_cents),
  CHECK (committed_cents BETWEEN 0 AND escrow_remaining_cents)
);
CREATE TABLE IF NOT EXISTS offers (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id),
  influencer_id TEXT NOT NULL REFERENCES influencers(id),
  offered_cents INTEGER NOT NULL CHECK (offered_cents > 0),  -- per video
  message TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PENDING', 'ACCEPTED', 'DECLINED', 'WITHDRAWN')),
  created_at TEXT NOT NULL,
  video_count INTEGER NOT NULL DEFAULT 1 CHECK (video_count >= 1),
  videos_paid INTEGER NOT NULL DEFAULT 0 CHECK (videos_paid >= 0 AND videos_paid <= video_count),
  rule_id TEXT REFERENCES campaign_rules(id)  -- NULL = the event's first rule
);
CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id),
  influencer_id TEXT NOT NULL REFERENCES influencers(id),
  offer_id TEXT REFERENCES offers(id),
  platform TEXT NOT NULL,
  video_url TEXT NOT NULL,
  post_url TEXT,
  caption TEXT NOT NULL,
  submitted_at TEXT NOT NULL,
  status TEXT NOT NULL,
  metrics_deadline TEXT,
  payout_status TEXT,
  price_cents INTEGER,                 -- price fixed when the video was sent (offer price or the rule's price then)
  rule_id TEXT REFERENCES campaign_rules(id)  -- NULL = the event's first rule
);
-- Several videos may be sent for one offer in parallel; the offer's videos_paid counter decides which are paid.
DROP INDEX IF EXISTS ux_submission_offer;
CREATE TABLE IF NOT EXISTS scorecards (
  submission_id TEXT PRIMARY KEY REFERENCES submissions(id),
  doc TEXT NOT NULL                    -- JSON AuditScorecard
);
CREATE TABLE IF NOT EXISTS ledger_entries (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id),
  submission_id TEXT REFERENCES submissions(id),
  influencer_id TEXT REFERENCES influencers(id),
  type TEXT NOT NULL CHECK (type IN ('LOCK', 'FEE', 'RELEASE', 'REFUND')),
  amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
  created_at TEXT NOT NULL
);
-- One payout and one fee per submission, ever: the database refuses a second one.
CREATE UNIQUE INDEX IF NOT EXISTS ux_ledger_release ON ledger_entries(submission_id) WHERE type = 'RELEASE';
CREATE UNIQUE INDEX IF NOT EXISTS ux_ledger_fee ON ledger_entries(submission_id) WHERE type = 'FEE';
CREATE TABLE IF NOT EXISTS footage (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id),
  video_url TEXT NOT NULL,
  duration_sec REAL NOT NULL,
  uploaded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metric_reads (
  post_url TEXT PRIMARY KEY,           -- how many times the cached metrics of a post were read (demo growth)
  reads INTEGER NOT NULL
);
-- Connected social accounts (OAuth). Tokens never leave the api.
CREATE TABLE IF NOT EXISTS social_accounts (
  influencer_id TEXT PRIMARY KEY REFERENCES influencers(id),
  platform TEXT NOT NULL,
  open_id TEXT NOT NULL,
  username TEXT,
  display_name TEXT,
  avatar_url TEXT,
  followers INTEGER,
  likes INTEGER,
  video_count INTEGER,
  is_verified INTEGER,
  scope TEXT NOT NULL,
  access_token TEXT NOT NULL,
  access_expires_at TEXT NOT NULL,
  refresh_token TEXT NOT NULL,
  refresh_expires_at TEXT NOT NULL,
  connected_at TEXT NOT NULL,
  UNIQUE (platform, open_id)
);
-- Connected YouTube channels (Google OAuth, read-only). Own table, so TikTok's stays as it is. Tokens never leave the api.
CREATE TABLE IF NOT EXISTS youtube_accounts (
  influencer_id TEXT PRIMARY KEY REFERENCES influencers(id),
  channel_id TEXT NOT NULL UNIQUE,
  title TEXT,
  handle TEXT,
  avatar_url TEXT,
  subscribers INTEGER,
  views INTEGER,
  video_count INTEGER,
  scope TEXT NOT NULL,
  access_token TEXT NOT NULL,
  access_expires_at TEXT NOT NULL,
  refresh_token TEXT,
  connected_at TEXT NOT NULL
);
-- One-time OAuth "state" values (CSRF protection), valid for 10 minutes.
CREATE TABLE IF NOT EXISTS oauth_states (
  state TEXT PRIMARY KEY,
  influencer_id TEXT NOT NULL REFERENCES influencers(id),
  created_at TEXT NOT NULL,
  used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clips (
  id TEXT PRIMARY KEY,
  campaign_id TEXT NOT NULL REFERENCES campaigns(id),
  footage_id TEXT NOT NULL REFERENCES footage(id),
  doc TEXT NOT NULL                    -- JSON EventClip
);
"""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)  # explicit BEGIN/COMMIT
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _allow_withdrawn(conn: sqlite3.Connection) -> None:
    """Databases created before offers could be WITHDRAWN have an older CHECK constraint. SQLite can't change a CHECK in
    place, so the table is rebuilt (SQLite's documented procedure: new table, copy, drop old, rename new)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'offers'").fetchone()
    if row is None or "WITHDRAWN" in row[0]:
        return
    create = re.search(r"CREATE TABLE IF NOT EXISTS offers \((.*?)\n\);", SCHEMA, re.S).group(1)
    old_columns = [r[1] for r in conn.execute("PRAGMA table_info(offers)")]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"CREATE TABLE offers_new ({create}\n)")
        new_columns = [r[1] for r in conn.execute("PRAGMA table_info(offers_new)")]
        names = ", ".join(c for c in old_columns if c in new_columns)
        conn.execute(f"INSERT INTO offers_new ({names}) SELECT {names} FROM offers")
        conn.execute("DROP TABLE offers")
        conn.execute("ALTER TABLE offers_new RENAME TO offers")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def init(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")  # readers don't wait for the payout transaction
        columns = {r[1] for r in conn.execute("PRAGMA table_info(submissions)")}
        if columns and "price_cents" not in columns:  # database created before this column existed
            conn.execute("ALTER TABLE submissions ADD COLUMN price_cents INTEGER")
        _allow_withdrawn(conn)
        offer_columns = {r[1] for r in conn.execute("PRAGMA table_info(offers)")}
        if offer_columns and "video_count" not in offer_columns:
            conn.execute("ALTER TABLE offers ADD COLUMN video_count INTEGER NOT NULL DEFAULT 1 CHECK (video_count >= 1)")
            conn.execute("ALTER TABLE offers ADD COLUMN videos_paid INTEGER NOT NULL DEFAULT 0 CHECK (videos_paid >= 0)")
        for table, column in (("campaigns", "rule_name TEXT"), ("campaigns", "cover_url TEXT"),
                              ("offers", "rule_id TEXT REFERENCES campaign_rules(id)"),
                              ("submissions", "rule_id TEXT REFERENCES campaign_rules(id)")):  # added later
            existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if existing and column.split()[0] not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        conn.executescript(SCHEMA)
    finally:
        conn.close()


class transaction:
    """`with transaction(conn):` runs one BEGIN IMMEDIATE ... COMMIT, rolling back on any error."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> None:
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")


def cents(eur: Decimal | int | float | str) -> int:
    value = Decimal(str(eur)) * 100
    if value != value.to_integral_value():
        raise ValueError(f"{eur} has more than 2 decimals")
    return int(value)


def eur(cents_value: int) -> Decimal:
    return (Decimal(cents_value) / 100).quantize(Decimal("0.01"))


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def rows(conn: sqlite3.Connection, sql: str, *args) -> Iterator[sqlite3.Row]:
    return iter(conn.execute(sql, args).fetchall())
