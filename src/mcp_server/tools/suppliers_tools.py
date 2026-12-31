import json
from fastmcp import FastMCP
from ..http_base import erp_client


def register_supplier_tools(mcp:FastMCP):
    @mcp.tool(description='根据名称关键字搜索供应商。\n\n        Args:\n            name: 供应商名称关键字，例如"博世"、"电装"\n\n        Returns:\n            匹配的供应商列表JSON\n        ')
    async def supplier_query(name:str) -> str:
        '''根据名称关键字搜索供应商'''

        result = await erp_client.get("/api/suppliers/search", params={"name": name})
        return json.dumps(result, ensure_ascii=False, indent=2)


    @mcp.tool(description='获取单个供应商的详细信息。\n\n        Args:\n            id: 供应商ID\n\n        Returns:\n            供应商详细信息JSON，包含 supplierCode, name, contactPerson, phone, email, address, creditRating, status\n        ')
    async def supplier_get(id:int)->str:
        """根据供应商ID查询详细信息"""
        result=await erp_client.get(f"/api/suppliers/get/{id}")
        return json.dumps(result,ensure_ascii=False,indent=2)

    @mcp.tool(description='创建新供应商。\n\n        Args:\n            supplier_code: 供应商编码（必填）\n            name: 供应商名称（必填）\n            contact_person: 联系人\n            phone: 联系电话\n            email: 邮箱\n            address: 地址\n            credit_rating: 信用评级 A/B/C/D\n            status: 合作状态 1=合作中 0=停止\n\n        Returns:\n            创建结果JSON\n        ')
    async def supplier_create(
        supplier_code:str,
        name:str,
        contact_person:str=None,
        phone:str=None,
        email:str=None,
        address:str=None,
        credit_rating:str=None,
        status:int=1,
    )->str:
        '''创建供应商'''

        data={
            "supplierCode":supplier_code,
            "name":name,
            "contactPerson":contact_person,
            "phone":phone,
            "email":email,
            "address":address,
            "creditRating":credit_rating,
            "status":status,
        }
        data = {k:v for k,v in data.items() if v is not None}
        result = await erp_client.post("/api/suppliers/create",json_data=data)
        return json.dumps(result,ensure_ascii=False,indent=2)

    @mcp.tool(description='分页查询供应商列表。\n\n        Args:\n            current: 当前页码，默认1\n            size: 每页大小，默认10\n            name: 供应商名称（可选，模糊匹配）\n            status: 合作状态（可选）：1=合作中, 0=已停止\n            credit_rating: 信用评级（可选）：A/B/C/D\n\n        Returns:\n            分页供应商数据JSON，包含 records, total, current, size, pages\n        ')
    async def supplier_page(
        current:int=1,
        size:int=10,
        name:str=None,
        status:int=None,
        credit_rating:str=None,
    )->str:
        """分页查询供应商列表"""
        params={
            "current":current,
            "size":size,
            "name":name,
            "status":status,
            "creditRating":credit_rating,

        }

        result=await erp_client.get('/api/suppliers/page',params=params)
        return json.dumps(result,ensure_ascii=False,indent=2)

    @mcp.tool(description='更新供应商合作状态。\n\n        Args:\n            id: 供应商ID\n            status: 新状态 1=合作中 0=已停止\n\n        Returns:\n            操作结果JSON\n        ')
    async def supplier_update_status(id:int,status:int) ->str:
        """更新供应商合作状态"""
        result=await erp_client.patch(
            f"/api/suppliers/update-status/{id}",
            params={'status':status}
        )
        return  json.dumps(result,ensure_ascii=False,indent=2)
    

