"""Load contracts/fixtures into the database.

From the repo root:  PYTHONPATH=.:apps/api python3 -m hypeup_api.seed --reset
(--reset wipes all data first: use it to restore the demo start state before going on stage.)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from contracts.schemas import Campaign, Influencer, LedgerEntry, User

from .config import FIXTURES_DIR, Settings
from .store import Store


def _load(model, name: str, folder: Path) -> list:
    return [model.model_validate(o) for o in json.loads((folder / name).read_text(encoding="utf-8"))]


FICTIONAL_COMPETITORS = {"Red Bull": "Zyntra Energy", "Monster": "Kravo Rush"}


def rename_fixture_competitors(store: Store) -> None:
    """Older seeds named real brands as the demo event's competitors. Rename them to invented ones (no-op once done)."""
    with store.conn() as c:
        for cid, rules in c.execute("SELECT id, rules FROM campaigns WHERE rules LIKE '%Red Bull%' OR rules LIKE '%Monster%'").fetchall():
            for old, new in FICTIONAL_COMPETITORS.items():
                rules = rules.replace(old, new)
            c.execute("UPDATE campaigns SET rules = ? WHERE id = ?", (rules, cid))
        for sid, doc in c.execute("SELECT submission_id, doc FROM scorecards WHERE doc LIKE '%Red Bull%' OR doc LIKE '%Monster%'").fetchall():
            for old, new in FICTIONAL_COMPETITORS.items():
                doc = doc.replace(old, new)
            c.execute("UPDATE scorecards SET doc = ? WHERE submission_id = ?", (doc, sid))


def seed(store: Store, folder: Path = FIXTURES_DIR, reset: bool = False) -> bool:
    """Seeds when the database is empty (or after reset). Returns True if it seeded."""
    if reset:
        store.reset()
    if not store.is_empty():
        rename_fixture_competitors(store)
        return False
    store.seed(_load(User, "users.json", folder), _load(Influencer, "influencers.json", folder),
               _load(Campaign, "campaigns.json", folder), _load(LedgerEntry, "ledger.json", folder))
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed the HYPEUP api database from contracts/fixtures.")
    parser.add_argument("--reset", action="store_true", help="delete all data first (demo start state)")
    args = parser.parse_args()
    settings = Settings()
    done = seed(Store(settings.database_path), reset=args.reset)
    print(f"{'Seeded' if done else 'Already seeded, nothing changed'}: {settings.database_path}")
