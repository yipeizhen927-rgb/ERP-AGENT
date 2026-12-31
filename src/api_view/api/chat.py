"""
核心 SSE 流式对话 + 中断检测 + 中断恢复 + 展示消息持久化

关键设计：
- 双模式流: stream_mode=["messages", "values"], subgraphs=True
- 输出格式: (namespace, mode, data) 三元组
- 中断检测在 messages 处理之前（values 流优先）
- display_messages 实时累积（用户消息 + 助手回复 + 工具调用）
- SSE 事件协议: token / tool_start / tool_args / tool_result / tool_end / interrupt / done
"""
import json
import uuid
from typing import AsyncGenerator
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pymongo.errors import DuplicateKeyError, PyMongoError
from fastapi.responses import StreamingResponse
from langgraph.types import Command

from ..agent_loader import agent_loader
from ..security import Identity, get_identity
from ..approvals import pending_from_state, validate_resume
from ..conversations import conversation_lease
from ..reviews import attach_review, checked_review
from ..web_config import get_db
from ..agent_loader import owner_filter
from ..rate_limit import rate_limit_dependency
from ...agent.schema import ChatRequest, ResumeRequest, SSEEvent
from ...agent.log_utils import web_logger
from ...agent.tools.mcp_client import GatewayUnavailable
from ...agent.observability import (
    bind_identity,
    grant_actions,
    current_trace_id,
    record_llm_usage,
    record_tool_call,
)
from ...agent.config import LLM_MODEL

router = APIRouter(prefix="/api/chat", tags=["chat"])


def sse_event(event: str, data: dict) -> str:
    """格式化 SSE 事件（严格遵循 event:/data: 协议，使用 SSEEvent 结构）"""
    payload = SSEEvent(event=event, data=data)
    return (
        f"event: {payload.event}\n"
        f"data: {json.dumps(payload.data, ensure_ascii=False)}\n\n"
    )


def _is_internal_namespace(namespace) -> bool:
    """评审器/评分器所在的子图 namespace（内部流程，不应展示给用户）。"""
    ns = str(namespace or "").lower()
    return "rubric" in ns or "grader" in ns


def _is_internal_token(token, content: str) -> bool:
    """判断消息是否来自评审器内部（GraderResponse / grader 反馈文本）。"""
    name = str(getattr(token, "name", "") or "").lower()
    if "grader" in name or "rubric" in name:
        return True
    if isinstance(content, str):
        head = content.lstrip()[:200]
        if head.startswith("A grader reviewed your work") or "Grader feedback:" in head:
            return True
    return False


# Harness 阶段 → 前端展示文案
PHASE_LABELS = {
    "planning": "📝 规划中",
    "executing": "⚙️ 执行中",
    "reviewing": "🔍 审查中",
    "result": "📊 已完成",
    "thinking": "💭 思考中",
}


async def stream_chat_response(message, thread_id, identity, entry, config, trace_id, resume=None, grants=()):
    """沙箱和批准的参数只在当前请求的流任务内生效。"""
    bind_identity(identity.tenant_id, identity.user_id, trace_id)
    async with agent_loader.active_run(identity, entry):
        with grant_actions(*grants) if grants else grant_actions("", ()):
            async for event in _stream(message, thread_id, identity, entry["agent"], config, resume):
                yield event


