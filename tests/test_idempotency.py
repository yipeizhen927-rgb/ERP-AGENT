import asyncio
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from pymongo.errors import AutoReconnect

from src.mcp_server import idempotency, trace
from src.mcp_server.tools import order_tools
from src.orders import action_digest, normalize_action


def run(coro):
    return asyncio.run(coro)


def test_unavailable_store_prevents_write(monkeypatch, order):
    fake = Mock()
    fake.begin.side_effect = AutoReconnect("offline")
    monkeypatch.setattr(idempotency, "idempotency_store", fake)
    fn = AsyncMock()
    result = run(idempotency.arun_idempotent("order_create", order, fn))
    assert json.loads(result)["code"] == 503
    fn.assert_not_awaited()


def test_idempotent_executes_once_and_isolates_owners(mongo_db, order):
    fn = AsyncMock(return_value={"code": 200, "data": {"id": 1}})

    async def submit(tenant, user, payload):
        trace.bind("trace", tenant, user)
        return await idempotency.arun_idempotent("order_create", payload, fn)

    first = run(submit("A", "alice", order))
    assert run(submit("A", "alice", dict(reversed(list(order.items()))))) == first
    assert json.loads(run(submit("A", "bob", order)))["code"] == 409
    assert json.loads(run(submit("A", "alice", {**order, "supplierId": 2})))["code"] == 409
    assert fn.await_count == 1
    assert run(submit("B", "alice", order)) == first
    assert fn.await_count == 2


def test_concurrent_retry_only_one_writer(mongo_db, order):
    async def scenario():
        trace.bind("req", "t", "u")
        rejected = AsyncMock(return_value={"code": 422})
        assert (await idempotency.arun_idempotent("order_create", order, rejected))["code"] == 422
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def send():
            calls.append(True)
            started.set()
            await release.wait()
            return {"code": 200}

        async def attempt():
            return await idempotency.arun_idempotent("order_create", order, send)

        tasks = [asyncio.create_task(attempt()) for _ in range(16)]
        await asyncio.wait_for(started.wait(), timeout=5)
        assert json.loads(await attempt())["code"] == 409
        release.set()
        results = await asyncio.gather(*tasks)
        assert len(calls) == 1
        assert {"code": 200} in results
        assert mongo_db.erp_write_requests.find_one()["status"] == "completed"

    run(scenario())


@pytest.mark.parametrize("response", [{"code": 500}, {"invalid": True}, httpx.ReadTimeout("lost ack")])
def test_uncertain_result_requires_reconciliation(mongo_db, response, order):
    fn = AsyncMock(side_effect=[response])

    async def scenario():
        for _ in range(2):
            result = await idempotency.arun_idempotent("order_create", order, fn)
            assert json.loads(result)["code"] == 503
        fn.assert_awaited_once()

    run(scenario())
    record = mongo_db.erp_write_requests.find_one()
    assert record["status"] == "unknown" and "expires_at" not in record


def test_update_and_status_enforce_approval_and_transition(monkeypatch, mongo_db):
    client = Mock()
    client.get = AsyncMock(return_value={"code": 200, "data": {"status": 1}})
    client.patch = AsyncMock(return_value={"code": 200})
    client.put = AsyncMock(return_value={"code": 200})
    monkeypatch.setattr(order_tools, "erp_client", client)

    async def send(name, args, approved=None):
        digest = action_digest(name, normalize_action(name, approved or args))
        trace.bind("request", "tenant", "alice", digest, (digest,))
        return json.loads(await order_tools._write(name, args))["code"]

    change = {"id": 9, "status": 2}
    assert run(send("order_update_status", change, {**change, "id": 10})) == 403
    assert run(send("order_update_status", {**change, "status": 4})) == 409
    for _ in range(2):
        assert run(send("order_update_status", change)) == 200
        assert run(send("order_update", {"id": 9, "order_data": '{"remark":"test"}'})) == 200
    client.patch.assert_awaited_once_with("/api/orders/update-status/9", params={"status": 2})
    client.put.assert_awaited_once_with("/api/orders/update/9", json_data={"remark": "test"})


def test_production_requires_database_approval_even_with_headers(mongo_db, monkeypatch, order):
    monkeypatch.setattr(idempotency, "APP_ENV", "prod")
    send = AsyncMock(return_value={"code": 200})
    digest = action_digest("order_create", order)
    trace.bind("req", "tenant", "buyer", "approval", (digest,))
    mongo_db.approval_audit.insert_one({
        "tenant_id": "other", "user_id": "buyer", "trace_id": "req", "interrupt_id": "approval",
        "actions": [{"decision": "approve", "digest": digest}],
    })
    response = run(idempotency.arun_idempotent("order_create", order, send))
    assert json.loads(response)["code"] == 403
    send.assert_not_awaited()
    assert not mongo_db.erp_write_requests.count_documents({})


@pytest.mark.parametrize("current", [[], {"code": 200, "success": False, "data": {"status": 0}}])
def test_unconfirmed_current_status_blocks_patch(mongo_db, monkeypatch, current):
    client = Mock(get=AsyncMock(return_value=current), patch=AsyncMock())
    monkeypatch.setattr(order_tools, "erp_client", client)
    args = {"id": 9, "status": 1}
    digest = action_digest("order_update_status", args)
    trace.bind("request", "tenant", "buyer", "approval", (digest,))
    result = run(order_tools._write("order_update_status", args))
    assert json.loads(result)["code"] == 412
    client.patch.assert_not_awaited()


def test_one_time_production_grant_survives_cache_expiration(mongo_db, monkeypatch, order):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setattr(idempotency, "APP_ENV", "prod")
    digest = action_digest("order_create", order)
    now = datetime.now(timezone.utc)
    audit = mongo_db.approval_audit
    audit.insert_one({
        "tenant_id": "factory", "user_id": "buyer", "trace_id": "req",
        "interrupt_id": "approval", "kind": "hitl_approval",
        "grant_expires_at": now - timedelta(seconds=1),
        "actions": [{"decision": "approve", "digest": digest}],
    })
    send = AsyncMock(return_value={"code": 200})

    async def submit():
        trace.bind("req", "factory", "buyer", "approval", (digest,))
        return await idempotency.arun_idempotent("order_create", order, send)

    assert json.loads(run(submit()))["code"] == 403
    send.assert_not_awaited()
    audit.update_one({}, {"$set": {"grant_expires_at": now + timedelta(minutes=5)}})

    async def race():
        return await asyncio.gather(*(submit() for _ in range(8)))

    results = run(race())
    assert results.count({"code": 200}) == 1
    assert sum(isinstance(r, str) and json.loads(r)["code"] == 403 for r in results) == 7
    mongo_db.erp_write_requests.delete_one({"status": "completed"})
    assert json.loads(run(submit()))["code"] == 403
    assert audit.find_one()["actions"][0]["execution"] == "completed"
    send.assert_awaited_once()
