"""
HITL 人工介入工具
request_user_input - 通用结构化追问（补充、选择、确认）
request_order_info - 当订单必填字段缺失时，向用户请求补充信息
"""
import ast
import json
import re
from copy import deepcopy
from langchain_core.tools import tool
from langgraph.types import interrupt

from ..log_utils import agent_logger

ORDER_REQUIRED_FIELDS = ["orderNumber", "supplierId", "expectedDeliveryDate", "warehouseLocation"]
ORDER_DETAIL_REQUIRED_FIELDS = ["partId", "quantity", "unitPrice"]

# 给用户展示的中文字段名（避免直接暴露内部英文字段）
FIELD_LABELS = {
    "orderNumber": "订单编号",
    "supplierId": "供应商ID",
    "orderDetail": "订单明细",
    "partId": "零部件ID",
    "quantity": "数量",
    "unitPrice": "单价",
    "expectedDeliveryDate": "期望到货日期",
    "warehouseLocation": "收货仓库",
    "supplier_part_mismatch_confirm": "供应商与物料不一致确认",
    "unitPrice_anomaly_confirm": "单价异常确认",
}


def _label(field: str) -> str:
    for key, label in FIELD_LABELS.items():
        if field.startswith(key):
            return label
    return field


def _loads_maybe(raw):
    """兼容 JSON 以及模型偶尔输出的 Python 字面量（单引号/True/False）。"""
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        try:
            return ast.literal_eval(text)
        except (ValueError, SyntaxError):
            return None


def validate_order_data(data: dict) -> list:
    """字段补充按行定位，最终业务合法性由订单契约校验。"""
    missing = [key for key in ORDER_REQUIRED_FIELDS if not str(data.get(key) or "").strip()]
    rows = data.get("orderDetail")
    if not isinstance(rows, list) or not rows:
        return missing + ["orderDetail"]
    for i, row in enumerate(rows):
        for field in ORDER_DETAIL_REQUIRED_FIELDS:
            if not isinstance(row, dict) or not row.get(field):
                missing.append(f"orderDetail[{i}].{field}")
    return missing


def parse_supplement_text(text: str, current_data: dict) -> dict:
    """按行合并补充信息。补充部分字段不允许截断已有明细。"""
    result = deepcopy(current_data)
    rows = result.get("orderDetail")
    if not isinstance(rows, list):
        rows = []
    rows = [row if isinstance(row, dict) else {} for row in rows]
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict):
        updates = parsed.pop("orderDetail", [])
        if isinstance(updates, list):
            for i, patch in enumerate(updates):
                if not isinstance(patch, dict):
                    continue
                while len(rows) <= i:
                    rows.append({})
                rows[i].update(patch)
        result.update(parsed)
        if rows:
            result["orderDetail"] = rows
        return result

    if not isinstance(text, str):
        return result
    result["orderDetail"] = rows or [{}]
    for field, pattern, convert in [
        ("partId", r"(?:partId|物料\s*ID|零件\s*ID)[=:\s]*(\d+)", int),
        ("quantity", r"(?:quantity|数量)[=:\s]*(\d+)", int),
        ("unitPrice", r"(?:unitPrice|单价)[=:\s]*(\d+(?:\.\d+)?)", float),
    ]:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            result["orderDetail"][0][field] = convert(match.group(1))

    # ----- 3.4 供应商 ID -----
    supplier_match = re.search(
        r'(?:supplierId|供应商\s*ID)[=:\s]*(\d+)',
        text,
        re.IGNORECASE,
    )
    if supplier_match:
        result["supplierId"] = int(supplier_match.group(1))

    # ----- 3.5 期望到货日期 -----
    date_match = re.search(
        r'(?:expectedDeliveryDate|期望到货日期|到货日期)[=:\s]*(\d{4}-\d{2}-\d{2})',
        text,
        re.IGNORECASE,
    )
    if date_match:
        result["expectedDeliveryDate"] = date_match.group(1)

    # ----- 3.6 收货仓库 -----
    warehouse_match = re.search(
        r'(?:warehouseLocation|收货仓库|仓库)[=:\s]*([^\s,，;；]+)',
        text,
        re.IGNORECASE,
    )
    if warehouse_match:
        result["warehouseLocation"] = warehouse_match.group(1)

    # ----- 3.7 订单编号 -----
    order_no_match = re.search(
        r'(?:orderNumber|订单编号|订单号)[=:\s]*([A-Za-z0-9\-]+)',
        text,
        re.IGNORECASE,
    )
    if order_no_match:
        result["orderNumber"] = order_no_match.group(1)

    # ============ 第4步：返回处理后的结果 ============
    # 将合并了提取数据的字典返回给调用者
    return result