async def _stream(message, thread_id, identity, agent, config, resume) -> AsyncGenerator[str, None]:
    tenant_id, user_id = identity.tenant_id, identity.user_id
    display_messages = await agent_loader.get_display_messages(thread_id, tenant_id, user_id)
    if resume is not None:
        current_input = Command(resume=resume)
    else:
        display_messages.append({
            "id": str(uuid.uuid4()),
            "role": "user",
            "content": message,
            "timestamp": datetime.now().isoformat(),
        })
        await agent_loader.save_display_messages(thread_id, display_messages, tenant_id, user_id)
        current_input = {"messages": [{"role": "user", "content": message}]}

    # 当前助手消息累积缓冲
    assistant_content = ""
    usage_prompt = 0
    usage_completion = 0
    tool_calls_buffer = []
    tool_indexes = {}
    thinking_emitted = False
    phase = "thinking"  # 当前阶段: thinking → planning → executing → reviewing → result
    last_phase = "thinking"  # 上次已发射的阶段（去重）
    last_todos_sig = None  # 上次已发射的 todo 列表签名（去重）
    harness_trace: list = []  # Harness 阶段流转 trace（P3 可观测）
    # 评审未通过后，等「修订稿真正开始输出」时再丢弃上一版草稿；
    # 避免最后一次评审未通过但没有新稿时把内容清空导致丢回复。
    pending_revision = False
    revision_payload: dict | None = None

    try:
        # 发射“深度思考”事件（前端展示思考动画）
        yield sse_event("thinking", {"status": "start"})

        async for namespace, chunk_type, chunk in agent.astream(
            input=current_input,
            config=config,
            stream_mode=["messages", "values", "custom"],
            subgraphs=True,
        ):
            # ===== 中断检测 + 结构化 Harness 状态读取（必须在 messages 处理之前）=====
            if chunk_type == "values":
                if isinstance(chunk, dict):
                    # --- 结构化阶段流转（来自 HarnessPhaseMiddleware 写入的 state.phase）---
                    new_phase = chunk.get("phase")
                    if new_phase and new_phase != last_phase:
                        last_phase = new_phase
                        phase = new_phase
                        label = PHASE_LABELS.get(new_phase, new_phase)
                        harness_trace.append({
                            "type": "phase",
                            "phase": new_phase,
                            "label": label,
                            "timestamp": datetime.now().isoformat(),
                        })
                        yield sse_event("phase", {
                            "phase": new_phase,
                            "label": label,
                        })

                    # --- 结构化 todo 列表（来自 TodoListMiddleware 的 write_todos 状态）---
                    todos = chunk.get("todos")
                    if todos is not None:
                        todos_sig = json.dumps(todos, ensure_ascii=False, sort_keys=True)
                        if todos_sig != last_todos_sig:
                            last_todos_sig = todos_sig
                            plan_items = [
                                {
                                    "id": f"todo-{i}",
                                    "content": t.get("content", ""),
                                    "status": t.get("status", "pending"),
                                }
                                for i, t in enumerate(todos)
                            ]
                            if plan_items:
                                yield sse_event("todo_update", {
                                    "phase": "planning",
                                    "todos": plan_items,
                                })

                # 等根图完整提交检查点后再发审批卡。不能提前关闭子图生成器。
                continue

            # ===== Custom 流处理（评审器等中间件的结构化事件）=====
            if chunk_type == "custom":
                if isinstance(chunk, dict):
                    ev_type = chunk.get("type", "")
                    if ev_type == "rubric_evaluation_start":
                        # 评审器开始 grading → 进入审查阶段
                        if phase != "reviewing":
                            phase = "reviewing"
                            last_phase = "reviewing"
                            yield sse_event("phase", {"phase": "reviewing", "label": "🔍 审查中"})
                    elif ev_type == "rubric_evaluation_end":
                        # 评审器产出结构化判定 → 发射 review_result 事件
                        review_data = {
                            "verdict": chunk.get("result", ""),
                            "explanation": chunk.get("explanation", ""),
                            "criteria": chunk.get("criteria", []),
                            "iteration": chunk.get("iteration", 0),
                        }
                        harness_trace.append({
                            "type": "review",
                            **review_data,
                            "timestamp": datetime.now().isoformat(),
                        })
                        yield sse_event("review_result", review_data)

                        # 评审未通过 → 标记待修订；等修订稿真正开始输出时再丢弃草稿
                        if review_data["verdict"] == "needs_revision":
                            pending_revision = True
                            revision_payload = {
                                "verdict": "needs_revision",
                                "iteration": review_data["iteration"],
                                "explanation": review_data["explanation"],
                            }
                continue

            # ===== Messages 流处理 =====
            if chunk_type == "messages":
                # chunk 格式: (message_chunk, metadata_dict)
                metadata = {}
                if isinstance(chunk, (list, tuple)) and len(chunk) >= 1:
                    token = chunk[0]
                    if len(chunk) >= 2 and isinstance(chunk[1], dict):
                        metadata = chunk[1]
                else:
                    token = chunk
                agent_name = str(metadata.get("lc_agent_name", "") or "")

                if token is None:
                    continue

                token_type = getattr(token, "type", "")
                content = getattr(token, "content", "")
                tool_call_chunks = getattr(token, "tool_call_chunks", None)
                if not tool_call_chunks and token_type == "ai" and getattr(token, "tool_calls", None):
                    tool_call_chunks = [
                        {**call, "index": idx, "args": json.dumps(call["args"], ensure_ascii=False)}
                        for idx, call in enumerate(token.tool_calls)
                    ]

                # 统计 token 用量（OpenAI 兼容流式响应可能在末尾 chunk 带 usage_metadata）
                usage = getattr(token, "usage_metadata", None)
                if isinstance(usage, dict):
                    usage_prompt += int(usage.get("input_tokens") or 0)
                    usage_completion += int(usage.get("output_tokens") or 0)
                elif getattr(token, "response_metadata", None):
                    tu = (token.response_metadata or {}).get("token_usage") or {}
                    usage_prompt += int(tu.get("prompt_tokens") or 0)
                    usage_completion += int(tu.get("completion_tokens") or 0)

                # 过滤评审器内部消息（grader 反馈/评分工具），不展示给用户
                if _is_internal_namespace(namespace) or _is_internal_token(token, content):
                    continue

                # 过滤框架自动生成的会话摘要（lc_source=summarization）
                additional = getattr(token, "additional_kwargs", None) or {}
                if isinstance(additional, dict) and additional.get("lc_source") == "summarization":
                    continue
                if isinstance(content, str):
                    head = content.lstrip()
                    if head.startswith(
                        ("## SESSION INTENT", "## SUMMARY", "## ARTIFACTS", "## NEXT STEPS")
                    ):
                        continue

                # 修订稿真正开始输出 → 丢弃上一版草稿并通知前端清屏
                is_new_output = bool(tool_call_chunks) or (
                    isinstance(content, str) and bool(content.strip())
                )
                if pending_revision and is_new_output:
                    assistant_content = ""
                    tool_calls_buffer = []
                    pending_revision = False
                    yield sse_event("revision", revision_payload or {"verdict": "needs_revision"})
                    revision_payload = None

                # AIMessage with tool_call_chunks → tool_start / tool_args
                if tool_call_chunks:
                    # 首次收到工具调用时结束 thinking 状态
                    if not thinking_emitted:
                        yield sse_event("thinking", {"status": "end"})
                        thinking_emitted = True
                    for tc in tool_call_chunks:
                        if isinstance(tc, dict):
                            index = (namespace, tc.get("index", 0))
                            if tc.get("name"):
                                tool = {
                                    "id": tc.get("id") or str(uuid.uuid4()),
                                    "name": tc["name"], "args": "", "status": "running",
                                }
                                tool_calls_buffer.append(tool)
                                tool_indexes[index] = tool
                                yield sse_event("tool_start", {"name": tool["name"], "id": tool["id"]})
                            if tc.get("args") and index in tool_indexes:
                                tool = tool_indexes[index]
                                tool["args"] += tc["args"]
                                yield sse_event("tool_args", {"args": tc["args"], "id": tool["id"]})
                    continue

                # ToolMessage → tool_result / tool_end
                if token_type == "tool":
                    tool_name = getattr(token, "name", None) or "unknown"
                    call_id = getattr(token, "tool_call_id", "")
                    failed = getattr(token, "status", None) == "error"
                    uncertain = False
                    tool_content = content if isinstance(content, str) else str(content)
                    try:
                        parsed = json.loads(tool_content)
                        if isinstance(parsed, dict) and "code" in parsed:
                            uncertain = parsed.get("execution") == "unknown" or str(parsed["code"]) == "202"
                            failed |= parsed.get("success") is False or str(parsed["code"]) not in {"0", "200", "201", "204"}
                    except ValueError:
                        pass
                    # 匹配调用 ID，避免同一个工具并发请求时串结果
                    for tc in tool_calls_buffer:
                        if tc["id"] == call_id:
                            tc["result"] = tool_content[:1000]
                            tc["status"] = "unknown" if uncertain else ("error" if failed else "done")
                            break

                    # 检测 TODO 工具调用，发射任务列表更新事件
                    if "todo" in tool_name.lower() or "task" in tool_name.lower():
                        try:
                            # 尝试从工具参数中提取 todo 列表
                            todo_args = None
                            for tc in tool_calls_buffer:
                                if tc["name"] == tool_name and tc.get("args"):
                                    todo_args = tc["args"]
                                    break
                            if todo_args:
                                yield sse_event("todo_update", {
                                    "tool": tool_name,
                                    "args": todo_args[:2000],
                                    "result": tool_content[:500],
                                })
                        except Exception:
                            pass

                    record_tool_call(tool_name, "unknown" if uncertain else ("error" if failed else "ok"))
                    yield sse_event("tool_result", {
                        "name": tool_name,
                        "content": tool_content[:2000], "id": call_id, "failed": failed, "uncertain": uncertain,
                    })
                    yield sse_event("tool_end", {
                        "id": getattr(token, "tool_call_id", ""),
                    })
                    continue

                # 子图草稿仅供主 Agent 汇总。工具事件仍可展开查看。
                if namespace or agent_name in {"procurement-order", "procurement-analyst"}:
                    continue
                # AIMessage 纯文本 → token 事件
                if content and isinstance(content, str) and token_type in {"AIMessageChunk", "ai"}:
                    # 首次收到 token 时结束 thinking
                    if not thinking_emitted:
                        yield sse_event("thinking", {"status": "end"})
                        thinking_emitted = True
                    if not assistant_content and not content.strip():
                        continue
                    assistant_content += content

                    yield sse_event("token", {"content": content, "source": "main"})

        # 根图执行完毕，以数据库中的真实中断为准，刷新后可重建同一张卡。
        pending = pending_from_state(await agent.aget_state(config), identity)
        for call in tool_calls_buffer:
            if call["status"] == "running":
                call["status"] = "paused" if pending else "unknown"
        if assistant_content or tool_calls_buffer:
            display_messages.append({
                "id": str(uuid.uuid4()), "role": "assistant", "content": assistant_content,
                "toolCalls": tool_calls_buffer or None, "timestamp": datetime.now().isoformat(),
            })
        await agent_loader.save_display_messages(thread_id, display_messages, tenant_id, user_id)
        await agent_loader.save_harness_trace(thread_id, harness_trace, tenant_id, user_id)
        await get_db().conversations.update_one(
            owner_filter(tenant_id, user_id, thread_id),
            {"$set": {"pending": pending is not None}},
        )
        if pending:
            await attach_review(pending, identity, thread_id)
            yield sse_event("interrupt", pending.card)
        yield sse_event("done", {
            "thread_id": thread_id, "interrupted": pending is not None,
            "usage": {"prompt_tokens": usage_prompt, "completion_tokens": usage_completion},
        })
    except Exception:
        web_logger.error(f"Stream failed trace={current_trace_id()}", exc_info=True)
        yield sse_event("error", {
            "message": "处理未完成，请刷新会话核对结果。请勿直接重复下单。",
            "trace_id": current_trace_id(),
        })
    finally:
        record_llm_usage(LLM_MODEL, usage_prompt, usage_completion)


