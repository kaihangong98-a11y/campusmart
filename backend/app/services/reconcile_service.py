"""分店对账（A-FR08）：按支付日期范围取支付批次（主单），按统计时点复算累计退款与净额。

口径：
- 原始实收：统计范围内已支付订单的实付金额（按订单行归属店铺）；
- 期内退款：退款发生时间落在支付日期范围内、且截至统计时点已成功的退款；
- 累计退款：截至统计时点已成功的全部退款（可跨日，失败/被拒绝的退款不冲减净额）；
- 净额 = 原始实收 − 累计退款。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .. import db
from ..db import biz_now
from ..utils import TZ8, BizError, day_end_utc, day_start_utc, ensure_aware, parse_dt
from .order_service import (
    AFTER_SALE_LABELS,
    LINE_LABELS,
    REFUND_KIND_LABELS,
    REFUND_STATUS_LABELS,
    _refund_public,
)


def _validate_range(pay_from: str | None, pay_to: str | None) -> tuple[str, str]:
    now = biz_now()
    today = now.astimezone(TZ8).strftime("%Y-%m-%d")
    pay_to = (pay_to or today).strip()
    if not pay_from:
        # 默认最近 7 天
        pay_from = (datetime.strptime(pay_to, "%Y-%m-%d") - timedelta(days=6)).strftime("%Y-%m-%d")
    else:
        pay_from = pay_from.strip()
    try:
        s = day_start_utc(pay_from)
        e = day_end_utc(pay_to)
    except Exception:
        raise BizError(400, "INVALID_DATE", "支付日期格式应为 YYYY-MM-DD")
    if s >= e:
        raise BizError(400, "INVALID_DATE_RANGE", "支付开始日期不能晚于结束日期")
    if (e - s).days > 400:
        raise BizError(400, "DATE_RANGE_TOO_LARGE", "单次对账的支付日期范围不能超过 400 天")
    return pay_from, pay_to


def reconcile(campus: str | None, pay_from: str | None, pay_to: str | None, cutoff: str | None = None, page: int = 1, size: int = 10) -> dict:
    page = max(1, int(page))
    size = min(100, max(1, int(size)))
    pay_from, pay_to = _validate_range(pay_from, pay_to)
    start = day_start_utc(pay_from)
    end = day_end_utc(pay_to)
    if cutoff:
        try:
            cutoff_utc = parse_dt(cutoff)
        except Exception:
            raise BizError(400, "INVALID_CUTOFF", "统计时点格式不正确，应为 ISO 时间，如 2026-12-24T23:59:59+08:00")
    else:
        cutoff_utc = biz_now()

    query: dict = {"pay_status": "paid", "pay_time": {"$gte": start, "$lt": end}}
    campus_filter = None if (not campus or campus == "全部") else campus
    if campus_filter:
        query["campus"] = campus_filter

    proj = {
        "_id": 1, "pay_time": 1, "pay_date": 1, "campus": 1, "buyer_name": 1, "paid_amount": 1, "total_original": 1,
        "discount_total": 1, "promo": 1, "stores": 1, "line_count": 1, "status": 1, "created_at": 1,
    }
    orders = list(db.db.orders.find(query, proj).sort([("pay_time", -1), ("_id", -1)]))
    order_ids = [o["_id"] for o in orders]

    refunds_by_order: dict[str, list[dict]] = {}
    CHUNK = 2000
    for i in range(0, len(order_ids), CHUNK):
        chunk = order_ids[i : i + CHUNK]
        for r in db.db.refunds.find(
            {"order_id": {"$in": chunk}, "status": "success"},
            {"order_id": 1, "store_id": 1, "store_name": 1, "amount": 1, "created_at": 1, "kind": 1, "line_id": 1, "after_sale_id": 1},
        ):
            refunds_by_order.setdefault(r["order_id"], []).append(r)

    store_summary: dict[str, dict] = {}
    total_paid = 0
    total_period = 0
    total_cum = 0
    rows: list[dict] = []

    for o in orders:
        rfs = refunds_by_order.get(o["_id"], [])
        cum = 0
        period = 0
        refund_by_store: dict[str, int] = {}
        period_by_store: dict[str, int] = {}
        for r in rfs:
            r_at = ensure_aware(r["created_at"])
            if r_at <= cutoff_utc:
                amt = int(r["amount"])
                cum += amt
                refund_by_store[r["store_id"]] = refund_by_store.get(r["store_id"], 0) + amt
                if start <= r_at < end:
                    period += amt
                    period_by_store[r["store_id"]] = period_by_store.get(r["store_id"], 0) + amt
        paid = int(o.get("paid_amount", 0))
        total_paid += paid
        total_cum += cum
        total_period += period
        store_rows = []
        for s in o.get("stores") or []:
            sid = s["store_id"]
            s_paid = int(s.get("paid_amount", 0))
            s_ref = refund_by_store.get(sid, 0)
            s_period = period_by_store.get(sid, 0)
            store_rows.append(
                {
                    "store_id": sid,
                    "store_name": s.get("store_name") or sid,
                    "paid": s_paid,
                    "refund_period": s_period,
                    "refund_cum": s_ref,
                    "net": s_paid - s_ref,
                }
            )
            agg = store_summary.setdefault(
                sid,
                {"store_id": sid, "store_name": s.get("store_name") or sid, "paid": 0, "refund_period": 0, "refund_cum": 0, "net": 0, "order_count": 0},
            )
            agg["paid"] += s_paid
            agg["refund_period"] += s_period
            agg["refund_cum"] += s_ref
            agg["order_count"] += 1
        rows.append(
            {
                "order_id": o["_id"],
                "pay_time": o.get("pay_time"),
                "pay_date": o.get("pay_date"),
                "campus": o.get("campus"),
                "buyer_name": o.get("buyer_name"),
                "paid_amount": paid,
                "total_original": o.get("total_original"),
                "discount_total": o.get("discount_total"),
                "promo_name": (o.get("promo") or {}).get("name") if o.get("promo") else None,
                "order_status": o.get("status"),
                "refund_period": period,
                "refund_cum": cum,
                "net": paid - cum,
                "refund_count": len(rfs),
                "stores": store_rows,
                "line_count": o.get("line_count"),
            }
        )

    by_store = []
    for agg in sorted(store_summary.values(), key=lambda x: x["store_id"]):
        agg["net"] = agg["paid"] - agg["refund_cum"]
        by_store.append(agg)

    total = len(rows)
    paged = rows[(page - 1) * size : page * size]
    return {
        "params": {
            "campus": campus_filter or "全部",
            "pay_from": pay_from,
            "pay_to": pay_to,
            "cutoff": cutoff_utc,
            "generated_at": biz_now(),
        },
        "summary": {
            "order_count": total,
            "paid_total": total_paid,
            "period_refund_total": total_period,
            "cum_refund_total": total_cum,
            "net_total": total_paid - total_cum,
            "by_store": by_store,
        },
        "rows": paged,
        "pagination": {"page": page, "size": size, "total": total, "pages": (total + size - 1) // size},
    }


def reconcile_order_detail(order_id: str, cutoff: str | None = None) -> dict:
    """某支付批次的订单行级追溯：每行实收、截至统计时点已退、净额及退款来源。"""
    order = db.db.orders.find_one({"_id": order_id})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
    if order.get("pay_status") != "paid":
        raise BizError(409, "NOT_PAID_ORDER", "该订单未完成支付，不纳入实收对账")
    if cutoff:
        try:
            cutoff_utc = parse_dt(cutoff)
        except Exception:
            raise BizError(400, "INVALID_CUTOFF", "统计时点格式不正确")
    else:
        cutoff_utc = biz_now()

    lines = list(db.db.order_lines.find({"order_id": order_id}).sort("seq", 1))
    refunds = list(db.db.refunds.find({"order_id": order_id}).sort("created_at", 1))
    after_sales = {a["_id"]: a for a in db.db.after_sales.find({"order_id": order_id})}
    refunds_out = []
    counted = 0
    for r in refunds:
        counted_flag = r["status"] == "success" and ensure_aware(r["created_at"]) <= cutoff_utc
        if counted_flag:
            counted += int(r["amount"])
        item = _refund_public(r)
        item["counted"] = counted_flag
        item["created_at"] = r.get("created_at")
        item["after_sale_status"] = after_sales.get(r.get("after_sale_id"), {}).get("status") if r.get("after_sale_id") else None
        refunds_out.append(item)

    lines_out = []
    for l in lines:
        l_refunds = [r for r in refunds if r["line_id"] == l["_id"]]
        l_cum = sum(
            int(r["amount"]) for r in l_refunds if r["status"] == "success" and ensure_aware(r["created_at"]) <= cutoff_utc
        )
        lines_out.append(
            {
                "line_id": l["_id"],
                "seq": l.get("seq"),
                "store_id": l["store_id"],
                "store_name": l.get("store_name"),
                "sku_id": l["sku_id"],
                "name": l.get("name_snapshot"),
                "attrs_text": l.get("attrs_text"),
                "qty": l.get("qty"),
                "unit_price": l.get("unit_price"),
                "original_amount": l.get("original_amount"),
                "discount_share": l.get("discount_share"),
                "paid_amount": l.get("paid_amount"),
                "fulfill_status": l.get("fulfill_status"),
                "fulfill_status_label": LINE_LABELS.get(l.get("fulfill_status"), l.get("fulfill_status")),
                "after_sale_status": l.get("after_sale_status"),
                "after_sale_status_label": AFTER_SALE_LABELS.get(l.get("after_sale_status")) if l.get("after_sale_status") else None,
                "refunded_cum": l_cum,
                "net": int(l.get("paid_amount", 0)) - l_cum,
                "refund_sources": [
                    {
                        "refund_id": r["_id"],
                        "amount": r.get("amount"),
                        "kind": r.get("kind"),
                        "kind_label": REFUND_KIND_LABELS.get(r.get("kind"), r.get("kind")),
                        "status": r.get("status"),
                        "status_label": REFUND_STATUS_LABELS.get(r.get("status"), r.get("status")),
                        "created_at": r.get("created_at"),
                        "biz_date": r.get("biz_date"),
                        "after_sale_id": r.get("after_sale_id"),
                        "counted": r["status"] == "success" and ensure_aware(r["created_at"]) <= cutoff_utc,
                    }
                    for r in l_refunds
                ],
            }
        )

    paid = int(order.get("paid_amount", 0))
    return {
        "order_id": order_id,
        "pay_time": order.get("pay_time"),
        "pay_date": order.get("pay_date"),
        "campus": order.get("campus"),
        "buyer_name": order.get("buyer_name"),
        "order_status": order.get("status"),
        "cutoff": cutoff_utc,
        "paid_amount": paid,
        "total_original": order.get("total_original"),
        "discount_total": order.get("discount_total"),
        "promo": order.get("promo"),
        "stores": order.get("stores") or [],
        "refunded_cum": counted,
        "net_amount": paid - counted,
        "lines": lines_out,
        "refunds": refunds_out,
        "after_sales": [
            {"after_sale_id": a["_id"], "line_id": a["line_id"], "status": a.get("status"), "status_label": AFTER_SALE_LABELS.get(a.get("status"), a.get("status")), "refund_amount": a.get("refund_amount"), "refunded_at": a.get("refunded_at")}
            for a in after_sales.values()
        ],
    }
