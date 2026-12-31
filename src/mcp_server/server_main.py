"""
MCP Server 入口
FastMCP 实例创建，注册所有 tools；支持 SSE / Streamable HTTP，支持内部 token 鉴权。
"""
import sys
import os
import secrets
from urllib.parse import urlsplit
from contextlib import asynccontextmanager

# Windows 控制台默认 GBK，输出 emoji/中文日志会抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware
from fastmcp.server.dependencies import get_http_headers
from fastmcp.exceptions import AuthorizationError

from src.mcp_server.server_config import (
    APP_ENV,
    ERP_BASE_URL,
    ERP_SERVICE_TOKEN,
    IDEMPOTENCY_REQUIRED,
    IDEMPOTENCY_TTL_SECONDS,
    MCP_HOST,
    MCP_PORT,
    MCP_TRANSPORT,
    MCP_STREAMABLE_PATH,
    MCP_AUTH_TOKEN,
)
from src.mcp_server import trace as mcp_trace
from src.mcp_server.http_base import erp_client
from src.mcp_server.idempotency import idempotency_store
from src.identity import valid_id
from src.agent.log_utils import mcp_logger
from src.mcp_server.tools.suppliers_tools import register_supplier_tools
from src.mcp_server.tools.parts_tools import register_parts_tools
from src.mcp_server.tools.order_tools import register_order_tools
from src.mcp_server.tools.inventory_tools import register_inventory_tools


class InternalTokenMiddleware(Middleware):
    """校验调用方内部 token（生产必须开启；为空表示 dev 不校验）。"""

    def __init__(self, token: str):
        self._token = token

    async def on_request(self, context, call_next):
        if self._token:
            try:
                raw_headers = get_http_headers(
                    include={"authorization", "x-mcp-token"}
                ) or {}
                headers = {str(k).lower(): v for k, v in dict(raw_headers).items()}
            except Exception:
                headers = {}
            auth = str(headers.get("authorization", ""))
            provided = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            provided = provided or str(headers.get("x-mcp-token", "")).strip()
            if not secrets.compare_digest(provided.encode(), self._token.encode()):
                raise AuthorizationError("invalid MCP internal token")
        return await call_next(context)


class TraceMiddleware(Middleware):
    """把 Web 端传入的 traceId/tenant/user 注入 MCP 上下文，再透传给 Java ERP。"""

    async def on_request(self, context, call_next):
        try:
            raw = get_http_headers(
                include={"x-request-id", "x-tenant-id", "x-user-id", "x-approval-id", "x-approved-actions"}
            ) or {}
            headers = {str(k).lower(): v for k, v in dict(raw).items()}
        except Exception:
            headers = {}
        for key in ("x-tenant-id", "x-user-id", "x-approval-id", "x-request-id"):
            if headers.get(key) and not valid_id(headers[key]):
                raise AuthorizationError("invalid request context")
        mcp_trace.bind(
            headers.get("x-request-id", ""),
            headers.get("x-tenant-id", ""),
            headers.get("x-user-id", ""),
            headers.get("x-approval-id", ""),
            headers.get("x-approved-actions", "").split(","),
        )
        trace_id = headers.get("x-request-id", "")
        if trace_id:
            mcp_logger.info(
                f"MCP request trace={trace_id} tenant={headers.get('x-tenant-id','')} "
                f"user={headers.get('x-user-id','')}"
            )
        return await call_next(context)


    async def on_call_tool(self, context, call_next):
        if APP_ENV == "prod" and not all(mcp_trace.actor()):
            raise AuthorizationError("missing tenant or user")
        return await call_next(context)


def validate_mcp_config():
    if APP_ENV not in {"prod", "dev"} or MCP_TRANSPORT not in {"streamable-http", "sse"}:
        raise RuntimeError("无效的运行环境或 MCP 传输协议")
    if IDEMPOTENCY_TTL_SECONDS <= 0:
        raise RuntimeError("幂等有效期必须为正数")
    if APP_ENV == "prod":
        if len(MCP_AUTH_TOKEN.strip()) < 32 or not IDEMPOTENCY_REQUIRED:
            raise RuntimeError("生产环境必须配置至少 32 字符的 MCP_AUTH_TOKEN 并启用幂等存储")
        endpoint = urlsplit(ERP_BASE_URL)
        if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username is not None
                or endpoint.query or endpoint.fragment):
            raise RuntimeError("生产 ERP_BASE_URL 必须是无凭证、无查询参数的 HTTPS 服务地址")
        if not ERP_SERVICE_TOKEN or ERP_SERVICE_TOKEN == MCP_AUTH_TOKEN:
            raise RuntimeError("生产环境需要独立的 ERP_SERVICE_TOKEN")
    elif not MCP_AUTH_TOKEN and MCP_HOST not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("未鉴权的开发 MCP 只能监听本机")


@asynccontextmanager
async def lifespan(server):
    validate_mcp_config()
    try:
        yield
    finally:
        await erp_client.close()
        idempotency_store.close()


# 创建 MCP Server 实例
mcp = FastMCP(
    name="ERP-Procurement-MCP",
    lifespan=lifespan,
    instructions="摩托车零部件采购管理系统 MCP 网关，提供供应商、零部件、订单、库存查询和管理能力。",
)
if MCP_AUTH_TOKEN:
    mcp.add_middleware(InternalTokenMiddleware(MCP_AUTH_TOKEN))
mcp.add_middleware(TraceMiddleware())

# 注册所有工具
register_supplier_tools(mcp)
register_parts_tools(mcp)
register_order_tools(mcp)
register_inventory_tools(mcp)


if __name__ == "__main__":
    print(
        f"[MCP] Starting on {MCP_HOST}:{MCP_PORT} "
        f"transport={MCP_TRANSPORT} auth={'on' if MCP_AUTH_TOKEN else 'off'}"
    )
    if MCP_TRANSPORT == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host=MCP_HOST,
            port=MCP_PORT,
            path=MCP_STREAMABLE_PATH,
            stateless_http=True,
            json_response=True,
        )
    else:
        mcp.run(transport="sse", host=MCP_HOST, port=MCP_PORT)
