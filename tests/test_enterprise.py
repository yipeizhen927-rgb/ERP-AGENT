import asyncio
import time
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from src.api_view import security
from src.api_view.reviews import stages
from src.mcp_server import trace
from src.mcp_server.http_base import erp_client


def test_identity_provider_requires_issuer_audience_and_department(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = Mock()
    keys.get_signing_key_from_jwt.return_value = SimpleNamespace(key=private.public_key())
    monkeypatch.setattr(security, "signing_keys", lambda url: keys)
    monkeypatch.setattr(security, "AUTH_MODE", "oidc")
    monkeypatch.setattr(security, "APP_ENV", "prod")
    monkeypatch.setattr(security, "OIDC_ISSUER", "https://id.example.org")
    monkeypatch.setattr(security, "OIDC_AUDIENCE", "procurement")
    now = int(time.time())
    claims = dict(iss=security.OIDC_ISSUER, aud="procurement", iat=now, exp=now + 120,
                  sub="alice", department_id="assembly", tenant_id="factory", roles=["procurement_buyer"])

    def token(**changes):
        return jwt.encode({**claims, **changes}, private, algorithm="RS256", headers={"kid": "test"})

    assert security.decode_token(token()).department_id == "assembly"
    for bad in (token(iss="wrong"), token(aud="other"), token(department_id=""),
                security.create_token("factory", "alice")):
        with pytest.raises(HTTPException) as err:
            security.decode_token(bad)
        assert err.value.status_code == 401


def test_finance_threshold_uses_batch_total(monkeypatch):
    from decimal import Decimal
    from src.api_view import reviews
    monkeypatch.setattr(reviews, "FINANCE_LIMIT", Decimal("10000"))
    item = {"tool_name": "order_create", "order_data": {"totalAmount": 5000}}
    assert stages([item]) == ["procurement_approver"]
    assert stages([item, item]) == ["procurement_approver", "finance_approver"]
    assert "finance_approver" in stages([{"tool_name": "order_update", "order_data": {}}])


@pytest.mark.parametrize("change, expected, commits", [
    ({"inventoryValid": False}, 412, 0), ({"version": 4}, 412, 0),
    ({"status": 0}, 412, 0), ({"validationToken": ""}, 412, 0),
    ({"conflict": True}, 412, 1), ({"missing_receipt": True}, 502, 1), ({}, 200, 1),
])
def test_erp_transaction_guard(monkeypatch, change, expected, commits):
    calls = []

    def handle(request):
        if request.url.path == "/api/orders/prepare":
            return httpx.Response(200, json={"code": 200, "data": {
                "version": 3, "status": 1, "inventoryValid": True, "validationToken": "ticket", **change,
            }})
        calls.append(request)
        assert request.headers["If-Match"] == '"3"'
        assert request.headers["Idempotency-Key"] == "key"
        if change.get("conflict"):
            return httpx.Response(412, json={"code": 412})
        return httpx.Response(200, json={"code": 200},
                              headers={} if change.get("missing_receipt") else {"Idempotency-Key": "key"})

    async def run():
        trace.bind("trace", "t1", "buyer")
        trace.set_write_key("key")
        async with httpx.AsyncClient(base_url="https://erp.test", transport=httpx.MockTransport(handle)) as client:
            monkeypatch.setattr(erp_client, "_client", client)
            return await erp_client.commit_order("order_update_status", {"id": 5, "expected_version": 3, "status": 2})

    assert asyncio.run(run())["code"] == expected
    assert len(calls) == commits


def test_production_sandbox_requires_tls_files(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "APP_ENV", "prod")
    monkeypatch.setenv("DOCKER_HOST", "tcp://sandbox.internal:2376")
    monkeypatch.setenv("DOCKER_CERT_PATH", str(tmp_path))
    monkeypatch.setenv("DOCKER_TLS_VERIFY", "1")
    with pytest.raises(RuntimeError):
        security.validate_sandbox_transport()
    for name in ("ca.pem", "cert.pem", "key.pem"):
        (tmp_path / name).touch()
    security.validate_sandbox_transport()
    monkeypatch.setenv("DOCKER_TLS_VERIFY", "0")
    with pytest.raises(RuntimeError):
        security.validate_sandbox_transport()


def test_live_eval_requires_complete_sse_and_expected_tools():
    from evals.run_eval import run_live

    def respond(request):
        assert request.url.path == "/api/chat/stream"
        return httpx.Response(200, text=(
            'event: tool_start\ndata: {"name":"supplier_page"}\n\n'
            'event: token\ndata: {"content":"供应商"}\n\n'
            'event: done\ndata: {}\n\n'
        ))

    with httpx.Client(base_url="https://test.local", transport=httpx.MockTransport(respond)) as client:
        cases = [{"id": tool, "message": "查询", "expect_tools": [tool], "expect_any": ["供应商"]}
                 for tool in ["supplier_page", "inventory_warning"]]
        result = run_live(cases, client)
        assert result["passed"] == result["failed"] == 1