async def _prepare(thread_id, identity):
    try:
        entry = await agent_loader.get_agent(identity.tenant_id, identity.user_id, identity.username)
    except GatewayUnavailable:
        raise HTTPException(503, "ERP 网关暂不可用，请稍后重试") from None
    config = agent_loader.create_config(thread_id, identity.user_id, identity.username, identity.tenant_id)
    state = await entry["agent"].aget_state(config)
    return entry, config, pending_from_state(state, identity)


async def _new_run(request: ChatRequest, identity: Identity = Depends(rate_limit_dependency)):
    thread_id = request.thread_id or agent_loader.generate_thread_id()
    async with conversation_lease(identity.tenant_id, thread_id):
        await agent_loader.open_conversation(thread_id, identity, request.message)
        yield thread_id, identity


async def _resume_run(thread_id: str, identity: Identity = Depends(rate_limit_dependency)):
    async with conversation_lease(identity.tenant_id, thread_id):
        await agent_loader.require_conversation(thread_id, identity.tenant_id, identity.user_id)
        yield identity


def _response(thread_id: str, events):
    return StreamingResponse(
        events, media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Thread-Id": thread_id, "X-Accel-Buffering": "no"},
    )


@router.post("/stream")
async def chat_stream(request: ChatRequest, run=Depends(_new_run)):
    thread_id, identity = run
    entry, config, pending = await _prepare(thread_id, identity)
    if pending:
        raise HTTPException(409, "请先处理当前审批或补充请求")
    return _response(thread_id, stream_chat_response(
        request.message, thread_id, identity, entry, config, current_trace_id()
    ))


