"""Synthetic demo data: loads once, is consistent with the money rules, shows up in analytics, and comes out cleanly."""
from contracts.schemas import AuditScorecard
from hypeup_api import synthetic

from .test_m1 import auth, make


def test_load_is_consistent_and_removable(tmp_path):
    client, app = make(tmp_path)
    store, settings = app.state.store, app.state.settings
    assert synthetic.load(store, settings) is True and synthetic.load(store, settings) is False  # once only
    with store.conn() as c:
        for (doc,) in c.execute("SELECT doc FROM scorecards WHERE submission_id LIKE 'sub_syn_%'"):
            AuditScorecard.model_validate_json(doc)  # every scorecard passes the contract's own checks
        for cid, budget, held in c.execute("SELECT id, budget_cents, escrow_remaining_cents FROM campaigns WHERE id LIKE 'cmp_syn_%'"):
            paid = c.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM ledger_entries WHERE campaign_id = ? AND type IN ('RELEASE', 'FEE')",
                             (cid,)).fetchone()[0]
            assert budget - paid == held  # held money = budget minus what was paid out
        assert c.execute("SELECT COUNT(DISTINCT influencer_id) FROM submissions WHERE id LIKE 'sub_syn_%'").fetchone()[0] >= 10
    body = client.get("/platform/analytics", headers=auth(client, "usr_team_hypeup")).json()
    shown = [r for r in body["benchmarks"] if not r.get("hidden")]
    assert shown and all(r["creators"] >= 5 for r in shown)  # enough creators for real benchmark rows
    assert body["funnel"]["gmvEur"] > 0 and body["economics"]["checks"] >= 40
    brand = client.get("/brands/me/analytics", headers=auth(client, "usr_syn_brand_lumo")).json()
    assert brand["totals"]["videosReceived"] > 0
    assert synthetic.remove(store) >= 40
    with store.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM users WHERE id LIKE 'usr_syn_%'").fetchone()[0] == 0
    assert client.get("/campaigns/cmp_syn_lumo_rooftop", headers=auth(client, "usr_brand_volt")).status_code == 404
