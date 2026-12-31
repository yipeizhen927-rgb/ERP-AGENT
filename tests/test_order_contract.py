import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.agent.schema import ResumeRequest
from src.api_view.approvals import pending_from_state, validate_resume
from src.api_view.security import Identity
from src.orders import normalize_action


def normalize(data):
    return normalize_action("order_create", {"order_data": json.dumps(data)})


def test_exact_order_total(order):
    assert normalize(order)["totalAmount"] == 0.30
    assert normalize({**order, "totalAmount": 0.30}) == normalize(order)


@pytest.mark.parametrize("invalid", [
    {"status": 2}, {"orderNumber": ""}, {"orderDetail": []}, {"supplierId": True},
    {"totalAmount": 1}, {"warehouseLocation": " "}, {"expectedDeliveryDate": "2026-02-29"},
    {"tenantId": "other"}, {"orderDetail": [{"partId": 1, "quantity": 0, "unitPrice": 2}]},
    {"orderDetail": [{"partId": -1, "quantity": 1, "unitPrice": 2}]},
    {"orderDetail": [{"partId": 1, "quantity": True, "unitPrice": 2}]},
    {"orderDetail": [{"partId": 1, "quantity": 1, "unitPrice": 2.001}]},
    {"orderDetail": [{"partId": 1, "quantity": 1, "unitPrice": -1}]},
])
def test_invalid_create_rejected(order, invalid):
    with pytest.raises(ValueError):
        normalize({**order, **invalid})


@pytest.mark.parametrize("args", [
    {"id": 1, "order_data": '{"status":1}'},
    {"id": 0, "order_data": '{"remark":"test"}'},
    {"id": 1, "order_data": "{}"},
    {"id": 1, "order_data": '{"totalAmount":1}'},
])
def test_invalid_update_rejected(args):
    with pytest.raises(ValueError):
        normalize_action("order_update", args)


def test_multiple_actions_and_stale_approval(order):
    actor = Identity("t", "user", roles=("procurement_approver",))
    item = SimpleNamespace(id="id1", value={"action_requests": [
        {"name": "order_create", "args": {"order_data": json.dumps(order)}},
        {"name": "order_update", "args": {"id": 10, "order_data": '{"remark":"test"}'}},
    ]})
    state = SimpleNamespace(config={"configurable": {"checkpoint_id": "c1"}}, interrupts=[item])
    pending = pending_from_state(state, actor)
    assert len(pending.card["actions"]) == 2

    def request(*types):
        return ResumeRequest(interrupt_id=pending.id, resume={"decisions": [{"type": t} for t in types]})

    assert len(validate_resume(pending, request("approve", "reject"), actor)[0]) == 1
    for malformed in [request("approve"), request("edit", "approve"),
                      ResumeRequest(interrupt_id=pending.id, resume={"supplement": "yes"})]:
        with pytest.raises(HTTPException):
            validate_resume(pending, malformed, actor)
    state.config["configurable"]["checkpoint_id"] = "c2"
    with pytest.raises(HTTPException) as exc:
        validate_resume(pending_from_state(state, actor), request("approve", "approve"), actor)
    assert exc.value.status_code == 409


def test_partial_supplement_does_not_replace_unmodified_lines(order):
    from src.agent.tools.hitl_tools import parse_supplement_text, validate_order_data
    order["orderDetail"].append({"partId": 4, "unitPrice": 20})
    assert validate_order_data(order) == ["orderDetail[1].quantity"]
    merged = parse_supplement_text('{"orderDetail":[{}, {"quantity": 5}]}', order)
    assert merged["orderDetail"][0] == order["orderDetail"][0]
    assert merged["orderDetail"][1] == {"partId": 4, "unitPrice": 20, "quantity": 5}
    assert "quantity" not in order["orderDetail"][1]
    legacy = parse_supplement_text('{"orderDetail":[{"quantity": 12}]}', merged)
    assert legacy["orderDetail"][1] == merged["orderDetail"][1]
    assert validate_order_data(legacy) == []
