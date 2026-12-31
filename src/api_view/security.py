"""
身份认证与租户上下文。

- 生产：`AUTH_MODE=oidc` 或 `AUTH_MODE=jwt`，从 `Authorization: Bearer <JWT>` 解析 tenant_id/user_id
- 开发：`AUTH_MODE=dev`，从 `X-Tenant-Id` / `X-User-Id` / `X-Username` 读取（便于联调）

禁止再信任请求体里的 user_id —— 身份必须由服务端鉴权结果决定。
"""
from __future__ import annotations

import asyncio
import os
import time
from functools import lru_cache
from urllib.parse import urlsplit
from dataclasses import dataclass
from typing import Optional

import jwt
from fastapi import Depends, Header, HTTPException, Request, status

from ..agent.config import (
    APP_ENV,
    ALLOWED_ORIGINS,
    MCP_AUTH_TOKEN,
    SANDBOX_MODE,
    SANDBOX_SHARED,
    SANDBOX_READ_ONLY,
    SANDBOX_NETWORK_MODE,

    AUTH_MODE,
    DEFAULT_TENANT,
    DEFAULT_USER,
    JWT_ALGORITHM,
    JWT_SECRET,
    JWT_TTL_SECONDS,
)
from ..identity import valid_id
from ..agent.log_utils import web_logger
from ..agent.observability import bind_identity


OIDC_ISSUER = os.getenv("OIDC_ISSUER", "")
OIDC_AUDIENCE = os.getenv("OIDC_AUDIENCE", "")
OIDC_JWKS_URL = os.getenv("OIDC_JWKS_URL", "")


@lru_cache(maxsize=1)
def signing_keys(url):
    return jwt.PyJWKClient(url, timeout=5, lifespan=300)


@dataclass(frozen=True)
class Identity:
    tenant_id: str
    user_id: str
    username: str = "用户"
    roles: tuple[str, ...] = ("user",)
    department_id: str = ""

    @property
    def key(self) -> str:
        return f"{self.tenant_id}:{self.user_id}"


def validate_security_config() -> None:
    """生产环境启动前校验安全配置，配置不安全时拒绝启动。"""
    if APP_ENV not in {"dev", "prod"} or AUTH_MODE not in {"dev", "jwt", "oidc"}:
        raise RuntimeError("APP_ENV 或 AUTH_MODE 配置错误")
    if APP_ENV != "prod":
        return
    if AUTH_MODE == "dev":
        raise RuntimeError("生产环境必须配置 JWT")
    if AUTH_MODE == "oidc":
        for url in (OIDC_ISSUER, OIDC_JWKS_URL):
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.fragment:
                raise RuntimeError("请配置 HTTPS OIDC 签发方与 JWKS 地址")
        if not OIDC_AUDIENCE.strip():
            raise RuntimeError("缺少 OIDC_AUDIENCE")
    elif len(JWT_SECRET.strip()) < 32 or JWT_SECRET in {
        "dev-insecure-secret-change-me-32chars-min", "please-change-to-a-long-random-secret",
    }:
        raise RuntimeError("请使用独立生成的 JWT_SECRET（至少 32 字符）")
    if len(MCP_AUTH_TOKEN.strip()) < 32 or MCP_AUTH_TOKEN == JWT_SECRET:
        raise RuntimeError("MCP_AUTH_TOKEN 必须独立配置且至少 32 字符")
    if not ALLOWED_ORIGINS or "*" in ALLOWED_ORIGINS:
        raise RuntimeError("生产环境必须指定 ALLOWED_ORIGINS")
    if SANDBOX_MODE != "managed" or SANDBOX_SHARED or not SANDBOX_READ_ONLY or SANDBOX_NETWORK_MODE != "none":
        raise RuntimeError("生产环境必须启用独立、只读、断网的 managed 沙箱")


def validate_sandbox_transport() -> None:
    if APP_ENV != "prod":
        return
    from pathlib import Path

    endpoint = urlsplit(os.getenv("DOCKER_HOST", ""))
    certs = Path(os.getenv("DOCKER_CERT_PATH", ""))
    if (endpoint.scheme != "tcp" or not endpoint.hostname or not endpoint.port
            or endpoint.username is not None or endpoint.path or endpoint.fragment or endpoint.query
            or os.getenv("DOCKER_TLS_VERIFY") != "1" or not certs.is_absolute()
            or not all((certs / name).is_file() for name in ("ca.pem", "cert.pem", "key.pem"))):
        raise RuntimeError("生产沙箱需要配置专用 Docker TCP 地址、TLS 验证和客户端证书")


