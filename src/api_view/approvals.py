"""从服务端检查点生成审批卡，并验证发回的决策。"""
from dataclasses import dataclass

from fastapi import HTTPException

from ..orders import action_digest, normalize_action
from . import security
from .security import Identity, can_approve


@dataclass(frozen=True)
class Pending:
    graph_id: str
    card: dict

    @property
    def id(self) -> str:
        return self.card["interrupt_id"]


def pending_from_state(state, identity: Identity) -> Pending | None:
    interrupts = getattr(state, "interrupts", ())
    if not interrupts:
        return None
    # 并行中断逐个恢复，绝不把一份决策广播给其他中断。
    item = interrupts[0]
    value = item.value
    if not isinstance(value, dict) or not item.id:
        raise HTTPException(409, "中断格式无法识别，请联系管理员")
    checkpoint = state.config["configurable"]["checkpoint_id"]
    # 在同一节点多次追问时 LangGraph 可能复用中断 ID。
    public_id = action_digest("interrupt", [checkpoint, item.id, value])
    card = {"interrupt_id": public_id}
    if value.get("type") == "order_info_request":
        card.update(
            interrupt_type="order_info_supplement",
            missing_fields=value.get("missing_fields", []),
            message=value.get("message", ""),
            extracted_data=value.get("current_data", {}),
        )
    elif value.get("type") == "user_input_request":
        card.update(
            interrupt_type="user_input_request",
            title=value.get("title", "请补充信息"),
            description=value.get("description", ""),
            fields=value.get("fields", []),
        )
    else:
        requests = value.get("action_requests")
        if not isinstance(requests, list) or not requests:
            raise HTTPException(409, "未找到待审批操作")
        actions = []
        for request in requests:
            name = request.get("name")
            try:
                data = normalize_action(name, request.get("args"))
                if security.APP_ENV == "prod" and name != "order_create" and "expected_version" not in data:
                    raise ValueError("请查询 ERP 当前订单版本后重新申请")
                actions.append({"tool_name": name, "order_data": data})
            except ValueError as exc:
                actions.append({"tool_name": name, "error": str(exc)})
        card.update(
            interrupt_type="hitl_approval", actions=actions, **actions[0],
            can_approve=can_approve(identity),
        )
    return Pending(item.id, card)


def validate_resume(pending: Pending | None, request, identity: Identity):
    if not pending or request.interrupt_id != pending.id:
        raise HTTPException(409, "审批或补充请求已失效，请重新打开会话")
    data = request.resume
    kind = pending.card["interrupt_type"]
    audit = {"interrupt_id": pending.id, "kind": kind}
    if kind != "hitl_approval":
        text = data.get("supplement")
        if set(data) != {"supplement"} or not isinstance(text, str) or not text.strip() or len(text) > 16384:
            raise HTTPException(422, "请提交有效补充信息")
        return (), {**audit, "decision": "supplement"}

    decisions = data.get("decisions")
    actions = pending.card["actions"]
    if set(data) != {"decisions"} or not isinstance(decisions, list) or len(decisions) != len(actions):
        raise HTTPException(422, "审批决策数量与操作不一致")
    digests, details, approved_targets = [], [], set()
    for decision, action in zip(decisions, actions):
        if decision not in ({"type": "approve"}, {"type": "reject"}):
            raise HTTPException(422, "只接受批准或拒绝，修改订单需重新审批")
        name = action["tool_name"]
        payload = action.get("order_data", {})
        digest = action_digest(name, payload)
        if decision["type"] == "approve":
            if not can_approve(identity):
                raise HTTPException(403, "当前账号没有采购审批权限")
            if "error" in action:
                raise HTTPException(422, action["error"])
            target = payload.get("id", payload.get("orderNumber"))
            if target in approved_targets or len(digests) >= 16:
                raise HTTPException(422, "请拆分重复或过多的订单操作")
            approved_targets.add(target)
            digests.append(digest)
        details.append({
            "tool": name, "decision": decision["type"], "digest": digest,
            "order": payload.get("id", payload.get("orderNumber")),
        })
    return tuple(digests), {**audit, "actions": details}
