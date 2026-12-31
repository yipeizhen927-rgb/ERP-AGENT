#本文件代码主要负责监控监控监控Agent的对话上下文长度
#为什么需要监控？因为随着用户不断与Agent交互，历史对话会越来越多，导致：
#Token消耗增加
#大模型推理成本增加
#重要信息可能被大量历史消息干扰
#超出模型上下文窗口
#解决这个问题的一种方式就是：上下文压缩
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class ToolsSummarizationMiddleware(AgentMiddleware):
   

    def __init__(self):
        
        self.tools = []

    @property
    def name(self) -> str:
        return "ToolsSummarizationMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        #监控消息长度
        #从agent的运行状态中获取所有消息，并统计消息数量
        
        messages = state.get("messages", []) if isinstance(state, dict) else []
        msg_count = len(messages)
        if msg_count > 40:
            #如果消息数量超过40条，就记录一条日志，提示可以考虑压缩上下文
            middleware_logger.debug(
                f"Conversation length: {msg_count} messages (consider compacting)"
            )
        return None
