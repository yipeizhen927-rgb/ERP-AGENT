"""本地采购演示。脚本模型和内存 ERP 只在这个入口生效。"""
import argparse
import asyncio
import json
import os
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta

import httpx
import uvicorn
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from .temp_mongo import local_port, temporary_mongo


def _text(message):
    content = message.content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content)


def _tool(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "id": uuid.uuid4().hex, "args": args}])


class ScenarioModel(BaseChatModel):
    """固定的模型替身，真实调用 task、询问工具与 MCP，禁止访问外部模型。"""

    @property
    def _llm_type(self):
        return "local-scenario"

    def bind_tools(self, tools, **kwargs):
        return self.bind(available={t.name for t in tools if hasattr(t, "name")})

    def _generate(self, messages, stop=None, run_manager=None, available=(), **kwargs):
        message = self.reply(messages[-1], available)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def reply(self, last, available):
        text = _text(last)
        if last.type == "tool":
            if last.name == "task":
                return AIMessage(content=text)
            if last.name == "request_order_info":
                return _tool("order_create", order_data=text)
            try:
                result = json.loads(text)
            except (ValueError, TypeError):
                return AIMessage(content="本次操作未提交，请核对审批决定。")
            if result.get("code") != 200:
                return AIMessage(content=result.get("message") or "请核对业务结果。")
            data = result["data"]
            if last.name == "order_create":
                return AIMessage(content=(
                    f"演示订单 **{data['orderNumber']}** 已创建，状态为待审核。\n\n"
                    f"合计 **¥{data['totalAmount']:,.2f}**，收货仓库为 {data['warehouseLocation']}。"
                ))
            if not data:
                return AIMessage(content="当前没有符合条件的演示记录。")
            rows = ["| " + " | ".join(data[0]) + " |", "|" + "---|" * len(data[0])]
            rows.extend("| " + " | ".join(map(str, row.values())) + " |" for row in data)
            return AIMessage(content="演示数据查询结果\n\n" + "\n".join(rows))

        if "task" in available:
            target = "procurement-order" if any(key in text for key in ("下单", "创建", "新建", "订单")) else "procurement-analyst"
            return _tool("task", subagent_type=target, description=text)
        if "库存" in text:
            return _tool("inventory_warning")
        if "供应商" in text and "supplier_page" in available:
            return _tool("supplier_page")
        if "在途" in text or "已发货" in text:
            return _tool("order_page", status=2)
        if "order_create" in available and any(key in text for key in ("下单", "创建", "新建")):
            draft = {
                "orderNumber": "PO" + date.today().strftime("%Y%m%d") + uuid.uuid4().hex[:6].upper(),
                "supplierId": 801, "expectedDeliveryDate": (date.today() + timedelta(days=7)).isoformat(),
                "orderDetail": [
                    {"partId": 231, "quantity": 50, "unitPrice": 12.5, "remark": "深沟球轴承"},
                    {"partId": 245, "quantity": 20, "unitPrice": 48.8, "remark": "前制动片"},
                ],
            }
            return _tool("request_order_info", extracted_data=json.dumps(draft, ensure_ascii=False),
                         missing_fields='["warehouseLocation"]')
        return AIMessage(content="本地演示支持库存预警、供应商对比、在途订单和新建采购单。")


def erp_transport():
    orders = {}

    def handle(request):
        path = request.url.path
        if path == "/api/orders/create" and request.method == "POST":
            data = json.loads(request.content)
            key = (request.headers["X-Tenant-Id"], data["orderNumber"])
            if key in orders:
                return httpx.Response(409, json={"code": 409})
            orders[key] = data
        elif path == "/api/inventory/warning":
            data = [{"零件": "深沟球轴承", "现存量": 30, "安全库存": 80, "建议补货": 50},
                    {"零件": "前制动片", "现存量": 15, "安全库存": 35, "建议补货": 20}]
        elif path == "/api/suppliers/page":
            data = [{"编号": 801, "供应商": "示例供应商 A", "供货范围": "轴承、制动片", "信用评级": "A"},
                    {"编号": 802, "供应商": "示例供应商 B", "供货范围": "制动片", "信用评级": "B"}]
        elif path == "/api/orders/page":
            data = [{"单号": "PO-DEMO-803", "供应商": "示例供应商 A", "状态": "已发货",
                     "期望到货": (date.today() + timedelta(days=2)).isoformat()}]
        else:
            return httpx.Response(404, json={"code": 404})
        return httpx.Response(200, json={"code": 200, "data": data})

    return httpx.MockTransport(handle)


def demo_app(uri):
    # 在第一次导入业务模块前完成隔离，避免读取项目 .env 或使用实际连接串。
    os.environ.update(
        ENV_FILE=".env.local-demo-unused", APP_ENV="dev", AUTH_MODE="jwt",
        JWT_SECRET=secrets.token_hex(32), MCP_AUTH_TOKEN=secrets.token_hex(32),
        MCP_TRANSPORT="streamable-http", MCP_STREAMABLE_PATH="/mcp",
        MCP_HOST="127.0.0.1", MCP_SERVER_URL="http://127.0.0.1:" + str(local_port()),
        ERP_SERVICE_TOKEN="", ERP_BASE_URL="http://127.0.0.1:1", MONGODB_URI=uri, MONGODB_DB_NAME="procurement_demo",
        LLM_BASE_URL="http://127.0.0.1:1", LLM_API_KEY="demo", LLM_FALLBACK_MODEL="",
        SEARCH_ENABLE="false", REDIS_URL="", SANDBOX_MODE="state", SANDBOX_SHARED="false",
        IDEMPOTENCY_REQUIRED="true", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false",
    )
    from src.agent import main_agent
    from src.agent.config import MCP_SERVER_URL
    from src.api_view.web_main import app
    from src.mcp_server.server_main import mcp
    from src.mcp_server.http_base import erp_client

    main_agent.get_llm = ScenarioModel
    app.state.demo = True
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        gateway = mcp.http_app(path="/mcp", stateless_http=True, json_response=True)
        port = int(MCP_SERVER_URL.rsplit(":", 1)[1])
        server = uvicorn.Server(uvicorn.Config(gateway, host="127.0.0.1", port=port, log_level="warning"))
        # 同一事件循环共享模拟 ERP，子服务不接管主进程的退出信号。
        from contextlib import nullcontext
        server.capture_signals = nullcontext
        task = asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        raise RuntimeError("MCP 演示服务启动失败")
                    await asyncio.sleep(0.05)
            async with httpx.AsyncClient(base_url="http://erp.demo", transport=erp_transport()) as client:
                erp_client._client = client
                async with original(application):
                    yield
        finally:
            server.should_exit = True
            await task

    app.router.lifespan_context = lifespan
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with temporary_mongo() as uri:
        uvicorn.run(demo_app(uri), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