@router.post("/{thread_id}/resume")
async def chat_resume(thread_id: str, request: ResumeRequest, identity: Identity = Depends(_resume_run)):
    entry, config, pending = await _prepare(thread_id, identity)
    digests, audit = validate_resume(pending, request, identity)
    audit.update(await checked_review(pending, identity, thread_id, digests))
    try:
        await agent_loader.save_approval_audit(
            thread_id, identity.tenant_id, identity.user_id, current_trace_id(), audit
        )
    except DuplicateKeyError:
        raise HTTPException(409, "该审批已记录，请先核对审批回执") from None
    except PyMongoError:
        raise HTTPException(503, "无法写入审计记录，未执行该操作") from None
    if audit["kind"] == "hitl_approval":
        await get_db().order_reviews.update_one(
            {"_id": pending.id, "owner": identity.user_id, "tenant_id": identity.tenant_id},
            {"$set": {"state": "released" if digests else "cancelled", "next_role": None}},
        )
    return _response(thread_id, stream_chat_response(
        "", thread_id, identity, entry, config, current_trace_id(),
        resume={pending.graph_id: request.resume}, grants=(pending.id, digests),
    ))


@router.get("/{thread_id}/state")
async def chat_state(thread_id: str, identity: Identity = Depends(get_identity)):
    await agent_loader.require_conversation(thread_id, identity.tenant_id, identity.user_id)
    _, _, pending = await _prepare(thread_id, identity)
    await attach_review(pending, identity, thread_id)
    return {"thread_id": thread_id, "interrupted": bool(pending), "interrupt": pending.card if pending else None}


@router.get("/{thread_id}/history")
async def chat_history(thread_id: str, identity: Identity = Depends(get_identity)):
    await agent_loader.require_conversation(thread_id, identity.tenant_id, identity.user_id)
    messages = await agent_loader.get_display_messages(thread_id, identity.tenant_id, identity.user_id)
    return {"thread_id": thread_id, "messages": messages}
