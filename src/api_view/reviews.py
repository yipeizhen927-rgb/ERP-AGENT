"""同部门独立复核。审批人只查看操作快照，无权打开申请人的会话。"""
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from . import security
from .conversations import conversation_lease
from .security import Identity, get_identity
from .web_config import get_db
from ..orders import action_digest

router = APIRouter(prefix="/api/reviews", tags=["reviews"])
FINANCE_LIMIT = Decimal(os.getenv("FINANCE_REVIEW_CNY", "10000"))
if not FINANCE_LIMIT.is_finite() or FINANCE_LIMIT <= 0:
    raise RuntimeError("FINANCE_REVIEW_CNY 必须为正数")


def stages(actions):
    total = sum(Decimal(str(item["order_data"].get("totalAmount", 0))) for item in actions)
    roles = ["procurement_approver"]
    if total >= FINANCE_LIMIT or any(item["tool_name"] != "order_create" for item in actions):
        roles.append("finance_approver")
    return roles


def scope(identity):
    return {"tenant_id": identity.tenant_id, "department_id": identity.department_id}


async def attach_review(pending, identity, thread):
    if security.APP_ENV != "prod" or not pending or pending.card["interrupt_type"] != "hitl_approval":
        return
    card = pending.card
    actions = card["actions"]
    if not card["can_approve"] or any("error" in item for item in actions):
        return
    record = {
        **scope(identity), "owner": identity.user_id, "thread": thread,
        "actions": actions, "stages": stages(actions), "votes": [],
        "state": "pending", "next_role": "procurement_approver",
        "created_at": datetime.now(timezone.utc),
    }
    coll = get_db().order_reviews
    await coll.update_one({"_id": pending.id}, {"$setOnInsert": record}, upsert=True)
    row = await coll.find_one({"_id": pending.id, **scope(identity), "owner": identity.user_id})
    if not row:
        raise HTTPException(403, "部门已变更，请重新申请")
    card["review"] = {"state": row["state"], "next_role": row["next_role"]}
    card["can_approve"] = row["state"] == "approved"


async def checked_review(pending, identity, thread, digests):
    if security.APP_ENV != "prod" or not digests:
        return {}
    row = await get_db().order_reviews.find_one({
        "_id": pending.id, **scope(identity), "owner": identity.user_id,
        "thread": thread, "state": "approved",
    })
    if not row:
        raise HTTPException(409, "尚未完成独立复核，请刷新审批状态")
    expected = [action_digest(a["tool_name"], a["order_data"]) for a in row["actions"]]
    voters = {v["user"] for v in row["votes"]}
    if (list(digests) != expected or identity.user_id in voters
            or len(voters) != len(row["stages"])
            or [v["role"] for v in row["votes"]] != row["stages"]
            or any(v["decision"] != "approve" for v in row["votes"])
            or not set(stages(row["actions"])).issubset(row["stages"])):
        raise HTTPException(409, "复核内容或审批策略变化，请重新申请")
    return {"department_id": identity.department_id, "reviewers": row["votes"]}


def eligible(identity):
    return {**scope(identity), "state": "pending", "next_role": {"$in": list(identity.roles)},
            "owner": {"$ne": identity.user_id}, "votes.user": {"$ne": identity.user_id}}


@router.get("")
async def inbox(identity: Identity = Depends(get_identity)):
    cursor = get_db().order_reviews.find(eligible(identity), {
        "owner": 1, "actions": 1, "created_at": 1, "next_role": 1,
    }).sort("created_at", 1).limit(50)
    return [item async for item in cursor]


class Vote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]
    role: Literal["procurement_approver", "finance_approver"]


@router.post("/{review_id}")
async def vote(review_id: str, body: Vote, identity: Identity = Depends(get_identity)):
    coll = get_db().order_reviews
    row = await coll.find_one({"_id": review_id, **eligible(identity)})
    if not row or row["next_role"] != body.role:
        raise HTTPException(404, "没有可处理的复核任务")
    async with conversation_lease(identity.tenant_id, row["thread"]):
        index = len(row["votes"]) + 1
        state = "rejected" if body.decision == "reject" else (
            "approved" if index == len(row["stages"]) else "pending"
        )
        next_role = row["stages"][index] if state == "pending" else None
        result = await coll.update_one(
            {"_id": review_id, **scope(identity), "state": "pending", "next_role": body.role,
             "votes.user": {"$ne": identity.user_id}},
            {"$push": {"votes": {"user": identity.user_id, "role": body.role,
                                  "decision": body.decision, "at": datetime.now(timezone.utc)}},
             "$set": {"state": state, "next_role": next_role}},
        )
        if not result.modified_count:
            raise HTTPException(409, "任务已变化，请刷新")
        return {"state": state}
