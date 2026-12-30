"""购物车与结算前重新核价（A-FR02）。"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .. import db
from ..db import biz_now
from ..security import Actor, require_role
from ..services import quotes, sku_service
from ..utils import BizError

router = APIRouter(prefix="/api", tags=["cart"])


class CartAddIn(BaseModel):
    sku_id: str
    qty: int = 1


class CartPatchIn(BaseModel):
    qty: Optional[int] = None
    selected: Optional[bool] = None


class PreviewIn(BaseModel):
    items: Optional[list[dict]] = None
    promo_id: Optional[str] = None
    delivery_choices: Optional[dict] = None


def _cart_doc(user_id: str) -> dict:
    return db.db.carts.find_one({"_id": user_id}) or {"_id": user_id, "items": []}


def _save_cart(user_id: str, items: list[dict]) -> None:
    db.db.carts.update_one(
        {"_id": user_id}, {"$set": {"items": items, "updated_at": biz_now()}}, upsert=True
    )


def build_cart(actor) -> dict:
    cart = _cart_doc(actor.user_id)
    raw_items = list(cart.get("items") or [])
    sku_ids = [it["sku_id"] for it in raw_items]
    skus = {s["_id"]: s for s in db.db.skus.find({"_id": {"$in": sku_ids}})} if sku_ids else {}
    stores = {s["_id"]: s for s in db.db.stores.find({"_id": {"$in": list({s["store_id"] for s in skus.values()})}})} if skus else {}
    out = []
    selected_original = 0
    selected_count = 0
    for it in raw_items:
        sku = skus.get(it["sku_id"])
        issues: list[dict] = []
        if not sku:
            out.append(
                {
                    "sku_id": it["sku_id"], "qty": it.get("qty", 1), "selected": bool(it.get("selected", True)), "valid": False,
                    "name": "未知商品", "attrs_text": "", "store_id": None, "store_name": "—", "ref_price": it.get("ref_price"),
                    "price": None, "price_changed": False, "stock": 0, "subtotal_estimate": 0,
                    "issues": [{"code": "SKU_NOT_FOUND", "message": "该商品规格已不存在或已被移除"}],
                }
            )
            continue
        store = stores.get(sku["store_id"]) or {}
        valid = True
        if not store:
            valid = False
            issues.append({"code": "STORE_NOT_FOUND", "message": "所属店铺不存在"})
        elif store.get("status") != "open":
            valid = False
            issues.append({"code": "STORE_SUSPENDED", "message": f"店铺「{store.get('name')}」暂停营业，暂不可结算"})
        if sku.get("status") != "on_sale":
            valid = False
            issues.append({"code": "SKU_OFF_SHELF", "message": f"商品已{'下架' if sku.get('status') == 'off_shelf' else '下架/未上架'}，不可结算"})
        stock_avail = int(sku.get("stock", 0))
        if valid and stock_avail <= 0:
            valid = False
            issues.append({"code": "STOCK_EMPTY", "message": "已售罄，不可结算"})
        elif valid and stock_avail < int(it.get("qty", 0)):
            issues.append({"code": "STOCK_SHORT", "message": f"库存不足：当前仅剩 {stock_avail} 件，结算时将按可售数量核算"})
        ref_price = it.get("ref_price")
        price_changed = ref_price is not None and int(ref_price) != int(sku["price"])
        if price_changed:
            issues.append({"code": "PRICE_CHANGED", "message": f"价格已由 ¥{int(ref_price) / 100:.2f} 调整为 ¥{int(sku['price']) / 100:.2f}"})
        subtotal = int(sku["price"]) * int(it.get("qty", 0))
        out.append(
            {
                "sku_id": sku["_id"],
                "qty": int(it.get("qty", 1)),
                "selected": bool(it.get("selected", True)),
                "valid": valid,
                "name": sku["name"],
                "attrs_text": sku.get("attrs_text"),
                "category": sku.get("category"),
                "store_id": sku["store_id"],
                "store_name": store.get("name") or sku.get("store_name"),
                "store_status": store.get("status"),
                "sku_status": sku.get("status"),
                "image_media_id": (sku.get("media_ids") or [None])[0],
                "ref_price": int(ref_price) if ref_price is not None else None,
                "price": int(sku["price"]),
                "price_changed": price_changed,
                "stock": stock_avail,
                "subtotal_estimate": subtotal,
                "issues": issues,
            }
        )
        if it.get("selected", True) and valid:
            selected_original += subtotal
            selected_count += int(it.get("qty", 0))

    return {
        "items": out,
        "count": len(out),
        "selected_count": selected_count,
        "estimated_original": selected_original,
        "available_promos": quotes.available_promos(selected_original, biz_now()) if selected_original > 0 else [],
    }


@router.get("/cart")
def get_cart(actor: Actor = Depends(require_role("buyer"))) -> dict:
    return build_cart(actor)


@router.post("/cart/items")
def add_to_cart(body: CartAddIn, actor: Actor = Depends(require_role("buyer"))) -> dict:
    qty = body.qty
    if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1 or qty > 999:
        raise BizError(400, "INVALID_QTY", "购买数量须为 1–999 的整数")
    sku = db.db.skus.find_one({"_id": body.sku_id})
    if not sku:
        raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
    store = db.db.stores.find_one({"_id": sku["store_id"]}) or {}
    if sku.get("status") != "on_sale":
        raise BizError(409, "SKU_UNAVAILABLE", "该商品已下架或未上架，暂不能加入购物车")
    if store.get("status") != "open":
        raise BizError(409, "STORE_SUSPENDED", f"店铺「{store.get('name')}」暂停营业，暂不接单")
    stock_avail = int(sku.get("stock", 0))
    if stock_avail <= 0:
        raise BizError(409, "SOLD_OUT", "该商品已售罄")
    cart = _cart_doc(actor.user_id)
    items: list[dict] = list(cart.get("items") or [])
    existing = next((it for it in items if it["sku_id"] == body.sku_id), None)
    message = "已加入购物车"
    if existing:
        target = int(existing.get("qty", 0)) + qty
    else:
        target = qty
    if target > stock_avail:
        target = stock_avail
        message = f"库存仅剩 {stock_avail} 件，购物车数量已按可售量调整"
    if existing:
        existing["qty"] = min(999, target)
        existing["selected"] = True
    else:
        items.append({"sku_id": body.sku_id, "qty": target, "selected": True, "ref_price": int(sku["price"]), "added_at": biz_now()})
    _save_cart(actor.user_id, items)
    out = build_cart(actor)
    out["message"] = message
    return out


@router.patch("/cart/items/{sku_id}")
def patch_cart_item(sku_id: str, body: CartPatchIn, actor: Actor = Depends(require_role("buyer"))) -> dict:
    cart = _cart_doc(actor.user_id)
    items: list[dict] = list(cart.get("items") or [])
    item = next((it for it in items if it["sku_id"] == sku_id), None)
    if not item:
        raise BizError(404, "CART_ITEM_NOT_FOUND", "购物车中没有该规格")
    message = None
    if body.qty is not None:
        if not isinstance(body.qty, int) or isinstance(body.qty, bool) or body.qty < 0 or body.qty > 999:
            raise BizError(400, "INVALID_QTY", "购买数量须为 0–999 的整数（0 表示移除）")
        if body.qty == 0:
            items = [it for it in items if it["sku_id"] != sku_id]
        else:
            sku = db.db.skus.find_one({"_id": sku_id})
            if not sku:
                raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
            avail = int(sku.get("stock", 0))
            if avail <= 0:
                raise BizError(409, "SOLD_OUT", "该商品已售罄，无法调整数量")
            if body.qty > avail:
                message = f"库存仅剩 {avail} 件，数量已调整为 {avail} 件"
                item["qty"] = avail
            else:
                item["qty"] = body.qty
    if body.selected is not None and any(it["sku_id"] == sku_id for it in items):
        item["selected"] = bool(body.selected)
    _save_cart(actor.user_id, items)
    out = build_cart(actor)
    if message:
        out["message"] = message
    return out


@router.delete("/cart/items/{sku_id}")
def remove_cart_item(sku_id: str, actor: Actor = Depends(require_role("buyer"))) -> dict:
    cart = _cart_doc(actor.user_id)
    items = [it for it in (cart.get("items") or []) if it["sku_id"] != sku_id]
    _save_cart(actor.user_id, items)
    out = build_cart(actor)
    out["message"] = "已从购物车移除"
    return out


@router.delete("/cart")
def clear_cart(actor: Actor = Depends(require_role("buyer"))) -> dict:
    _save_cart(actor.user_id, [])
    out = build_cart(actor)
    out["message"] = "购物车已清空"
    return out


@router.post("/checkout/preview")
def checkout_preview(body: PreviewIn, actor: Actor = Depends(require_role("buyer"))) -> dict:
    """按当前价格、库存与优惠重新核算。不扣库存、不创建订单、不自动移除商品。"""
    cart = _cart_doc(actor.user_id)
    cart_ref = {it["sku_id"]: it.get("ref_price") for it in (cart.get("items") or [])}
    if body.items:
        items = []
        for it in body.items:
            item = {"sku_id": it.get("sku_id"), "qty": it.get("qty")}
            if it.get("ref_price") is None and it.get("sku_id") in cart_ref and cart_ref[it.get("sku_id")] is not None:
                item["ref_price"] = cart_ref[it.get("sku_id")]
            elif it.get("ref_price") is not None:
                item["ref_price"] = it.get("ref_price")
            items.append(item)
    else:
        items = [
            {"sku_id": it["sku_id"], "qty": it.get("qty", 1), **({"ref_price": it["ref_price"]} if it.get("ref_price") is not None else {})}
            for it in (cart.get("items") or [])
            if it.get("selected", True)
        ]
        if not items:
            raise BizError(400, "EMPTY_SELECTION", "请先勾选要结算的商品")
    quote = quotes.compute_quote(actor, items, body.promo_id, body.delivery_choices)
    return {"quote": quote, "checked_at": quote["generated_at"]}
