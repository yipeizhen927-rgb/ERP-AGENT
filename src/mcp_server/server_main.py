import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from fastmcp import FastMCP
from src.mcp_server.tools.suppliers_tools import register_supplier_tools
from src.mcp_server.server_config import MCP_HOST,MCP_PORT
from src.mcp_server.tools.parts_tools import register_parts_tools
from src.mcp_server.tools.inventory_tools import register_inventory_tools
from src.mcp_server.tools.order_tools import register_order_tools
mcp = FastMCP(name="ERP-Procurement-MCP", instructions="摩托车零部件采购管理系统 MCP 网关，提供供应商、零部件、订单、库存查询和管理能力。")
#创建FastMCP这个对象


register_supplier_tools(mcp)
register_parts_tools(mcp)
register_inventory_tools(mcp)#调用注册函数，并把创建的Fastmcp这个对象传给这个函数
register_order_tools(mcp)
if __name__ == "__main__":
    mcp.run(
        transport="sse",
        host=MCP_HOST,
        port=MCP_PORT
    )










































