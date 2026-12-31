"""使用 DeepSeek 搜索采购相关网页。"""
import httpx
from langchain_core.tools import tool

from ..config import DEEPSEEK_API_KEY, SEARCH_ENABLE


@tool
def web_search(query: str) -> str:
    """搜索互联网，返回相关网页的标题、链接和摘要。"""
    if not SEARCH_ENABLE:
        return "管理员未启用联网搜索"
    if not DEEPSEEK_API_KEY:
        return "联网搜索需要配置 DEEPSEEK_API_KEY"
    try:
        response = httpx.post(
            "https://api.deepseek.com/v1/tools/search",
            headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
            json={"query": query, "count": 5},
            timeout=30,
        )
        response.raise_for_status()
        results = response.json()["results"]
        return "\n\n".join(
            "\n".join((item["title"], item["url"], item.get("summary") or item.get("snippet", "")))
            for item in results
        ) or "未找到相关网页"
    except httpx.HTTPStatusError as error:
        return f"搜索失败（HTTP {error.response.status_code}）"
    except (httpx.RequestError, ValueError, KeyError, TypeError):
        return "搜索服务暂时不可用"
