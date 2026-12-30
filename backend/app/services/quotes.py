"""核价与优惠分摊。

规则（A-FR03 / 第 03 章）：
- 按行原价占比分摊优惠，金额以分计；
- 前几行向下取整，余数优先归最后一行；
- 单行优惠不得超过原价，超出部分转给仍有余额的行（按固定行序）；
- 优惠总额不得超过参与优惠的商品金额；
- 参与分摊的行序固定为（店铺号、规格号）升序，保证同一清单重复核价结果一致。
"""
from __future__ import annotations

from .. import db
from ..db import biz_now
from ..utils import BizError, canonical_json, ensure_aware, sha256_hex


def allocate_discount(originals: list[int], discount: int) -> list[int]:
    """把优惠总额（分）按原价占比分摊到各行。"""
    n = len(originals)
    if n == 0:
        return []
    total = sum(originals)
    if discount <= 0:
        return [0] * n
    if discount > total:
        raise BizError(400, "DISCOUNT_EXCEEDS_AMOUNT", "优惠总额不得超过参与优惠的商品金额")
    shares = [0] * n
    for i in range(n - 1):
        shares[i] = discount * originals[i] // total
    shares[-1] = discount - sum(shares[:-1])
    # 封顶：单行优惠不得超过原价，超出部分按固定行序转给仍有余额的行
    for i in range(n):
        if shares[i] > originals[i]:
            excess = shares[i] - originals[i]
            shares[i] = originals[i]
            for j in range(n):
                if excess <= 0:
                    break
                room = originals[j] - shares[j]
                if room > 0:
                    add = min(room, excess)
                    shares[j] += add
                    excess -= add
            if excess > 0:  # 理论上不会发生（discount <= total）
                raise BizError(400, "DISCOUNT_EXCEEDS_AMOUNT", "优惠分摊失败：优惠超过可分摊金额")
    return shares


def _promo_public(doc: dict | None) -> dict | None:
    if not doc:
        return None
    return {
        "_id": doc["_id"],
        "promo_id": doc["_id"],
        "name": doc.get("name"),
        "threshold": int(doc.get("threshold", 0)),
        "reduce": int(doc.get("reduce", 0)),
    }


def pick_promo(total_original: int, now, promo_id: str | None = None) -> dict | None:
    """选择优惠：优惠需买家在结算时主动选择（promo_id）；不选则原价结算。

    指定了 promo_id 时校验其有效性与使用门槛。
    """
    if not promo_id:
        return None
    doc = db.db.promotions.find_one({"_id": promo_id})
    ok = (
        doc
        and doc.get("active")
        and ensure_aware(doc.get("start_at")) <= now <= ensure_aware(doc.get("end_at"))
        and total_original >= int(doc.get("threshold", 0))
    )
    if not ok:
        raise BizError(409, "PROMO_UNAVAILABLE", "所选优惠已失效或未达到使用门槛，请重新核价")
    return doc


def available_promos(total_original: int, now) -> list[dict]:
    """当前订单金额可用的优惠活动（供买家选择，未选不自动生效）。"""
    out = []
    for c in db.db.promotions.find({"active": True, "threshold": {"$lte": total_original}}).sort("reduce", -1):
        if ensure_aware(c.get("start_at")) <= now <= ensure_aware(c.get("end_at")):
            out.append(_promo_public(c))
    out.sort(key=lambda d: (-int(d["reduce"]), int(d["threshold"]), d["_id"]))
    return out


def normalize_items(items: list[dict]) -> list[dict]:
    if not items:
        raise BizError(400, "EMPTY_ITEMS", "请选择要结算的商品")
    seen = set()
    out = []
    for raw in items:
        sku_id = str(raw.get("sku_id") or "").strip()
        if not sku_id:
            raise BizError(400, "INVALID_ITEM", "结算清单中存在缺少规格号的商品")
        if sku_id in seen:
            raise BizError(400, "DUPLICATE_ITEM", "结算清单中存在重复的规格，请合并数量后重试")
        seen.add(sku_id)
        try:
            qty = int(raw.get("qty"))
        except (TypeError, ValueError):
            raise BizError(400, "INVALID_QTY", "购买数量必须为正整数")
        if qty < 1 or qty > 999:
            raise BizError(400, "INVALID_QTY", "购买数量须在 1 至 999 之间")
        item = {"sku_id": sku_id, "qty": qty}
        ref_price = raw.get("ref_price")
        if ref_price is not None and str(ref_price) != "":
            try:
                item["ref_price"] = int(ref_price)
            except (TypeError, ValueError):
                pass
        out.append(item)
    return out


