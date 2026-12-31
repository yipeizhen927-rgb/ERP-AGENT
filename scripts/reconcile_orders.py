"""按租户列出需要人工核对的审批项。只读，不对 ERP 发起请求。"""
import argparse
import json
import os
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient

from src.identity import valid_id


def pending_actions(db, tenant: str, cutoff: datetime, limit: int):
    if not valid_id(tenant) or not 1 <= limit <= 1000:
        raise ValueError("无效的租户或条数")
    action_filter = {
        "decision": "approve",
        "execution": {"$nin": ["completed", "failed"]},
    }
    pipeline = [
        {"$match": {
            "tenant_id": tenant,
            "kind": "hitl_approval",
            "grant_expires_at": {"$lte": cutoff},
            "actions": {"$elemMatch": action_filter},
        }},
        {"$sort": {"grant_expires_at": 1}},
        {"$unwind": "$actions"},
        {"$match": {f"actions.{key}": value for key, value in action_filter.items()}},
        {"$limit": limit},
        {"$project": {
            "_id": 0, "trace_id": 1, "created_at": 1, "tenant_id": 1,
            "order": "$actions.order", "tool": "$actions.tool",
            "execution": {"$ifNull": ["$actions.execution", "not_dispatched"]},
            "write_key": "$actions.write_key",
        }},
    ]
    for row in db.approval_audit.aggregate(pipeline, maxTimeMS=10000):
        key = row.pop("write_key", None)
        if key:
            write = db.erp_write_requests.find_one(
                {"_id": key, "tenant_id": tenant}, {"status": 1, "_id": 0}
            )
            row["write_status"] = write["status"] if write else "unavailable"
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--grace-minutes", type=int, default=5)
    args = parser.parse_args()
    if not valid_id(args.tenant) or not 1 <= args.limit <= 1000 or not 0 <= args.grace_minutes <= 1440:
        parser.error("检查租户标识、条数（1–1000）和宽限分钟数（0–1440）")
    uri = os.getenv("RECONCILE_MONGODB_URI")
    database = os.getenv("MONGODB_DB_NAME")
    if not uri or not database:
        parser.error("请通过环境注入 RECONCILE_MONGODB_URI 和 MONGODB_DB_NAME")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=args.grace_minutes)
    with MongoClient(uri, serverSelectionTimeoutMS=5000, timeoutMS=15000) as client:
        for row in pending_actions(client[database], args.tenant, cutoff, args.limit):
            print(json.dumps(row, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
