"""交易主单核心服务：提交、支付、关闭、交付核销、缺货撤销、订单查询视图。

设计要点：
- 幂等：提交标识 (buyer_id, submit_id) 唯一；支付重试返回原结果；库存变动有幂等键；
- 并发：库存扣减使用带条件的原子更新（stock >= qty 且状态在售）；全部行成功才算支付成功；
- 事务：MongoDB 为副本集时使用多文档事务；为单机部署时自动降级为“条件更新 + 补偿回滚”，
  并依靠幂等键保证重试不会重复扣减或重复退款；
- 权限：买家仅见本人订单；商家仅见本店子单与本店分摊金额；平台运营只读全量。
"""
from __future__ import annotations

import random
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from .. import db
from ..db import biz_now, run_tx
from ..utils import BizError, biz_date_of, canonical_json, new_id, sha256_hex
from . import audit, notify, quotes, stock

LINE_LABELS = {
    "pending_payment": "待付款",
    "pending_delivery": "待交付",
    "delivered": "已交付",
    "completed": "已完成",
    "cancelled": "已取消（缺货）",
    "closed": "已关闭",
}
SUB_LABELS = {
    "pending_payment": "待付款",
    "pending_delivery": "待交付",
    "delivered": "已交付",
    "cancelled": "已取消",
    "closed": "已关闭",
}
ORDER_LABELS = {
    "pending_payment": "待付款",
    "paid": "已付款",
    "partially_refunded": "部分退款",
    "refunded": "已全额退款",
    "closed": "已关闭",
}
PAY_LABELS = {"unpaid": "未支付", "paid": "已支付", "failed": "支付失败", "closed": "已关闭"}
CLOSE_REASON_LABELS = {
    "buyer_closed": "买家放弃支付，主动关闭",
    "stock_unavailable": "商品可售量不足，整笔支付失败",
}
AFTER_SALE_LABELS = {
    "pending_review": "待审",
    "approved": "待退货",
    "received": "已收到退货",
    "refunded": "已退款",
    "rejected": "已拒绝",
    "reviewing": "平台复核中",
    "rejected_final": "维持拒绝",
}
REFUND_KIND_LABELS = {"cancel": "缺货撤销退款", "return": "退货退款"}
REFUND_STATUS_LABELS = {"success": "退款成功", "failed": "退款失败"}
DELIVERY_LABELS = {"pickup": "自提", "delivery": "配送"}
MOVEMENT_LABELS = {
    "init": "期初建账",
    "sale": "销售扣减",
    "restock_cancel": "缺货撤销回补",
    "restock_return": "退货验收回补",
    "damage": "破损退货（不增加可售）",
    "count_loss": "盘亏",
    "count_gain": "盘盈",
    "adjust": "手工调整（未售出）",
}


class _StockFail(Exception):
    def __init__(self, failures: list[dict]):
        super().__init__("stock failure")
        self.failures = failures


# ---------------------------------------------------------------------------
# 通用：子单状态重算、主单退款/净额重算
# ---------------------------------------------------------------------------
def recompute_sub(session, sub_id: str) -> str:
    lines = list(db.db.order_lines.find({"sub_id": sub_id}, {"fulfill_status": 1}, session=session))
    sts = [l["fulfill_status"] for l in lines]
    if not sts:
        new = "pending_payment"
    elif "pending_payment" in sts:
        new = "pending_payment"
    elif "pending_delivery" in sts:
        new = "pending_delivery"
    elif any(x in ("delivered", "completed") for x in sts):
        new = "delivered"
    elif all(x == "cancelled" for x in sts):
        new = "cancelled"
    elif all(x == "closed" for x in sts):
        new = "closed"
    else:
        new = "cancelled"
    # version 每次清单变化都递增，用于识别“旧页面提交的过期清单”
    db.db.sub_orders.update_one(
        {"_id": sub_id}, {"$set": {"fulfill_status": new}, "$inc": {"version": 1}}, session=session
    )
    return new


def recalc_order_refund_state(session, order_id: str, now=None) -> dict:
    """按“成功退款记录”重新汇总主单已退金额与净额（失败退款不冲减净额）。"""
    now = now or biz_now()
    refunds = list(
        db.db.refunds.find({"order_id": order_id, "status": "success"}, {"amount": 1}, session=session)
    )
    refunded = sum(int(r["amount"]) for r in refunds)
    order = db.db.orders.find_one({"_id": order_id}, session=session)
    paid = int(order["paid_amount"])
    net = paid - refunded
    status = order["status"]
    if order["pay_status"] == "paid":
        if refunded > 0 and refunded >= paid:
            status = "refunded"
        elif refunded > 0:
            status = "partially_refunded"
        elif status in ("partially_refunded", "refunded"):
            status = "paid"
    db.db.orders.update_one(
        {"_id": order_id},
        {"$set": {"refunded_total": refunded, "net_amount": net, "status": status}},
        session=session,
    )
    return {"refunded_total": refunded, "net_amount": net, "status": status, "paid_amount": paid}


# ---------------------------------------------------------------------------
# 提交订单（待付款）
# ---------------------------------------------------------------------------
def _submit_existing(existing: dict, payload_hash: str) -> tuple[str, bool]:
    if existing.get("request_hash") == payload_hash:
        return existing["_id"], True
    raise BizError(
        409,
        "SUBMIT_ID_CONFLICT",
        "该提交标识已用于其他商品、数量或交付方式，原提交未被修改；请重新核价后再提交",
        {"order_id": existing["_id"], "original_items": existing.get("items_snapshot")},
    )


