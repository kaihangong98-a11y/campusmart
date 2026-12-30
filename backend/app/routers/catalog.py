"""商品目录：在售规格检索、详情、店铺与优惠活动。"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Query

from .. import db
from ..db import biz_now
from ..security import Actor, get_actor
from ..services import sku_service, stock
from ..utils import BizError, ensure_aware

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


def _store_public(s: dict) -> dict:
    return {
        "store_id": s["_id"],
        "name": s["name"],
        "campus": s.get("campus"),
        "status": s.get("status"),
        "status_label": "营业中" if s.get("status") == "open" else "暂停营业",
        "pickup_point": s.get("pickup_point"),
        "delivery_modes": list(s.get("delivery_modes") or ["pickup"]),
        "description": s.get("description"),
    }


@router.get("/skus")
def list_skus(
    q: str | None = None,
    store_id: str | None = None,
    category: str | None = None,
    campus: str | None = None,
    sort: str = "hot",
    page: int = 1,
    size: int = 24,
    actor: Actor = Depends(get_actor),
) -> dict:
    page = max(1, int(page))
    size = min(48, max(1, int(size)))
    query: dict = {"status": "on_sale"}
    if store_id:
        query["store_id"] = store_id
    if category:
        query["category"] = category
    if q and q.strip():
        rx = {"$regex": re.escape(q.strip()), "$options": "i"}
        query["$or"] = [{"name": rx}, {"attrs_text": rx}, {"category": rx}, {"store_name": rx}]
    stores = {s["_id"]: s for s in db.db.stores.find({})}
    if campus and campus != "全部":
        ids = [sid for sid, s in stores.items() if s.get("campus") == campus]
        query["store_id"] = {"$in": ids} if not store_id else store_id
        if store_id and store_id not in ids:
            query["store_id"] = {"$in": []}
    sort_map = {
        "hot": [("sold_count", -1), ("_id", 1)],
        "new": [("created_at", -1), ("_id", 1)],
        "price_asc": [("price", 1), ("_id", 1)],
        "price_desc": [("price", -1), ("_id", 1)],
    }
    order_by = sort_map.get(sort, sort_map["hot"])
    total = db.db.skus.count_documents(query)
    docs = list(db.db.skus.find(query).sort(order_by).skip((page - 1) * size).limit(size))
    items = []
    for sku in docs:
        cache = stock.get_stock_cached(sku)
        items.append(sku_service.sku_public(sku, stores.get(sku["store_id"]), cache, include_cache=True))
    categories = sorted(db.db.skus.distinct("category", {"status": "on_sale"}))
    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "pages": (total + size - 1) // size,
        "categories": categories,
        "stores": [_store_public(s) for s in stores.values() if s.get("status") == "open"],
    }


@router.get("/skus/{sku_id}")
def sku_detail(sku_id: str, actor: Actor = Depends(get_actor)) -> dict:
    sku = db.db.skus.find_one({"_id": sku_id})
    if not sku:
        raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
    store = db.db.stores.find_one({"_id": sku["store_id"]}) or {}
    cache = stock.get_stock_cached(sku)
    media_ids = list(sku.get("media_ids") or [])
    media_docs = {m["_id"]: m for m in db.db.media.find({"_id": {"$in": media_ids}})} if media_ids else {}
    media = []
    for mid in media_ids:
        m = media_docs.get(mid)
        if m:
            media.append({"media_id": m["_id"], "kind": m.get("kind"), "title": m.get("title"), "mime": m.get("mime"), "seq": m.get("seq"), "source": m.get("source")})
    now = biz_now()
    promos = [
        {"promo_id": p["_id"], "name": p.get("name"), "threshold": int(p.get("threshold", 0)), "reduce": int(p.get("reduce", 0))}
        for p in db.db.promotions.find({"active": True}).sort("reduce", -1)
        if ensure_aware(p.get("start_at")) <= now <= ensure_aware(p.get("end_at"))
    ]
    return {
        "sku": sku_service.sku_public(sku, store, cache, include_cache=True),
        "media": media,
        "store": _store_public(store) if store else None,
        "promotions": promos,
    }


@router.get("/stores")
def list_stores(actor: Actor = Depends(get_actor)) -> dict:
    stores = list(db.db.stores.find({}).sort("_id", 1))
    return {"items": [_store_public(s) for s in stores]}


@router.get("/promotions")
def list_promotions(actor: Actor = Depends(get_actor)) -> dict:
    now = biz_now()
    out = []
    for p in db.db.promotions.find({"active": True}).sort("reduce", -1):
        if ensure_aware(p.get("start_at")) <= now <= ensure_aware(p.get("end_at")):
            out.append(
                {
                    "promo_id": p["_id"],
                    "name": p.get("name"),
                    "threshold": int(p.get("threshold", 0)),
                    "reduce": int(p.get("reduce", 0)),
                    "description": p.get("description") or f"满 ¥{int(p.get('threshold', 0)) / 100:.2f} 减 ¥{int(p.get('reduce', 0)) / 100:.2f}",
                    "start_at": p.get("start_at"),
                    "end_at": p.get("end_at"),
                }
            )
    return {"items": out}