def _validate_identity(tenant, user):
    if not valid_id(tenant) or not valid_id(user):
        raise HTTPException(status_code=401, detail="无效的租户或用户标识")


def can_approve(identity: Identity) -> bool:
    if APP_ENV == "prod":
        return "procurement_buyer" in identity.roles
    return AUTH_MODE == "dev" or bool({"procurement_approver", "admin"}.intersection(identity.roles))


def create_token(
    tenant_id: str,
    user_id: str,
    username: str = "用户",
    roles: tuple[str, ...] = ("user",),
    ttl_seconds: int | None = None,
    department_id: str = "",
) -> str:
    """签发 JWT（HS256），用于测试或对接统一登录服务。"""
    _validate_identity(tenant_id, user_id)
    now = int(time.time())
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "username": username,
        "roles": list(roles),
        "department_id": department_id,
        "iat": now,
        "exp": now + int(JWT_TTL_SECONDS if ttl_seconds is None else ttl_seconds),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Identity:
    try:
        required = {"require": ["exp", "iat", "sub", "tenant_id"]}
        if AUTH_MODE == "oidc":
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not header.get("kid"):
                raise jwt.InvalidTokenError()
            key = signing_keys(OIDC_JWKS_URL).get_signing_key_from_jwt(token).key
            payload = jwt.decode(token, key, algorithms=["RS256"], issuer=OIDC_ISSUER,
                                 audience=OIDC_AUDIENCE, options=required)
        else:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options=required)
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503, "身份服务暂不可用") from None
    except jwt.PyJWKClientError:
        raise HTTPException(401, "无法验证令牌签名") from None
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="token 已过期")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="token 无效") from None

    tenant_id, user_id = payload["tenant_id"], payload["sub"]
    _validate_identity(tenant_id, user_id)
    roles = payload.get("roles", ["user"])
    if not isinstance(roles, list) or not all(isinstance(item, str) for item in roles):
        raise HTTPException(status_code=401, detail="无效的角色声明")
    department = payload.get("department_id", "")
    if (department != "" or APP_ENV == "prod") and not valid_id(department):
        raise HTTPException(401, "缺少有效部门标识")
    return Identity(
        department_id=department,
        tenant_id=tenant_id,
        user_id=user_id,
        username=str(payload.get("username") or "用户"),
        roles=tuple(str(r) for r in roles),
    )


async def get_identity(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_tenant_id: Optional[str] = Header(default=None),
    x_user_id: Optional[str] = Header(default=None),
    x_username: Optional[str] = Header(default=None),
) -> Identity:
    """FastAPI 依赖：解析并返回当前请求身份。"""
    if AUTH_MODE in {"jwt", "oidc"} or authorization:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="缺少 Bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        identity = await asyncio.to_thread(decode_token, authorization.split(" ", 1)[1].strip())
        request.state.identity = identity
        bind_identity(identity.tenant_id, identity.user_id, getattr(request.state, "trace_id", None))
        return identity

    # dev 模式：允许通过 header 模拟不同租户/用户，便于本地联调与隔离测试
    identity = Identity(
        tenant_id=x_tenant_id or DEFAULT_TENANT,
        user_id=x_user_id or DEFAULT_USER,
        username=x_username or "用户",
    )
    _validate_identity(identity.tenant_id, identity.user_id)
    request.state.identity = identity
    bind_identity(identity.tenant_id, identity.user_id, getattr(request.state, "trace_id", None))
    return identity


def require_roles(*roles: str):
    """生成一个要求指定角色的依赖（示例：require_roles('admin')）。"""

    async def _checker(identity: Identity = Depends(get_identity)) -> Identity:
        if not set(roles).intersection(identity.roles):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="权限不足")
        return identity

    return _checker


def log_security_boot_info() -> None:
    web_logger.info(
        f"Security config: env={APP_ENV}, auth_mode={AUTH_MODE}, "
        f"jwt_ttl={JWT_TTL_SECONDS}s"
    )