def submit_order_with_id(
    actor,
    submit_id: str,
    items: list[dict],
    quote_hash: str,
    promo_id: str | None = None,
    delivery_choices: dict | None = None,
) -> dict:
    submit_id = (submit_id or "").strip()
    if not submit_id or len(submit_id) > 80:
        raise BizError(400, "SUBMIT_ID_REQUIRED", "缺少提交标识 submit_id（客户端应每次结算生成唯一值）")
    item_list = quotes.normalize_items(items)

    # 同一买家的提交标识全局唯一：先按“原提交”核对请求内容，再核价。
    # 这样即使商品此时已售罄/下架，沿用原标识更换商品或数量的请求也会得到
    # “提交标识冲突”而不是“需要重新核价”，且原订单不会被改写。
    existing = db.db.orders.find_one({"buyer_id": actor.user_id, "submit_id": submit_id})
    if existing:
        desired_items = [[it["sku_id"], it["qty"]] for it in sorted(item_list, key=lambda x: x["sku_id"])]
        applied_promo = (existing.get("promo") or {}).get("_id")
        existing_delivery = {s["store_id"]: s.get("delivery_mode") for s in (existing.get("stores") or [])}
        desired_delivery = dict(existing_delivery)
        if delivery_choices:
            for k, v in delivery_choices.items():
                if k in desired_delivery and v:
                    desired_delivery[k] = v
        if (
            existing.get("items_snapshot") == desired_items
            and (promo_id or None) == applied_promo
            and desired_delivery == existing_delivery
        ):
            return {"order_id": existing["_id"], "idempotent": True, "message": "该提交标识已处理，返回原订单"}
        raise BizError(
            409,
            "SUBMIT_ID_CONFLICT",
            "该提交标识已用于其他商品、数量或交付方式，原提交未被修改；请重新核价后再提交",
            {"order_id": existing["_id"], "original_items": existing.get("items_snapshot")},
        )

    quote = quotes.compute_quote(actor, item_list, promo_id, delivery_choices)
    if quote["has_blocking"]:
        raise BizError(409, "REQUOTE_REQUIRED", "部分商品已失效或不可结算，请核对最新核价结果后再确认", {"quote": quote})
    if not quote_hash or quote_hash != quote["quote_hash"]:
        raise BizError(409, "REQUOTE_REQUIRED", "价格、库存或优惠已发生变化，请确认最新核价结果后再提交", {"quote": quote})
    if not quote["lines"]:
        raise BizError(400, "EMPTY_ITEMS", "没有可结算的商品")

    applied_promo = quote["promo"]["_id"] if quote["promo"] else None
    payload_hash = sha256_hex(
        canonical_json(
            {
                "items": [[it["sku_id"], it["qty"]] for it in sorted(item_list, key=lambda x: x["sku_id"])],
                "promo": applied_promo,
                "delivery": quote["delivery_choices"],
            }
        )
    )

    existing = db.db.orders.find_one({"buyer_id": actor.user_id, "submit_id": submit_id})
    if existing:
        order_id, idem = _submit_existing(existing, payload_hash)
        return {"order_id": order_id, "idempotent": idem, "message": "该提交标识已处理，返回原订单" if idem else ""}

    now = biz_now()
    order_id = new_id("O")
    subs_docs: list[dict] = []
    lines_docs: list[dict] = []
    stores_summary: list[dict] = []

    for group in quote["groups"]:
        sub_id = new_id("SO")
        subs_docs.append(
            {
                "_id": sub_id,
                "order_id": order_id,
                "store_id": group["store_id"],
                "store_name": group["store_name"],
                "buyer_id": actor.user_id,
                "buyer_name": actor.name,
                "campus": actor.campus or "东校区",
                "delivery_mode": group["delivery_mode"],
                "pickup_point": group["pickup_point"],
                "pickup_code": None,
                "fulfill_status": "pending_payment",
                "paid_amount": group["subtotal_paid"],
                "line_count": len(group["lines"]),
                "version": 1,
                "pay_time": None,
                "pay_date": None,
                "created_at": now,
                "delivered_at": None,
                "delivered_by": None,
                "delivered_by_name": None,
                "batch": "live",
            }
        )
        stores_summary.append(
            {
                "store_id": group["store_id"],
                "store_name": group["store_name"],
                "sub_id": sub_id,
                "paid_amount": group["subtotal_paid"],
                "delivery_mode": group["delivery_mode"],
            }
        )
        for line in group["lines"]:
            lines_docs.append(
                {
                    "_id": new_id("L"),
                    "order_id": order_id,
                    "sub_id": sub_id,
                    "store_id": group["store_id"],
                    "store_name": group["store_name"],
                    "buyer_id": actor.user_id,
                    "buyer_name": actor.name,
                    "campus": actor.campus or "东校区",
                    "seq": line["seq"],
                    "sku_id": line["sku_id"],
                    "name_snapshot": line["name"],
                    "attrs_snapshot": {},
                    "attrs_text": line["attrs_text"],
                    "category": line["category"],
                    "image_media_id": line.get("image_media_id"),
                    "unit_price": line["unit_price"],
                    "qty": line["qty"],
                    "original_amount": line["original_amount"],
                    "discount_share": line["discount_share"],
                    "paid_amount": line["paid_amount"],
                    "fulfill_status": "pending_payment",
                    "after_sale_id": None,
                    "after_sale_status": None,
                    "refunded_amount": 0,
                    "refund_status": None,
                    "refund_id": None,
                    "cancelled_at": None,
                    "cancel_reason": None,
                    "cancelled_by": None,
                    "cancelled_by_name": None,
                    "delivered_at": None,
                    "delivered_by": None,
                    "delivered_by_name": None,
                    "created_at": now,
                    "pay_time": None,
                    "pay_date": None,
                    "batch": "live",
                }
            )

    order_doc = {
        "_id": order_id,
        "buyer_id": actor.user_id,
        "buyer_name": actor.name,
        "buyer_username": actor.username,
        "campus": actor.campus or "东校区",
        "submit_id": submit_id,
        "request_hash": payload_hash,
        "quote_hash": quote["quote_hash"],
        "items_snapshot": [[it["sku_id"], it["qty"]] for it in item_list],
        "promo": quote["promo"],
        "total_original": quote["totals"]["original"],
        "discount_total": quote["totals"]["discount"],
        "paid_amount": quote["totals"]["payable"],
        "refunded_total": 0,
        "net_amount": quote["totals"]["payable"],
        "status": "pending_payment",
        "pay_status": "unpaid",
        "pay_time": None,
        "pay_date": None,
        "closed_at": None,
        "close_reason": None,
        "last_pay_error": None,
        "stores": stores_summary,
        "store_ids": [s["store_id"] for s in stores_summary],
        "line_count": len(lines_docs),
        "batch": "live",
        "source": "live",
        "created_at": now,
    }

    def _create(session):
        again = db.db.orders.find_one({"buyer_id": actor.user_id, "submit_id": submit_id}, session=session)
        if again:
            return {"existing": again}
        # 先插入子单/订单行，最后插入主单作为提交完成的标志
        if subs_docs:
            db.db.sub_orders.insert_many(subs_docs, session=session)
        if lines_docs:
            db.db.order_lines.insert_many(lines_docs, session=session)
        db.db.orders.insert_one(order_doc, session=session)
        audit.log(
            "order",
            order_id,
            "submit",
            actor=actor,
            to_status="pending_payment",
            extra={"paid_amount": order_doc["paid_amount"], "submit_id": submit_id, "line_count": len(lines_docs)},
            at=now,
            session=session,
        )
        return {"created": order_id}

    try:
        res = run_tx(_create)
    except DuplicateKeyError:
        # 并发重复提交：清理单机模式下可能残留的孤儿子单/行，返回原订单
        db.db.sub_orders.delete_many({"order_id": order_id})
        db.db.order_lines.delete_many({"order_id": order_id})
        again = db.db.orders.find_one({"buyer_id": actor.user_id, "submit_id": submit_id})
        if again:
            oid, idem = _submit_existing(again, payload_hash)
            return {"order_id": oid, "idempotent": idem, "message": "该提交标识已处理，返回原订单"}
        raise
    if res.get("existing"):
        oid, idem = _submit_existing(res["existing"], payload_hash)
        return {"order_id": oid, "idempotent": idem, "message": "该提交标识已处理，返回原订单"}
    return {"order_id": order_id, "idempotent": False, "message": "订单已创建，等待支付"}


# ---------------------------------------------------------------------------
# 支付（模拟支付网关，成功才扣库存）
# ---------------------------------------------------------------------------
def _deduct_cart(session, buyer_id: str, purchased: list[tuple[str, int]]) -> None:
    cart = db.db.carts.find_one({"_id": buyer_id}, session=session)
    if not cart:
        return
    items = list(cart.get("items") or [])
    changed = False
    for sku_id, qty in purchased:
        for it in items:
            if it["sku_id"] == sku_id and it.get("qty", 0) > 0:
                it["qty"] = max(0, int(it["qty"]) - int(qty))
                changed = True
    items = [it for it in items if int(it.get("qty", 0)) > 0]
    if changed:
        db.db.carts.update_one(
            {"_id": buyer_id}, {"$set": {"items": items, "updated_at": biz_now()}}, session=session
        )


