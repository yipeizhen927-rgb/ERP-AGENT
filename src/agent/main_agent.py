
import os
import io
import tarfile
import fnmatch
from typing import Optional
from pathlib import Path

from deepagents import create_deep_agent, RubricMiddleware
from deepagents.backends import CompositeBackend, StoreBackend, LocalShellBackend

from .config import (
    get_llm, MONGODB_URI, MONGODB_DB_NAME,
    SKILLS_STORE_NAMESPACE, INTERRUPT_ON_TOOLS,
    MAX_MODEL_CALLS, MAX_TOOL_CALLS,
)
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)

from .backends.custom_opensandbox import DockerSandboxBackend

from .schema import ProcurementContext
from .log_utils import agent_logger
from .memory.prompts import MAIN_SYSTEM_PROMPT


PROJECT_ROOT = Path(__file__).parent.parent.parent
SKILLS_DIR = PROJECT_ROOT / "src" / "skills"
MEMORY_DIR = Path(__file__).parent / "memory"



#创建函数，规定哪些文件不上传
def _upload_project_to_sandbox(sandbox):
    skip_patterns = [
        ".git", "__pycache__", "node_modules", ".next", ".venv",
        ".env", ".env.*", ".local", ".aws", ".ssh", ".codex", ".agents",
        ".eggs", "*.pyc", "*.pyo", ".DS_Store", ".docker",
        "*.png", "*.jpg", "*.jpeg", "*.gif",
    ]


#在Docker里面创建文件夹
    remote_dir = "/workspace/src"
    try:
        sandbox.execute(f"mkdir -p '{remote_dir}'")

        # 1. 准备一个装文件的压缩包
        tar_stream = io.BytesIO()
        file_count = 0

        # 2. 寻找文件、过滤文件、打包
        with tarfile.open(fileobj=tar_stream, mode="w:gz") as tar:
            for file_path in sorted(PROJECT_ROOT.rglob("*")):

                if not file_path.is_file():
                    continue

                rel_path = file_path.relative_to(PROJECT_ROOT)

                # 跳过不需要上传的文件
                if any(
                    fnmatch.fnmatch(part, pattern)
                    for part in rel_path.parts
                    for pattern in skip_patterns
                ):
                    continue
                #把文件加入压缩包
                tar.add(str(file_path), arcname=str(rel_path))
                file_count += 1

        # 3. 取出压缩包数据
        data = tar_stream.getvalue()

        # 4. 上传到 Docker
        sandbox._container.put_archive(remote_dir, data)

        # 5. 记录日志
        agent_logger.info(
            f"Project uploaded: {file_count} files, "
            f"compressed size: {len(data)} bytes"
        )

        return True
    except Exception as e:
        agent_logger.warning(f"Project upload to sandbox failed (non-fatal): {e}")
        return False
#第一部分总结：把ERP-AGENT项目文件打包，然后上传到Docker沙箱，让Agent能够在沙箱中使用这些代码和文件



#读取项目里面的技能说明文件，将里面的内容整理成文字，供后续加入Agent的System Prompt
def _load_skills_prompt(skills_dir: Path) -> str:
    #检查skills文件夹是否存在
    if not skills_dir.exists():
        return ""
    #找到所有skill.md文件，并且把里面的文字读取到content
    skill_sections = [] 
    for skill_md in sorted(skills_dir.rglob("SKILL.md")):
        try:
            content = skill_md.read_text(encoding="utf-8").strip()
            #把技能的文件路径和说明内容装进skil_sections列表
            if content:
                rel_path = str(skill_md.relative_to(skills_dir))
                skill_sections.append(f"### Skill: {rel_path}\n{content}")
        except Exception as e:
            agent_logger.warning(f"Failed to load skill {skill_md}: {e}")
   #把其他.md技能文档也加载进来
    for md_file in sorted(skills_dir.rglob("*.md")):
        if md_file.name == "SKILL.md":
            continue
        try:
            content = md_file.read_text(encoding="utf-8").strip()
            if content and len(content) > 20:
                rel_path = str(md_file.relative_to(skills_dir))
                skill_sections.append(f"### Skill: {rel_path}\n{content}")
        except Exception:
            pass

    if not skill_sections:
        return ""


    
#自动生成skills目录
    import re as _re
    skill_summary = []#skill_sections存放技能的完整说明，skill_summary存放技能的简短介绍。
    for section in skill_sections:
        name_match = _re.search(r"name: (\S+)", section)
        desc_match = _re.search(r"description: (.+)", section)
        name = name_match.group(1) if name_match else "?"
        desc = desc_match.group(1) if desc_match else ""
        if name not in ("skill-name", "str", "?"):
            skill_summary.append(f"- **{name}**: {desc}")


   #把前面整理好的Skills信息拼成一段完整文字，然后返回
    summary_block = "\n".join(skill_summary) if skill_summary else ""

    return (
        "\n\n---\n\n"
        "## 可用技能 (Skills)\n\n"
        "以下技能已加载到沙箱 **/skills/** 目录和 **/src/skills/** 目录，可通过沙箱执行：\n\n"
        + (summary_block + "\n\n---\n\n" if summary_block else "")
        + "\n\n".join(skill_sections)
    )

