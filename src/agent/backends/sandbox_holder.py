
from typing import Optional

_active_sandbox = None#公共储物柜


def set_sandbox(sandbox):#存放沙箱对象
    global _active_sandbox
    _active_sandbox = sandbox


def get_sandbox():#获取沙箱对象
    return _active_sandbox


def has_sandbox() -> bool:#判断当前保存的沙箱是否可用
    if _active_sandbox is None:
        return False
    try:
        return _active_sandbox.ping()
    except Exception:
        return False