def _pay_tx(actor, order_id: str, session) -> dict:
    order = db.db.orders.find_one({"_id": order_id}, session=session)
    if order["pay_status"] == "paid":
        return {"idempotent": True, "sku_ids": []}
    if order["status"] != "pending_payment":
        raise BizError(409, "ORDER_NOT_PAYABLE", "订单已关闭或状态已变化，无法继续支付", {"status": order["status"]})
    lines = list(db.db.order_lines.find({"order_id": order_id}, session=session).sort("seq", 1))
    if not lines:
        raise BizError(409, "ORDER_EMPTY", "订单没有可支付的订单行")

    now = biz_now()
    pay_date = biz_date_of(now)
    failures: list[dict] = []
    deducted: list[dict] = []

    for line in lines:
        if line["fulfill_status"] != "pending_payment":
            continue
        sku = db.db.skus.find_one_and_update(
            {"_id": line["sku_id"], "status": "on_sale", "stock": {"$gte": line["qty"]}},
            {"$inc": {"stock": -line["qty"], "sold_count": line["qty"]}, "$set": {"updated_at": now}},
            session=session,
            return_document=ReturnDocument.AFTER,
        )
        if not sku:
            cur = db.db.skus.find_one({"_id": line["sku_id"]}, session=session) or {}
            if cur.get("status") != "on_sale":
                code = "SKU_UNAVAILABLE"
                msg = f"店铺「{line['store_name']}」的「{line['name_snapshot']}（{line['attrs_text']}）」已下架或不可售"
            else:
                code = "SOLD_OUT"
                msg = (
                    f"店铺「{line['store_name']}」的「{line['name_snapshot']}（{line['attrs_text']}）」"
                    f"可售量不足：需要 {line['qty']} 件，仅剩 {int(cur.get('stock', 0))} 件"
                )
            failures.append(
                {
                    "line_id": line["_id"],
                    "sku_id": line["sku_id"],
                    "store_id": line["store_id"],
                    "store_name": line["store_name"],
                    "name": line["name_snapshot"],
                    "attrs_text": line["attrs_text"],
                    "requested_qty": line["qty"],
                    "available_qty": int(cur.get("stock", 0)),
                    "code": code,
                    "message": msg,
                }
            )
            continue
        # 销售扣减台账：幂等键 sale:{line_id}
        if not db.db.stock_movements.find_one({"idem_key": f"sale:{line['_id']}"}, session=session):
            stock.record_movement(
                session,
                sku_id=line["sku_id"],
                store_id=line["store_id"],
                mv_type="sale",
                qty=-int(line["qty"]),
                ref_order_id=order_id,
                ref_line_id=line["_id"],
                note="支付成功，扣减可售量",
                operator=actor,
                idem_key=f"sale:{line['_id']}",
                at=now,
            )
        deducted.append(line)

    if failures:
        # 单机 MongoDB（无事务）模式：补偿回滚已扣减的行，保证“整笔失败不留部分扣减”
        if session is None:
            for prev in reversed(deducted):
                db.db.skus.update_one(
                    {"_id": prev["sku_id"]}, {"$inc": {"stock": prev["qty"], "sold_count": -prev["qty"]}}
                )
                db.db.stock_movements.delete_one({"idem_key": f"sale:{prev['_id']}"})
        raise _StockFail(failures)

    try:
        # 1) 主单先以条件更新“占位”：未支付 → 已支付
        r = db.db.orders.update_one(
            {"_id": order_id, "pay_status": {"$ne": "paid"}, "status": "pending_payment"},
            {
                "$set": {
                    "status": "paid",
                    "pay_status": "paid",
                    "pay_time": now,
                    "pay_date": pay_date,
                    "last_pay_error": None,
                },
                "$unset": {"last_pay_attempt_at": ""},
            },
            session=session,
        )
        if r.modified_count == 0:
            cur = db.db.orders.find_one({"_id": order_id}, session=session)
            if cur and cur.get("pay_status") == "paid":
                raise BizError(409, "PAYMENT_CONFLICT_RETRY", "订单已被支付，请刷新订单查看支付结果")
            raise BizError(409, "ORDER_STATE_CHANGED", "订单状态已变化，请刷新后重试")

        # 2) 订单行、子单推进为待交付，生成取货凭证码
        for line in lines:
            db.db.order_lines.update_one(
                {"_id": line["_id"], "fulfill_status": "pending_payment"},
                {"$set": {"fulfill_status": "pending_delivery", "pay_time": now, "pay_date": pay_date}},
                session=session,
            )

        subs = list(db.db.sub_orders.find({"order_id": order_id}, session=session))
        for sub in subs:
            code = f"{random.randint(0, 999999):06d}"
            db.db.sub_orders.update_one(
                {"_id": sub["_id"]},
                {
                    "$set": {
                        "fulfill_status": "pending_delivery",
                        "pickup_code": code,
                        "pay_time": now,
                        "pay_date": pay_date,
                    },
                    "$inc": {"version": 1},
                },
                session=session,
            )

        # 3) 支付记录（模拟网关，本次为成功）
        pay_id = new_id("PAY")
        db.db.payments.insert_one(
            {
                "_id": pay_id,
                "order_id": order_id,
                "buyer_id": actor.user_id,
                "amount": order["paid_amount"],
                "status": "success",
                "channel": "mock",
                "note": "模拟支付成功",
                "created_at": now,
                "biz_date": pay_date,
            },
            session=session,
        )

        # 4) 变更历史
        audit.log(
            "order",
            order_id,
            "pay_success",
            actor=actor,
            from_status="pending_payment",
            to_status="paid",
            extra={"amount": order["paid_amount"], "payment_id": pay_id, "pay_date": pay_date},
            at=now,
            session=session,
        )
        for line in lines:
            audit.log(
                "order_line",
                line["_id"],
                "pay",
                actor=actor,
                from_status="pending_payment",
                to_status="pending_delivery",
                at=now,
                session=session,
            )

        # 5) 通知：商家按店铺、买家按用户
        for sub in subs:
            notify.notify(
                title="新订单待交付",
                body=f"订单 {order_id} 已支付，本店分摊实收 ¥{int(sub['paid_amount']) / 100:.2f}，请及时备货并安排交付。",
                kind="order",
                link=f"#/m/orders/{sub['_id']}",
                store_ids=[sub["store_id"]],
                ref_type="order",
                ref_id=order_id,
                session=session,
            )
        notify.notify(
            title="支付成功",
            body=f"订单 {order_id} 实付 ¥{int(order['paid_amount']) / 100:.2f}，商家正在备货，可在订单详情查看取货凭证。",
            kind="order",
            link=f"#/orders/{order_id}",
            user_ids=[actor.user_id],
            ref_type="order",
            ref_id=order_id,
            session=session,
        )

        # 6) 已结算商品从购物车扣减（未勾选/无效商品保留）
        _deduct_cart(session, actor.user_id, [(l["sku_id"], int(l["qty"])) for l in lines])
        return {"idempotent": False, "sku_ids": [l["sku_id"] for l in lines]}
    except Exception:
        if session is None:
            for prev in reversed(deducted):
                db.db.skus.update_one(
                    {"_id": prev["sku_id"]}, {"$inc": {"stock": prev["qty"], "sold_count": -prev["qty"]}}
                )
                db.db.stock_movements.delete_one({"idem_key": f"sale:{prev['_id']}"})
        raise


def _close_order_after_stock_failure(order_id: str, failures: list[dict], actor) -> None:
    now = biz_now()
    order = db.db.orders.find_one({"_id": order_id})
    if not order or order["status"] != "pending_payment":
        return
    detail = "；".join(f["message"] for f in failures)[:500]
    r = db.db.orders.update_one(
        {"_id": order_id, "status": "pending_payment"},
        {
            "$set": {
                "status": "closed",
                "pay_status": "failed",
                "close_reason": "stock_unavailable",
                "close_reason_detail": detail,
                "closed_at": now,
                "net_amount": 0,
            }
        },
    )
    if r.modified_count == 0:
        return
    db.db.order_lines.update_many(
        {"order_id": order_id, "fulfill_status": "pending_payment"}, {"$set": {"fulfill_status": "closed"}}
    )
    db.db.sub_orders.update_many(
        {"order_id": order_id, "fulfill_status": "pending_payment"}, {"$set": {"fulfill_status": "closed"}}
    )
    db.db.payments.insert_one(
        {
            "_id": new_id("PAY"),
            "order_id": order_id,
            "buyer_id": actor.user_id,
            "amount": order["paid_amount"],
            "status": "failed",
            "channel": "mock",
            "reason": "stock_unavailable",
            "failures": failures,
            "created_at": now,
            "biz_date": biz_date_of(now),
        }
    )
    audit.log(
        "order",
        order_id,
        "pay_failed_stock",
        actor=actor,
        from_status="pending_payment",
        to_status="closed",
        reason="商品可售量不足，整笔支付失败，未扣减库存",
        extra={"failures": failures},
        at=now,
    )
    notify.notify(
        title="支付失败（库存不足）",
        body=f"订单 {order_id} 中部分商品可售量不足，整笔交易已关闭，未产生扣款，也未扣减任何库存。请重新选购。",
        kind="warn",
        link="#/cart",
        user_ids=[actor.user_id],
        ref_type="order",
        ref_id=order_id,
    )


def pay_order(actor, order_id: str, simulate_pay: str = "success") -> dict:
    order = db.db.orders.find_one({"_id": order_id})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
    if order["buyer_id"] != actor.user_id:
        raise BizError(403, "FORBIDDEN", "只能支付本人的订单")
    if order["pay_status"] == "paid":
        return {"order_id": order_id, "idempotent": True, "message": "订单已支付成功，返回原支付结果，未重复扣款"}
    if order["status"] != "pending_payment":
        raise BizError(409, "ORDER_NOT_PAYABLE", "订单已关闭，无法继续支付", {"status": order["status"]})
    if simulate_pay not in ("success", "fail"):
        raise BizError(400, "INVALID_PAY_SIMULATION", "simulate_pay 仅支持 success 或 fail")

    if simulate_pay == "fail":
        now = biz_now()
        db.db.payments.insert_one(
            {
                "_id": new_id("PAY"),
                "order_id": order_id,
                "buyer_id": actor.user_id,
                "amount": order["paid_amount"],
                "status": "failed",
                "channel": "mock",
                "reason": "gateway_declined",
                "note": "模拟支付失败（网关拒绝）",
                "created_at": now,
                "biz_date": biz_date_of(now),
            }
        )
        db.db.orders.update_one(
            {"_id": order_id, "pay_status": {"$ne": "paid"}, "status": "pending_payment"},
            {"$set": {"pay_status": "failed", "last_pay_error": "模拟支付失败（网关拒绝）", "last_pay_attempt_at": now}},
        )
        audit.log(
            "order",
            order_id,
            "pay_failed",
            actor=actor,
            from_status="pending_payment",
            to_status="pending_payment",
            reason="模拟支付失败：网关拒绝",
            extra={"amount": order["paid_amount"]},
            at=now,
        )
        raise BizError(
            402,
            "PAYMENT_FAILED",
            "模拟支付失败：未产生扣款，库存未变动，订单仍为待付款，可重新发起支付",
            {"order_id": order_id},
        )

    try:
        res = run_tx(lambda s: _pay_tx(actor, order_id, s))
    except _StockFail as exc:
        _close_order_after_stock_failure(order_id, exc.failures, actor)
        raise BizError(
            409,
            "STOCK_UNAVAILABLE",
            "商品可售量不足，整笔支付失败：未扣款，且未扣减任何一行库存",
            {"order_id": order_id, "failures": exc.failures},
        )
    if res.get("sku_ids"):
        stock.invalidate_stock(res["sku_ids"])
    return {
        "order_id": order_id,
        "idempotent": bool(res.get("idempotent")),
        "message": "订单已支付成功（原支付结果）" if res.get("idempotent") else "支付成功",
    }