#以上 第二部分：自动读取ERP-AGENT项目里的Skills说明文档，整理出“技能目录”+完整技能说明，最后把这些文字交给大模型。


#在创建Agent之前，读取用户的身份信息和历史偏好，整理成一份用户资料，交给Agent使用。

#接收用户信息
async def precompute_agent_context(
    user_id: str = "default_user",
    username: str = "用户",
    store=None,
) -> ProcurementContext:

    #准备保存用户偏好的字典
    preferences = {}
    #如果有存储系统，就去查找当前用户以前保存的偏好信息。
    if store is not None:
        try:
            namespace = ("user-preferences", user_id)
            items = store.search(namespace)
            #从查找的记录中，找到key等于preference，
            #而且值是字典的数据，再合并到preferences
            for item in items:
                if item.key == "preferences" and isinstance(item.value, dict):
                    preferences.update(item.value)
            if preferences:#日志记录偏好字段名称
                agent_logger.info(
                    f"Loaded preferences for {user_id}: "
                    f"{list(preferences.keys())}"
                )
        except Exception as e:
            agent_logger.warning(f"Failed to load preferences: {e}")

    return ProcurementContext(
        user_id=user_id,
        username=username,
        preferences=preferences,
    )

#以上第三部分：在创建Agent之前，从store中读取当前用户以前保存的偏好，再把用户身份和偏好整理成一份资料，供Agent使用。

