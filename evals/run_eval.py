"""
Agent 回归评测（可选 live 模式）。

用法：
    python evals/run_eval.py            # 只做静态校验/提示
    python evals/run_eval.py --live     # 配置 EVAL_API_ORIGIN 与 EVAL_ACCESS_TOKEN

输出 evals/report.json，失败时退出码非 0，可接 CI / 发布门禁。
"""
import argparse
import os

import httpx
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load_cases() -> list[dict]:
    return json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))


def run_live(cases: list[dict], client: httpx.Client) -> dict:
    from scripts.verify_demo import collect

    report = {"cases": [], "passed": 0, "failed": 0}
    for case in cases:
        started = time.perf_counter()
        try:
            events = collect(client.post("/api/chat/stream", json={
                "message": case["message"], "thread_id": "eval-" + uuid.uuid4().hex,
            }))
            errors = [kind for kind, _ in events if kind in {"error", "interrupt"}]
        except (httpx.HTTPError, ValueError, AssertionError, IndexError, KeyError):
            events, errors = [], ["request_failed"]
        tools = [data.get("name") for kind, data in events if kind == "tool_start"]
        answer = "".join(data.get("content", "") for kind, data in events if kind == "token")
        elapsed = time.perf_counter() - started
        missing_tools = [t for t in case.get("expect_tools", []) if t not in tools]
        keyword_ok = any(k in answer for k in case.get("expect_any", [])) if case.get("expect_any") else True
        passed = not missing_tools and keyword_ok and not errors

        report["cases"].append({
            "id": case["id"],
            "passed": passed,
            "tools": tools,
            "missing_tools": missing_tools,
            "keyword_ok": keyword_ok,
            "errors": len(errors),
            "latency_s": round(elapsed, 2),
            "answer_len": len(answer),
        })
        report["passed" if passed else "failed"] += 1

    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="真实调用 Agent")
    args = parser.parse_args()

    cases = load_cases()
    if not args.live:
        print(f"Loaded {len(cases)} eval cases. 使用 --live 执行真实回归。")
        return 0

    origin = httpx.URL(os.getenv("EVAL_API_ORIGIN", ""))
    token = os.getenv("EVAL_ACCESS_TOKEN", "").strip()
    if (not origin.host or origin.userinfo or origin.raw_path != b"/" or origin.fragment or not token
            or (origin.scheme != "https" and not (
                origin.scheme == "http" and origin.host in {"127.0.0.1", "::1", "localhost"}))):
        parser.error("请配置专用测试环境 EVAL_API_ORIGIN（HTTPS 或回环地址）和 EVAL_ACCESS_TOKEN")
    with httpx.Client(base_url=origin, headers={"Authorization": "Bearer " + token},
                      timeout=120, trust_env=False) as client:
        report = run_live(cases, client)
    out = Path(__file__).parent / "report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
