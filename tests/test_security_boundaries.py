"""生产配置、身份声明、导出文件与容器隔离的回归测试。"""
import asyncio
import time
from unittest.mock import Mock

import httpx
import jwt
import pytest
from fastapi import HTTPException

from src import downloads
from src.agent.backends import sandbox_setup
from src.agent.tool_policy import subagent_denied_tools
from src.api_view import security
from src.api_view.web_main import app
from src.mcp_server import server_main


@pytest.mark.parametrize("unsafe", [
    {"AUTH_MODE": "dev"}, {"JWT_SECRET": "short"}, {"MCP_AUTH_TOKEN": "a" * 40},
    {"ALLOWED_ORIGINS": ["*"]}, {"SANDBOX_SHARED": True}, {"SANDBOX_MODE": "existing"},
    {"SANDBOX_NETWORK_MODE": "bridge"}, {"SANDBOX_READ_ONLY": False},
])
def test_production_rejects_unsafe_config(monkeypatch, unsafe):
    valid = dict(
        APP_ENV="prod", AUTH_MODE="jwt", JWT_SECRET="a" * 40, MCP_AUTH_TOKEN="b" * 40,
        ALLOWED_ORIGINS=["https://erp.example.org"], SANDBOX_SHARED=False,
        SANDBOX_READ_ONLY=True, SANDBOX_MODE="managed", SANDBOX_NETWORK_MODE="none",
    )
    for key, value in valid.items():
        monkeypatch.setattr(security, key, value)
    security.validate_security_config()
    for key, value in unsafe.items():
        monkeypatch.setattr(security, key, value)
    with pytest.raises(RuntimeError):
        security.validate_security_config()


def test_mcp_config_requires_token_and_write_store(monkeypatch):
    monkeypatch.setattr(server_main, "APP_ENV", "prod")
    monkeypatch.setattr(server_main, "MCP_AUTH_TOKEN", "")
    with pytest.raises(RuntimeError):
        server_main.validate_mcp_config()
    monkeypatch.setattr(server_main, "MCP_AUTH_TOKEN", "b" * 40)
    monkeypatch.setattr(server_main, "IDEMPOTENCY_REQUIRED", False)
    with pytest.raises(RuntimeError):
        server_main.validate_mcp_config()


@pytest.mark.parametrize("claims", [
    {"sub": ".."}, {"sub": "buyer:2"}, {"tenant_id": "a/b"},
    {"roles": "procurement_approver"}, {"roles": [1]}, {"exp": None}, {"iat": None},
])
def test_rejects_malformed_claims(claims):
    now = int(time.time())
    payload = {"sub": "u1", "tenant_id": "t1", "iat": now, "exp": now + 60, **claims}
    token = jwt.encode({k: v for k, v in payload.items() if v is not None}, security.JWT_SECRET, algorithm="HS256")
    with pytest.raises(HTTPException) as exc:
        security.decode_token(token)
    assert exc.value.status_code == 401


def test_authorized_downloads_and_request_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(downloads, "ROOT", tmp_path.resolve())
    monkeypatch.setattr(security, "AUTH_MODE", "jwt")
    url = downloads.publish("factory", "Alice", "采购明细.csv", b"private")
    (tmp_path / "legacy.csv").write_bytes(b"unowned")

    def headers(tenant, user):
        token = security.create_token(tenant, user)
        return {"Authorization": "Bearer " + token, "X-User-Id": "Alice", "X-Tenant-Id": "factory"}

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://web") as client:
            owner = headers("factory", "Alice")
            response = await client.get(url, headers=owner)
            assert response.status_code == 200 and response.content == b"private"
            assert "no-store" in response.headers["Cache-Control"]
            assert response.headers["X-Request-Id"]
            for tenant, user in [("Factory", "Alice"), ("factory", "alice"), ("factory", "Bob")]:
                assert (await client.get(url, headers=headers(tenant, user))).status_code == 404
            assert (await client.get("/api/download/legacy.csv", headers=owner)).status_code == 404
            assert (await client.get(url, params={"token": security.create_token("factory", "Alice")})).status_code == 401

    asyncio.run(run())


def test_sandbox_creation_never_downgrades_on_failure(monkeypatch):
    client = Mock()
    client.containers.run.side_effect = RuntimeError("runtime unavailable")
    monkeypatch.setattr(sandbox_setup.docker, "from_env", lambda: client)
    with pytest.raises(RuntimeError, match="runtime unavailable"):
        sandbox_setup.create_secure_sandbox()
    client.containers.run.assert_called_once()
    args = client.containers.run.call_args.kwargs
    assert args["network_mode"] == "none" and args["read_only"] and args["user"] == "1000:1000"
    assert args["cap_drop"] == ["ALL"] and "cap_add" not in args
    assert any(opt.startswith("seccomp={") for opt in args["security_opt"])
    client.containers.get.assert_not_called()
    client.close.assert_called_once()


def test_tool_allowlist_requires_an_exact_name():
    tools = {"order_update", "order_update_status", "order_get"}
    assert subagent_denied_tools(tools, {"order_update"}) == {"order_get", "order_update_status"}


