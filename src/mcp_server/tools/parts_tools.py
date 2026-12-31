import json
from fastmcp import FastMCP
from ..http_base import erp_client


def register_parts_tools(mcp:FastMCP):

    @mcp.tool(description='根据名称关键字搜索零部件。\n\n        Args:\n            name: 零件名称关键字，例如"火花塞"、"刹车片"、"滤芯"\n\n        Returns:\n            匹配的零部件列表JSON\n        ')
    async def part_search(name:str) ->str:
        """根据名称关键字搜索零部件，例如火花塞、刹车片、滤芯。"""
        result=await erp_client.get(
            "/api/parts/search",
            params={"name":name}
        )
        return json.dumps(result,ensure_ascii=False,indent=2)
#python数据转换成json字符串

    @mcp.tool(description='获取单个零部件的详细信息。\n\n        Args:\n            id: 零部件ID\n\n        Returns:\n            零部件详细信息JSON，包含 partCode, name, model, specification, unit, purchasePrice, suggestedRetailPrice, stockWarningValue, supplierId, category, description\n        ')
    async def part_query(id:int) ->str:
        """根据零件ID查询详细信息"""
        result=await erp_client.get(f"/api/parts/get/{id}")
        return json.dumps(result,ensure_ascii=False,indent=2)

    @mcp.tool(description='获取指定供应商的所有产品列表。\n\n        Args:\n            supplier_id: 供应商ID\n\n        Returns:\n            该供应商提供的零部件列表JSON\n        ')
    async def part_by_supplier(supplier_id: int) -> str:
        """根据供应商ID查询该供应商提供的所有零件。"""
        result = await erp_client.get(
            f"/api/parts/supplier/{supplier_id}"
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool(description='分页查询零部件列表。\n\n        Args:\n            current: 当前页码，默认1\n            size: 每页大小，默认10\n            name: 零件名称（可选，模糊匹配）\n            category: 分类（可选），例如"发动机系统"、"制动系统"、"电气系统"\n            supplier_id: 供应商ID（可选）\n\n        Returns:\n            分页零部件数据JSON，包含 records, total, current, size, pages\n        ')
    async def part_page(
        current: int = 1,
        size: int = 10,
        name: str = None,
        category: str = None,
        supplier_id: int = None,
    ) -> str:
        """分页查询零件，支持名称、分类和供应商筛选。"""
        params = {
            "current": current,
            "size": size,
            "name": name,
            "category": category,
            "supplierId": supplier_id,
        }
        result = await erp_client.get(
            "/api/parts/page",
            params=params
        )
        return json.dumps(result, ensure_ascii=False, indent=2)

    @mcp.tool(description='创建新零部件。\n\n        Args:\n            part_code: 零件编码（必填）\n            name: 零件名称（必填）\n            purchase_price: 采购单价（必填，>=0）\n            model: 型号\n            specification: 规格\n            unit: 单位（个/套/件）\n            suggested_retail_price: 建议零售价\n            stock_warning_value: 库存预警值\n            supplier_id: 供应商ID\n            category: 分类\n            description: 描述\n\n        Returns:\n            创建结果JSON\n        ')
    async def part_create(
        part_code: str,
        name: str,
        purchase_price: float,
        model: str = None,
        specification: str = None,
        unit: str = None,
        suggested_retail_price: float = None,
        stock_warning_value: int = None,
        supplier_id: int = None,
        category: str = None,
        description: str = None,
    ) -> str:
        """创建零件。编码、名称、采购价格必填，其余参数可选。"""
        data = {
            "partCode": part_code,
            "name": name,
            "purchasePrice": purchase_price,
            "model": model,
            "specification": specification,
            "unit": unit,
            "suggestedRetailPrice": suggested_retail_price,
            "stockWarningValue": stock_warning_value,
            "supplierId": supplier_id,
            "category": category,
            "description": description,
        }

        data = {k: v for k, v in data.items() if v is not None}

        result = await erp_client.post(
            "/api/parts/create",
            json_data=data
        )

        return json.dumps(result, ensure_ascii=False, indent=2)