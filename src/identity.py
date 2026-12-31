"""用于租户键、存储命名空间和 HTTP 头的标识符。"""
import re

IDENTIFIER = r"^[A-Za-z0-9_-][A-Za-z0-9_@.-]{0,95}$"


def valid_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(IDENTIFIER, value) is not None
        and not value.endswith(".")
    )
