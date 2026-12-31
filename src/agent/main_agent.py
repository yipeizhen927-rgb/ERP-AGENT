"""
主入口：create_main_agent() + precompute_agent_context()
DeepAgent 核心组装 — 严格遵循 Harness Engineering 架构
"""
import asyncio
from typing import Optional
from pathlib import Path

from deepagents import create_deep_agent, RubricMiddleware
from deepagents.backends import CompositeBackend, StoreBackend, StateBackend
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
    ModelRetryMiddleware,
    ModelFallbackMiddleware,
)

from .backends.custom_opensandbox import DockerSandboxBackend

from .config import (
    APP_ENV,
    get_llm,
    get_fallback_llm,
    SEARCH_ENABLE,
    SKILLS_STORE_NAMESPACE,
    PREFERENCES_STORE_NAMESPACE,
    INTERRUPT_ON_TOOLS,
    MAX_MODEL_CALLS,
    MAX_TOOL_CALLS,
    LLM_MAX_RETRIES,
    SANDBOX_MODE,
    SANDBOX_SHARED,
)
from .schema import ProcurementContext, UserPreferences, load_user_preferences
from .log_utils import agent_logger
from .memory.prompts import MAIN_SYSTEM_PROMPT

# 项目路径
PROJECT_ROOT = Path(__file__).parent.parent.parent
SKILLS_DIR = PROJECT_ROOT / "src" / "skills"
MEMORY_DIR = Path(__file__).parent / "memory"


def _init_sandbox_backend(tenant_id: str = "default", user_id: str = "default_user"):
    """初始化沙箱后端（SandboxManager 五态管理 + SandboxBackendProxy 热替换）。

    模式由 config 控制：
    - SANDBOX_MODE=managed：每个 tenant:user 独立容器（生产推荐）
    - SANDBOX_MODE=existing + SANDBOX_SHARED=true：复用外部 erp-sandbox（单机/联调）
    - SANDBOX_MODE=existing + SANDBOX_SHARED=false：从 manager 认领独立容器
    - 无 Docker 时 dev 使用图状态文件系统；prod 直接失败（fail closed）

    Returns:
        (composite_backend, middleware_sandbox, sandbox_manager, actual_sandbox)
    """
    if APP_ENV == "dev" and SANDBOX_MODE == "state":
        return None, None, None, None
    from .backends.sandbox_proxy import SandboxBackendProxy

    key = f"{tenant_id}:{user_id}"
    manager = None
    try:
        from .backends.sandbox_manager import sandbox_manager as manager_instance
        manager = manager_instance
    except Exception as e:
        agent_logger.warning(f"SandboxManager unavailable: {e}")

    # 1) 联调模式：复用外部固定容器（显式开启 SANDBOX_SHARED 才走这里）
    if SANDBOX_MODE == "existing" and SANDBOX_SHARED:
        try:
            actual = DockerSandboxBackend(container_name="erp-sandbox")
            proxy = SandboxBackendProxy(actual)
            agent_logger.info(
                f"Sandbox backend: shared 'erp-sandbox' (key={key})"
            )
            return proxy, proxy, None, actual
        except Exception as e:
            agent_logger.warning(f"Existing 'erp-sandbox' unavailable ({e})")

    # 2) 通过 SandboxManager 创建/认领独立容器（按 tenant:user）
    if manager is not None:
        try:
            actual = manager.get_sandbox(key)
            proxy = SandboxBackendProxy(actual)
            agent_logger.info(
                f"Sandbox backend: managed container={actual.container_name} (key={key})"
            )
            return proxy, proxy, manager, actual
        except Exception as e:
            agent_logger.warning(f"SandboxManager create/claim failed: {e}")

    # 3) 无沙箱：dev 回退；prod fail closed
    if APP_ENV == "prod":
        raise RuntimeError("生产环境无法创建沙箱，拒绝降级到宿主机执行")
    agent_logger.warning("Docker unavailable: using state files without shell access")
    return None, None, None, None


