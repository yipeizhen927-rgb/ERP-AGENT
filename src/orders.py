"""采购订单写入契约。审批预览与 MCP 执行共用同一套验证和金额计算。"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ORDER_WRITES = frozenset({"order_create", "order_update", "order_update_status"})
PositiveId = Annotated[int, Field(strict=True, gt=0, le=9007199254740991)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2, allow_inf_nan=False)]
OrderNumber = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]


class OrderModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Line(OrderModel):
    partId: PositiveId
    quantity: int = Field(strict=True, gt=0, le=2147483647)
    unitPrice: Amount
    remark: str | None = Field(default=None, max_length=500)


class OrderUpdate(OrderModel):
    orderNumber: OrderNumber | None = None
    supplierId: PositiveId | None = None
    expectedDeliveryDate: date | None = None
    warehouseLocation: str | None = Field(default=None, min_length=1, max_length=128)
    remark: str | None = Field(default=None, max_length=500)
    orderDetail: list[Line] | None = Field(default=None, min_length=1, max_length=200)
    totalAmount: Amount | None = None

    @model_validator(mode="after")
    def validate_totals(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("没有可更新的字段")
        if self.orderDetail is None:
            if self.totalAmount is not None:
                raise ValueError("修改总金额时必须提供完整明细")
            return self
        total = sum(row.quantity * row.unitPrice for row in self.orderDetail)
        if total >= Decimal("1000000000000"):
            raise ValueError("订单总额超出范围")
        if self.totalAmount is not None and self.totalAmount != total:
            raise ValueError("总金额与明细不一致")
        self.totalAmount = total
        return self

    def payload(self) -> dict:
        data = self.model_dump(mode="json", exclude_none=True)
        # ERP 接口接收 JSON 数字。校验和求和全程使用 Decimal，仅在序列化时转换。
        if self.orderDetail:
            data["totalAmount"] = float(self.totalAmount)
            for line in data["orderDetail"]:
                line["unitPrice"] = float(line["unitPrice"])
        return data


class OrderCreate(OrderUpdate):
    orderNumber: OrderNumber
    supplierId: PositiveId
    expectedDeliveryDate: date
    warehouseLocation: str = Field(min_length=1, max_length=128)
    orderDetail: list[Line] = Field(min_length=1, max_length=200)
    status: int = Field(default=0, strict=True, ge=0, le=0)


class Target(OrderModel):
    id: PositiveId
    expected_version: int | None = Field(default=None, strict=True, ge=0, le=9007199254740991)


class StatusChange(Target):
    status: int = Field(strict=True, ge=1, le=4)


def normalize_action(name: str, arguments: dict) -> dict:
    """拒绝未知字段、跨接口修改状态和不一致的订单金额。"""
    if name not in ORDER_WRITES or not isinstance(arguments, dict):
        raise ValueError("该操作不支持订单审批")
    try:
        if name == "order_update_status":
            return StatusChange.model_validate(arguments).model_dump(exclude_none=True)
        args = arguments.copy()
        raw = args.pop("order_data", None)
        if not isinstance(raw, str) or len(raw) > 131072:
            raise ValueError("请提供 JSON 格式的订单数据，长度不能超过 128 KiB")
        data = json.loads(raw, parse_float=Decimal)
        if isinstance(data, dict) and "expectedDeliveryDate" in data:
            value = data["expectedDeliveryDate"]
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError("期望到货日期格式应为 YYYY-MM-DD")
        if name == "order_create":
            if args:
                raise ValueError("创建订单时包含额外参数")
            return OrderCreate.model_validate(data).payload()
        return {**Target.model_validate(args).model_dump(exclude_none=True), **OrderUpdate.model_validate(data).payload()}
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("订单 JSON 格式错误") from None
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        field = ".".join(str(key) for key in error["loc"])
        message = str(error["ctx"]["error"]) if error["type"] == "value_error" else "字段缺失或格式、取值不合法"
        raise ValueError(f"{field or '订单'} {message}") from None


def action_digest(name: str, payload: Any) -> str:
    canonical = json.dumps([name, payload], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
