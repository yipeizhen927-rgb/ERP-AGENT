"""
AgentLoader：按 (tenant_id, user_id) 管理 Agent 实例与会话持久化。

生产改造点：
- 不再全局单例一个 Agent；每个租户+用户独立 Agent/沙箱，带 LRU 上限
- checkpoint thread_id 带租户+用户前缀，避免跨租户串状态
- Store / 偏好 / 技能 / 会话全部按租户隔离
- 删除会话时同步删除 checkpoint
- 审批动作写审计表 approval_audit
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from weakref import WeakValueDictionary

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from ..agent.config import MAX_AGENTS_CACHE, SANDBOX_MODE, SANDBOX_SHARED
from ..agent.log_utils import web_logger
from ..agent.schema import ConversationRecord, DisplayMessage
from .web_config import get_db


def owner_filter(tenant_id: str, user_id: str, thread_id: str) -> dict:
    return {"tenant_id": tenant_id, "user_id": user_id, "thread_id": thread_id}


class AgentLoader:
    """Agent 加载器（按 tenant:user 缓存，LRU 淘汰）。"""

    def __init__(self):
        self._initialized = False
        self._agents: "OrderedDict[str, dict]" = OrderedDict()
        self._key_locks = WeakValueDictionary()
        self._lock = asyncio.Lock()
        self._checkpointer = None
        self._store = None
        self._mongo_client = None

    # ============================================================
    # 初始化 / Agent 获取
    # ============================================================

    async def initialize(self):
        """初始化持久化基础设施（MongoDB checkpointer/store + 索引 + 异步偏好 worker）。"""
        if self._initialized:
            return

        web_logger.info("Initializing persistence...")
        from langgraph.checkpoint.mongodb import MongoDBSaver
        from pymongo import MongoClient
        from .mongodb_store import MongoDBStore
        from .web_config import MONGODB_URI, MONGODB_DB_NAME

        self._mongo_client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
        self._checkpointer = await asyncio.to_thread(MongoDBSaver, self._mongo_client, db_name=MONGODB_DB_NAME)
        self._store = await asyncio.to_thread(
            MongoDBStore,
            uri=MONGODB_URI,
            db_name=MONGODB_DB_NAME,
            collection_name="langgraph_store",
        )

        await self._ensure_indexes()

        # 异步偏好抽取 worker（生产可替换为 Redis/MQ）
        try:
            from ..agent.memory.preference_worker import ensure_worker
            from ..agent.config import ASYNC_PREFERENCE
            if ASYNC_PREFERENCE:
                await ensure_worker(self._store)
        except Exception as e:
            web_logger.warning(f"Preference worker not started: {e}")

        self._initialized = True
        web_logger.info("Persistence initialized")

    async def _ensure_indexes(self):
        try:
            db = get_db()
            await db.conversations.create_index(
                [("tenant_id", 1), ("user_id", 1), ("updated_at", -1)]
            )
            await db.conversations.create_index(
                [("tenant_id", 1), ("thread_id", 1)], unique=True
            )
            await db.display_messages.create_index(
                [("tenant_id", 1), ("thread_id", 1)], unique=True
            )
            await db.harness_traces.create_index(
                [("tenant_id", 1), ("thread_id", 1)], unique=True
            )
            await db.approval_audit.create_index(
                [("tenant_id", 1), ("user_id", 1), ("created_at", -1)]
            )
            await db.approval_audit.create_index(
                [("tenant_id", 1), ("user_id", 1), ("thread_id", 1), ("created_at", -1)]
            )
            await db.order_reviews.create_index([
                ("tenant_id", 1), ("department_id", 1), ("state", 1), ("next_role", 1), ("created_at", 1),
            ])
            await db.approval_audit.create_index("interrupt_id")
            await db.approval_audit.create_index([("tenant_id", 1), ("grant_expires_at", 1)])
            await db.conversation_leases.create_index("expires_at", expireAfterSeconds=0)
        except Exception:
            web_logger.error("Required MongoDB indexes could not be initialized")
            raise

    async def get_agent(
        self,
        tenant_id: str = "default",
        user_id: str = "default_user",
        username: str = "用户",
    ) -> dict:
        """获取（或创建）指定租户+用户的 Agent 实例。"""
        await self.initialize()
        key = f"{tenant_id}:{user_id}"

        # 同一用户并发请求只创建一次 Agent；不同用户之间不互相阻塞
        key_lock = self._key_locks.setdefault(key, asyncio.Lock())
        async with key_lock:
            async with self._lock:
                entry = self._agents.get(key)
                if entry is not None:
                    self._agents.move_to_end(key)
                    return entry

            from ..agent.main_agent import create_main_agent, precompute_agent_context

            context = await precompute_agent_context(
                user_id=user_id,
                username=username,
                store=self._store,
                tenant_id=tenant_id,
            )
            # create_main_agent 内部有同步 Docker/MCP 调用，放到线程避免阻塞事件循环

            sandbox_out: dict = {}
            agent = await asyncio.to_thread(
                create_main_agent,
                context,
                self._checkpointer,
                self._store,
                sandbox_out,
            )
            entry = {
                "key": key,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "agent": agent,
                "sandbox": sandbox_out.get("sandbox"),
                "created_at": datetime.now().isoformat(),
            }

            async with self._lock:
                self._agents[key] = entry
                self._agents.move_to_end(key)
                web_logger.info(f"Agent cached for {key} (cache={len(self._agents)})")
                while len(self._agents) > max(1, MAX_AGENTS_CACHE):
                    old_key, _old_entry = self._agents.popitem(last=False)
                    web_logger.info(f"Agent cache evicted: {old_key}")
            return entry

    @staticmethod
    def _release_sandbox(key: str) -> None:
        """仅 managed 模式销毁独立沙箱；共享容器不能销毁。"""
        if SANDBOX_MODE != "managed" or SANDBOX_SHARED:
            return
        try:
            from ..agent.backends.sandbox_manager import sandbox_manager
            sandbox_manager.destroy_user_sandbox(key)
            web_logger.info(f"Sandbox released for evicted agent: {key}")
        except Exception as e:
            web_logger.warning(f"Failed to release sandbox for {key}: {e}")

    def _get_cached(self, tenant_id: str, user_id: str) -> dict | None:
        return self._agents.get(f"{tenant_id}:{user_id}")

    @asynccontextmanager
    async def active_run(self, identity, entry):
        """将租户沙箱的使用周期绑定至响应流，防止空闲回收中断长任务。"""
        backend = entry.get("sandbox")
        manager = None
        if backend is not None and SANDBOX_MODE == "managed" and not SANDBOX_SHARED:
            from ..agent.backends.sandbox_manager import sandbox_manager
            manager = sandbox_manager
            key_lock = self._key_locks.setdefault(identity.key, asyncio.Lock())
            async with key_lock:
                start = asyncio.create_task(asyncio.to_thread(manager.start_run, identity.key, backend))
                try:
                    await asyncio.shield(start)
                except asyncio.CancelledError:
                    await start
                    await asyncio.to_thread(manager.finish_run, identity.key)
                    raise
        token = self.activate(identity.tenant_id, identity.user_id, entry=entry)
        try:
            yield
        finally:
            self.deactivate(token)
            if manager is not None:
                await asyncio.shield(asyncio.to_thread(manager.finish_run, identity.key))

    def activate(self, tenant_id: str, user_id: str, *, entry=None):
        """把当前请求绑定到该用户沙箱（ContextVar），返回 reset token。"""
        entry = entry if entry is not None else self._get_cached(tenant_id, user_id)
        from ..agent.backends.sandbox_holder import set_sandbox
        return set_sandbox((entry or {}).get("sandbox"))

    def bind_sandbox(self, tenant_id: str, user_id: str, sandbox):
        """main_agent 创建时把沙箱登记到对应缓存项。"""
        key = f"{tenant_id}:{user_id}"
        entry = self._agents.get(key)
        if entry is not None:
            entry["sandbox"] = sandbox

    @staticmethod
    def deactivate(token) -> None:
        if token is None:
            return
        from ..agent.backends.sandbox_holder import reset_sandbox
        reset_sandbox(token)

    # ============================================================
    # 运行配置 / 会话
    # ============================================================

    @staticmethod
    def checkpoint_thread_id(tenant_id: str, user_id: str, thread_id: str) -> str:
        return f"t:{tenant_id}:u:{user_id}:{thread_id}"

    def create_config(
        self,
        thread_id: str,
        user_id: str = "default_user",
        username: str = "用户",
        tenant_id: str = "default",
    ) -> dict:
        return {
            "configurable": {
                "thread_id": self.checkpoint_thread_id(tenant_id, user_id, thread_id),
                "client_thread_id": thread_id,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "username": username,
            }
        }

    def generate_thread_id(self) -> str:
        return str(uuid.uuid4())

    async def open_conversation(self, thread_id: str, identity, message: str):
        """首轮开始前原子确定归属。后续对话保留原始标题。"""
        db = get_db()
        owner = owner_filter(identity.tenant_id, identity.user_id, thread_id)
        record = ConversationRecord(
            **owner, username=identity.username,
            title=message.strip()[:32] + ("…" if len(message.strip()) > 32 else ""),
        )
        # 兼容旧版本首轮中断仅写入展示消息的情况，禁止其他用户认领。
        orphan = await db.display_messages.find_one(
            {"tenant_id": identity.tenant_id, "thread_id": thread_id}, {"user_id": 1}
        )
        if orphan and orphan.get("user_id") != identity.user_id:
            raise HTTPException(404, "会话不存在")
        try:
            await db.conversations.update_one(
                owner, {"$setOnInsert": record.model_dump()}, upsert=True
            )
        except DuplicateKeyError:
            raise HTTPException(404, "会话不存在") from None

    async def require_conversation(self, thread_id: str, tenant_id: str, user_id: str) -> dict:
        doc = await get_db().conversations.find_one(
            owner_filter(tenant_id, user_id, thread_id), {"_id": 0}
        )
        if not doc:
            raise HTTPException(404, "会话不存在")
        return doc

    async def save_display_messages(self, thread_id: str, messages: list, tenant_id: str, user_id: str):
        owner = owner_filter(tenant_id, user_id, thread_id)
        normalized = [DisplayMessage.model_validate(m).model_dump(exclude_none=True) for m in messages]
        now = datetime.now().isoformat()
        db = get_db()
        await db.display_messages.update_one(
            owner, {"$set": {"messages": normalized, "updated_at": now}}, upsert=True
        )
        await db.conversations.update_one(owner, {"$set": {"updated_at": now}})

    async def get_display_messages(self, thread_id: str, tenant_id: str, user_id: str) -> list:
        doc = await get_db().display_messages.find_one(
            owner_filter(tenant_id, user_id, thread_id), {"messages": 1}
        )
        return doc.get("messages", []) if doc else []

    async def get_conversations(self, user_id: str, tenant_id: str = "default") -> list:
        cursor = get_db().conversations.find(
            {"tenant_id": tenant_id, "user_id": user_id},
            {"_id": 0, "thread_id": 1, "title": 1, "created_at": 1, "updated_at": 1, "pending": 1},
        ).sort("updated_at", -1)
        return [doc async for doc in cursor]

    async def delete_conversation(self, thread_id: str, tenant_id: str, user_id: str):
        owner = owner_filter(tenant_id, user_id, thread_id)
        await self.require_conversation(thread_id, tenant_id, user_id)
        if self._checkpointer is not None:
            checkpoint_id = self.checkpoint_thread_id(tenant_id, user_id, thread_id)
            await self._checkpointer.adelete_thread(checkpoint_id)
        db = get_db()
        await db.order_reviews.update_many(
            {"tenant_id": tenant_id, "thread": thread_id, "owner": user_id,
             "state": {"$in": ["pending", "approved"]}},
            {"$set": {"state": "cancelled", "next_role": None}},
        )
        await db.display_messages.delete_one(owner)
        await db.harness_traces.delete_one(owner)
        await db.conversations.delete_one(owner)

    async def save_harness_trace(self, thread_id: str, trace: list, tenant_id: str, user_id: str):
        await get_db().harness_traces.update_one(
            owner_filter(tenant_id, user_id, thread_id),
            {"$set": {"trace": trace, "updated_at": datetime.now().isoformat()}},
            upsert=True,
        )

    async def save_approval_audit(
        self, thread_id: str, tenant_id: str, user_id: str, trace_id: str, summary: dict
    ):
        """只记决策、操作与摘要。审计写入失败时不执行决策。"""
        now = datetime.now(timezone.utc)
        grant = {}
        if summary["kind"] == "hitl_approval":
            # 授权窗口从人工决定起算，待审批卡本身不受影响。此字段不能创建 TTL 索引。
            grant["grant_expires_at"] = now + timedelta(minutes=5)
            grant["_id"] = f"{tenant_id}:{user_id}:{summary['interrupt_id']}"
        await get_db().approval_audit.insert_one({
            **owner_filter(tenant_id, user_id, thread_id),
            "trace_id": trace_id,
            **summary,
            **grant,
            "created_at": now.isoformat(),
        })

    async def close(self):
        """关闭资源（managed 模式销毁独立沙箱，共享容器保留）。"""
        for key in list(self._agents.keys()):
            await asyncio.to_thread(self._release_sandbox, key)
        self._agents.clear()
        self._initialized = False
        try:
            if self._store is not None:
                self._store.close()
        except Exception:
            pass
        try:
            if self._mongo_client is not None:
                self._mongo_client.close()
        except Exception:
            pass


# 全局单例
agent_loader = AgentLoader()
