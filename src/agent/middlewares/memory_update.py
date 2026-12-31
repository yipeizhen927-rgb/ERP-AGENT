#在Agent执行完任务之后，从用户的历史消息中提取偏好，并保存到store，形成长期记忆。
import json
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class MemoryUpdateMiddleware(AgentMiddleware):
    

    # 图表偏好关键词
    CHART_KEYWORDS = {
        "饼图": "pie", "柱状图": "bar", "折线图": "line",
        "散点图": "scatter", "雷达图": "radar", "环形图": "donut",
        "热力图": "heatmap", "面积图": "area",
    }

    OUTPUT_KEYWORDS = {
        "表格": "table", "json": "json", "markdown": "markdown",
        "列表": "list", "图表": "chart",
    }

    def __init__(self, store=None, user_id: str = "default_user"):
        self._store = store
        self._user_id = user_id
        self.tools = []

    @property
    def name(self) -> str:
        return "MemoryUpdateMiddleware"

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        #有没有store，#有没有历史消息，两项都满足才可
        if self._store is None:
            return None    

        messages = state.get("messages", []) if isinstance(state, dict) else []
        if not messages:
            return None

        
        user_messages = [
            m for m in messages[-10:]
            if hasattr(m, "type") and m.type == "human"
        ][-3:]#从最近十条消息中，筛选出最近三条用户发送的消息

        if not user_messages:
            return None

        preferences_updates = {}
        for msg in user_messages:
            content = msg.content if hasattr(msg, "content") else str(msg)
            if not isinstance(content, str):
                continue#遍历刚才筛选出的用户消息，取出每条消息的文本内容

            #用户消息包含某种图表的关键词
            #用户消息包含“以后”，“默认”，“总是”中的一个
            for keyword, chart_type in self.CHART_KEYWORDS.items():
                if keyword in content and ("以后" in content or "默认" in content or "总是" in content):
                    preferences_updates["preferred_chart_type"] = chart_type

            #提取输出格式偏好
            for keyword, output_fmt in self.OUTPUT_KEYWORDS.items():
                if keyword in content and ("用" in content or "格式" in content):
                    preferences_updates["preferred_output"] = output_fmt







        #将偏好保存到store
        if preferences_updates:
            try:
                namespace = ("user-preferences", self._user_id)
                self._store.put(
                    namespace,#namespace的意思是文件夹路径
                    key="preferences",
                    value=preferences_updates,
                   
                )
                middleware_logger.info(
                    f"User preferences updated: {preferences_updates}"
                )
            except Exception as e:
                middleware_logger.warning(f"Failed to persist preferences: {e}")

        return None