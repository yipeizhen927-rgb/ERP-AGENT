"""按业务标识抢占写入。网络异常时保留待核对记录，禁止盲目重试。"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

from . import trace
from .server_config import (
    APP_ENV, IDEMPOTENCY_REQUIRED, IDEMPOTENCY_TTL_SECONDS, MONGODB_DB_NAME, MONGODB_URI,
)
from ..agent.log_utils import mcp_logger
from ..orders import action_digest


def compute_key(tool_name: str, payload: dict) -> str:
    """新订单在同一租户内以单号唯一，更新以一次审批为单位。"""
    tenant, user = trace.actor()
    if tool_name == "order_create" and payload.get("orderNumber"):
        target = [tenant, payload["orderNumber"]]
    else:
        target = [tenant, user, trace.approval_id() or payload, payload.get("id")]
    return action_digest(tool_name, target)


def problem(code: int, message: str) -> str:
    return json.dumps({"code": code, "message": message, "data": None}, ensure_ascii=False)


class IdempotencyStore:
    """同步 PyMongo 仅在线程池运行。导入模块、执行查询时均不触碰幂等表。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._client = None
        self._collection = None

    def collection(self):
        with self._lock:
            if self._collection is None:
                client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=3000, timeoutMS=5000)
                try:
                    # 旧表用 created_at 自动过期，不能用于存放需要人工核对的记录。
                    collection = client[MONGODB_DB_NAME]["erp_write_requests"]
                    collection.create_index("expires_at", expireAfterSeconds=0)
                    self._client = client
                    self._collection = collection
                except Exception:
                    client.close()
                    raise
            return self._collection

    def close(self):
        with self._lock:
            if self._client:
                self._client.close()
            self._client = self._collection = None

    def record_action(self, digest: str, key: str, status: str) -> bool:
        """只有 Web 写入的同一租户、用户、请求及参数的批准记录可以关联。"""
        if not trace.approval_id():
            return False
        tenant, user = trace.actor()
        coll = self.collection().database["approval_audit"]
        # 原子消费批准项，防止并发重放覆盖终态或在幂等记录过期后再次执行。
        action = {"decision": "approve", "digest": digest}
        query = {
            "tenant_id": tenant, "user_id": user, "trace_id": trace.current_trace_id(),
            "interrupt_id": trace.approval_id(), "kind": "hitl_approval",
        }
        now = datetime.now(timezone.utc)
        if status == "submitted":
            action["execution"] = {"$exists": False}
            query["grant_expires_at"] = {"$gt": now}
        else:
            action.update(execution="submitted", write_key=key)
        query["actions"] = {"$elemMatch": action}
        result = coll.update_one(
            query,
            {"$set": {"actions.$.execution": status, "actions.$.write_key": key,
                      "actions.$.updated_at": now}},
        )
        return result.matched_count == 1

    def begin(self, key: str, fingerprint: str, attempt: str) -> tuple[str, Any]:
        coll = self.collection()
        now = datetime.now(timezone.utc)
        fields = {
            "status": "in_progress", "attempt": attempt, "updated_at": now,
            "fingerprint": fingerprint, "trace_id": trace.current_trace_id(),
            "approval_id": trace.approval_id(),
            "tenant_id": trace.actor()[0], "user_id": trace.actor()[1],
        }
        try:
            coll.insert_one({"_id": key, **fields, "created_at": now})
            return "new", None
        except DuplicateKeyError:
            doc = coll.find_one({"_id": key})
            if not doc:
                return "in_progress", None
            if doc.get("fingerprint") != fingerprint:
                return "conflict", None
            if doc["status"] == "failed":
                # 只有一个竞争者能从 failed 切换到 in_progress。
                result = coll.update_one(
                    {"_id": key, "status": "failed", "attempt": doc["attempt"]},
                    {"$set": fields, "$unset": {"expires_at": ""}},
                )
                return ("new" if result.modified_count else "in_progress"), None
            return doc["status"], doc.get("result")

    def finish(self, key: str, attempt: str, status: str, result: Any = None):
        now = datetime.now(timezone.utc)
        fields = {"status": status, "updated_at": now}
        if status == "completed":
            fields["result"] = result
        if status != "unknown":
            fields["expires_at"] = now + timedelta(seconds=IDEMPOTENCY_TTL_SECONDS)
        updated = self.collection().update_one(
            {"_id": key, "attempt": attempt, "status": "in_progress"},
            {"$set": fields},
        )
        if updated.matched_count != 1:
            raise RuntimeError("写入占用已失效")


idempotency_store = IdempotencyStore()


def outcome(result: Any) -> str:
    if not isinstance(result, dict):
        return "unknown"
    code = str(result.get("code", ""))
    if code in {"0", "200", "201", "204"} and result.get("success") is not False:
        return "completed"
    if code in {"400", "401", "403", "404", "409", "412", "422", "429"}:
        return "failed"
    return "unknown"


async def arun_idempotent(tool_name: str, payload: dict, fn):
    key = compute_key(tool_name, payload)
    digest = action_digest(tool_name, payload)
    try:
        authorized = await asyncio.to_thread(idempotency_store.record_action, digest, key, "submitted")
    except PyMongoError:
        return problem(503, "审批记录不可用，未执行写入")
    if APP_ENV == "prod" and not authorized:
        return problem(403, "批准记录不存在、已使用或已过期，请核对审批记录")
    result = await _execute(key, tool_name, payload, fn)
    if authorized:
        parsed = json.loads(result) if isinstance(result, str) else result
        status = outcome(parsed)
        if isinstance(result, str) and str(parsed["code"]) in {"409", "503"}:
            status = "unknown"
        try:
            saved = await asyncio.to_thread(idempotency_store.record_action, digest, key, status)
            if not saved:
                mcp_logger.error("Audit state mismatch: key=%s", key[:12])
        except PyMongoError:
            mcp_logger.error(f"Audit result pending reconciliation: key={key[:12]}")
    return result


async def _execute(key: str, tool_name: str, payload: dict, fn):
    fingerprint = action_digest(tool_name, [trace.actor(), payload])
    attempt = uuid.uuid4().hex
    uncertain = json.dumps({
        "code": 503, "execution": "unknown", "data": None,
        "message": "写入结果待核对。请按单号或请求编号查询 ERP，禁止自动重试或更换单号重下。",
    }, ensure_ascii=False)
    try:
        status, cached = await asyncio.to_thread(idempotency_store.begin, key, fingerprint, attempt)
    except PyMongoError:
        mcp_logger.error("ERP write store unavailable")
        if IDEMPOTENCY_REQUIRED:
            return problem(503, "幂等存储不可用，已阻止写入")
        status = "disabled"

    if status == "completed":
        return cached
    if status == "conflict":
        return problem(409, "该单号或审批已绑定其他请求，请先核对订单")
    if status == "in_progress":
        return problem(409, "请求处理中或待核对，请勿重复提交")
    if status not in {"new", "disabled"}:
        return uncertain

    token = trace.set_write_key(key)
    try:
        try:
            result = await fn()
            state = outcome(result)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            state, result = "failed", problem(503, "未连接到 ERP，稍后可重试")
        except httpx.HTTPError:
            state, result = "unknown", uncertain
        # 进程退出、取消或未预期的异常均保持占用，不能视作未执行。
        if status != "disabled":
            try:
                await asyncio.to_thread(idempotency_store.finish, key, attempt, state, result)
            except (PyMongoError, RuntimeError):
                mcp_logger.error(f"ERP result persistence failed: key={key[:12]}")
                return uncertain
        return uncertain if state == "unknown" else result
    finally:
        trace.reset_write_key(token)