def close_order(actor, order_id: str) -> dict:
    """买家放弃支付：关闭待付款交易。不退款、不回补未扣库存。"""
    order = db.db.orders.find_one({"_id": order_id})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
    if order["buyer_id"] != actor.user_id:
        raise BizError(403, "FORBIDDEN", "只能关闭本人的订单")
    if order["pay_status"] == "paid":
        raise BizError(409, "ALREADY_PAID", "订单已支付，不能关闭；如不需要商品，请申请售后或联系商家")
    if order["status"] == "closed":
        return {"order_id": order_id, "already": True, "message": "订单已关闭"}

    def _tx(session):
        now = biz_now()
        r = db.db.orders.update_one(
            {"_id": order_id, "status": "pending_payment"},
            {"$set": {"status": "closed", "pay_status": "closed", "close_reason": "buyer_closed", "closed_at": now, "net_amount": 0}},
            session=session,
        )
        if r.modified_count == 0:
            cur = db.db.orders.find_one({"_id": order_id}, session=session)
            if cur and cur["status"] == "closed":
                return {"already": True}
            raise BizError(409, "ORDER_STATE_CHANGED", "订单状态已变化（可能已支付），请刷新后查看")
        db.db.order_lines.update_many(
            {"order_id": order_id, "fulfill_status": "pending_payment"}, {"$set": {"fulfill_status": "closed"}}, session=session
        )
        db.db.sub_orders.update_many(
            {"order_id": order_id, "fulfill_status": "pending_payment"}, {"$set": {"fulfill_status": "closed"}}, session=session
        )
        audit.log(
            "order",
            order_id,
            "close_by_buyer",
            actor=actor,
            from_status="pending_payment",
            to_status="closed",
            reason="买家放弃支付，关闭待付款交易；不退款，不回补未扣库存",
            at=now,
            session=session,
        )
        return {"already": False}

    res = run_tx(_tx)
    return {"order_id": order_id, "already": bool(res.get("already")), "message": "订单已关闭"}


def confirm_order(actor, order_id: str) -> dict:
    """买家确认完成：已交付的订单行 → 已完成。"""
    order = db.db.orders.find_one({"_id": order_id})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
    if order["buyer_id"] != actor.user_id:
        raise BizError(403, "FORBIDDEN", "只能操作本人的订单")

    def _tx(session):
        lines = list(
            db.db.order_lines.find({"order_id": order_id, "fulfill_status": "delivered"}, session=session)
        )
        if not lines:
            raise BizError(409, "NOTHING_TO_CONFIRM", "没有可确认完成的已交付订单行")
        now = biz_now()
        for line in lines:
            db.db.order_lines.update_one(
                {"_id": line["_id"], "fulfill_status": "delivered"},
                {"$set": {"fulfill_status": "completed", "completed_at": now}},
                session=session,
            )
            audit.log("order_line", line["_id"], "confirm_complete", actor=actor, from_status="delivered", to_status="completed", at=now, session=session)
        for sub_id in {l["sub_id"] for l in lines}:
            recompute_sub(session, sub_id)
        return {"count": len(lines)}

    res = run_tx(_tx)
    return {"order_id": order_id, "confirmed_lines": res["count"], "message": "已确认完成，感谢使用"}


# ---------------------------------------------------------------------------
# 交付核销（A-FR05）
# ---------------------------------------------------------------------------
def _slim_line(l: dict) -> dict:
    return {
        "line_id": l["_id"],
        "seq": l.get("seq"),
        "name": l.get("name_snapshot"),
        "attrs_text": l.get("attrs_text"),
        "sku_id": l.get("sku_id"),
        "qty": l.get("qty"),
        "unit_price": l.get("unit_price"),
        "paid_amount": l.get("paid_amount"),
        "fulfill_status": l.get("fulfill_status"),
        "fulfill_status_label": LINE_LABELS.get(l.get("fulfill_status"), l.get("fulfill_status")),
        "after_sale_status": l.get("after_sale_status"),
        "after_sale_status_label": AFTER_SALE_LABELS.get(l.get("after_sale_status")) if l.get("after_sale_status") else None,
        "cancel_reason": l.get("cancel_reason"),
        "cancelled_at": l.get("cancelled_at"),
        "delivered_at": l.get("delivered_at"),
        "delivered_by_name": l.get("delivered_by_name"),
    }


def _sub_public(sub: dict, lines: list[dict]) -> dict:
    return {
        "_id": sub["_id"],
        "sub_id": sub["_id"],
        "order_id": sub["order_id"],
        "store_id": sub["store_id"],
        "store_name": sub["store_name"],
        "buyer_id": sub.get("buyer_id"),
        "buyer_name": sub.get("buyer_name"),
        "campus": sub.get("campus"),
        "delivery_mode": sub.get("delivery_mode"),
        "delivery_mode_label": DELIVERY_LABELS.get(sub.get("delivery_mode"), sub.get("delivery_mode")),
        "pickup_point": sub.get("pickup_point"),
        "fulfill_status": sub.get("fulfill_status"),
        "fulfill_status_label": SUB_LABELS.get(sub.get("fulfill_status"), sub.get("fulfill_status")),
        "paid_amount": sub.get("paid_amount"),
        "line_count": sub.get("line_count"),
        "version": sub.get("version"),
        "pay_time": sub.get("pay_time"),
        "pay_date": sub.get("pay_date"),
        "delivered_at": sub.get("delivered_at"),
        "delivered_by_name": sub.get("delivered_by_name"),
        "created_at": sub.get("created_at"),
        "lines": [_slim_line(l) for l in lines],
    }


def _deliverable_payload(sub: dict, lines: list[dict]) -> dict:
    pending = [l for l in lines if l["fulfill_status"] == "pending_delivery"]
    cancelled = [l for l in lines if l["fulfill_status"] == "cancelled"]
    delivered = [l for l in lines if l["fulfill_status"] in ("delivered", "completed")]
    notice = None
    if cancelled and pending:
        notice = f"清单已变化：有 {len(cancelled)} 行在备货期间被取消，请仅就剩余的 {len(pending)} 行确认交付。"
    elif cancelled and not pending and not delivered:
        notice = "该子单的订单行已全部取消，无可交付商品。"
    return {
        "sub_id": sub["_id"],
        "order_id": sub["order_id"],
        "store_id": sub["store_id"],
        "store_name": sub["store_name"],
        "buyer_name": sub.get("buyer_name"),
        "delivery_mode": sub.get("delivery_mode"),
        "delivery_mode_label": DELIVERY_LABELS.get(sub.get("delivery_mode"), sub.get("delivery_mode")),
        "pickup_point": sub.get("pickup_point"),
        "fulfill_status": sub.get("fulfill_status"),
        "fulfill_status_label": SUB_LABELS.get(sub.get("fulfill_status"), sub.get("fulfill_status")),
        "pickup_code_required": sub.get("delivery_mode") == "pickup",
        "checklist_version": int(sub.get("version", 1)),
        "paid_amount": sub.get("paid_amount"),
        "pending_lines": [_slim_line(l) for l in pending],
        "cancelled_lines": [_slim_line(l) for l in cancelled],
        "delivered_lines": [_slim_line(l) for l in delivered],
        "notice": notice,
        "pay_time": sub.get("pay_time"),
        "delivered_at": sub.get("delivered_at"),
    }


def deliverable(actor, sub_id: str) -> dict:
    sub = db.db.sub_orders.find_one({"_id": sub_id})
    if not sub:
        raise BizError(404, "SUB_NOT_FOUND", "子单不存在")
    if sub["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能处理本店子单")
    lines = list(db.db.order_lines.find({"sub_id": sub_id}).sort("seq", 1))
    payload = _deliverable_payload(sub, lines)
    tooltip = None
    if sub.get("delivery_mode") == "pickup" and sub["fulfill_status"] in ("pending_delivery", "delivered"):
        tooltip = "自提交付须输入买家订单中出示的 6 位取货凭证码"
    payload["pickup_note"] = tooltip
    return payload


