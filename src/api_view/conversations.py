"""同一租户、同一会话只允许一个流或删除操作，跨进程互斥。"""
import asyncio
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError, PyMongoError

from ..identity import valid_id
from ..agent.log_utils import web_logger
from .web_config import get_db


@asynccontextmanager
async def conversation_lease(tenant: str, thread: str):
    if not valid_id(thread):
        raise HTTPException(422, "无效会话编号")
    coll = get_db().conversation_leases
    key = f"{tenant}:{thread}"
    owner = {"_id": key, "token": uuid.uuid4().hex}
    period = timedelta(minutes=2)
    now = datetime.now(timezone.utc)
    try:
        # 利用 _id 唯一索引原子取得空闲/过期的会话。TTL 清理无需及时发生。
        await coll.update_one(
            {"_id": key, "expires_at": {"$lte": now}},
            {"$set": {"token": owner["token"], "expires_at": now + period}},
            upsert=True,
        )
    except DuplicateKeyError:
        raise HTTPException(409, "会话正在处理，请稍后刷新") from None

    request_task = asyncio.current_task()

    async def renew():
        while True:
            await asyncio.sleep(30)
            try:
                now = datetime.now(timezone.utc)
                result = await coll.update_one(
                    {**owner, "expires_at": {"$gt": now}},
                    {"$set": {"expires_at": now + period}},
                )
                if result.matched_count:
                    continue
            except PyMongoError:
                web_logger.error("Conversation lease renewal failed")
            request_task.cancel()
            return

    heartbeat = asyncio.create_task(renew())
    try:
        yield
    finally:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat
        with suppress(PyMongoError):
            await asyncio.shield(coll.delete_one(owner))