#create_main_agent（）负责把大模型、Docker沙箱、ERP工具、子AGENT、Middleware、Skills和用户记忆组装到一起，最终创建一个完整的主agent
#开始创建主Agent，接收三个参数
def create_main_agent(
    user_context: Optional[ProcurementContext] = None,
    checkpointer=None,
    store=None,
):
    #检查user_context，有没有用户资料，没有就创建默认资料
    if user_context is None:
        user_context = ProcurementContext()
    #记录正在为哪个用户创建Agent
    agent_logger.info(
        f"Creating main agent for user: {user_context.user_id}"
    )

    llm = get_llm()#获取大模型对象


    """如上一部分：做三件事：1.接收用户资料、任务状态存储器和长期存储对象
                        2.如果没有传入用户资料，就创建一份默认资料。
                        3.调用get_llm(),获得已经配置好的大模型对象。"""



    #连接Docker沙箱
    try:
        sandbox_backend = DockerSandboxBackend(container_name="erp-sandbox")
        agent_logger.info("Using Docker sandbox backend (erp-sandbox)")
    #在Docker沙箱里创建文件夹
        try:
            sandbox_backend.execute(
                "mkdir -p /workspace/charts /workspace/output /workspace/data /skills /src/skills"
            )
            agent_logger.info("Sandbox directories created")
    #上传本地项目文件：把整个ERP-Agent项目从Macbook上传到Docker

            _upload_project_to_sandbox(sandbox_backend)
    #复制skills：把已经上传到Docker里的Skills文件，再复制到Docker内部的其他文件夹。
            sandbox_backend.execute(
                "cp -r /workspace/src/src/skills/* /src/skills/ 2>/dev/null || true"
            )
            sandbox_backend.execute(
                "cp -r /workspace/src/src/skills/* /skills/ 2>/dev/null || true"
            )
            agent_logger.info("Skills synced to /skills/ and /src/skills/ in sandbox")

        except Exception as init_err:
            agent_logger.warning(f"Sandbox initialization error (non-fatal): {init_err}")

        from .backends.sandbox_holder import set_sandbox
        #把当前连接好的Docker沙箱对象保存到一个共享位置，让其他工具可以找到它。
        set_sandbox(sandbox_backend)

    except Exception as e:
        agent_logger.warning(f"Docker sandbox unavailable ({e}), falling back to LocalShell")
        #让文件操作使用虚拟路径映射
        sandbox_backend = LocalShellBackend(virtual_mode=True)

    def backend_factory(rt):
        routes = {}

        if store is not None:
            routes["/memories/"] = StoreBackend(
                namespace=lambda _rt: (user_context.user_id,),
            )

            routes["/persisted-skills/"] = StoreBackend(
                namespace=lambda _rt: SKILLS_STORE_NAMESPACE,
            )

        return CompositeBackend(
            default=sandbox_backend,
            routes=routes,
        )


    """以上部分：1.创建Docker运行环境
               2.Backend文件路由
               """
    

    from .tools.mcp_client import load_mcp_tools_sync
    from .tools.chart_generator import generate_chart
    from .tools.web_search import web_search
    from .tools.web_fetch import web_fetch, install_skill
    from .tools.hitl_tools import request_order_info
    from .tools.download_sandbox_file import (
        download_sandbox_file,
        list_sandbox_files
    )
    from .tools.document_generator import (
        generate_document,
        generate_table_report
    )





    #从MCP Server加载ERP业务工具
    mcp_tools = load_mcp_tools_sync()
    #收集项目自定义工具
    custom_tools = [
        generate_chart,
        web_search,
        web_fetch,
        install_skill,
        request_order_info,
        download_sandbox_file,
        list_sandbox_files,
        generate_document,
        generate_table_report
    ]

    all_tools = mcp_tools + custom_tools

    agent_logger.info(
        f"Tools loaded: {len(mcp_tools)} MCP + {len(custom_tools)} custom = {len(all_tools)} total"
    )

    #以上部分为加载工具


    
    #以下部分为配置subagent多智能体
    from .subagents.loader import (
        load_subagent_configs,
        resolve_subagent_tools,
        get_delegation_context_prompt
    )

    #读取子Agent的YAML配置，招聘专业员工，查看岗位说明

    subagent_configs = load_subagent_configs()

    #为各子Agent匹配工具，给员工分配权限和工具
    subagents = resolve_subagent_tools(
        subagent_configs,
        all_tools
    )
    #生成任务交接规则，规定接口工作时要说明哪些信息
    delegation_prompt = get_delegation_context_prompt(
        subagent_configs
    )



    
    from .middlewares.sandbox_health import SandboxHealthMiddleware
    from .middlewares.context_injection import ContextInjectionMiddleware
    from .middlewares.skills_sync import SkillsSyncMiddleware
    from .middlewares.user_skills_restore import UserSkillsRestoreMiddleware
    from .middlewares.tools_summarization import ToolsSummarizationMiddleware
    from .middlewares.memory_update import MemoryUpdateMiddleware
    from .middlewares.sandbox_breaker import SandboxCircuitBreakerMiddleware

    from .harness import HarnessPhaseMiddleware, load_harness_config

    #负责加载harness配置
    _harness_config = load_harness_config()
    #如果读取的Harness配置是字典，就从中找review配置，否则使用空字典
    _review_cfg = _harness_config.get("review", {}) if isinstance(_harness_config, dict) else {}
    #从review配置中读取max_iterations，如果没有这个配置，就默认使用3
    _review_max_iterations = _review_cfg.get("max_iterations", 3)

    middlewares = [
        SandboxHealthMiddleware(),
        HarnessPhaseMiddleware(),
        ContextInjectionMiddleware(user_context=user_context),
        SkillsSyncMiddleware(skills_dir=SKILLS_DIR, sandbox_backend=sandbox_backend),
        UserSkillsRestoreMiddleware(store=store, user_id=user_context.user_id),
        ToolsSummarizationMiddleware(),
        MemoryUpdateMiddleware(store=store, user_id=user_context.user_id),
        SandboxCircuitBreakerMiddleware(failure_threshold=3, recovery_timeout=60),
        RubricMiddleware(model=llm, max_iterations=_review_max_iterations),
        ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS),
        ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS),
    ]#这一部分决定Agent运行过程中收到哪些管理和约束。

    """上方中间件对象：Agent 开始运行前

① SandboxHealth：检查沙箱状态（配置管理器时）

② HarnessPhase：判断任务类型、准备评审标准

③ ContextInjection：获取用户上下文

④ SkillsSync：同步 Skills

⑤ UserSkillsRestore：恢复持久化技能

Agent 执行过程中

⑥ ToolsSummarization：监控工具结果摘要

⑧ SandboxCircuitBreaker：沙箱调用失败时熔断

⑩ ModelCallLimit：限制模型调用次数

⑪ ToolCallLimit：限制工具调用次数

评审与任务结束阶段

⑨ RubricMiddleware：根据评审标准检查结果

⑦ MemoryUpdate：提取并保存识别到的用户偏好

② HarnessPhase：更新任务最终阶段"""

 
    '''system prompt：1.基础工作规则+用户身份和偏好2.子agent任务交接说明3.skills技能说明'''
    system_prompt = MAIN_SYSTEM_PROMPT.format(
        user_id=user_context.user_id,
        username=user_context.username,
        preferences=str(user_context.preferences) if user_context.preferences else "无特殊偏好",
    )

    if delegation_prompt:
        system_prompt += delegation_prompt

    skills_prompt = _load_skills_prompt(SKILLS_DIR)

    if skills_prompt:
        system_prompt += skills_prompt
        agent_logger.info(f"Skills loaded into prompt from {SKILLS_DIR}")



    agent = create_deep_agent(
        model=llm,
        tools=all_tools,
        system_prompt=system_prompt,
        middleware=middlewares,
        subagents=subagents if subagents else None,
        skills=None,
        memory=[str(MEMORY_DIR / "AGENTS.md")],
        backend=backend_factory,
        interrupt_on=INTERRUPT_ON_TOOLS,
        checkpointer=checkpointer,
        store=store,
        name="procurement-main-agent",
    )

    agent_logger.info(
        f"Main agent created: {len(all_tools)} tools, "
        f"{len(subagents)} subagents, {len(middlewares)} middlewares"
    )

    return agent

