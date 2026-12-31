"""隔离压测与重启恢复演练。每次启动独立 MongoDB，使用合成业务数据。"""
import argparse
import asyncio
import json
import math
import os
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from .temp_mongo import temporary_mongo, local_port
from .verify_demo import collect


@asynccontextmanager
async def service(uri):
    port = local_port()
    env = {**os.environ, "ACCEPTANCE_MONGO": uri, "ACCEPTANCE_PORT": str(port)}
    with Path(".local/recovery.log").open("a", encoding="utf8") as log:
        proc = subprocess.Popen(
            [sys.executable, "-c",
             "import os,uvicorn; from scripts.local_demo import demo_app; "
             "uvicorn.run(demo_app(os.environ['ACCEPTANCE_MONGO']), "
             "host='127.0.0.1', port=int(os.environ['ACCEPTANCE_PORT']))"],
            env=env, stdout=log, stderr=log,
        )
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=60, trust_env=False) as client:
                async with asyncio.timeout(60):
                    while True:
                        if proc.poll() is not None:
                            raise RuntimeError("演练服务启动失败，见 .local/recovery.log")
                        try:
                            ready = await client.get("/ready")
                            if ready.is_success:
                                break
                        except httpx.ConnectError:
                            pass
                        await asyncio.sleep(0.2)
                assert (await client.get("/api/auth/config")).json()["demo"] is True
                yield client
        finally:
            proc.terminate()
            await asyncio.to_thread(proc.wait, timeout=15)


async def login(client, account):
    response = await client.post("/api/auth/dev-token", params={"user_id": account})
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


async def run(uri, count, concurrency):
    path = "/api/chat/stream"
    thread = uuid.uuid4().hex
    base = f"/api/chat/{thread}"
    async with service(uri) as client:
        auth = await login(client, "buyer")
        events = collect(await client.post(path, headers=auth, json={"message": "新建采购订单", "thread_id": thread}))
        card = dict(events)["interrupt"]
        supplement = {"interrupt_id": card["interrupt_id"], "resume": {"supplement": '{"warehouseLocation":"仓库A"}'}}
        card = dict(collect(await client.post(base + "/resume", headers=auth, json=supplement)))["interrupt"]
        assert card["order_data"]["totalAmount"] == 1601

    async with service(uri) as client:
        auth = await login(client, "buyer")
        restored = (await client.get(base + "/state", headers=auth)).json()["interrupt"]
        assert card == restored
        data = {"interrupt_id": card["interrupt_id"], "resume": {"decisions": [{"type": "approve"}]}}
        replies = await asyncio.gather(*(client.post(base + "/resume", headers=auth, json=data)
                                         for _ in range(concurrency)))
        assert sum(r.status_code == 409 for r in replies) == concurrency - 1
        result = collect(next(r for r in replies if r.status_code == 200))
        assert not result[-1][1]["interrupted"]
        records = (await client.get(f"/api/history/{thread}/approvals", headers=auth)).json()["records"]
        assert len(records) == 1 and records[0]["actions"][0]["execution"] == "completed"
        users = [await login(client, f"load-{i}") for i in range(concurrency)]
        gate = asyncio.Semaphore(concurrency)

        async def query(index):
            async with gate:
                started = time.perf_counter()
                response = await client.post(path, headers=users[index % concurrency], json={"message": "库存预警"})
                events = collect(response)
                assert any("轴承" in v["content"] for k, v in events if k == "token")
                return time.perf_counter() - started

        start = time.perf_counter()
        times = sorted(await asyncio.gather(*(query(i) for i in range(count))))
        seconds = time.perf_counter() - start
    async with service(uri) as client:
        auth = await login(client, "buyer")
        assert (await client.post(base + "/resume", headers=auth, json=data)).status_code == 409
    return {"profile": "local-synthetic", "restarts": 2, "approval_success": 1,
            "conflicts": concurrency - 1, "concurrency": concurrency, "queries": count,
            "p95_seconds": round(times[math.ceil(count * .95) - 1], 3), "qps": round(count / seconds, 2)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=int, default=32)
    parser.add_argument("--concurrency", type=int, default=8)
    args = parser.parse_args()
    if not 2 <= args.concurrency <= 16 or not args.concurrency <= args.queries <= 30 * args.concurrency:
        parser.error("并发范围为 2 到 16，每个用户 1 到 30 个请求")
    Path(".local").mkdir(exist_ok=True)
    with temporary_mongo() as mongo:
        report = asyncio.run(run(mongo, args.queries, args.concurrency))
    Path(".local/recovery.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report))
