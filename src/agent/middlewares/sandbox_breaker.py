
import time
from typing import Any, Callable, Awaitable

from langchain_core.messages import ToolMessage
from langgraph.types import Command
from langchain.agents.middleware import AgentMiddleware, Runtime, ToolCallRequest
from ..log_utils import middleware_logger


class SandboxCircuitBreakerMiddleware(AgentMiddleware):
    #指定需要监控的工具（这个集合指定了哪些工具属于沙箱工具）
    #我只希望熔断器拦截沙箱相关工具，而不是让整个ERP-AGENT停止运行
    SANDBOX_TOOLS = {"execute", "run_code", "run_python", "shell", "bash"}
#初始化熔断器的属性：连续失败阈值（failure_threshold:3次，恢复等待时间（recovery_timeout):60秒
    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 60.0,
    ):
        self._failure_threshold = failure_threshold#连续失败多少次后触发熔断
        self._recovery_timeout = recovery_timeout#熔断多久后允许尝试恢复
        self._failure_count: int = 0#记录当前连续失败次数
        self._state: str = "CLOSED"  # CLOSED / OPEN / HALF_OPEN#记录熔断器当前状态
        self._last_failure_time: float = 0#记录最后一次失败的时间
        self.tools = []

    @property
    def name(self) -> str:
        return "SandboxCircuitBreakerMiddleware"

    def _is_sandbox_tool(self, tool_name: str) -> bool:
        #判断传入的工具名称是否属于沙箱工具
        return tool_name.lower() in self.SANDBOX_TOOLS





#这部分是整个熔断器的工具调用入口，主要负责判断Agent想调用什么工具，以及是否需要进行熔断检查
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        
        tool_name = request.tool_call.get("name", "")

        # 非沙箱工具直接通过
        if not self._is_sandbox_tool(tool_name):
            return await handler(request)

        # 熔断器状态判断
        if self._state == "OPEN":
            # 检查是否到达恢复时间
            if time.time() - self._last_failure_time >= self._recovery_timeout:
                self._state = "HALF_OPEN"
                middleware_logger.info("Circuit breaker → HALF_OPEN (attempting recovery)")
            else:#即没有到达恢复时间
                
                middleware_logger.warning(
                    f"Circuit breaker OPEN: skipping sandbox tool '{tool_name}'"
                )
                return ToolMessage(
                    content=f"[沙箱暂时不可用] 工具 '{tool_name}' 被熔断器拦截。"
                            f"沙箱服务正在恢复中，请稍后重试或使用其他工具完成任务。",
                    tool_call_id=request.tool_call.get("id", ""),
                    status="error",
                )

        
        try:#如果允许调用，就执行工具（即熔断器处于CLOSED或者HALF_OPEN,就执行这一部分）
            result = await handler(request)
            
            self._on_success()
            return result
        except Exception as e:#执行过程中抛出异常
            self._on_failure(tool_name, e)
            # 返回错误消息而非抛出异常（让 Agent 知道失败了但可以继续）
            return ToolMessage(
                content=f"[沙箱调用失败] {tool_name}: {str(e)[:200]}。"
                        f"连续失败 {self._failure_count} 次。",
                tool_call_id=request.tool_call.get("id", ""),
                status="error",
            )






    def _on_success(self):
        """工具调用成功"""
        if self._state == "HALF_OPEN":
            middleware_logger.info("Circuit breaker → CLOSED (sandbox recovered)")
        self._failure_count = 0
        self._state = "CLOSED"

    def _on_failure(self, tool_name: str, error: Exception):
        """工具调用失败"""
        self._failure_count += 1
        self._last_failure_time = time.time()

        if self._failure_count >= self._failure_threshold:
            self._state = "OPEN"
            middleware_logger.error(
                f"Circuit breaker → OPEN after {self._failure_count} failures. "
                f"Last error: {tool_name}: {error}"
            )
        else:
            middleware_logger.warning(
                f"Sandbox tool failure ({self._failure_count}/{self._failure_threshold}): "
                f"{tool_name}: {error}"
            )