def deliver_suborder(actor, sub_id: str, line_ids: list[str], pickup_code: str | None, checklist_version: int, note: str | None = None) -> dict:
    if not isinstance(line_ids, list) or not line_ids:
        raise BizError(400, "LINE_IDS_REQUIRED", "请选择要交付的订单行")
    if checklist_version is None:
        raise BizError(400, "CHECKLIST_VERSION_REQUIRED", "缺少清单版本号，请刷新交付清单后重试")
    try:
        checklist_version = int(checklist_version)
    except (TypeError, ValueError):
        raise BizError(400, "CHECKLIST_VERSION_REQUIRED", "清单版本号格式不正确")

    def _tx(session) -> dict:
        sub = db.db.sub_orders.find_one({"_id": sub_id}, session=session)
        if not sub:
            raise BizError(404, "SUB_NOT_FOUND", "子单不存在")
        if sub["store_id"] != actor.store_id:
            raise BizError(403, "FORBIDDEN_STORE", "只能处理本店子单")
        lines = list(db.db.order_lines.find({"sub_id": sub_id}, session=session).sort("seq", 1))

        if sub["fulfill_status"] == "delivered":
            d = db.db.deliveries.find_one({"sub_id": sub_id}, sort=[("at", -1)], session=session)
            return {"already": True, "delivery_id": d["_id"] if d else None}
        if sub["fulfill_status"] in ("cancelled", "closed"):
            # 旧页面（清单版本已过期）提交：优先告知“清单已变化”，并附最新清单
            if checklist_version != int(sub.get("version", 1)):
                raise BizError(
                    409,
                    "CHECKLIST_CHANGED",
                    "交付清单已发生变化（相关订单行已取消或缺货撤销），请核对最新清单后再操作",
                    {"deliverable": _deliverable_payload(sub, lines)},
                )
            raise BizError(
                409,
                "SUB_NOT_DELIVERABLE",
                "该子单已取消或已关闭，无可交付商品",
                {"fulfill_status": sub["fulfill_status"], "deliverable": _deliverable_payload(sub, lines)},
            )

        pending = [l for l in lines if l["fulfill_status"] == "pending_delivery"]
        if not pending:
            d = db.db.deliveries.find_one({"sub_id": sub_id}, sort=[("at", -1)], session=session)
            if d:
                return {"already": True, "delivery_id": d["_id"]}
            raise BizError(409, "NOTHING_TO_DELIVER", "该子单没有待交付的订单行", {"deliverable": _deliverable_payload(sub, lines)})

        if sub.get("delivery_mode") == "pickup":
            if not pickup_code or str(pickup_code).strip() != str(sub.get("pickup_code") or ""):
                raise BizError(403, "PICKUP_CODE_INVALID", "取货凭证不符，无法交付；请核对买家出示的取货凭证")

        # 交接前重新核对清单：版本不一致说明清单已变化，必须刷新确认剩余项目
        if checklist_version != int(sub.get("version", 1)):
            raise BizError(
                409,
                "CHECKLIST_CHANGED",
                "交付清单已发生变化（可能有一行已取消、已交付或已退款），请核对最新清单并确认剩余项目后再交付",
                {"deliverable": _deliverable_payload(sub, lines)},
            )

        pending_ids = {l["_id"] for l in pending}
        bad = []
        for lid in line_ids:
            if lid not in pending_ids:
                line = next((l for l in lines if l["_id"] == lid), None)
                bad.append({"line_id": lid, "exists": bool(line), "fulfill_status": line["fulfill_status"] if line else None})
        if bad:
            statuses = {b["fulfill_status"] for b in bad}
            if "cancelled" in statuses:
                code, msg = "LINE_CANCELLED", "所选订单行已取消（退款已完成），不能交付；请刷新清单后确认剩余项目"
            elif statuses & {"delivered", "completed"}:
                code, msg = "LINE_ALREADY_DELIVERED", "所选订单行已交付，无需重复交付"
            else:
                code, msg = "LINE_NOT_DELIVERABLE", "所选订单行当前不可交付，请刷新清单后重试"
            raise BizError(409, code, msg, {"bad_lines": bad, "deliverable": _deliverable_payload(sub, lines)})

        now = biz_now()
        for lid in line_ids:
            r = db.db.order_lines.update_one(
                {"_id": lid, "fulfill_status": "pending_delivery"},
                {"$set": {"fulfill_status": "delivered", "delivered_at": now, "delivered_by": actor.user_id, "delivered_by_name": actor.name}},
                session=session,
            )
            if r.modified_count == 0:
                cur = db.db.order_lines.find_one({"_id": lid}, session=session)
                fresh_sub = db.db.sub_orders.find_one({"_id": sub_id}, session=session)
                fresh_lines = list(db.db.order_lines.find({"sub_id": sub_id}, session=session).sort("seq", 1))
                raise BizError(
                    409,
                    "LINE_STATE_CHANGED",
                    "订单行状态已被其他操作更新，请核对最新清单后重试",
                    {"line_status": cur["fulfill_status"] if cur else None, "deliverable": _deliverable_payload(fresh_sub, fresh_lines)},
                )

        delivered = [l for l in pending if l["_id"] in set(line_ids)]
        delivery_id = new_id("DL")
        db.db.deliveries.insert_one(
            {
                "_id": delivery_id,
                "sub_id": sub_id,
                "order_id": sub["order_id"],
                "store_id": sub["store_id"],
                "store_name": sub["store_name"],
                "buyer_id": sub["buyer_id"],
                "mode": sub.get("delivery_mode"),
                "pickup_verified": sub.get("delivery_mode") == "pickup",
                "pickup_point": sub.get("pickup_point"),
                "line_ids": list(line_ids),
                "lines": [
                    {"line_id": l["_id"], "name": l["name_snapshot"], "attrs_text": l.get("attrs_text"), "qty": l["qty"]}
                    for l in delivered
                ],
                "operator_id": actor.user_id,
                "operator_name": actor.name,
                "role": actor.role,
                "at": now,
                "biz_date": biz_date_of(now),
                "note": (note or "").strip() or None,
                "checklist_version": int(sub.get("version", 1)),
            },
            session=session,
        )

        remaining = [l for l in lines if l["fulfill_status"] == "pending_delivery" and l["_id"] not in set(line_ids)]
        new_status = "delivered" if not remaining else "pending_delivery"
        set_fields: dict[str, Any] = {"fulfill_status": new_status}
        if new_status == "delivered":
            set_fields.update({"delivered_at": now, "delivered_by": actor.user_id, "delivered_by_name": actor.name})
            # 未交付的已取消行保持已取消；子单交付完成
        db.db.sub_orders.update_one(
            {"_id": sub_id}, {"$set": set_fields, "$inc": {"version": 1}}, session=session
        )

        for l in delivered:
            audit.log(
                "order_line", l["_id"], "deliver", actor=actor, from_status="pending_delivery", to_status="delivered",
                extra={"delivery_id": delivery_id, "sub_id": sub_id}, at=now, session=session,
            )
        audit.log(
            "sub_order", sub_id, "deliver", actor=actor, from_status=sub["fulfill_status"], to_status=new_status,
            extra={"delivery_id": delivery_id, "line_ids": list(line_ids)}, at=now, session=session,
        )
        notify.notify(
            title="订单已交付",
            body=f"店铺「{sub['store_name']}」已交付订单 {sub['order_id']} 中的 {len(delivered)} 件商品，可在订单详情查看交付记录。",
            kind="order",
            link=f"#/orders/{sub['order_id']}",
            user_ids=[sub["buyer_id"]],
            ref_type="order",
            ref_id=sub["order_id"],
            session=session,
        )
        return {"already": False, "delivery_id": delivery_id}

    res = run_tx(_tx)
    delivery = db.db.deliveries.find_one({"_id": res["delivery_id"]}) if res.get("delivery_id") else None
    sub = db.db.sub_orders.find_one({"_id": sub_id})
    lines = list(db.db.order_lines.find({"sub_id": sub_id}).sort("seq", 1))
    return {
        "already": bool(res.get("already")),
        "delivery": delivery,
        "deliverable": _deliverable_payload(sub, lines),
        "message": "该子单已完成交付（重复核销不增加交付数）" if res.get("already") else "交付成功，已记录经办人与时间",
    }


# ---------------------------------------------------------------------------
# 缺货撤销（A-FR06）
# ---------------------------------------------------------------------------
def _already_delivered_error(line: dict, session=None):
    as_doc = db.db.after_sales.find_one(
        {"line_id": line["_id"]}, {"_id": 1, "status": 1, "refund_amount": 1}, session=session
    )
    return BizError(
        409,
        "ALREADY_DELIVERED",
        "该订单行已交付，不能按未发货缺货状态撤销；请引导买家提交售后申请（主单净额不变）",
        {
            "next_action": "after_sale",
            "line_id": line["_id"],
            "order_id": line["order_id"],
            "after_sale_id": as_doc["_id"] if as_doc else None,
            "after_sale_status": as_doc["status"] if as_doc else None,
        },
    )


