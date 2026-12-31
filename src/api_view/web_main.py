"""
FastAPI 应用入口（生产加固版）

- 启动前校验安全配置（生产禁止无鉴权）
- TraceContextMiddleware：traceId / 延迟 / 状态码指标
- CORS 白名单
- /metrics Prometheus、/health、/ready
- lifespan 初始化持久化与异步偏好 worker
"""
import asyncio
import os
import sys
from contextlib import asynccontextmanager

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .api.chat import router as chat_router
from .api.history import router as history_router
from .agent_loader import agent_loader
from .security import Identity, get_identity, log_security_boot_info, require_roles, validate_security_config, validate_sandbox_transport
from .web_config import close_mongo_client
from ..agent.config import ALLOWED_ORIGINS, APP_ENV, AUTH_MODE, METRICS_ENABLED
from ..downloads import file_path
from ..agent.log_utils import web_logger
from ..agent.observability import TraceContextMiddleware, metrics_response


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    validate_security_config()
    validate_sandbox_transport()
    log_security_boot_info()
    web_logger.info("Starting ERP Agent Web Server...")
    try:
        await agent_loader.initialize()
        yield
    finally:
        from ..agent.memory.preference_worker import stop_worker
        await stop_worker()
        await agent_loader.close()
        await close_mongo_client()


app = FastAPI(
    title="DeepAgent 智能采购助手",
    description="基于 Harness Engineering 架构的摩托车零部件采购智能助手 API",
    version="1.0.0",
    lifespan=lifespan,
)

# Trace / metrics
app.add_middleware(TraceContextMiddleware)

# CORS 白名单（生产不要用 *）
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS or ["*"],
    allow_credentials=False,
    expose_headers=["X-Request-Id", "X-Thread-Id", "Retry-After"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(chat_router)
app.include_router(history_router)
from .reviews import router as review_router
app.include_router(review_router)

@app.get("/api/download/{filename}")
async def download_file(filename: str, identity: Identity = Depends(get_identity)):
    """仅允许访问当前租户与账号生成的文件。"""
    try:
        target = file_path(identity.tenant_id, identity.user_id, filename)
    except ValueError:
        raise HTTPException(404, "文件不存在") from None
    if not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(
        target, filename=filename,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                 "Content-Security-Policy": "default-src 'none'; sandbox"},
    )


@app.get("/api/auth/me")
async def me(identity: Identity = Depends(get_identity)):
    return {"tenant_id": identity.tenant_id, "user_id": identity.user_id,
            "username": identity.username, "roles": identity.roles, "department_id": identity.department_id}


@app.get("/api/auth/config")
async def auth_config():
    return {"development": APP_ENV == "dev" and AUTH_MODE != "oidc", "demo": getattr(app.state, "demo", False)}


@app.get("/")
async def root():
    return {"message": "DeepAgent 智能采购助手 API", "version": "1.0.0"}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready():
    """就绪探针：检查 MongoDB 连接。"""
    try:
        client = agent_loader._mongo_client
        if client is None:
            raise RuntimeError("mongo not initialized")
        await asyncio.to_thread(client.admin.command, "ping")
        return {"status": "ready"}
    except Exception:
        raise HTTPException(status_code=503, detail="持久化服务未就绪") from None

if APP_ENV == "dev" and AUTH_MODE != "oidc":
    @app.post("/api/auth/dev-token")
    async def dev_token(
        tenant_id: str = "default",
        user_id: str = "default_user",
        username: str = "用户",
    ):
        """仅开发环境：签发测试 JWT，方便前端联调生产鉴权模式。"""
        from .security import create_token
        return {
            "token": create_token(tenant_id, user_id, username, roles=("procurement_approver",)),
            "token_type": "Bearer",
        }

if METRICS_ENABLED:
    @app.get("/metrics", dependencies=[Depends(require_roles("metrics", "admin"))] if APP_ENV == "prod" else [])
    async def metrics():
        return metrics_response()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
