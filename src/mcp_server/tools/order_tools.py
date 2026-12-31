"""
采购订单管理 MCP 工具
order_create / order_update / order_page / order_get / order_search_details / order_statistics
"""
import json
from fastmcp import FastMCP
from ..http_base import erp_client
from .. import trace, server_config
from ..idempotency import arun_idempotent, problem
from ...orders import action_digest, normalize_action


async def _write(name: str, args: dict) -> str:
    try:
        payload = normalize_action(name, args)
    except ValueError as exc:
        return problem(422, str(exc))
    if not trace.approved(action_digest(name, payload)):
        return problem(403, "本次操作与已审批内容不匹配，请重新发起审批")

    async def invoke():
        if server_config.APP_ENV == "prod":
            return await erp_client.commit_order(name, payload)
        if name == "order_create":
            return await erp_client.post("/api/orders/create", json_data=payload)
        order_id = payload["id"]
        if name == "order_update":
            body = {key: value for key, value in payload.items() if key not in {"id", "expected_version"}}
            return await erp_client.put(f"/api/orders/update/{order_id}", json_data=body)
        current = await erp_client.get(f"/api/orders/get/{order_id}")
        item = current.get("data") if isinstance(current, dict) else None
        old = item.get("status") if isinstance(item, dict) else None
        if type(old) is not int or str(current.get("code")) not in {"0", "200"} or current.get("success") is False:
            return {"code": 412, "message": "无法确认当前状态，未发起变更"}
        if old + 1 != payload["status"]:
            return {"code": 409, "message": "仅允许按顺序推进订单状态，请刷新后核对"}
        return await erp_client.patch(
            f"/api/orders/update-status/{order_id}", params={"status": payload["status"]}
        )

    result = await arun_idempotent(name, payload, invoke)
    return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)



def register_order_tools(mcp: FastMCP):
    """注册采购订单管理工具到 MCP Server"""

    @mcp.tool()
    async def order_create(order_data: str) -> str:
        """创建采购订单。

        Args:
            order_data: 订单数据JSON字符串，格式：
                {
                    "orderNumber": "PO20260101001",  // 必填，订单编号
                    "supplierId": 1,                 // 必填，供应商ID
                    "totalAmount": 2550.0,           // 总金额，须与明细一致，允许省略
                    "status": 0,                     // 创建时只能是待审核
                    "expectedDeliveryDate": "2026-11-18", // 期望到货日期
                    "warehouseLocation": "A区-1号库",     // 收货仓库
                    "remark": "备注",
                    "orderDetail": [                 // 订单明细列表
                        {
                            "partId": 1,            // 必填，零部件ID
                            "quantity": 100,        // 必填，数量>=1
                            "unitPrice": 25.5,      // 必填，单价
                            "remark": "明细备注"
                        }
                    ]
                }

        Returns:
            创建结果JSON，包含订单ID和完整订单信息
        """
        return await _write("order_create", {"order_data": order_data})

    @mcp.tool()
    async def order_update(id: int, order_data: str, expected_version: int | None = None) -> str:
        """更新采购订单。

        Args:
            id: 订单ID
            expected_version: 修改前用 order_get 获取的 version，生产必填
            order_data: 只传修改字段的 JSON 字符串，不能传 status。修改明细须传完整明细。

        Returns:
            更新结果JSON
        """
        return await _write("order_update", {"id": id, "order_data": order_data, "expected_version": expected_version})

    @mcp.tool()
    async def order_page(
        current: int = 1,
        size: int = 10,
        order_number: str = None,
        status: int = None,
        start_date: str = None,
        end_date: str = None,
    ) -> str:
        """分页查询采购订单列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10
            order_number: 订单编号（可选，模糊匹配）
            status: 订单状态（可选）：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成
            start_date: 开始日期（可选），格式 yyyy-MM-dd
            end_date: 结束日期（可选），格式 yyyy-MM-dd

        Returns:
            分页订单数据JSON
        """
        # 订单列表单次最多 20 条，降低上下文成本
        size = max(1, min(int(size), 20))
        params = {
            "current": current,
            "size": size,
            "orderNumber": order_number,
            "status": status,
            "startDate": start_date,
            "endDate": end_date,
        }
        result = await erp_client.get("/api/orders/page", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_get(id: int) -> str:
        """获取单个采购订单的详细信息（含订单明细）。

        Args:
            id: 订单ID

        Returns:
            订单详细信息JSON，包含 orderNumber, totalAmount, status, orderTime, orderDetail[]
        """
        result = await erp_client.get(f"/api/orders/get/{id}")
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_search_details(
        part_name: str = None,
        start_date: str = None,
        end_date: str = None,
        limit: int = 50,
    ) -> str:
        """搜索订单明细，支持按零部件名称和时间范围过滤。

        Args:
            part_name: 零部件名称（可选，模糊匹配）
            start_date: 开始时间（可选），支持 yyyy-MM-dd 或 yyyy-MM-dd HH:mm:ss
            end_date: 结束时间（可选），支持 yyyy-MM-dd 或 yyyy-MM-dd HH:mm:ss
            limit: 最多返回明细条数，默认50，最大200（控制上下文成本）

        Returns:
            订单明细列表JSON，每条包含零部件信息和供应商信息
        """
        params = {
            "partName": part_name,
            "startDate": start_date,
            "endDate": end_date,
        }
        result = await erp_client.get("/api/orders/search-details", params=params)
        limit = max(1, min(int(limit), 200))
        if isinstance(result, dict) and isinstance(result.get("data"), list):
            rows = result["data"]
            result = {**result, "data": rows[:limit], "truncated": len(rows) > limit}
        elif isinstance(result, list):
            result = result[:limit]
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_statistics(
        start_date: str = None,
        end_date: str = None,
    ) -> str:
        """获取采购统计数据。

        Args:
            start_date: 开始日期（可选），格式 yyyy-MM-dd
            end_date: 结束日期（可选），格式 yyyy-MM-dd

        Returns:
            采购统计JSON，包含订单总数、总金额、各状态数量等
        """
        params = {
            "startDate": start_date,
            "endDate": end_date,
        }
        result = await erp_client.get("/api/orders/statistics", params=params)
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def order_update_status(id: int, status: int, expected_version: int | None = None) -> str:
        """更新订单状态。

        Args:
            id: 订单ID
            expected_version: 修改前用 order_get 获取的 version，生产必填
            status: 只能推进到下一状态：1=已审核,2=已发货,3=已收货,4=已完成

        Returns:
            操作结果JSON
        """
        return await _write("order_update_status", {"id": id, "status": status, "expected_version": expected_version})