def _load_skills_prompt(skills_dir: Path) -> str:
    """构建技能索引（只放 name/description），完整内容由 load_skill 按需加载。

    这样避免把所有 SKILL.md 全量塞进 system prompt，降低 token 成本和注意力稀释。
    """
    if not skills_dir.exists():
        return ""

    import re as _re

    def _meta(text: str, key: str) -> str:
        m = _re.search(rf"^\s*{key}\s*:\s*(.+)$", text, _re.MULTILINE)
        return m.group(1).strip() if m else ""

    from .skill_catalog import published_guides

    entries = []
    for name, path in published_guides(skills_dir):
        text = path.read_text(encoding="utf-8")
        entries.append((name, _meta(text, "description"), path.relative_to(skills_dir).as_posix()))

    if not entries:
        return ""

    lines = [
        "\n\n---\n\n",
        "## 可用技能索引 (Skills)\n\n",
        "仅使用已发布的采购技能。",
        "命中某个技能后，必须调用 `load_skill(skill_name)` 获取完整步骤；",
        "不要在未加载技能的情况下臆造流程。\n\n",
    ]
    for name, desc, rel in entries:
        lines.append(f"- **{name}**: {desc or '（无描述）'}  `({rel})`\n")
    return "".join(lines)

async def precompute_agent_context(
    user_id: str = "default_user",
    username: str = "用户",
    store=None,
    tenant_id: str = "default",
) -> ProcurementContext:
    """
    预计算 Agent 上下文

    使用 schema.UserPreferences 从 Store 加载用户历史偏好（namespace 来自
    config.PREFERENCES_STORE_NAMESPACE），构造完整的 ProcurementContext。
    如果 Store 不可用则使用默认偏好。
    """
    preferences = await asyncio.to_thread(load_user_preferences, store, user_id, tenant_id)
    if preferences != UserPreferences():
        agent_logger.info(
            f"Loaded preferences for tenant={tenant_id} user={user_id} "
            f"from {PREFERENCES_STORE_NAMESPACE}"
        )

    return ProcurementContext(
        tenant_id=tenant_id,
        user_id=user_id,
        username=username,
        preferences=preferences.model_dump(),
    )


