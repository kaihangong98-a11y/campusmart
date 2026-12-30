"""商家接口：工作台、商品发布与改价、订单履约（交付核销/缺货撤销）、退款重试、库存盘点。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body, Depends

from .. import db
from ..db import biz_now
from ..security import Actor, require_role
from ..services import aftersale_service, order_service, sku_service, stocktake_service
from ..services.order_service import AFTER_SALE_LABELS, _refund_public
from ..utils import BizError, biz_date_of

router = APIRouter(prefix="/api/merchant", tags=["merchant"])


@router.get("/dashboard")
def dashboard(actor: Actor = Depends(require_role("merchant"))) -> dict:
    sid = actor.store_id
    store = db.db.stores.find_one({"_id": sid}) or {}
    today = biz_date_of(biz_now())
    pending_subs = db.db.sub_orders.count_documents({"store_id": sid, "fulfill_status": "pending_delivery"})
    pending_lines = db.db.order_lines.count_documents({"store_id": sid, "fulfill_status": "pending_delivery"})
    skus_total = db.db.skus.count_documents({"store_id": sid})
    skus_on_sale = db.db.skus.count_documents({"store_id": sid, "status": "on_sale"})
    low_stock = list(
        db.db.skus.find({"store_id": sid, "status": "on_sale", "stock": {"$lte": 5}}).sort("stock", 1).limit(5)
    )
    pending_as = db.db.after_sales.count_documents({"store_id": sid, "status": {"$in": ["pending_review", "approved", "received"]}})
    failed_refunds = db.db.refunds.count_documents({"store_id": sid, "status": "failed"})
    today_subs = db.db.sub_orders.count_documents({"store_id": sid, "pay_date": today})
    today_pending = db.db.sub_orders.count_documents({"store_id": sid, "pay_date": today, "fulfill_status": "pending_delivery"})
    recent = order_service.list_merchant_suborders(actor, status="pending_delivery", page=1, size=5)
    return {
        "store": {
            "store_id": sid, "name": store.get("name"), "campus": store.get("campus"), "status": store.get("status"),
            "status_label": "营业中" if store.get("status") == "open" else "暂停营业（仅阻止新交易，原订单仍需处理）",
            "pickup_point": store.get("pickup_point"),
        },
        "stats": {
            "pending_suborders": pending_subs, "pending_lines": pending_lines,
            "skus_total": skus_total, "skus_on_sale": skus_on_sale,
            "pending_after_sales": pending_as, "failed_refunds": failed_refunds,
            "today_suborders": today_subs, "today_pending": today_pending,
        },
        "low_stock": [
            {"sku_id": s["_id"], "name": s["name"], "attrs_text": s.get("attrs_text"), "stock": int(s.get("stock", 0)), "price": int(s.get("price", 0))}
            for s in low_stock
        ],
        "recent_pending": recent["items"],
        "today": today,
    }


# ---------------------------------------------------------------------------
# 商品规格（A-FR01）
# ---------------------------------------------------------------------------
@router.get("/skus")
def list_skus(
    status: str | None = None, q: str | None = None, page: int = 1, size: int = 20,
    actor: Actor = Depends(require_role("merchant")),
) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    query: dict = {"store_id": actor.store_id}
    if status and status != "all":
        query["status"] = status
    if q and q.strip():
        import re

        rx = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{"name": rx}, {"attrs_text": rx}, {"_id": q.strip()}]
    total = db.db.skus.count_documents(query)
    docs = list(db.db.skus.find(query).sort([("updated_at", -1), ("_id", 1)]).skip((page - 1) * size).limit(size))
    store = db.db.stores.find_one({"_id": actor.store_id}) or {}
    pending_ids = {st["sku_id"] for st in db.db.stocktakes.find({"store_id": actor.store_id, "status": "pending"}, {"sku_id": 1})}
    items = []
    for s in docs:
        pub = sku_service.sku_public(s, store, include_cache=False)
        pub["has_pending_stocktake"] = s["_id"] in pending_ids
        items.append(pub)
    return {
        "items": items, "total": total, "page": page, "size": size, "pages": (total + size - 1) // size,
        "counts": {
            "all": db.db.skus.count_documents({"store_id": actor.store_id}),
            "on_sale": db.db.skus.count_documents({"store_id": actor.store_id, "status": "on_sale"}),
            "off_shelf": db.db.skus.count_documents({"store_id": actor.store_id, "status": "off_shelf"}),
            "draft": db.db.skus.count_documents({"store_id": actor.store_id, "status": "draft"}),
        },
    }


@router.post("/skus")
def create_sku(body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    return sku_service.create_sku(actor, body)


@router.put("/skus/{sku_id}")
def update_sku(sku_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    return sku_service.update_sku(actor, sku_id, body)


@router.get("/skus/{sku_id}/inventory")
def sku_inventory(sku_id: str, limit: int = 50, actor: Actor = Depends(require_role("merchant"))) -> dict:
    return stocktake_service.list_inventory(actor, sku_id, limit)


# ---------------------------------------------------------------------------
# 订单履约（A-FR05 / A-FR06）
# ---------------------------------------------------------------------------
@router.get("/orders")
def list_orders(
    status: str | None = None, pay_from: str | None = None, pay_to: str | None = None,
    q: str | None = None, page: int = 1, size: int = 10,
    actor: Actor = Depends(require_role("merchant")),
) -> dict:
    return order_service.list_merchant_suborders(actor, status, pay_from, pay_to, q, page, size)


@router.get("/suborders/{sub_id}")
def suborder_detail(sub_id: str, actor: Actor = Depends(require_role("merchant"))) -> dict:
    return order_service.deliverable(actor, sub_id)


@router.post("/suborders/{sub_id}/deliver")
def deliver_suborder(sub_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    res = order_service.deliver_suborder(
        actor, sub_id, body.get("line_ids"), body.get("pickup_code"), body.get("checklist_version"), body.get("note")
    )
    res["order"] = order_service.order_detail(res["deliverable"]["order_id"], actor)
    return res


@router.post("/lines/{line_id}/cancel")
def cancel_line(line_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    res = order_service.cancel_line(actor, line_id, body.get("reason") or "", bool(body.get("simulate_refund_fail")))
    res["refund"] = order_service._refund_public(res["refund"]) if res.get("refund") else None
    res["order"] = order_service.order_detail(res["order_id"], actor)
    return res


@router.get("/refunds")
def list_refunds(
    status: str | None = None, page: int = 1, size: int = 10, actor: Actor = Depends(require_role("merchant"))
) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    q: dict = {"store_id": actor.store_id}
    if status and status != "all":
        q["status"] = status
    total = db.db.refunds.count_documents(q)
    docs = list(db.db.refunds.find(q).sort([("created_at", -1), ("_id", -1)]).skip((page - 1) * size).limit(size))
    return {
        "items": [_refund_public(r) for r in docs],
        "total": total, "page": page, "size": size, "pages": (total + size - 1) // size,
        "failed_count": db.db.refunds.count_documents({"store_id": actor.store_id, "status": "failed"}),
    }


@router.post("/refunds/{refund_id}/retry")
def retry_refund(refund_id: str, actor: Actor = Depends(require_role("merchant"))) -> dict:
    res = aftersale_service.retry_refund(actor, refund_id)
    res["order"] = order_service.order_detail(res["order_id"], actor)
    return res


# ---------------------------------------------------------------------------
# 售后处理（A-FR07）
# ---------------------------------------------------------------------------
@router.get("/after-sales")
def list_after_sales(
    status: str | None = None, page: int = 1, size: int = 10, actor: Actor = Depends(require_role("merchant"))
) -> dict:
    res = aftersale_service.list_after_sales(actor, status, page, size)
    counts = {"all": db.db.after_sales.count_documents({"store_id": actor.store_id})}
    for st in ("pending_review", "approved", "received", "rejected", "reviewing", "refunded"):
        counts[st] = db.db.after_sales.count_documents({"store_id": actor.store_id, "status": st})
    res["counts"] = counts
    return res


@router.get("/after-sales/{as_id}")
def after_sale_detail(as_id: str, actor: Actor = Depends(require_role("merchant"))) -> dict:
    return aftersale_service.after_sale_detail(actor, as_id)


@router.post("/after-sales/{as_id}/review")
def review_after_sale(as_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    res = aftersale_service.review_after_sale(actor, as_id, body.get("decision"), body.get("reason"))
    res["after_sale"] = aftersale_service.after_sale_detail(actor, as_id)
    return res


@router.post("/after-sales/{as_id}/receive")
def receive_return(as_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    res = aftersale_service.receive_return(actor, as_id, body.get("inspection"), body.get("note"))
    res["after_sale"] = aftersale_service.after_sale_detail(actor, as_id)
    return res


@router.post("/after-sales/{as_id}/refund")
def refund_after_sale(as_id: str, body: Optional[dict] = Body(default=None), actor: Actor = Depends(require_role("merchant"))) -> dict:
    simulate_fail = bool((body or {}).get("simulate_fail"))
    res = aftersale_service.refund_after_sale(actor, as_id, simulate_fail)
    res["after_sale"] = aftersale_service.after_sale_detail(actor, as_id)
    return res


# ---------------------------------------------------------------------------
# 库存盘点（A-FR10）
# ---------------------------------------------------------------------------
@router.get("/stocktakes")
def list_stocktakes(page: int = 1, size: int = 10, actor: Actor = Depends(require_role("merchant"))) -> dict:
    return stocktake_service.list_stocktakes(actor, page, size)


@router.post("/stocktakes")
def start_stocktake(body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    sku_id = (body.get("sku_id") or "").strip()
    if not sku_id:
        raise BizError(400, "SKU_REQUIRED", "请选择要盘点的规格")
    return stocktake_service.start_stocktake(actor, sku_id)


@router.get("/stocktakes/{st_id}")
def get_stocktake(st_id: str, actor: Actor = Depends(require_role("merchant"))) -> dict:
    return stocktake_service.get_stocktake(actor, st_id)


@router.post("/stocktakes/{st_id}/confirm")
def confirm_stocktake(st_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("merchant"))) -> dict:
    return stocktake_service.confirm_stocktake(
        actor, st_id, body.get("physical_qty"), body.get("based_on_book_qty"), body.get("reason")
    )