def compute_quote(actor, items: list[dict], promo_id: str | None = None, delivery_choices: dict | None = None) -> dict:
    """按当前价格、库存与有效优惠重新核算，返回清单、问题项、分摊明细与核价指纹。"""
    now = biz_now()
    items = normalize_items(items)
    delivery_choices = delivery_choices or {}

    sku_ids = [it["sku_id"] for it in items]
    skus = {s["_id"]: s for s in db.db.skus.find({"_id": {"$in": sku_ids}})}
    store_ids = list({s["store_id"] for s in skus.values()})
    stores = {s["_id"]: s for s in db.db.stores.find({"_id": {"$in": store_ids}})}

    items_sorted = sorted(items, key=lambda it: ((skus.get(it["sku_id"]) or {}).get("store_id", "~"), it["sku_id"]))

    issues: list[dict] = []
    lines: list[dict] = []

    for it in items_sorted:
        sku = skus.get(it["sku_id"])
        if not sku:
            issues.append(
                {
                    "sku_id": it["sku_id"],
                    "store_id": None,
                    "store_name": "—",
                    "sku_name": "未知商品",
                    "attrs_text": "",
                    "code": "SKU_NOT_FOUND",
                    "message": "商品规格不存在或已被移除",
                    "requested_qty": it["qty"],
                    "available_qty": 0,
                    "billable_qty": 0,
                    "blocking": True,
                }
            )
            continue
        store = stores.get(sku["store_id"]) or {}
        store_name = store.get("name") or "未知店铺"
        base_issue = {
            "sku_id": sku["_id"],
            "store_id": sku["store_id"],
            "store_name": store_name,
            "sku_name": sku["name"],
            "attrs_text": sku.get("attrs_text", ""),
            "requested_qty": it["qty"],
            "available_qty": max(0, int(sku.get("stock", 0))),
            "billable_qty": 0,
        }
        if not store:
            issues.append({**base_issue, "code": "STORE_NOT_FOUND", "message": f"店铺「{store_name}」不存在或已关闭", "blocking": True})
            continue
        if store.get("status") != "open":
            issues.append(
                {
                    **base_issue,
                    "code": "STORE_SUSPENDED",
                    "message": f"店铺「{store_name}」暂停营业，暂不接单，请移除该商品后结算",
                    "blocking": True,
                }
            )
            continue
        if sku.get("status") != "on_sale":
            reason = "已下架" if sku.get("status") == "off_shelf" else "尚未上架"
            issues.append(
                {
                    **base_issue,
                    "code": "SKU_OFF_SHELF",
                    "message": f"店铺「{store_name}」的「{sku['name']}（{sku.get('attrs_text', '')}）」{reason}，无法购买",
                    "blocking": True,
                }
            )
            continue
        available = max(0, int(sku.get("stock", 0)))
        if available <= 0:
            issues.append(
                {
                    **base_issue,
                    "code": "STOCK_EMPTY",
                    "message": f"店铺「{store_name}」的「{sku['name']}（{sku.get('attrs_text', '')}）」已售罄",
                    "blocking": True,
                }
            )
            continue

        price = int(sku["price"])
        billable = min(it["qty"], available)
        blocking = False
        if available < it["qty"]:
            issues.append(
                {
                    **base_issue,
                    "code": "STOCK_SHORT",
                    "billable_qty": billable,
                    "message": f"店铺「{store_name}」的「{sku['name']}（{sku.get('attrs_text', '')}）」库存不足：仅剩 {available} 件，本行按 {billable} 件结算",
                    "blocking": False,
                }
            )
        ref_price = it.get("ref_price")
        price_changed = ref_price is not None and ref_price != price
        if price_changed:
            issues.append(
                {
                    **base_issue,
                    "code": "PRICE_CHANGED",
                    "billable_qty": billable,
                    "old_price": ref_price,
                    "new_price": price,
                    "message": f"店铺「{store_name}」的「{sku['name']}（{sku.get('attrs_text', '')}）」价格已由 ¥{ref_price / 100:.2f} 调整为 ¥{price / 100:.2f}，优惠将按新价重算",
                    "blocking": False,
                }
            )

        media_ids = sku.get("media_ids") or []
        lines.append(
            {
                "sku_id": sku["_id"],
                "store_id": sku["store_id"],
                "store_name": store_name,
                "name": sku["name"],
                "attrs_text": sku.get("attrs_text", ""),
                "category": sku.get("category", ""),
                "unit_price": price,
                "qty": billable,
                "requested_qty": it["qty"],
                "original_amount": price * billable,
                "ref_price": ref_price,
                "price_changed": price_changed,
                "stock_available": available,
                "image_media_id": media_ids[0] if media_ids else None,
                "discount_share": 0,
                "paid_amount": 0,
                "seq": 0,
                "status": "clamped" if billable < it["qty"] else "ok",
            }
        )

    for idx, line in enumerate(lines, start=1):
        line["seq"] = idx

    total_original = sum(l["original_amount"] for l in lines)
    promo = pick_promo(total_original, now, promo_id) if lines else None
    # 优惠总额不得超过参与优惠的商品金额
    discount = min(int(promo["reduce"]), total_original) if promo else 0
    shares = allocate_discount([l["original_amount"] for l in lines], discount) if lines else []
    for line, share in zip(lines, shares):
        line["discount_share"] = share
        line["paid_amount"] = line["original_amount"] - share

    # 按店分组
    groups_map: dict[str, dict] = {}
    for line in lines:
        store_id = line["store_id"]
        if store_id not in groups_map:
            store = stores.get(store_id) or {}
            modes = store.get("delivery_modes") or ["pickup"]
            chosen = delivery_choices.get(store_id) or ("pickup" if "pickup" in modes else modes[0])
            if chosen not in modes:
                raise BizError(400, "DELIVERY_MODE_INVALID", f"店铺「{store.get('name', store_id)}」不支持所选交付方式")
            groups_map[store_id] = {
                "store_id": store_id,
                "store_name": store.get("name") or line["store_name"],
                "campus": store.get("campus"),
                "pickup_point": store.get("pickup_point"),
                "delivery_modes": modes,
                "available_modes": modes,
                "delivery_mode": chosen,
                "subtotal_original": 0,
                "subtotal_discount": 0,
                "subtotal_paid": 0,
                "qty": 0,
                "lines": [],
            }
        g = groups_map[store_id]
        g["lines"].append(line)
        g["subtotal_original"] += line["original_amount"]
        g["subtotal_discount"] += line["discount_share"]
        g["subtotal_paid"] += line["paid_amount"]
        g["qty"] += line["qty"]

    quote_hash = sha256_hex(
        canonical_json(
            {
                "promo": promo["_id"] if promo else None,
                "lines": [
                    [l["sku_id"], l["qty"], l["unit_price"], l["discount_share"], l["paid_amount"]] for l in lines
                ],
            }
        )
    )

    return {
        "lines": lines,
        "groups": list(groups_map.values()),
        "issues": issues,
        "totals": {
            "original": total_original,
            "discount": discount,
            "payable": total_original - discount,
            "qty": sum(l["qty"] for l in lines),
            "line_count": len(lines),
        },
        "promo": _promo_public(promo),
        "available_promos": available_promos(total_original, now) if lines else [],
        "quote_hash": quote_hash,
        "generated_at": now.isoformat(),
        "has_blocking": any(i.get("blocking") for i in issues),
        "delivery_choices": {g["store_id"]: g["delivery_mode"] for g in groups_map.values()},
    }
