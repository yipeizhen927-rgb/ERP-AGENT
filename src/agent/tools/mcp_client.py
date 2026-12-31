"""
MCP 工具加载模块
使用 langchain-mcp-adapters 连接 MCP Server，加载经审核的 ERP 工具

生产级实现：
- 连接重试（指数退避）
- 连接健康检查
- 生产环境拒绝缺少 ERP 工具的 Agent，避免将降级状态写入缓存
"""
import asyncio
import time
from typing import List

import httpx
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from ..config import (
    APP_ENV,
    MCP_SERVER_URL,
    MCP_SSE_URL,
    MCP_STREAMABLE_URL,
    MCP_TRANSPORT,
    MCP_AUTH_TOKEN,
    MCP_TIMEOUT,
)
from ..log_utils import mcp_logger
from ..observability import trace_headers
from ...orders import ORDER_WRITES


class GatewayUnavailable(RuntimeError):
    """业务网关离线或没有发布要求的接口。"""


ERP_READ_TOOLS = frozenset({
    "supplier_query", "supplier_page", "supplier_get",
    "part_query", "part_search", "part_by_supplier", "part_page",
    "inventory_warning", "inventory_page", "inventory_check", "inventory_get",
    "order_page", "order_get", "order_search_details", "order_statistics",
})
PUBLISHED_TOOLS = ERP_READ_TOOLS | ORDER_WRITES


def _published_tools(tools):
    accepted = [tool for tool in tools if tool.name in PUBLISHED_TOOLS]
    names = {tool.name for tool in accepted}
    if len(accepted) != len(names) or (APP_ENV == "prod" and names != PUBLISHED_TOOLS):
        raise GatewayUnavailable("ERP 工具清单不完整或存在重名")
    return accepted


def _trace_http_client(headers=None, timeout=None, auth=None, **kwargs):
    """为每次 MCP 会话注入当前请求的 trace/tenant/user header。"""
    merged = dict(headers or {})
    merged.update(trace_headers())
    return httpx.AsyncClient(
        headers=merged,
        timeout=timeout,
        auth=auth,
        follow_redirects=False,
        **kwargs,
    )

# 重试配置
MAX_RETRIES = 3
RETRY_BASE_DELAY = 1.0  # 秒
RETRY_BACKOFF_FACTOR = 2.0

# 缓存（避免重复连接）
_cached_tools: List[BaseTool] | None = None
_cache_time: float = 0
CACHE_TTL = 300  # 5分钟缓存


async def load_mcp_tools(force_refresh: bool = False) -> List[BaseTool]:
    """
    异步加载 MCP 工具列表（带重试和缓存）.

    Args:
        force_refresh: 强制刷新缓存

    Returns:
        审核清单内的工具列表。生产连接失败时抛出 GatewayUnavailable。
    """
    global _cached_tools, _cache_time

    # 检查缓存
    if not force_refresh and _cached_tools is not None:
        if time.time() - _cache_time < CACHE_TTL:
            return _cached_tools

    use_streamable = MCP_TRANSPORT == "streamable-http"
    endpoint = MCP_STREAMABLE_URL if use_streamable else MCP_SSE_URL
    static_headers = (
        {"Authorization": f"Bearer {MCP_AUTH_TOKEN}"} if MCP_AUTH_TOKEN else {}
    )
    mcp_logger.info(
        f"Connecting to MCP Server: {endpoint} (transport={MCP_TRANSPORT})"
    )

    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            if use_streamable:
                connection = {
                    "transport": "streamable_http",
                    "url": endpoint,
                    "headers": static_headers,
                    "timeout": MCP_TIMEOUT,
                    "httpx_client_factory": _trace_http_client,
                }
            else:
                connection = {
                    "transport": "sse",
                    "url": endpoint,
                    "headers": static_headers,
                    "httpx_client_factory": _trace_http_client,
                }
            client = MultiServerMCPClient({"erp": connection})

            tools = _published_tools(await client.get_tools())

            if tools:
                _cached_tools = tools
                _cache_time = time.time()
                mcp_logger.info(
                    f"Loaded {len(tools)} MCP tools: {[t.name for t in tools]}"
                )
                return tools
            else:
                mcp_logger.warning("MCP Server returned 0 tools")
                return []

        except Exception as e:
            last_error = type(e).__name__
            delay = RETRY_BASE_DELAY * (RETRY_BACKOFF_FACTOR ** attempt)
            mcp_logger.warning(
                f"MCP connection attempt {attempt + 1}/{MAX_RETRIES} failed: {last_error}. "
                f"Retrying in {delay:.1f}s..."
            )
            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(delay)

    mcp_logger.error("MCP tool discovery failed after %d attempts (%s)", MAX_RETRIES, last_error)
    if APP_ENV == "prod":
        raise GatewayUnavailable("ERP 网关未就绪")
    return []


def load_mcp_tools_sync(force_refresh: bool = False) -> List[BaseTool]:
    """
    同步包装：加载 MCP 工具列表

    处理各种事件循环状态：
    - 无事件循环 → asyncio.run()
    - 有运行中的事件循环 → ThreadPoolExecutor + asyncio.run()
    """
    # 先检查缓存
    global _cached_tools, _cache_time
    if not force_refresh and _cached_tools is not None:
        if time.time() - _cache_time < CACHE_TTL:
            return _cached_tools

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        # 在异步上下文中（如 FastAPI startup）
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, load_mcp_tools(force_refresh))
            return future.result(timeout=30)
    else:
        # 无运行中的事件循环
        return asyncio.run(load_mcp_tools(force_refresh))


def invalidate_cache():
    """清除工具缓存（MCP Server 重启后调用）"""
    global _cached_tools, _cache_time
    _cached_tools = None
    _cache_time = 0
    mcp_logger.info("MCP tools cache invalidated")