def _cancel_line_tx(actor, line_id: str, reason: str, simulate_refund_fail: bool, session) -> dict:
    line = db.db.order_lines.find_one({"_id": line_id}, session=session)
    if not line:
        raise BizError(404, "LINE_NOT_FOUND", "订单行不存在")
    if line["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能处理本店的订单行")

    if line["fulfill_status"] == "cancelled":
        refund = db.db.refunds.find_one({"line_id": line_id}, session=session)
        return {"already": True, "line_id": line_id, "order_id": line["order_id"], "refund": refund, "sku_id": None}

    if line["fulfill_status"] in ("delivered", "completed"):
        raise _already_delivered_error(line, session)
    if line["fulfill_status"] != "pending_delivery":
        label = LINE_LABELS.get(line["fulfill_status"], line["fulfill_status"])
        raise BizError(409, "LINE_NOT_CANCELLABLE", f"当前订单行状态为「{label}」，不能按缺货撤销", {"fulfill_status": line["fulfill_status"]})

    now = biz_now()
    refund_status = "failed" if simulate_refund_fail else "success"
    r = db.db.order_lines.update_one(
        {"_id": line_id, "fulfill_status": "pending_delivery"},
        {
            "$set": {
                "fulfill_status": "cancelled",
                "cancelled_at": now,
                "cancel_reason": reason,
                "cancelled_by": actor.user_id,
                "cancelled_by_name": actor.name,
                "refund_status": refund_status,
            }
        },
        session=session,
    )
    if r.modified_count == 0:
        cur = db.db.order_lines.find_one({"_id": line_id}, session=session)
        if cur and cur["fulfill_status"] in ("delivered", "completed"):
            raise _already_delivered_error(cur, session)
        raise BizError(
            409,
            "LINE_STATE_CHANGED",
            "订单行状态已被其他操作更新，请刷新后查看最新状态",
            {"fulfill_status": cur["fulfill_status"] if cur else None},
        )

    # 回补库存：撤回销售扣减（幂等键 restock_cancel:{line_id}，重复操作不会二次回补）
    mv = db.db.stock_movements.find_one({"idem_key": f"restock_cancel:{line_id}"}, session=session)
    if not mv:
        db.db.skus.update_one(
            {"_id": line["sku_id"]}, {"$inc": {"stock": int(line["qty"])}, "$set": {"updated_at": now}}, session=session
        )
        stock.record_movement(
            session,
            sku_id=line["sku_id"],
            store_id=line["store_id"],
            mv_type="restock_cancel",
            qty=int(line["qty"]),
            ref_order_id=line["order_id"],
            ref_line_id=line_id,
            note=f"缺货撤销，回补可售量：{reason}",
            operator=actor,
            idem_key=f"restock_cancel:{line_id}",
            at=now,
        )

    # 退款记录：同一订单行至多一条（唯一索引 line_id），重复操作返回原结果
    refund = db.db.refunds.find_one({"line_id": line_id}, session=session)
    if not refund:
        refund = {
            "_id": new_id("R"),
            "order_id": line["order_id"],
            "line_id": line_id,
            "sub_id": line["sub_id"],
            "store_id": line["store_id"],
            "store_name": line["store_name"],
            "buyer_id": line["buyer_id"],
            "buyer_name": line.get("buyer_name"),
            "amount": int(line["paid_amount"]),
            "kind": "cancel",
            "status": refund_status,
            "after_sale_id": None,
            "reason": reason,
            "idem_key": f"cancel:{line_id}",
            "attempt": 1,
            "created_at": now,
            "biz_date": biz_date_of(now),
            "pay_date": line.get("pay_date"),
            "operator_id": actor.user_id,
            "operator_name": actor.name,
            "note": "模拟退款失败：未冲减净额，可重试" if simulate_refund_fail else "缺货撤销：按该行实付金额原路退回",
        }
        db.db.refunds.insert_one(refund, session=session)
    refund_ok = refund["status"] == "success"

    db.db.order_lines.update_one(
        {"_id": line_id},
        {
            "$set": {
                "refund_id": refund["_id"],
                "refunded_amount": int(line["paid_amount"]) if refund_ok else 0,
                "refund_status": "refunded" if refund_ok else "failed",
            }
        },
        session=session,
    )

    sub_status = recompute_sub(session, line["sub_id"])
    order_state = recalc_order_refund_state(session, line["order_id"], now)

    audit.log(
        "order_line", line_id, "cancel_out_of_stock", actor=actor, from_status="pending_delivery", to_status="cancelled",
        reason=reason, extra={"refund_id": refund["_id"], "refund_amount": int(line["paid_amount"]), "refund_status": refund["status"], "restock_qty": int(line["qty"])},
        at=now, session=session,
    )
    audit.log(
        "refund", refund["_id"], "create", actor=actor, to_status=refund["status"],
        extra={"order_id": line["order_id"], "line_id": line_id, "amount": int(line["paid_amount"]), "kind": "cancel"}, at=now, session=session,
    )
    audit.log(
        "order", line["order_id"], "refund_applied", actor=actor, to_status=order_state["status"],
        extra={"refunded_total": order_state["refunded_total"], "net_amount": order_state["net_amount"]}, at=now, session=session,
    )
    notify.notify(
        title="商家缺货撤销与退款" if refund_ok else "商家缺货撤销（退款处理中）",
        body=(
            f"店铺「{line['store_name']}」因「{reason}」取消了订单 {line['order_id']} 中的「{line['name_snapshot']}（{line['attrs_text']}）」"
            f"，按原实付退款 ¥{int(line['paid_amount']) / 100:.2f}。主单实收 ¥{order_state['paid_amount'] / 100:.2f}，"
            f"已退 ¥{order_state['refunded_total'] / 100:.2f}，净额 ¥{order_state['net_amount'] / 100:.2f}。"
            + ("" if refund_ok else "（模拟退款失败，商家将重试退款，期间净额暂不冲减）")
        ),
        kind="refund",
        link=f"#/orders/{line['order_id']}",
        user_ids=[line["buyer_id"]],
        ref_type="order",
        ref_id=line["order_id"],
        session=session,
    )
    return {
        "already": False,
        "line_id": line_id,
        "order_id": line["order_id"],
        "refund": refund,
        "sku_id": line["sku_id"],
        "sub_status": sub_status,
        "order": order_state,
    }


def cancel_line(actor, line_id: str, reason: str, simulate_refund_fail: bool = False) -> dict:
    reason = (reason or "").strip()
    if len(reason) < 2:
        raise BizError(400, "REASON_REQUIRED", "请填写缺货撤销原因（至少 2 个字）")
    pre = db.db.order_lines.find_one({"_id": line_id})
    if not pre:
        raise BizError(404, "LINE_NOT_FOUND", "订单行不存在")
    if pre["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能处理本店的订单行")
    res = run_tx(lambda s: _cancel_line_tx(actor, line_id, reason, bool(simulate_refund_fail), s))
    if res.get("sku_id"):
        stock.invalidate_stock([res["sku_id"]])
    res["message"] = (
        "该订单行此前已撤销，返回原退款结果，未产生第二笔退款"
        if res.get("already")
        else ("缺货撤销成功（模拟退款失败，可稍后重试退款）" if simulate_refund_fail else "缺货撤销成功，已按该行实付金额退款并回补库存")
    )
    return res


# ---------------------------------------------------------------------------
# 订单详情与列表视图（按角色裁剪字段）
# ---------------------------------------------------------------------------
def _line_public(l: dict) -> dict:
    d = {
        "line_id": l["_id"],
        "order_id": l["order_id"],
        "sub_id": l["sub_id"],
        "seq": l.get("seq"),
        "store_id": l["store_id"],
        "store_name": l["store_name"],
        "sku_id": l["sku_id"],
        "name": l.get("name_snapshot"),
        "name_snapshot": l.get("name_snapshot"),
        "attrs_text": l.get("attrs_text"),
        "category": l.get("category"),
        "image_media_id": l.get("image_media_id"),
        "unit_price": l.get("unit_price"),
        "qty": l.get("qty"),
        "original_amount": l.get("original_amount"),
        "discount_share": l.get("discount_share"),
        "paid_amount": l.get("paid_amount"),
        "fulfill_status": l.get("fulfill_status"),
        "fulfill_status_label": LINE_LABELS.get(l.get("fulfill_status"), l.get("fulfill_status")),
        "after_sale_id": l.get("after_sale_id"),
        "after_sale_status": l.get("after_sale_status"),
        "after_sale_status_label": AFTER_SALE_LABELS.get(l.get("after_sale_status")) if l.get("after_sale_status") else None,
        "refunded_amount": l.get("refunded_amount", 0),
        "refund_status": l.get("refund_status"),
        "refund_id": l.get("refund_id"),
        "cancel_reason": l.get("cancel_reason"),
        "cancelled_at": l.get("cancelled_at"),
        "cancelled_by_name": l.get("cancelled_by_name"),
        "delivered_at": l.get("delivered_at"),
        "delivered_by_name": l.get("delivered_by_name"),
        "pay_time": l.get("pay_time"),
        "created_at": l.get("created_at"),
    }
    return d


