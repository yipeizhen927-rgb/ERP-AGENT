"""用户导出目录。禁止目录跳转、Windows 设备名和跨用户符号链接。"""
import re
from pathlib import Path, PureWindowsPath
from urllib.parse import quote

from .identity import valid_id

ROOT = Path(__file__).resolve().parent / "download"
MAX_BYTES = 16 * 1024 * 1024


def validate_filename(name: str) -> str:
    if (not re.fullmatch(r"[\w-][\w .-]{0,127}", name)
            or name.endswith((".", " ")) or PureWindowsPath(name).is_reserved()):
        raise ValueError("文件名无效")
    return name


def file_path(tenant: str, user: str, name: str) -> Path:
    if not valid_id(tenant) or not valid_id(user):
        raise ValueError("未绑定有效身份")
    validate_filename(name)
    # 使用区分大小写的字节编码，避免 Windows 文件系统合并大小写不同的账号。
    path = ROOT / tenant.encode().hex() / user.encode().hex() / name
    if path.resolve() != path or ROOT.is_symlink():
        raise ValueError("文件路径无效")
    return path


def publish(tenant: str, user: str, name: str, content: bytes) -> str:
    if len(content) > MAX_BYTES:
        raise ValueError("导出文件超过 16 MiB")
    target = file_path(tenant, user, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return f"/api/download/{quote(name)}"
