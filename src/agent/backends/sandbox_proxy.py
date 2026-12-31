
from typing import Optional, List
from .custom_opensandbox import CustomOpenSandbox, ExecuteResponse
from ..log_utils import sandbox_logger


class SandboxBackendProxy:

    # 1. 初始化与热替换

    def __init__(self, backend: Optional[CustomOpenSandbox] = None):
        self._backend = backend

    @property
    def backend(self) -> CustomOpenSandbox:
        if self._backend is None:
            raise RuntimeError("No sandbox backend available")
            #raise执行后就不继续往下执行了
        return self._backend

    def replace_backend(self, new_backend: CustomOpenSandbox):
        old = self._backend
        self._backend = new_backend
        if old:
            old.destroy()
        sandbox_logger.info("Sandbox backend hot-swapped")

    # 2. 命令与代码执行

    def execute(self, command: str, timeout: int = 30) -> ExecuteResponse:
        return self.backend.execute(command, timeout=timeout)

    def python_exec(self, script: str) -> ExecuteResponse:
        return self.backend.python_exec(script)

    def go_exec(self, code: str) -> ExecuteResponse:
        return self.backend.go_exec(code)

    def node_exec(self, code: str) -> ExecuteResponse:
        return self.backend.node_exec(code)

    # 3. 文件读取、写入和编辑

    def read_file(self, path: str) -> str:
        return self.backend.read_file(path)

    def write_file(self, path: str, content: str | bytes) -> str:
        return self.backend.write_file(path, content)

    def edit_file(self, path: str, old_text: str, new_text: str) -> str:
        return self.backend.edit_file(path, old_text, new_text)

    def cat(self, path: str) -> str:
        return self.backend.cat(path)

    # 4. 文件与目录管理

    def list_dir(self, path: str = ".") -> list[str]:
        return self.backend.list_dir(path)

    def mkdir(self, path: str) -> str:
        return self.backend.mkdir(path)

    def rm(self, path: str) -> str:
        return self.backend.rm(path)

    def cp(self, src: str, dst: str) -> str:
        return self.backend.cp(src, dst)

    def mv(self, src: str, dst: str) -> str:
        return self.backend.mv(src, dst)

    def glob(self, pattern: str, base_path: str = ".") -> list[str]:
        return self.backend.glob(pattern, base_path)

    def grep(self, pattern: str, path: str = ".", recursive: bool = True) -> list[str]:
        return self.backend.grep(pattern, path, recursive)

    def file_exists(self, path: str) -> bool:
        return self.backend.file_exists(path)

    def download_file_to_host(self, remote_path: str, local_path: str) -> str:
        return self.backend.download_file_to_host(remote_path, local_path)

    def upload_directory(self, local_dir: str, remote_dir: str) -> str:
        return self.backend.upload_directory(local_dir, remote_dir)

    # 5. 环境管理与依赖安装

    def pwd(self) -> str:
        return self.backend.pwd()

    def env(self) -> str:
        return self.backend.env()

    def pip_install(self, package: str) -> str:
        return self.backend.pip_install(package)

    # 6. 健康检查与连接管理

    def ping(self) -> bool:
        if self._backend is None:
            return False
        return self._backend.ping()

    def destroy(self):
        if self._backend:
            self._backend.destroy()