def _refund_public(r: dict) -> dict:
    return {
        "refund_id": r["_id"],
        "order_id": r["order_id"],
        "line_id": r["line_id"],
        "sub_id": r.get("sub_id"),
        "store_id": r["store_id"],
        "store_name": r.get("store_name"),
        "buyer_id": r.get("buyer_id"),
        "buyer_name": r.get("buyer_name"),
        "amount": r.get("amount"),
        "kind": r.get("kind"),
        "kind_label": REFUND_KIND_LABELS.get(r.get("kind"), r.get("kind")),
        "status": r.get("status"),
        "status_label": REFUND_STATUS_LABELS.get(r.get("status"), r.get("status")),
        "after_sale_id": r.get("after_sale_id"),
        "reason": r.get("reason"),
        "note": r.get("note"),
        "attempt": r.get("attempt", 1),
        "created_at": r.get("created_at"),
        "biz_date": r.get("biz_date"),
        "pay_date": r.get("pay_date"),
        "retried_at": r.get("retried_at"),
        "operator_id": r.get("operator_id"),
        "operator_name": r.get("operator_name"),
    }


def _after_sale_public(a: dict) -> dict:
    return {
        "after_sale_id": a["_id"],
        "order_id": a["order_id"],
        "line_id": a["line_id"],
        "sub_id": a.get("sub_id"),
        "store_id": a["store_id"],
        "store_name": a.get("store_name"),
        "buyer_id": a.get("buyer_id"),
        "buyer_name": a.get("buyer_name"),
        "reason": a.get("reason"),
        "evidence_ids": a.get("evidence_ids") or [],
        "status": a.get("status"),
        "status_label": AFTER_SALE_LABELS.get(a.get("status"), a.get("status")),
        "apply_amount": a.get("apply_amount"),
        "refund_amount": a.get("refund_amount"),
        "conclusion": a.get("conclusion"),
        "reject_reason": a.get("reject_reason"),
        "inspection": a.get("inspection"),
        "inspection_note": a.get("inspection_note"),
        "applied_at": a.get("applied_at"),
        "reviewed_at": a.get("reviewed_at"),
        "reviewed_by_name": a.get("reviewed_by_name"),
        "approved_at": a.get("approved_at"),
        "received_at": a.get("received_at"),
        "received_by_name": a.get("received_by_name"),
        "refunded_at": a.get("refunded_at"),
        "buyer_returned_at": a.get("buyer_returned_at"),
        "refund_id": a.get("refund_id"),
        "appeal": a.get("appeal"),
        "review": a.get("review"),
        "history": a.get("history") or [],
        "line_snapshot": a.get("line_snapshot"),
    }


def _timeline_for(order_id: str, line_ids: list[str], sub_ids: list[str], store_id: str | None = None, refund_ids: list[str] | None = None, after_sale_ids: list[str] | None = None) -> list[dict]:
    ors: list[dict] = [
        {"obj_type": "order", "obj_id": order_id},
        {"obj_type": "order_line", "obj_id": {"$in": line_ids}},
        {"obj_type": "sub_order", "obj_id": {"$in": sub_ids}},
    ]
    if refund_ids:
        ors.append({"obj_type": "refund", "obj_id": {"$in": refund_ids}})
    if after_sale_ids:
        ors.append({"obj_type": "after_sale", "obj_id": {"$in": after_sale_ids}})
    logs = list(db.db.audit_logs.find({"$or": ors}).sort("at", 1).limit(200))
    out = []
    for lg in logs:
        if store_id is not None:
            # 商家视图：仅保留本店子单/订单行/本店退款相关的记录，避免泄露其他店铺信息
            if lg["obj_type"] == "order_line":
                continue
            if lg["obj_type"] == "sub_order" and lg["obj_id"] not in sub_ids:
                continue
            if lg["obj_type"] in ("refund", "after_sale") and lg["obj_id"] not in set(refund_ids or []) | set(after_sale_ids or []):
                continue
        out.append(
            {
                "at": lg.get("at"),
                "obj_type": lg.get("obj_type"),
                "obj_id": lg.get("obj_id"),
                "action": lg.get("action"),
                "from_status": lg.get("from_status"),
                "to_status": lg.get("to_status"),
                "operator_name": lg.get("operator_name"),
                "role": lg.get("role"),
                "reason": lg.get("reason"),
                "extra": lg.get("extra") or {},
            }
        )
    return out


def order_detail(order_id: str, actor) -> dict:
    order = db.db.orders.find_one({"_id": order_id})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
    subs = list(db.db.sub_orders.find({"order_id": order_id}).sort("store_id", 1))
    lines = list(db.db.order_lines.find({"order_id": order_id}).sort("seq", 1))
    refunds = list(db.db.refunds.find({"order_id": order_id}).sort("created_at", 1))
    after_sales = list(db.db.after_sales.find({"order_id": order_id}).sort("created_at", 1))
    deliveries = list(db.db.deliveries.find({"order_id": order_id}).sort("at", 1))

    if actor.role == "buyer":
        if order["buyer_id"] != actor.user_id:
            raise BizError(403, "FORBIDDEN", "只能查看本人的订单")
        subs_out = []
        for sub in subs:
            sub_lines = [l for l in lines if l["sub_id"] == sub["_id"]]
            item = _sub_public(sub, sub_lines)
            item["pickup_code"] = sub.get("pickup_code") if (order["pay_status"] == "paid" and sub.get("delivery_mode") == "pickup") else None
            item["deliveries"] = [
                {"delivery_id": d["_id"], "at": d.get("at"), "operator_name": d.get("operator_name"), "line_ids": d.get("line_ids"), "mode": d.get("mode")}
                for d in deliveries if d["sub_id"] == sub["_id"]
            ]
            item["lines"] = [_line_public(l) for l in sub_lines]
            subs_out.append(item)
        refund_total = sum(int(r["amount"]) for r in refunds if r["status"] == "success")
        timeline = _timeline_for(order_id, [l["_id"] for l in lines], [s["_id"] for s in subs], refund_ids=[r["_id"] for r in refunds], after_sale_ids=[a["_id"] for a in after_sales])
        return {
            "view": "buyer",
            "order_id": order["_id"],
            "_id": order["_id"],
            "buyer_id": order["buyer_id"],
            "buyer_name": order.get("buyer_name"),
            "campus": order.get("campus"),
            "status": order.get("status"),
            "status_label": ORDER_LABELS.get(order.get("status"), order.get("status")),
            "pay_status": order.get("pay_status"),
            "pay_status_label": PAY_LABELS.get(order.get("pay_status"), order.get("pay_status")),
            "pay_time": order.get("pay_time"),
            "pay_date": order.get("pay_date"),
            "created_at": order.get("created_at"),
            "closed_at": order.get("closed_at"),
            "close_reason": order.get("close_reason"),
            "close_reason_label": CLOSE_REASON_LABELS.get(order.get("close_reason"), order.get("close_reason")),
            "close_reason_detail": order.get("close_reason_detail"),
            "last_pay_error": order.get("last_pay_error"),
            "promo": order.get("promo"),
            "total_original": order.get("total_original"),
            "discount_total": order.get("discount_total"),
            "paid_amount": order.get("paid_amount"),
            "refunded_total": refund_total,
            "net_amount": int(order.get("paid_amount", 0)) - refund_total,
            "line_count": order.get("line_count"),
            "submit_id": order.get("submit_id"),
            "sub_orders": subs_out,
            "refunds": [_refund_public(r) for r in refunds],
            "after_sales": [_after_sale_public(a) for a in after_sales],
            "timeline": timeline,
            "actions": {
                "can_pay": order["status"] == "pending_payment",
                "can_close": order["status"] == "pending_payment",
                "can_confirm": any(l["fulfill_status"] == "delivered" for l in lines),
            },
        }

    if actor.role == "merchant":
        sid = actor.store_id
        own_subs = [s for s in subs if s["store_id"] == sid]
        if not own_subs:
            raise BizError(403, "FORBIDDEN", "只能查看本店参与的子单")
        own_sub_ids = {s["_id"] for s in own_subs}
        own_lines = [l for l in lines if l["sub_id"] in own_sub_ids]
        own_line_ids = {l["_id"] for l in own_lines}
        own_refunds = [r for r in refunds if r["store_id"] == sid]
        own_after_sales = [a for a in after_sales if a["store_id"] == sid]
        paid_store = sum(int(l["paid_amount"]) for l in own_lines if l["fulfill_status"] not in ("pending_payment", "closed"))
        refunded_store = sum(int(r["amount"]) for r in own_refunds if r["status"] == "success")
        subs_out = []
        for sub in own_subs:
            sub_lines = [l for l in own_lines if l["sub_id"] == sub["_id"]]
            item = _sub_public(sub, sub_lines)
            item.pop("pickup_code", None)
            item["lines"] = [_line_public(l) for l in sub_lines]
            subs_out.append(item)
        timeline = _timeline_for(
            order_id, list(own_line_ids), list(own_sub_ids),
            store_id=sid, refund_ids=[r["_id"] for r in own_refunds], after_sale_ids=[a["_id"] for a in own_after_sales],
        )
        return {
            "view": "merchant",
            "order_id": order["_id"],
            "_id": order["_id"],
            "buyer_name": order.get("buyer_name"),
            "campus": order.get("campus"),
            "status": order.get("status"),
            "status_label": ORDER_LABELS.get(order.get("status"), order.get("status")),
            "pay_time": order.get("pay_time"),
            "pay_date": order.get("pay_date"),
            "created_at": order.get("created_at"),
            "sub_orders": subs_out,
            "store_summary": {
                "store_id": sid,
                "store_name": actor.store_name,
                "paid_amount": paid_store,
                "refunded_amount": refunded_store,
                "net_amount": paid_store - refunded_store,
            },
            "refunds": [_refund_public(r) for r in own_refunds],
            "after_sales": [_after_sale_public(a) for a in own_after_sales],
            "timeline": timeline,
        }

    # 平台运营：只读全量
    subs_out = []
    for sub in subs:
        sub_lines = [l for l in lines if l["sub_id"] == sub["_id"]]
        item = _sub_public(sub, sub_lines)
        item["lines"] = [_line_public(l) for l in sub_lines]
        subs_out.append(item)
    timeline = _timeline_for(order_id, [l["_id"] for l in lines], [s["_id"] for s in subs], refund_ids=[r["_id"] for r in refunds], after_sale_ids=[a["_id"] for a in after_sales])
    return {
        "view": "ops",
        "order_id": order["_id"],
        "_id": order["_id"],
        "buyer_id": order["buyer_id"],
        "buyer_name": order.get("buyer_name"),
        "campus": order.get("campus"),
        "status": order.get("status"),
        "status_label": ORDER_LABELS.get(order.get("status"), order.get("status")),
        "pay_status": order.get("pay_status"),
        "pay_status_label": PAY_LABELS.get(order.get("pay_status"), order.get("pay_status")),
        "pay_time": order.get("pay_time"),
        "pay_date": order.get("pay_date"),
        "created_at": order.get("created_at"),
        "closed_at": order.get("closed_at"),
        "close_reason": order.get("close_reason"),
        "close_reason_label": CLOSE_REASON_LABELS.get(order.get("close_reason"), order.get("close_reason")),
        "last_pay_error": order.get("last_pay_error"),
        "promo": order.get("promo"),
        "total_original": order.get("total_original"),
        "discount_total": order.get("discount_total"),
        "paid_amount": order.get("paid_amount"),
        "refunded_total": sum(int(r["amount"]) for r in refunds if r["status"] == "success"),
        "net_amount": int(order.get("paid_amount", 0)) - sum(int(r["amount"]) for r in refunds if r["status"] == "success"),
        "line_count": order.get("line_count"),
        "batch": order.get("batch"),
        "sub_orders": subs_out,
        "refunds": [_refund_public(r) for r in refunds],
        "after_sales": [_after_sale_public(a) for a in after_sales],
        "deliveries": [
            {"delivery_id": d["_id"], "sub_id": d["sub_id"], "store_name": d.get("store_name"), "at": d.get("at"), "operator_name": d.get("operator_name"), "line_ids": d.get("line_ids"), "lines": d.get("lines")}
            for d in deliveries
        ],
        "timeline": timeline,
    }


