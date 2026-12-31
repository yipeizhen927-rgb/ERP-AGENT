"""
历史会话管理（按租户 + 用户隔离）
会话列表 / 消息查询 / 会话删除
"""
from fastapi import APIRouter, Depends

from ..agent_loader import agent_loader, owner_filter
from ..web_config import get_db
from ..conversations import conversation_lease
from ..security import Identity, get_identity

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("")
async def list_conversations(identity: Identity = Depends(get_identity)):
    """获取当前身份的会话列表"""
    conversations = await agent_loader.get_conversations(
        identity.user_id, identity.tenant_id
    )
    return {"conversations": conversations}


@router.get("/{thread_id}/messages")
async def get_messages(thread_id: str, identity: Identity = Depends(get_identity)):
    """获取指定会话的消息列表（校验租户/用户归属）"""
    await agent_loader.require_conversation(thread_id, identity.tenant_id, identity.user_id)
    messages = await agent_loader.get_display_messages(thread_id, identity.tenant_id, identity.user_id)
    return {"thread_id": thread_id, "messages": messages}


@router.delete("/{thread_id}")
async def delete_conversation(thread_id: str, identity: Identity = Depends(get_identity)):
    """删除会话（含 checkpoint）"""
    async with conversation_lease(identity.tenant_id, thread_id):
        await agent_loader.delete_conversation(thread_id, identity.tenant_id, identity.user_id)
    return {"success": True, "message": f"会话 {thread_id} 已删除"}


@router.get("/{thread_id}/approvals")
async def approval_history(thread_id: str, identity: Identity = Depends(get_identity)):
    """显示当前用户最近 50 次订单决策和 MCP 写入结果，不暴露补充表单与 ERP 原文。"""
    await agent_loader.require_conversation(thread_id, identity.tenant_id, identity.user_id)
    owner = owner_filter(identity.tenant_id, identity.user_id, thread_id)
    cursor = get_db().approval_audit.find(
        {**owner, "kind": "hitl_approval"},
        {"_id": 0, "created_at": 1, "trace_id": 1, "actions.tool": 1,
         "actions.order": 1, "actions.decision": 1, "actions.execution": 1},
    ).sort("created_at", -1).limit(50)
    return {"records": [record async for record in cursor]}
