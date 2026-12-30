"""售后接口：买家申请/查看/异议；商家审核/收货/退款（处理入口见 merchant.py）；平台争议复核。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends

from .. import db
from ..security import Actor, require_role
from ..services import aftersale_service

router = APIRouter(prefix="/api", tags=["after-sales"])


# ----------------------------- 买家 -----------------------------
@router.post("/after-sales/apply")
def apply_after_sale(body: dict = Body(...), actor: Actor = Depends(require_role("buyer"))) -> dict:
    res = aftersale_service.apply_after_sale(actor, body.get("line_id") or "", body.get("reason") or "", body.get("evidence_ids"))
    res["after_sale_detail"] = aftersale_service.after_sale_detail(actor, res["after_sale_id"])
    return res


@router.get("/after-sales")
def list_my_after_sales(
    status: str | None = None, page: int = 1, size: int = 10, actor: Actor = Depends(require_role("buyer"))
) -> dict:
    res = aftersale_service.list_after_sales(actor, status, page, size)
    counts = {"all": db.db.after_sales.count_documents({"buyer_id": actor.user_id})}
    for st in ("pending_review", "approved", "received", "rejected", "reviewing", "refunded", "rejected_final"):
        counts[st] = db.db.after_sales.count_documents({"buyer_id": actor.user_id, "status": st})
    res["counts"] = counts
    return res


@router.get("/after-sales/{as_id}")
def get_my_after_sale(as_id: str, actor: Actor = Depends(require_role("buyer"))) -> dict:
    return aftersale_service.after_sale_detail(actor, as_id)


@router.post("/after-sales/{as_id}/appeal")
def appeal_after_sale(as_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("buyer"))) -> dict:
    res = aftersale_service.appeal_after_sale(actor, as_id, body.get("reason") or "", body.get("evidence_ids"))
    res["after_sale"] = aftersale_service.after_sale_detail(actor, as_id)
    return res


@router.post("/after-sales/{as_id}/return-ship")
def mark_return_shipped(as_id: str, actor: Actor = Depends(require_role("buyer"))) -> dict:
    """买家常用于标记“已寄回/已送回商品”，仅记录时间，不改变退款或库存。"""
    from ..db import biz_now
    from ..utils import BizError
    from ..services import audit

    as_doc = db.db.after_sales.find_one({"_id": as_id})
    if not as_doc or as_doc["buyer_id"] != actor.user_id:
        raise BizError(404, "AFTER_SALE_NOT_FOUND", "售后单不存在")
    if as_doc["status"] != "approved":
        raise BizError(409, "INVALID_AFTER_SALE_STATE", "只有“待退货”状态的售后单可以标记已寄回")
    now = biz_now()
    db.db.after_sales.update_one({"_id": as_id}, {"$set": {"buyer_returned_at": now, "updated_at": now}})
    audit.log("after_sale", as_id, "buyer_return_shipped", actor=actor, from_status="approved", to_status="approved", reason="买家已寄回/送回商品，等待商家确认收货", at=now)
    return {"ok": True, "after_sale": aftersale_service.after_sale_detail(actor, as_id)}


# ----------------------------- 平台运营 -----------------------------
@router.get("/ops/disputes")
def list_disputes(
    status: str = "reviewing", page: int = 1, size: int = 10, actor: Actor = Depends(require_role("ops"))
) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    q: dict = {}
    if status == "reviewing":
        q["status"] = "reviewing"
    elif status == "resolved":
        q["review"] = {"$ne": None}
    elif status and status not in ("all", ""):
        q["status"] = status
    total = db.db.after_sales.count_documents(q)
    docs = list(db.db.after_sales.find(q).sort([("updated_at", -1), ("_id", -1)]).skip((page - 1) * size).limit(size))
    from ..services.order_service import _after_sale_public

    items = []
    for a in docs:
        item = _after_sale_public(a)
        item["created_at"] = a.get("created_at")
        item["updated_at"] = a.get("updated_at")
        items.append(item)
    return {
        "items": items, "total": total, "page": page, "size": size, "pages": (total + size - 1) // size,
        "counts": {"reviewing": db.db.after_sales.count_documents({"status": "reviewing"}), "resolved": db.db.after_sales.count_documents({"review": {"$ne": None}})},
    }


@router.get("/ops/after-sales/{as_id}")
def ops_after_sale_detail(as_id: str, actor: Actor = Depends(require_role("ops"))) -> dict:
    return aftersale_service.after_sale_detail(actor, as_id)


@router.post("/ops/disputes/{as_id}/review")
def ops_review_dispute(as_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("ops"))) -> dict:
    res = aftersale_service.ops_review_dispute(actor, as_id, body.get("decision"), body.get("reason") or "")
    res["after_sale"] = aftersale_service.after_sale_detail(actor, as_id)
    return res
