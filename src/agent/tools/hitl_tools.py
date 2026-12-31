import json
import re
from typing import Optional
from langchain_core.tools import tool
from langgraph.types import interrupt

from ..log_utils import agent_logger


ORDER_REQUIRED_FIELDS = ["orderNumber", "orderDetail"]


ORDER_DETAIL_REQUIRED_FIELDS = ["partId", "quantity", "unitPrice"]


def validate_order_data(data: dict) -> list:

    missing = []
    for field in ORDER_REQUIRED_FIELDS:
        if field not in data or data[field] is None:
            missing.append(field)

    if "orderDetail" in data and data["orderDetail"]:
        for i, detail in enumerate(data["orderDetail"]):
            for field in ORDER_DETAIL_REQUIRED_FIELDS:
                if field not in detail or detail[field] is None:
                    missing.append(f"orderDetail[{i}].{field}")
    elif "orderDetail" not in missing:
        missing.append("orderDetail (至少需要一条明细)")

    return missing

def parse_supplement_text(text: str, current_data: dict) -> dict:


    result = dict(current_data)


    try:


        parsed = json.loads(text)


        if isinstance(parsed, dict):


            result.update(parsed)

            return result


    except (json.JSONDecodeError, TypeError):

        pass


    part_id_match = re.search(r'(?:partId|物料\s*ID|零件\s*ID)[=:\s]*(\d+)', text, re.IGNORECASE)

    if part_id_match:


        result.setdefault("orderDetail", [{}])[0]["partId"] = int(part_id_match.group(1))


    qty_match = re.search(r'(?:quantity|数量)[=:\s]*(\d+)', text, re.IGNORECASE)

    if qty_match:


        result.setdefault("orderDetail", [{}])[0]["quantity"] = int(qty_match.group(1))


    price_match = re.search(r'(?:unitPrice|单价)[=:\s]*([\d.]+)', text, re.IGNORECASE)

    if price_match:

        result.setdefault("orderDetail", [{}])[0]["unitPrice"] = float(price_match.group(1))


    return result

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

    agent_logger.info(f"Requesting order info supplement. Missing: {missing}")


    max_rounds = 5
    for round_num in range(max_rounds):
        if not missing:
            return json.dumps(data, ensure_ascii=False, indent=2)


        supplement = interrupt({
            "type": "order_info_request",
            "missing_fields": missing,
            "current_data": data,
            "message": f"请补充以下订单信息: {', '.join(missing)}",
        })


        supplement_text = ""
        if isinstance(supplement, dict):
            supplement_text = supplement.get("supplement", "")
        elif isinstance(supplement, str):
            supplement_text = supplement


        data = parse_supplement_text(supplement_text, data)


        missing = validate_order_data(data)
        agent_logger.info(f"Round {round_num + 1}: still missing {missing}")


    if missing:
        return json.dumps({
            "error": f"经过{max_rounds}轮补充仍有字段缺失: {missing}",
            "current_data": data,
        }, ensure_ascii=False)

    return json.dumps(data, ensure_ascii=False, indent=2)
