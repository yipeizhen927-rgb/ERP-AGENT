"""
MCP Server 配置模块
ERP 后端地址 + MCP 监听配置
"""
import os
from ..agent.env_utils import get_env

# Java ERP 后端地址
APP_ENV = get_env("APP_ENV", "dev")
ERP_BASE_URL = get_env("ERP_BASE_URL", "http://127.0.0.1:8081")

ERP_SERVICE_TOKEN = get_env("ERP_SERVICE_TOKEN", "").strip()

# MCP Server 监听配置
MCP_HOST = os.getenv("MCP_HOST", "127.0.0.1")
MCP_PORT = int(os.getenv("MCP_PORT", "9000"))
# 生产推荐 streamable-http；sse 仅用于兼容旧客户端
MCP_TRANSPORT = os.getenv("MCP_TRANSPORT", "streamable-http")
MCP_STREAMABLE_PATH = os.getenv("MCP_STREAMABLE_PATH", "/mcp")
MCP_AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")

# HTTP 客户端配置
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "30"))
HTTP_MAX_CONNECTIONS = int(os.getenv("HTTP_MAX_CONNECTIONS", "20"))

# 幂等存储（有副作用工具防重复执行）
MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "erp_agent")
IDEMPOTENCY_REQUIRED = os.getenv("IDEMPOTENCY_REQUIRED", "true").lower() in ("1", "true", "yes")
IDEMPOTENCY_TTL_SECONDS = int(os.getenv("IDEMPOTENCY_TTL_SECONDS", "86400"))
