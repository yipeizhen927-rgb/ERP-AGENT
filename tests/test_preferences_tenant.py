from types import SimpleNamespace

from src.agent.schema import (
    load_user_preferences,
    merge_user_preferences,
    UserPreferences,
)


class FakeStore:
    def __init__(self):
        self.data = {}

    def get(self, namespace, key):
        value = self.data.get((tuple(namespace), key))
        return None if value is None else SimpleNamespace(value=value)

    def put(self, namespace, key, value):
        self.data[(tuple(namespace), key)] = value
        return SimpleNamespace(namespace=tuple(namespace), key=key, value=value)


def test_preferences_isolated_by_tenant_and_user():
    store = FakeStore()
    merge_user_preferences(store, "u1", {"preferred_chart_type": "pie"}, tenant_id="t1")
    merge_user_preferences(store, "u1", {"preferred_chart_type": "line"}, tenant_id="t2")
    merge_user_preferences(store, "u2", {"preferred_chart_type": "bar"}, tenant_id="t1")

    assert load_user_preferences(store, "u1", "t1").preferred_chart_type == "pie"
    assert load_user_preferences(store, "u1", "t2").preferred_chart_type == "line"
    assert load_user_preferences(store, "u2", "t1").preferred_chart_type == "bar"


def test_preferences_incremental_merge():
    store = FakeStore()
    merge_user_preferences(store, "u1", {"recent_suppliers": ["博世"]}, tenant_id="t1")
    merge_user_preferences(
        store,
        "u1",
        {"recent_suppliers": ["电装"], "preferred_output": "table"},
        tenant_id="t1",
    )
    prefs = load_user_preferences(store, "u1", "t1")
    assert prefs.recent_suppliers == ["博世", "电装"]
    assert prefs.preferred_output == "table"
    assert prefs.preferred_chart_type == UserPreferences().preferred_chart_type


def test_async_preferences_worker_drains_and_resets(monkeypatch):
    import asyncio
    from langchain_core.messages import HumanMessage
    from src.agent.memory import preference_worker as worker
    from src.agent.middlewares import memory_update

    store = FakeStore()
    runtime = SimpleNamespace(config={"configurable": {"tenant_id": "tenant2", "user_id": "buyer"}})
    monkeypatch.setattr(worker, "REDIS_URL", "")
    monkeypatch.setattr(memory_update, "ASYNC_PREFERENCE", True)
    middleware = memory_update.MemoryUpdateMiddleware(store)

    async def run():
        assert await worker.ensure_worker(store)
        try:
            await middleware.aafter_agent({"messages": [HumanMessage("以后都用折线图")]}, runtime)
            assert worker._queue.qsize() == 1
        finally:
            await worker.stop_worker()
        assert not await worker.enqueue("tenant2", "buyer", {"preferred_chart_type": "bar"})

    asyncio.run(run())
    assert load_user_preferences(store, "buyer", "tenant2").preferred_chart_type == "line"
    assert load_user_preferences(store, "buyer", "tenant1") == UserPreferences()
