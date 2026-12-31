"""从真实 FastAPI + LangGraph 中断经 MCP 客户端到模拟 ERP，不使用外部凭证。"""
import asyncio
import json
import pytest
from unittest.mock import AsyncMock

from pymongo.errors import AutoReconnect
from src.api_view.conversations import conversation_lease

import httpx
from langgraph.graph import StateGraph, MessagesState, START, END
from langgraph.types import interrupt
from langchain_core.messages import AIMessage

from src.api_view.agent_loader import agent_loader
from src.api_view.web_main import app
from src.api_view import security
from src.agent.tools import mcp_client
from src.mcp_server import idempotency, server_main
from src.mcp_server.http_base import erp_client


def _events(response):
    assert response.status_code == 200, response.text
    return [
        (event.splitlines()[0].split(": ")[1], json.loads(event.splitlines()[1][6:]))
        for event in response.text.strip().split("\n\n")
    ]


@pytest.mark.parametrize("enterprise, reject", [(False, False), (True, False), (True, True)])
def test_approval_flow(mongo_db, order, monkeypatch, enterprise, reject):
    from src.mcp_server import server_config
    from src.api_view import reviews
    from decimal import Decimal

    calls = []
    action = {"name": "order_create", "args": {"order_data": json.dumps(order)}}

    async def fake_erp(req):
        if enterprise:
            if req.url.path == "/api/orders/prepare":
                assert "Idempotency-Key" not in req.headers
                return httpx.Response(200, json={"code": 200, "data": {
                    "validationToken": "checked", "inventoryValid": True,
                }})
            calls.append(req)
            return httpx.Response(200, json={"code": 200, "data": {"id": 44}},
                                  headers={"Idempotency-Key": req.headers["Idempotency-Key"]})
        calls.append(req)
        return httpx.Response(200, json={"code": 200, "data": {"id": 44}})

    async def run():
        gateway = server_main.mcp.http_app(path="/mcp", stateless_http=True, json_response=True)
        factory = mcp_client._trace_http_client
        monkeypatch.setattr(
            mcp_client, "_trace_http_client",
            lambda **kwargs: factory(transport=httpx.ASGITransport(app=gateway), **kwargs),
        )
        monkeypatch.setattr(mcp_client, "MCP_STREAMABLE_URL", "http://gateway/mcp")
        monkeypatch.setattr(mcp_client, "MAX_RETRIES", 1)
        monkeypatch.setattr(mcp_client, "_cached_tools", None)
        monkeypatch.setattr(security, "AUTH_MODE", "jwt")
        monkeypatch.setattr(idempotency, "APP_ENV", "prod")
        token = security.create_token("t1", "buyer", department_id="A",
                                      roles=("procurement_buyer", "procurement_approver"))
        auth = {"Authorization": f"Bearer {token}"}
        async with app.router.lifespan_context(app), gateway.router.lifespan_context(gateway):
            if enterprise:
                monkeypatch.setattr(security, "APP_ENV", "prod")
                monkeypatch.setattr(server_config, "APP_ENV", "prod")
                monkeypatch.setattr(reviews, "FINANCE_LIMIT", Decimal("0.30"))
            async with httpx.AsyncClient(base_url="http://erp", transport=httpx.MockTransport(fake_erp)) as client:
                monkeypatch.setattr(erp_client, "_client", client)
                tools = {t.name: t for t in await mcp_client.load_mcp_tools()}
                assert "order_create" in tools
                assert "inventory_inbound" not in tools
                assert len(tools) == 18

                async def approve(state):
                    decision = interrupt({"action_requests": [action]})
                    if decision["decisions"][0]["type"] == "approve":
                        result = await tools["order_create"].ainvoke(action["args"])
                        return {"messages": [AIMessage(content=str(result))]}
                    return {"messages": [AIMessage(content="已拒绝")]}

                graph = StateGraph(MessagesState)
                graph.add_node("approve", approve)
                graph.add_edge(START, "approve")
                graph.add_edge("approve", END)
                agent = graph.compile(checkpointer=agent_loader._checkpointer)

                async def get_agent(*args):
                    return {"agent": agent}
                monkeypatch.setattr(agent_loader, "get_agent", get_agent)

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://web", headers=auth) as web:
                    thread = "thread1"
                    url = f"/api/chat/{thread}"
                    create = {"message": "订购 3 个轴承", "thread_id": thread, "user_id": "another"}
                    events = _events(await web.post("/api/chat/stream", json=create))
                    assert events[-1][0] == "done", events
                    card = dict(events)["interrupt"]
                    assert card["order_data"]["totalAmount"] == 0.30
                    assert (await web.get(url + "/state")).json()["interrupt"] == card
                    assert (await web.get("/api/history")).json()["conversations"][0]["pending"]
                    assert (await web.post("/api/chat/stream", json=create)).status_code == 409
                    data = {"interrupt_id": card["interrupt_id"], "resume_data": {"decisions": [{"type": "approve"}]}}
                    assert not calls
                    for tenant, user in [("t1", "other"), ("t2", "buyer")]:
                        other = {"Authorization": "Bearer " + security.create_token(tenant, user, department_id="A")}
                        for path in [url + "/history", url + "/state", f"/api/history/{thread}/messages", f"/api/history/{thread}/approvals"]:
                            assert (await web.get(path, headers=other)).status_code == 404
                        assert (await web.post(url + "/resume", json=data, headers=other)).status_code == 404
                        assert (await web.delete(f"/api/history/{thread}", headers=other)).status_code == 404
                        if tenant == "t1":
                            assert (await web.post("/api/chat/stream", json=create, headers=other)).status_code == 404
                    denied = {"Authorization": "Bearer " + security.create_token("t1", "buyer", department_id="A")}
                    assert (await web.post(url + "/resume", json=data, headers=denied)).status_code == 403
                    assert (await web.post(url + "/resume", json={**data, "interrupt_id": "stale"})).status_code == 409
                    assert not calls
                    async with conversation_lease("t1", thread):
                        assert (await web.post(url + "/resume", json=data)).status_code == 409
                        assert (await web.delete(f"/api/history/{thread}")).status_code == 409
                    if enterprise:
                        def reviewer(user, department="A"):
                            jwt_token = security.create_token(
                                "t1", user, department_id=department,
                                roles=("procurement_approver", "finance_approver"),
                            )
                            return {"Authorization": "Bearer " + jwt_token}

                        manager, finance = reviewer("manager"), reviewer("finance")
                        endpoint = "/api/reviews/" + card["interrupt_id"]
                        approve = {"role": "procurement_approver", "decision": "approve"}
                        assert (await web.post(url + "/resume", json=data)).status_code == 409
                        for h in (auth, reviewer("manager", "B")):
                            assert (await web.get("/api/reviews", headers=h)).json() == []
                            assert (await web.post(endpoint, headers=h, json=approve)).status_code == 404
                        items = (await web.get("/api/reviews", headers=manager)).json()
                        assert len(items) == 1 and "thread" not in items[0]
                        assert (await web.post(endpoint, headers=manager, json=approve)).json()["state"] == "pending"
                        assert (await web.post(url + "/resume", json=data)).status_code == 409
                        approve["role"] = "finance_approver"
                        assert (await web.post(endpoint, headers=manager, json=approve)).status_code == 404
                        if reject:
                            refusal = {**approve, "decision": "reject"}
                            assert (await web.post(endpoint, headers=finance, json=refusal)).json()["state"] == "rejected"
                            assert (await web.post(endpoint, headers=finance, json=approve)).status_code == 404
                            pending = (await web.get(url + "/state")).json()["interrupt"]
                            assert not pending["can_approve"] and pending["review"]["state"] == "rejected"
                            assert (await web.post(url + "/resume", json=data)).status_code == 409
                            assert not calls
                            return
                        assert (await web.post(endpoint, headers=finance, json=approve)).json()["state"] == "approved"
                        assert (await web.get(url + "/state")).json()["interrupt"]["can_approve"]
                    with monkeypatch.context() as patch:
                        patch.setattr(agent_loader, "save_approval_audit", AsyncMock(side_effect=AutoReconnect()))
                        assert (await web.post(url + "/resume", json=data)).status_code == 503
                    assert not calls
                    response = await web.post(url + "/resume", json=data)
                    events = _events(response)
                    assert events[-1][0] == "done", events
                    assert not events[-1][1]["interrupted"]
                    assert len(calls) == 1, events
                    req = calls[0]
                    assert req.url.path == ("/api/orders/commit" if enterprise else "/api/orders/create")
                    assert req.headers["X-Request-Id"] == response.headers["X-Request-Id"]
                    assert req.headers["X-User-Id"] == "buyer"
                    assert req.headers["X-Tenant-Id"] == "t1"
                    assert req.headers["Idempotency-Key"]
                    body = json.loads(req.content)
                    assert (body["order"] if enterprise else body) == card["order_data"]
                    assert (await web.post(url + "/resume", json=data)).status_code == 409
                    assert len(calls) == 1
                    audit = mongo_db.approval_audit.find_one()
                    assert audit["actions"][0]["decision"] == "approve"
                    assert audit["actions"][0]["execution"] == "completed"
                    from pymongo.errors import DuplicateKeyError
                    with pytest.raises(DuplicateKeyError):
                        await agent_loader.save_approval_audit(
                            thread, "t1", "buyer", "another-request",
                            {"kind": "hitl_approval", "interrupt_id": card["interrupt_id"],
                             "actions": audit["actions"]},
                        )
                    record = (await web.get(f"/api/history/{thread}/approvals")).json()["records"][0]
                    assert "write_key" not in record["actions"][0]
                    assert record["actions"][0]["execution"] == "completed"
                    assert "resume_data" not in audit
                    assert (await web.delete(f"/api/history/{thread}")).status_code == 200
                    assert not mongo_db.checkpoints.count_documents({})
                    assert not mongo_db.display_messages.count_documents({})
                    assert (await web.get(url + "/history")).status_code == 404

    asyncio.run(run())
