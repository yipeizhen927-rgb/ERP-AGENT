
import threading
from typing import Any, Dict, Optional

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger
from ..schema import ProcurementContext


class ContextInjectionMiddleware(AgentMiddleware):
    # 基于 LangChain 的 AgentMiddleware 管理用户上下文。
   
    """创建这个中间件对象时，实际上就是初始化了四个属性：
    self._default_context:默认用户上下文
    self._context_store:存放不同会话上下文的字典
    self._lock:保护共享数据读写的线程锁
    self.tools:额外工具列表，目前为空

    """


    def __init__(self, user_context: ProcurementContext | None = None):
        
        self._default_context = user_context or ProcurementContext()
        
        self._context_store: Dict[str, ProcurementContext] = {}
        self._lock = threading.Lock()
        self.tools = []

    @property
    #这里的目的是给中间件提供一个名称
    def name(self) -> str:
        return "ContextInjectionMiddleware"
    #在Agent开始工作前，确认当前是哪个会话，对应哪个用户，以及该用户有哪些偏好字段，并记录到日志中。
    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        
        
        thread_id = self._get_thread_id(runtime)
        ctx = self._get_context(thread_id)

        middleware_logger.debug(
            f"Context injected: thread={thread_id}, user={ctx.user_id}, "
            f"prefs={list(ctx.preferences.keys())}"
        )
        return None#return none相当于告诉langchain：我的中间件已经执行完毕，不需要修改Agent的状态，你继续执行后面的流程即可。

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        
        return None

#------------用户上下文管理
    def update_context(
        self,
        user_context: ProcurementContext,
        thread_id: str = "",
    ):
        
        with self._lock:
            if thread_id:
                self._context_store[thread_id] = user_context
                middleware_logger.debug(
                    f"Context updated for thread {thread_id}: user={user_context.user_id}"
                )
            else:
                self._default_context = user_context

    def get_current_context(self, thread_id: str = "") -> ProcurementContext:
        """获取当前上下文"""
        return self._get_context(thread_id)

    def clear_context(self, thread_id: str):
        """清除指定线程的上下文（会话结束时调用）"""
        with self._lock:
            self._context_store.pop(thread_id, None)

    # ============================================================
    # 内部方法
    # ============================================================

    def _get_context(self, thread_id: str) -> ProcurementContext:
        #获取指定id的上下文
        with self._lock:
            ctx = self._context_store.get(thread_id)
            if ctx is not None:
                return ctx
            return self._default_context

    def _get_thread_id(self, runtime: Runtime) -> str:
        """从 runtime 提取 thread_id"""
        try:#如果runtime有config属性，就把它取出来；如果没有，就创建一个空字典。
            config = runtime.config if hasattr(runtime, "config") else {}
            if isinstance(config, dict):
                configurable = config.get("configurable", {})
                return configurable.get("thread_id", "default")
        except Exception:
            pass
        return "default"





#作用就是创建一个ContextInjectionMiddleware中间件对象
def create_context_middleware(
    user_context: ProcurementContext | None = None,
) -> ContextInjectionMiddleware:
   
    return ContextInjectionMiddleware(user_context=user_context)
