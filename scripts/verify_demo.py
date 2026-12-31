"""只向显式开启 demo 标识的回环服务提交合成数据。"""
import argparse
import json
import uuid

import httpx


def collect(response):
    response.raise_for_status()
    events = []
    for block in response.text.strip().split("\n\n"):
        kind, raw = block.splitlines()
        events.append((kind.removeprefix("event: "), json.loads(raw.removeprefix("data: "))))
    assert events[-1][0] == "done", events[-1]
    return events


def verify(port=8000):
    with httpx.Client(base_url=f"http://127.0.0.1:{port}/api", timeout=45, trust_env=False) as web:
        if web.get("/auth/config").json().get("demo") is not True:
            raise RuntimeError("仅允许验证本地临时演示服务")
        token = web.post("/auth/dev-token", params={"user_id": "acceptance"}).json()["token"]
        web.headers["Authorization"] = "Bearer " + token
        for prompt, expected in [("库存预警", "轴承"), ("供应商对比", "评级"), ("在途订单", "已发货")]:
            stream = collect(web.post("/chat/stream", json={"message": prompt}))
            text = "".join(data["content"] for kind, data in stream if kind == "token")
            assert expected in text, (prompt, text)
            print(prompt, "通过")

        for decision in ("reject", "approve"):
            thread = uuid.uuid4().hex
            base = f"/chat/{thread}"
            stream = collect(web.post("/chat/stream", json={"thread_id": thread, "message": "新建采购订单"}))
            assert stream[-1][1]["interrupted"], stream
            card = dict(stream)["interrupt"]
            assert card["interrupt_type"] == "order_info_supplement"
            data = {"interrupt_id": card["interrupt_id"], "resume": {"supplement": '{"warehouseLocation":"二号库"}'}}
            stream = collect(web.post(base + "/resume", json=data))
            card = dict(stream)["interrupt"]
            assert web.get(base + "/state").json()["interrupt"] == card
            assert card["order_data"]["totalAmount"] == 1601
            data = {"interrupt_id": card["interrupt_id"], "resume": {"decisions": [{"type": decision}]}}
            stream = collect(web.post(base + "/resume", json=data))
            text = "".join(value["content"] for kind, value in stream if kind == "token")
            assert text.count("已创建") == int(decision == "approve"), text
            audit = web.get(f"/history/{thread}/approvals").json()["records"][0]["actions"][0]
            assert audit["decision"] == decision
            if decision == "approve":
                assert audit["execution"] == "completed", audit
            assert not stream[-1][1]["interrupted"]
            assert web.post(base + "/resume", json=data).status_code == 409
            print(decision, "与重复提交拦截通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    verify(parser.parse_args().port)
