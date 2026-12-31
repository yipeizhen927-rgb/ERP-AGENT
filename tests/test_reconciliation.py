from datetime import datetime, timedelta, timezone

from scripts.reconcile_orders import pending_actions


def test_only_expired_unconfirmed_approvals_are_reported(mongo_db):
    now = datetime.now(timezone.utc)
    record = {
        "tenant_id": "factory", "kind": "hitl_approval", "trace_id": "trace",
        "grant_expires_at": now - timedelta(minutes=6),
        "actions": [
            {"order": "a", "decision": "approve", "execution": "completed"},
            {"order": "b", "decision": "reject"},
            {"order": "c", "decision": "approve", "execution": "submitted", "write_key": "k"},
            {"order": "d", "decision": "approve"},
            {"order": "e", "decision": "approve", "execution": "unknown", "write_key": "other"},
        ],
    }
    mongo_db.approval_audit.insert_many([
        {**record, "tenant_id": "other"},
        {**record, "grant_expires_at": now + timedelta(minutes=1)},
        record,
    ])
    mongo_db.erp_write_requests.insert_many([
        {"_id": "k", "tenant_id": "factory", "status": "completed", "result": "private"},
        {"_id": "other", "tenant_id": "other", "status": "completed"},
    ])
    rows = list(pending_actions(mongo_db, "factory", now, 100))
    assert [r["order"] for r in rows] == ["c", "d", "e"]
    assert rows[0]["write_status"] == "completed"
    assert rows[1]["execution"] == "not_dispatched"
    assert rows[2]["write_status"] == "unavailable"
    assert all("result" not in r and "write_key" not in r for r in rows)
    assert mongo_db.approval_audit.count_documents({}) == 3
