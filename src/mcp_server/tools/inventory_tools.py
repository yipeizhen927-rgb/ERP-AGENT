import json
from fastmcp import FastMCP
from ..http_base import erp_client


def register_inventory_tools(mcp:FastMCP):
    @mcp.tool(description='获取库存预警列表，返回当前库存量低于安全库存的所有零部件。\n\n        Returns:\n            库存预警列表JSON，每条包含库存信息和零部件详情（名称、编码、分类等）\n        ')
    async def inventory_warning()->str:
        """查询ERP中当前库存低于安全库存的零部件。"""
        result=await erp_client.get("/api/inventory/warning")
        return json.dumps(result,ensure_ascii=False,indent=2)
    @mcp.tool(description='分页查询库存列表。\n\n        Args:\n            current: 当前页码，默认1\n            size: 每页大小，默认10\n            part_name: 零件名称（可选，模糊匹配）\n            warehouse_location: 仓库位置（可选）\n\n        Returns:\n            分页库存数据JSON，包含 currentQuantity, safetyStock, warehouseLocation, partDetail\n        ')
    async def inventory_page(
        current: int=1,
        size:int=10,
        part_name:str=None,
        warehouse_location:str=None
    )->str:
        """分页查询库存列表，可按零件名称和仓库位置筛选。"""
        params={
            "current":current,
            "size":size,
            "partName":part_name,
            "warehouseLocation":warehouse_location
            }
        result=await erp_client.get("/api/inventory/page",params=params)
        return json.dumps(result,ensure_ascii=False,indent=2)
    @mcp.tool(description='执行库存盘点，返回库存总览统计。\n\n        Returns:\n            库存盘点统计JSON，包含总SKU数、预警数量、总库存价值等\n        ')
    async def inventory_check() -> str:
        """执行库存盘点查询，返回库存总览统计。"""
        result = await erp_client.get(
            "/api/inventory/check"
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool(description='执行入库操作。\n\n        Args:\n            part_id: 零件ID（必填）.\n            quantity: 入库数量（必填，>0）\n            warehouse_location: 仓库位置（可选）\n\n        Returns:\n            操作结果JSON\n        ')
    async def inventory_inbound(
        part_id: int,
        quantity: int,
        warehouse_location: str = None,
    ) -> str:
        """零件入库。part_id为零件ID，quantity应为正整数。"""
        params = {
            "partId": part_id,
            "quantity": quantity,
            "warehouseLocation": warehouse_location,
        }

        result = await erp_client.post(
            "/api/inventory/inbound",
            params=params
        )

        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool(description='执行出库操作。\n\n        Args:\n            part_id: 零件ID（必填）\n            quantity: 出库数量（必填，>0）\n\n        Returns:\n            操作结果JSON\n        ')
    async def inventory_outbound(
        part_id: int,
        quantity: int,
    ) -> str:
        """零件出库。part_id为零件ID，quantity应为正整数。"""
        params = {
            "partId": part_id,
            "quantity": quantity,
        }

        result = await erp_client.post(
            "/api/inventory/outbound",
            params=params
        )

        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool(description='获取单条库存记录详情。\n\n        Args:\n            id: 库存记录ID\n\n        Returns:\n            库存详情JSON\n        ')
    async def inventory_get(id: int) -> str:
        """根据库存记录ID查询库存详情。"""
        result = await erp_client.get(
            f"/api/inventory/get/{id}"
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

        
        
    