@tool
def request_user_input(title: str, description: str = "", fields: str = "[]") -> str:
    """当需要用户补充信息、做选择或确认时，必须调用此工具生成结构化表单。

    适用场景：查不到零件需要用户提供名称/编码、需要用户在多个方案中选择、
    需要确认风险或业务规则、任何“必须等用户回答后才能继续”的情况。
    禁止在正文用编号、A/B/C/D、Markdown 表格向用户提问。

    Args:
        title: 表单标题（中文，简洁）
        description: 表单说明（中文，解释为什么需要这些信息）
        fields: JSON 数组字符串，每项字段：
            {
              "key": "part_code",              # 字段名（英文/拼音，提交时使用）
              "label": "零件编码",              # 中文字段名
              "type": "text",                  # text | number | date | select | textarea | confirm
              "required": true,
              "placeholder": "如 PC2001",
              "help": "可选说明",
              "options": [{"value": "create", "label": "直接下单"}]  # select 必填
            }

    Returns:
        用户填写内容的 JSON，例如 {"user_input": {"part_code": "PC2001"}}
    """
    specs = _loads_maybe(fields)
    if not isinstance(specs, list):
        specs = []

    clean_specs = []
    for spec in specs:
        if not isinstance(spec, dict) or not spec.get("key"):
            continue
        item = {
            "key": str(spec["key"]),
            "label": str(spec.get("label") or spec["key"]),
            "type": str(spec.get("type") or "text"),
            "required": bool(spec.get("required", True)),
        }
        for extra in ("placeholder", "help", "defaultValue"):
            if spec.get(extra):
                item[extra] = str(spec[extra])
        options = spec.get("options")
        if isinstance(options, list):
            opts = []
            for opt in options:
                if isinstance(opt, str):
                    opts.append({"value": opt, "label": opt})
                elif isinstance(opt, dict) and opt.get("value") is not None:
                    opts.append({
                        "value": str(opt["value"]),
                        "label": str(opt.get("label") or opt["value"]),
                    })
            if opts:
                item["options"] = opts
        clean_specs.append(item)

    if not clean_specs:
        clean_specs = [{
            "key": "input",
            "label": "请补充信息",
            "type": "textarea",
            "required": True,
        }]

    agent_logger.info(f"Requesting user input: {title}, fields={[f['key'] for f in clean_specs]}")

    resume_value = interrupt({
        "type": "user_input_request",
        "title": title or "请补充信息",
        "description": description or "",
        "fields": clean_specs,
    })

    raw = resume_value
    if isinstance(raw, dict):
        raw = raw.get("supplement") or raw.get("user_input") or raw

    parsed: dict = {}
    if isinstance(raw, str):
        loaded = _loads_maybe(raw)
        if isinstance(loaded, dict):
            parsed = loaded
        elif loaded is not None:
            parsed = {"input": loaded}
        else:
            parsed = {"input": raw}
    elif isinstance(raw, dict):
        parsed = raw

    return json.dumps({"user_input": parsed}, ensure_ascii=False, indent=2)


@tool
def request_order_info(extracted_data: str, missing_fields: str) -> str:
    """当订单必填字段缺失时，向用户请求补充信息。此工具会暂停执行等待用户输入。

    Args:
        extracted_data: 当前已提取的订单数据JSON字符串
        missing_fields: 缺失字段列表JSON字符串，例如 ["partId", "quantity"]

    Returns:
        完整的订单数据JSON（所有必填字段已填充）
    """
    try:
        data = json.loads(extracted_data) if isinstance(extracted_data, str) else extracted_data
    except json.JSONDecodeError:
        data = {}

    try:
        missing = json.loads(missing_fields) if isinstance(missing_fields, str) else missing_fields
    except json.JSONDecodeError:
        missing = []

    if not isinstance(data, dict):
        data = {}
    if not isinstance(missing, list) or not all(isinstance(key, str) for key in missing):
        missing = []
    if not missing:
        missing = validate_order_data(data)
    agent_logger.info(f"Requesting order info supplement. Missing: {missing}")

    # 循环：校验 → 中断等待补充 → 解析 → 校验 ... 直到完整
    max_rounds = 5
    for round_num in range(max_rounds):
        if not missing:
            return json.dumps(data, ensure_ascii=False, indent=2)

        # 触发中断，等待用户补充
        supplement = interrupt({
            "type": "order_info_request",
            "missing_fields": missing,
            "current_data": data,
            "message": f"请补充以下订单信息: {', '.join(_label(f) for f in missing)}",
        })

        # 解析用户补充内容
        supplement_text = ""
        if isinstance(supplement, dict):
            supplement_text = supplement.get("supplement", "")
        elif isinstance(supplement, str):
            supplement_text = supplement

        # 合并数据
        data = parse_supplement_text(supplement_text, data)

        # 重新校验
        missing = validate_order_data(data)
        agent_logger.info(f"Round {round_num + 1}: still missing {missing}")

    # 超过最大轮次
    if missing:
        return json.dumps({
            "error": f"经过{max_rounds}轮补充仍有字段缺失: {missing}",
            "current_data": data,
        }, ensure_ascii=False)

    return json.dumps(data, ensure_ascii=False, indent=2)