def test_running_sandbox_is_not_reclaimed(monkeypatch):
    from datetime import datetime, timedelta
    from src.agent.backends.sandbox_manager import sandbox_manager as manager, SandboxEntry, SandboxState
    from src.agent.backends.sandbox_proxy import SandboxBackendProxy

    key = "t1:buyer"
    backend = Mock(container_name="isolated-test")
    proxy = SandboxBackendProxy(backend)
    entry = SandboxEntry(backend, key, SandboxState.CLAIMED)
    monkeypatch.setattr(manager, "_entries", {entry.container_name: entry})
    monkeypatch.setattr(manager, "_user_map", {key: entry.container_name})
    monkeypatch.setattr(manager, "_active_runs", {})
    monkeypatch.setattr(manager, "_cleanup_mongodb_cache", Mock())
    manager.start_run(key, proxy)
    manager.start_run(key, proxy)
    manager.finish_run(key)
    entry.last_active_at = datetime.now() - timedelta(days=2)
    manager.cleanup_idle_sandboxes()
    backend.destroy_container.assert_not_called()
    manager.finish_run(key)
    manager.cleanup_idle_sandboxes()
    backend.destroy_container.assert_not_called()
    entry.last_active_at = datetime.now() - timedelta(days=2)
    manager.cleanup_idle_sandboxes()
    backend.destroy_container.assert_called_once()


def test_refuse_legacy_sandbox_mapping(mongo_db, mongo_uri, monkeypatch):
    from src.agent.backends.sandbox_manager import sandbox_manager as manager
    monkeypatch.setenv("MONGODB_URI", mongo_uri)
    monkeypatch.setenv("MONGODB_DB_NAME", mongo_db.name)
    mongo_db.sandbox_cache.insert_one({
        "user_id": "t:buyer", "container_name": "erp-sandbox", "container_id": "old",
    })
    client = Mock()
    client.containers.get.return_value = Mock(id="old", status="running", labels={})
    monkeypatch.setattr(sandbox_setup.docker, "from_env", lambda: client)
    assert manager._restore_from_mongodb("t:buyer") is None
    client.containers.get.return_value.remove.assert_not_called()
    client.close.assert_called_once()


def test_skills_share_one_catalog_across_prompt_and_sandbox():
    from src.agent.main_agent import _load_skills_prompt
    from src.agent.skill_catalog import SKILLS_DIR
    from src.agent.tools.load_skill import load_skill
    from src.agent.middlewares.skills_sync import SkillsSyncMiddleware

    prompt = _load_skills_prompt(SKILLS_DIR)
    assert "inventory-optimizer" in prompt
    assert "skill-management" not in prompt and "web-scraper" not in prompt
    assert "未找到" in load_skill.invoke({"skill_name": "inventory"})
    assert "SKILL.md" in load_skill.invoke({"skill_name": "inventory-optimizer"})
    backend = Mock(id="one")
    middleware = SkillsSyncMiddleware(SKILLS_DIR, backend)
    middleware._sync_to_sandbox()
    count = backend.write_file.call_count
    assert count > 0
    assert all("web-scraper" not in c.args[0] for c in backend.write_file.call_args_list)
    middleware._sync_to_sandbox()
    assert backend.write_file.call_count == count
    backend.id = "two"
    middleware._sync_to_sandbox()
    assert backend.write_file.call_count == 2 * count


def test_mcp_catalog_rejects_incomplete_gateway_and_ignores_extra_tools(monkeypatch):
    from types import SimpleNamespace
    from src.agent.tools import mcp_client

    monkeypatch.setattr(mcp_client, "APP_ENV", "prod")
    expected = [SimpleNamespace(name=name) for name in mcp_client.PUBLISHED_TOOLS]
    extra = SimpleNamespace(name="unaudited_write")
    assert mcp_client._published_tools([*expected, extra]) == expected
    with pytest.raises(mcp_client.GatewayUnavailable):
        mcp_client._published_tools(expected[:-1])
    with pytest.raises(mcp_client.GatewayUnavailable):
        mcp_client._published_tools([*expected, expected[0]])


def test_erp_service_credentials_and_cookie_isolation(monkeypatch):
    from src.mcp_server import http_base, trace

    monkeypatch.setattr(server_main, "APP_ENV", "prod")
    monkeypatch.setattr(server_main, "IDEMPOTENCY_REQUIRED", True)
    monkeypatch.setattr(server_main, "MCP_AUTH_TOKEN", "m" * 40)
    monkeypatch.setattr(server_main, "ERP_BASE_URL", "https://erp.test")
    for token in ("", "m" * 40):
        monkeypatch.setattr(server_main, "ERP_SERVICE_TOKEN", token)
        with pytest.raises(RuntimeError):
            server_main.validate_mcp_config()
    monkeypatch.setattr(server_main, "ERP_SERVICE_TOKEN", "service-test")
    server_main.validate_mcp_config()
    monkeypatch.setattr(server_main, "ERP_BASE_URL", "http://erp.test")
    with pytest.raises(RuntimeError):
        server_main.validate_mcp_config()

    monkeypatch.setattr(http_base, "ERP_BASE_URL", "https://erp.test")
    monkeypatch.setattr(http_base, "ERP_SERVICE_TOKEN", "service-test")
    monkeypatch.setattr(http_base.erp_client, "_client", None)
    users = []

    def handle(req):
        assert req.headers["Authorization"] == "Bearer service-test"
        assert "cookie" not in req.headers
        users.append(req.headers["X-User-Id"])
        return httpx.Response(202, json={"code": 200}, headers={"Set-Cookie": "session=private; Path=/"})

    async def run():
        client = http_base.erp_client
        original = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(
            transport=httpx.MockTransport(handle), **kw
        ))
        try:
            for user in ("one", "two"):
                trace.bind("req", "factory", user)
                result = await client.post("/api/orders/create")
                assert result["code"] == 202
            with pytest.raises(RuntimeError):
                await http_base._service_headers(httpx.Request("GET", "http://erp.test"))
        finally:
            await client.close()

    asyncio.run(run())
    assert users == ["one", "two"]
