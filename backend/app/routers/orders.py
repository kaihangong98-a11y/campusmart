"""买家订单接口：提交（待付款）、模拟支付、关闭、确认完成、列表与详情、按提交标识找回。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import db
from ..security import Actor, require_role
from ..services import order_service
from ..utils import BizError

router = APIRouter(prefix="/api/orders", tags=["orders"])


class SubmitIn(BaseModel):
    submit_id: str
    items: list[dict]
    quote_hash: str
    promo_id: Optional[str] = None
    delivery_choices: Optional[dict] = None


class PayIn(BaseModel):
    simulate_pay: str = "success"


@router.post("/submit")
def submit_order(body: SubmitIn, actor: Actor = Depends(require_role("buyer"))) -> dict:
    res = order_service.submit_order_with_id(
        actor, body.submit_id, body.items, body.quote_hash, body.promo_id, body.delivery_choices
    )
    out = dict(res)
    out["order"] = order_service.order_detail(res["order_id"], actor)
    return out


@router.get("/by-submit/{submit_id}")
def get_by_submit(submit_id: str, actor: Actor = Depends(require_role("buyer"))) -> dict:
    order = db.db.orders.find_one({"buyer_id": actor.user_id, "submit_id": submit_id})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "未找到该提交标识对应的订单")
    return order_service.order_detail(order["_id"], actor)


@router.patch("/{order_id}/pay")
def pay_order(order_id: str, body: PayIn, actor: Actor = Depends(require_role("buyer"))) -> dict:
    res = order_service.pay_order(actor, order_id, body.simulate_pay)
    res["order"] = order_service.order_detail(order_id, actor)
    return res


@router.post("/{order_id}/close")
def close_order(order_id: str, actor: Actor = Depends(require_role("buyer"))) -> dict:
    res = order_service.close_order(actor, order_id)
    res["order"] = order_service.order_detail(order_id, actor)
    return res


@router.post("/{order_id}/confirm")
def confirm_order(order_id: str, actor: Actor = Depends(require_role("buyer"))) -> dict:
    res = order_service.confirm_order(actor, order_id)
    res["order"] = order_service.order_detail(order_id, actor)
    return res


@router.get("")
def list_orders(
    status: str | None = None,
    page: int = 1,
    size: int = 10,
    actor: Actor = Depends(require_role("buyer")),
) -> dict:
    return order_service.list_buyer_orders(actor, status, page, size)


@router.get("/{order_id}")
def get_order(order_id: str, actor: Actor = Depends(require_role("buyer", "merchant", "ops"))) -> dict:
    return order_service.order_detail(order_id, actor)
