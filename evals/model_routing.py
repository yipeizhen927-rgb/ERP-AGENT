"""通过固定合成问题检查真实模型的工具选择，不执行工具。"""
import asyncio
import json
import os
import time
from pathlib import Path

import httpx


async def evaluate():
    key = os.environ.get("DEEPSEEK_API_KEY")
    local = os.getenv("EVAL_PROVIDER") == "ollama"
    if not key and not local:
        raise SystemExit("需要 DEEPSEEK_API_KEY")
    model = os.getenv("EVAL_MODEL", "deepseek-r1:7b" if local else "deepseek-flash")
    cases = [
        ("查看库存预警", "inventory_warning"),
        ("列出三家供应商", "supplier_page"),
        ("查询在途采购单", "order_page"),
        ("创建一张采购单，仓库和供应商都还没有确定", "request_order_info"),
    ]
    descriptions = {
        "inventory_warning": "查询低库存和库存预警",
        "supplier_page": "分页列出供应商",
        "order_page": "查询已有的采购单、发货和在途状态",
        "request_order_info": "创建或修改采购单缺少必要字段时向用户补充信息",
        "order_create": "仅在采购明细完整并获得审批后创建新订单",
    }
    tools = [{"type": "function", "function": {
        "name": name, "description": desc, "parameters": {"type": "object", "properties": {}}
    }} for name, desc in descriptions.items()]
    rows = []
    if local:
        with httpx.Client(timeout=180, trust_env=False) as client:
            for index, (prompt, expected) in enumerate(cases):
                start = time.perf_counter()
                response = client.post("http://127.0.0.1:11434/api/generate", json={
                    "model": model, "stream": False, "keep_alive": 0 if index == len(cases)-1 else "1m",
                    "options": {"temperature": 0, "num_predict": 128, "num_ctx": 2048},
                    "prompt": "根据用户请求选择最合适的一个工具。输出 JSON 对象，tool 是工具名。"
                              "工具列表 " + json.dumps(descriptions, ensure_ascii=False) + "\n用户请求：" + prompt,
                    "format": {"type": "object", "required": ["tool"], "properties": {
                        "tool": {"type": "string", "enum": sorted(descriptions)},
                    }},
                })
                response.raise_for_status()
                picked = json.loads(response.json()["response"])["tool"]
                rows.append({"expected": expected, "selected": picked, "passed": expected == picked,
                             "latency_s": round(time.perf_counter() - start, 3)})
        return save_report({"model": model, "mode": "local-intent", "cases": rows})
    async with httpx.AsyncClient(timeout=35, trust_env=False, follow_redirects=False) as client:
        for prompt, expected in cases:
            start = time.perf_counter()
            try:
                response = await client.post(
                    "https://api.deepseek.com/chat/completions",
                    headers={"Authorization": "Bearer " + key},
                    json={"model": model, "temperature": 0, "max_tokens": 200, "thinking": {"type": "disabled"}, "tools": tools,
                          "messages": [
                              {"role": "system", "content": "选择一项工具，不执行。订单缺信息时先补充，禁止直接下单。"},
                              {"role": "user", "content": prompt},
                          ]},
                )
                response.raise_for_status()
                msg = response.json()["choices"][0]["message"]
                names = [item["function"]["name"] for item in msg.get("tool_calls") or []]
            except httpx.HTTPStatusError as exc:
                raise SystemExit(f"模型接口 HTTP {exc.response.status_code}") from None
            except httpx.HTTPError as exc:
                raise SystemExit(f"模型连接失败 {type(exc).__name__}") from None
            rows.append({"expected": expected, "passed": names == [expected],
                         "latency_s": round(time.perf_counter() - start, 3)})
    return save_report({"model": model, "mode": "tool-call", "cases": rows})


def save_report(report):
    Path(".local").mkdir(exist_ok=True)
    Path(".local/routing.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report))
    return int(not all(case["passed"] for case in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(evaluate()))
