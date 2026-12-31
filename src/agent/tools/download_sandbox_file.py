"""只允许导出当前请求沙箱工作目录内的文件。"""
import shlex
from pathlib import PurePosixPath

from langchain_core.tools import tool

from ...downloads import publish, validate_filename
from ..backends.sandbox_holder import get_sandbox
from ..observability import current_tenant_id, current_user_id


def _workspace_path(path: str) -> PurePosixPath:
    remote = PurePosixPath(path)
    if not remote.is_relative_to("/workspace") or ".." in remote.parts or "\\" in path or "\x00" in path:
        raise ValueError("只能访问 /workspace 下的文件")
    return remote


@tool
def download_sandbox_file(remote_path: str, filename: str = "") -> str:
    """从当前用户沙箱的 /workspace 导出图表或报表，返回带鉴权的下载路径。"""
    sandbox = get_sandbox()
    if sandbox is None:
        return "当前用户沙箱不可用，未导出文件"
    try:
        remote = _workspace_path(remote_path)
        name = validate_filename(filename or remote.name)
        content = sandbox.read_file_bytes(str(remote))
        url = publish(current_tenant_id(), current_user_id(), name, content)
    except ValueError as exc:
        return str(exc)
    except Exception:
        return "导出失败，请检查沙箱中的文件是否存在"
    image = f"![{name}]({url})\n\n" if name.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")) else ""
    return f"{image}[下载 {name}]({url})（{len(content) / 1024:.1f} KB）"


@tool
def list_sandbox_files(path: str = "/workspace") -> str:
    """列出当前用户沙箱的工作目录。"""
    sandbox = get_sandbox()
    if sandbox is None:
        return "当前用户沙箱不可用"
    try:
        remote = _workspace_path(path)
        result = sandbox.execute(f"ls -lah -- {shlex.quote(str(remote))}")
        return result.output if result.exit_code == 0 else "无法访问该目录"
    except Exception:
        return "无法访问该目录"
