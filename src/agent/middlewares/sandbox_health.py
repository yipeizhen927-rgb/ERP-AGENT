#健康检查中间件，是在用户发送请求以后，Agent执行任务之前，主动检查沙箱是否正常，必要时重建沙箱
#而之前的sandboxcircuitbreakermiddleware是在agent开始执行任务之后，沙箱工具执行之前开始进行熔断检查
import asyncio
import time
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class SandboxHealthMiddleware(AgentMiddleware):
   

    def __init__(self, sandbox_manager=None, check_interval: float = 60.0):
        self._sandbox_manager = sandbox_manager
        self._check_interval = check_interval
        self._last_check: float = 0
        self._healthy: bool = True
        self._consecutive_failures: int = 0
        self.tools = []

    @property
    def name(self) -> str:
        return "SandboxHealthMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        #限制检查频率
        now = time.time()

        # 限频：避免每次调用都检查
        if now - self._last_check < self._check_interval:
            return None

        self._last_check = now
        #判断是否传入沙箱管理器
        if self._sandbox_manager is None:
            
            self._healthy = True
            return None

        #检查沙箱是否正常
        try:
            is_alive = self._ping_sandbox()
            if is_alive:
                self._healthy = True
                self._consecutive_failures = 0
                middleware_logger.debug("Sandbox health check: OK")
            #检查失败时尝试重建
            else:
                self._consecutive_failures += 1
                middleware_logger.warning(
                    f"Sandbox health check FAILED ({self._consecutive_failures} consecutive)"
                )
                #如果连续两次健康检查失败，就调用rebuild（）尝试重建沙箱
                if self._consecutive_failures >= 2:
                    middleware_logger.info("Attempting sandbox rebuild...")
                    self._sandbox_manager.rebuild()
                    self._consecutive_failures = 0
                    self._healthy = True
        except Exception as e:
            middleware_logger.error(f"Sandbox health check error: {e}")
            self._healthy = False

        return None




#检查沙箱是否正常，上面的函数需要调用这个函数
    def _ping_sandbox(self) -> bool:
        
        if self._sandbox_manager is None:
            return True
        try:
            container_id = self._sandbox_manager.get_active_container()
            if not container_id:
                return False
            
            import docker
            client = docker.from_env()
            container = client.containers.get(container_id)
            exit_code, _ = container.exec_run("echo ok", timeout=5)
            return exit_code == 0
        except Exception:
            return False