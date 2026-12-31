"""MCP 每个请求独立绑定身份、审批及追踪上下文。"""
from contextvars import ContextVar

_identity = ContextVar("mcp_actor", default=("", ""))
_trace = ContextVar("mcp_trace_id", default="")
_approval = ContextVar("mcp_approval_id", default="")
_grants = ContextVar("mcp_approved_actions", default=frozenset())
_write_key = ContextVar("erp_write_key", default="")


def bind(trace_id="", tenant_id="", user_id="", approval="", grants=()):
    _identity.set((tenant_id, user_id))
    _trace.set(trace_id)
    _approval.set(approval)
    _grants.set(frozenset(grants))
    _write_key.set("")


def actor() -> tuple[str, str]:
    return _identity.get()


def current_trace_id() -> str:
    return _trace.get()


def approval_id() -> str:
    return _approval.get()


def approved(digest: str) -> bool:
    return bool(approval_id()) and digest in _grants.get() and all(actor())


def set_write_key(key):
    return _write_key.set(key)


def reset_write_key(token):
    _write_key.reset(token)


def trace_headers() -> dict[str, str]:
    tenant, user = actor()
    headers = {
        "X-Request-Id": current_trace_id(), "X-Tenant-Id": tenant, "X-User-Id": user,
        "Idempotency-Key": _write_key.get(), "X-Approval-Id": approval_id(),
    }
    return {k: v for k, v in headers.items() if v}