def list_buyer_orders(actor, status: str | None = None, page: int = 1, size: int = 10) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    query: dict[str, Any] = {"buyer_id": actor.user_id}
    if status and status != "all":
        if status == "refunded_group":
            query["status"] = {"$in": ["partially_refunded", "refunded"]}
        elif status == "active":
            query["status"] = {"$in": ["paid", "partially_refunded"]}
        else:
            query["status"] = status
    total = db.db.orders.count_documents(query)
    orders = list(db.db.orders.find(query).sort([("created_at", -1), ("_id", -1)]).skip((page - 1) * size).limit(size))
    ids = [o["_id"] for o in orders]
    subs = list(db.db.sub_orders.find({"order_id": {"$in": ids}}).sort("store_id", 1)) if ids else []
    lines = list(db.db.order_lines.find({"order_id": {"$in": ids}}).sort("seq", 1)) if ids else []
    refunds = list(db.db.refunds.find({"order_id": {"$in": ids}})) if ids else []
    out = []
    for o in orders:
        o_lines = [l for l in lines if l["order_id"] == o["_id"]]
        o_subs = [s for s in subs if s["order_id"] == o["_id"]]
        refund_total = sum(int(r["amount"]) for r in refunds if r["order_id"] == o["_id"] and r["status"] == "success")
        out.append(
            {
                "order_id": o["_id"],
                "status": o.get("status"),
                "status_label": ORDER_LABELS.get(o.get("status"), o.get("status")),
                "pay_status": o.get("pay_status"),
                "pay_status_label": PAY_LABELS.get(o.get("pay_status"), o.get("pay_status")),
                "created_at": o.get("created_at"),
                "pay_time": o.get("pay_time"),
                "pay_date": o.get("pay_date"),
                "total_original": o.get("total_original"),
                "discount_total": o.get("discount_total"),
                "paid_amount": o.get("paid_amount"),
                "refunded_total": refund_total,
                "net_amount": int(o.get("paid_amount", 0)) - refund_total,
                "promo": o.get("promo"),
                "line_count": o.get("line_count"),
                "last_pay_error": o.get("last_pay_error"),
                "close_reason_label": CLOSE_REASON_LABELS.get(o.get("close_reason"), o.get("close_reason")),
                "store_names": [s["store_name"] for s in o_subs],
                "sub_statuses": [{"store_name": s["store_name"], "fulfill_status": s.get("fulfill_status"), "fulfill_status_label": SUB_LABELS.get(s.get("fulfill_status"), s.get("fulfill_status"))} for s in o_subs],
                "lines_preview": [
                    {"name": l.get("name_snapshot"), "attrs_text": l.get("attrs_text"), "qty": l.get("qty"), "image_media_id": l.get("image_media_id"), "fulfill_status": l.get("fulfill_status")}
                    for l in o_lines[:4]
                ],
            }
        )
    return {"items": out, "total": total, "page": page, "size": size, "pages": (total + size - 1) // size}


def list_merchant_suborders(
    actor, status: str | None = None, pay_from: str | None = None, pay_to: str | None = None,
    q: str | None = None, page: int = 1, size: int = 10,
) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    query: dict[str, Any] = {"store_id": actor.store_id}
    if status and status != "all":
        if status == "pending_delivery":
            query["fulfill_status"] = "pending_delivery"
        elif status == "delivered":
            query["fulfill_status"] = "delivered"
        elif status == "cancelled":
            query["fulfill_status"] = "cancelled"
        elif status == "pending_payment":
            query["fulfill_status"] = "pending_payment"
        else:
            query["fulfill_status"] = status
    if pay_from or pay_to:
        rng: dict[str, Any] = {}
        if pay_from:
            rng["$gte"] = pay_from
        if pay_to:
            rng["$lte"] = pay_to
        query["pay_date"] = rng
    if q:
        q = q.strip()
        query["$or"] = [{"order_id": q}, {"_id": q}]
    total = db.db.sub_orders.count_documents(query)
    subs = list(db.db.sub_orders.find(query).sort([("pay_time", -1), ("created_at", -1), ("_id", -1)]).skip((page - 1) * size).limit(size))
    sub_ids = [s["_id"] for s in subs]
    lines = list(db.db.order_lines.find({"sub_id": {"$in": sub_ids}}).sort("seq", 1)) if sub_ids else []
    refunds = list(db.db.refunds.find({"sub_id": {"$in": sub_ids}})) if sub_ids else []
    out = []
    for s in subs:
        s_lines = [l for l in lines if l["sub_id"] == s["_id"]]
        s_refunds = [r for r in refunds if r["sub_id"] == s["_id"]]
        paid_store = sum(int(l["paid_amount"]) for l in s_lines if l["fulfill_status"] not in ("cancelled", "closed"))
        refunded = sum(int(r["amount"]) for r in s_refunds if r["status"] == "success")
        item = _sub_public(s, s_lines)
        item.pop("pickup_code", None)
        item.update(
            {
                "lines": [_line_public(l) for l in s_lines],
                "refunds": [_refund_public(r) for r in s_refunds],
                "paid_store": paid_store,
                "refunded_store": refunded,
                "net_store": paid_store - refunded,
                "pending_line_count": sum(1 for l in s_lines if l["fulfill_status"] == "pending_delivery"),
                "cancelled_line_count": sum(1 for l in s_lines if l["fulfill_status"] == "cancelled"),
            }
        )
        out.append(item)
    return {"items": out, "total": total, "page": page, "size": size, "pages": (total + size - 1) // size}
