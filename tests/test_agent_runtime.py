"""用固定的模型响应驱动真实的主 Agent、订单子 Agent 和 HITL 中间件。"""
import asyncio
import json
from unittest.mock import Mock

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from pydantic import PrivateAttr

from src.agent import main_agent
from src.agent.tools import mcp_client
from src.agent.schema import ProcurementContext
from src.api_view.agent_loader import agent_loader
from src.api_view.approvals import pending_from_state
from src.api_view.security import Identity


class ScriptedModel(BaseChatModel):
    _replies: list = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self):
        return "local-script"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self._replies.pop(0))])


def test_deep_agent_delegation_and_approval(monkeypatch, order):
    submitted = Mock()

    @tool
    async def order_create(order_data: str) -> str:
        """提交订单。"""
        submitted(order_data)
        return '{"code":200}'

    model = ScriptedModel()
    model._replies.extend([
        AIMessage(content="", tool_calls=[{
            "name": "task", "id": "delegate",
            "args": {"subagent_type": "procurement-order", "description": "提交采购单"},
        }]),
        AIMessage(content="", tool_calls=[{
            "name": "order_create", "id": "write", "args": {"order_data": json.dumps(order)},
        }]),
        AIMessage(content="采购单提交成功"),
        AIMessage(content="已创建订单"),
    ])
    monkeypatch.setattr(main_agent, "get_llm", lambda: model)
    monkeypatch.setattr(main_agent, "get_fallback_llm", lambda: None)
    monkeypatch.setattr(main_agent, "_init_sandbox_backend", lambda *args: (None,) * 4)
    monkeypatch.setattr(mcp_client, "load_mcp_tools_sync", lambda: [order_create])
    identity = Identity("tenant1", "buyer")
    agent = main_agent.create_main_agent(
        ProcurementContext(tenant_id="tenant1", user_id="buyer"),
        InMemorySaver(), InMemoryStore(),
    )
    config = agent_loader.create_config("thread", "buyer", "采购员", "tenant1")

    async def run():
        async for _ in agent.astream(
            {"messages": [{"role": "user", "content": "提交订单"}]}, config=config,
            stream_mode=["messages", "values", "custom"], subgraphs=True,
        ):
            pass
        pending = pending_from_state(await agent.aget_state(config), identity)
        submitted.assert_not_called()
        assert pending and pending.card["tool_name"] == "order_create"
        await agent.ainvoke(Command(resume={pending.graph_id: {"decisions": [{"type": "approve"}]}}), config)
        submitted.assert_called_once_with(json.dumps(order))
        assert not (await agent.aget_state(config)).interrupts
    asyncio.run(run())