def create_main_agent(
    user_context: Optional[ProcurementContext] = None,
    checkpointer=None,
    store=None,
    agent_registry: Optional[dict] = None,
):
    """
    创建主 Agent 实例

    组装顺序（严格遵循文档）：
    1. LLM（DeepSeek）
    2. CompositeBackend 三层路由（default=sandbox, /memories/=Store, /persisted-skills/=Store）
    3. 工具加载（MCP + chart + web_search + hitl）
    4. 子Agent配置（YAML声明式）
    5. 中间件栈（7自定义 + 框架内置）
    6. 创建 Agent

    Args:
        user_context: 用户上下文（含偏好）
        checkpointer: LangGraph checkpointer（会话持久化）
        store: LangGraph store（跨会话存储）
        agent_registry: 可选输出字典，创建后写入 {"sandbox": 该用户沙箱句柄}，
            供 Web 层按请求 activate/deactivate，避免并发串沙箱

    Returns:
        CompiledStateGraph - 可执行的 Agent 图
    """
    if user_context is None:
        user_context = ProcurementContext()

    # 从 Store 加载该用户偏好（PREFERENCES_STORE_NAMESPACE + tenant + user，按用户隔离）
    if store is not None and not user_context.preferences:
        loaded_prefs = load_user_preferences(
            store, user_context.user_id, user_context.tenant_id
        )
        user_context.preferences = loaded_prefs.model_dump()
        if loaded_prefs != UserPreferences():
            agent_logger.info(
                f"Preferences loaded: user={user_context.user_id} "
                f"namespace={PREFERENCES_STORE_NAMESPACE}"
            )

    agent_logger.info(f"Creating main agent for user: {user_context.user_id}")

    # ===== 1. LLM =====
    llm = get_llm()
    # 先确认业务网关可用，避免在失败请求上分配容器。
    from .tools.mcp_client import load_mcp_tools_sync
    mcp_tools = load_mcp_tools_sync()

    # ===== 2. Backend - SandboxManager + SandboxBackendProxy + CompositeBackend =====
    # 五态生命周期管理器负责创建/认领/缓存/重建；proxy 提供稳定句柄与热替换；
    # 开发环境无 Docker 时禁用命令执行。
    sandbox_backend, sandbox_for_middleware, sandbox_manager, actual_sandbox = (
        _init_sandbox_backend(user_context.tenant_id, user_context.user_id)
    )

    # ✅ 把该用户的沙箱登记给上层（Web 层按请求 activate，避免并发串沙箱）
    if agent_registry is not None:
        agent_registry["sandbox"] = sandbox_backend

    if actual_sandbox is not None:
        actual_sandbox.execute(
            "mkdir -p /workspace/charts /workspace/output /workspace/data "
            "/workspace/procurement/data /workspace/procurement/charts /skills"
        )
    owner = (user_context.tenant_id, user_context.user_id)

    def backend_factory():
        """后端工厂：根据路径路由到不同后端"""
        routes = {}
        if store is not None:
            routes["/memories/"] = StoreBackend(namespace=lambda _rt: ("memories", *owner))
            routes["/persisted-skills/"] = StoreBackend(
                namespace=lambda _rt: (*SKILLS_STORE_NAMESPACE, *owner),
            )
        return CompositeBackend(
            default=sandbox_backend or StateBackend(),
            routes=routes,
        )

    # ===== 3. 加载工具 =====
    from .tools.chart_generator import generate_chart
    from .tools.web_search import web_search
    from .tools.hitl_tools import request_order_info, request_user_input
    from .tools.download_sandbox_file import download_sandbox_file, list_sandbox_files
    from .tools.document_generator import generate_document, generate_table_report
    from .tools.load_skill import load_skill

    custom_tools = [generate_chart,
                    request_order_info, request_user_input,
                    download_sandbox_file, list_sandbox_files,
                    generate_document, generate_table_report, load_skill]
    if SEARCH_ENABLE:
        custom_tools.append(web_search)
    if sandbox_backend is None:
        custom_tools = [t for t in custom_tools if t.name not in {
            "generate_chart", "download_sandbox_file", "list_sandbox_files"
        }]
    all_tools = mcp_tools + custom_tools

    # 主 Agent 不直接持有高危写工具（写操作交给子 Agent + 审批拦截）
    from .tool_policy import (
        ToolPolicyMiddleware,
        main_denied_tools,
        subagent_denied_tools,
    )
    all_tool_names = {t.name for t in all_tools}
    _main_denied = main_denied_tools(all_tool_names)
    main_tools = [t for t in all_tools if t.name not in _main_denied]

    agent_logger.info(
        f"Tools loaded: {len(mcp_tools)} MCP + {len(custom_tools)} custom "
        f"= {len(all_tools)} total (main={len(main_tools)}, denied={sorted(_main_denied)})"
    )

    # ===== 4. 加载子Agent配置 =====
    from .subagents.loader import load_subagent_configs, resolve_subagent_tools, get_delegation_context_prompt
    subagent_configs = load_subagent_configs()
    subagents = resolve_subagent_tools(subagent_configs, all_tools)
    # 生成委派上下文协议（注入主 Agent 提示词）
    delegation_prompt = get_delegation_context_prompt(subagent_configs)

    # 为每个子Agent挂载完整中间件栈（上下文注入/技能同步/压缩/熔断），
    # 让子Agent也能按 user_id 加载偏好，并把技能脚本同步到沙箱。
    from .middleware_config import get_all_subagent_middlewares
    subagent_middlewares = get_all_subagent_middlewares(
        user_context,
        store=store,
        sandbox_backend=sandbox_for_middleware,
    )
    for spec in subagents:
        mw = list(subagent_middlewares.get(spec.get("name")) or [])
        allowed = {t.name for t in spec.get("tools", [])}
        mw.append(
            ToolPolicyMiddleware(
                denied_tools=subagent_denied_tools(all_tool_names, allowed),
                role=str(spec.get("name")),
            )
        )
        spec["middleware"] = mw
    agent_logger.info(
        f"Subagent middlewares attached: {list(subagent_middlewares.keys())}"
    )


    # ===== 5. 组装中间件栈 =====
    # 自定义中间件
    from .middlewares.sandbox_health import SandboxHealthMiddleware
    from .middlewares.context_injection import ContextInjectionMiddleware
    from .middlewares.skills_sync import SkillsSyncMiddleware
    from .middlewares.user_skills_restore import UserSkillsRestoreMiddleware
    from .middlewares.tools_summarization import ToolsSummarizationMiddleware
    from .middlewares.memory_update import MemoryUpdateMiddleware
    from .middlewares.sandbox_breaker import SandboxCircuitBreakerMiddleware
    # Harness 阶段状态机 + 评审器（真 Harness 架构核心）
    from .harness import HarnessPhaseMiddleware, load_harness_config

    # 读取 Harness DSL 配置中的评审迭代上限
    _harness_config = load_harness_config()
    _review_cfg = _harness_config.get("review", {}) if isinstance(_harness_config, dict) else {}
    _review_max_iterations = _review_cfg.get("max_iterations", 3)

    # 注意：create_deep_agent 内部已自动添加：
    # - SummarizationMiddleware（自动摘要 + compact_conversation 工具）
    # - FilesystemMiddleware, SkillsMiddleware, SubAgentMiddleware
    # - TodoListMiddleware, PatchToolCallsMiddleware, MemoryMiddleware
    # 我们只需添加自定义中间件 + 调用限制

    # LLM 可靠性：重试 + 备用模型（未配置 fallback 时只重试）
    model_guard = [
        ModelRetryMiddleware(
            max_retries=max(0, LLM_MAX_RETRIES),
            backoff_factor=2.0,
            initial_delay=1.0,
            max_delay=30.0,
            jitter=True,
        )
    ]
    _fallback_llm = get_fallback_llm()
    if _fallback_llm is not None:
        model_guard.append(ModelFallbackMiddleware(llm, _fallback_llm))
        agent_logger.info("LLM fallback enabled")

    middlewares = [
        # --- 自定义中间件（执行顺序 1→8）---
        # 1. 沙箱健康检查：注入 SandboxManager，故障时 rebuild 并热替换 proxy
        SandboxHealthMiddleware(
            sandbox_manager=sandbox_manager,
            sandbox_backend=sandbox_for_middleware,
            user_id=user_context.user_id,
            tenant_id=user_context.tenant_id,
        ),
        HarnessPhaseMiddleware(),                                     # 2. 阶段状态机 + rubric 注入
        # 3. 用户上下文注入：按 user_id 从 Store 加载偏好并注入模型 system message
        ContextInjectionMiddleware(user_context=user_context, store=store),
        # 4. 技能同步（传入沙箱句柄，否则无法真正写入沙箱）
        SkillsSyncMiddleware(
            skills_dir=SKILLS_DIR,
            sandbox_backend=sandbox_for_middleware,
        ),
        # 5. 技能恢复（传入沙箱句柄，否则无法恢复持久化技能）
        UserSkillsRestoreMiddleware(
            store=store,
            user_id=user_context.user_id,
            tenant_id=user_context.tenant_id,
            sandbox_backend=sandbox_for_middleware,
        ),
        ToolsSummarizationMiddleware(),                               # 6. 摘要监控
        ToolPolicyMiddleware(denied_tools=_main_denied, role="main"),  # 6.5 工具权限
        MemoryUpdateMiddleware(store=store, user_id=user_context.user_id),      # 7. 偏好提取（按用户增量）
        SandboxCircuitBreakerMiddleware(failure_threshold=3, recovery_timeout=60),  # 8. 熔断器
        # --- Harness 评审器（RubricMiddleware）---
        # 收到 rubric 后，grader 子Agent 结构化产出 satisfied/needs_revision/failed，
        # needs_revision 时自动打回模型重做，形成真实 Review 回路（非 prompt 软约束）
        *([RubricMiddleware(model=llm, max_iterations=_review_max_iterations)] if _review_cfg.get("enabled", False) else []),
        # --- LLM 重试 / 备用模型 ---
        *model_guard,
        # --- 框架内置中间件（调用限制）---
        ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS),          # 模型调用上限
        ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS),            # 工具调用上限
    ]

    # ===== 6. 构建系统提示词 =====
    system_prompt = MAIN_SYSTEM_PROMPT.format(
        user_id=user_context.user_id,
        username=user_context.username,
        preferences=str(user_context.preferences) if user_context.preferences else "无特殊偏好",
    )
    system_prompt += "\n\n" + (MEMORY_DIR / "AGENTS.md").read_text(encoding="utf-8")
    # 注入子Agent委派上下文协议
    if delegation_prompt:
        system_prompt += delegation_prompt

    # ===== 6.5 手动加载 Skill 内容注入提示词 =====
    # 框架内置 skills 加载器无法解析含中文/空格的路径，改为手动加载
    skills_prompt = _load_skills_prompt(SKILLS_DIR)
    if skills_prompt:
        system_prompt += skills_prompt
        agent_logger.info(f"Skills loaded into prompt from {SKILLS_DIR}")

    # ===== 7. 创建 Agent =====
    # ❌ 不传 skills 参数（框架内置 SkillsMiddleware 无法处理含中文路径）
    # ✅ Skills 通过 _load_skills_prompt 注入 system_prompt + SkillsSyncMiddleware 同步到沙箱
    agent = create_deep_agent(
        model=llm,
        tools=main_tools,
        system_prompt=system_prompt,
        middleware=middlewares,
        subagents=subagents if subagents else None,
        skills=None,
        memory=None,
        backend=backend_factory(),
        interrupt_on=INTERRUPT_ON_TOOLS,
        checkpointer=checkpointer,
        store=store,
        name="procurement-main-agent",
    )

    agent_logger.info(
        f"Main agent created: {len(main_tools)} tools, "
        f"{len(subagents)} subagents, {len(middlewares)} middlewares"
    )
    return agent
