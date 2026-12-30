"""平台运营接口：总览、店铺管理、分店对账、业务时钟、履约统计、数据规模核验、演示场景。"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends

from .. import db
from ..config import CAMPUSES
from ..db import biz_now, set_clock
from ..security import Actor, require_role
from ..services import sku_service, stock
from ..services import audit as audit_svc
from ..services import order_service, reconcile_service
from ..services import notify as notify_svc
from ..utils import TZ8, BizError, day_end_utc, day_start_utc, new_id, now_utc, parse_dt

router = APIRouter(prefix="/api/ops", tags=["ops"])


def _sum_field(coll, match: dict, field: str, extra=None) -> dict:
    """分组求和（优先用聚合，环境不支持时退化为 Python 汇总）。"""
    try:
        group: dict = {"_id": None, "sum": {"$sum": f"${field}"}}
        if extra == "count":
            group["n"] = {"$sum": 1}
        res = list(db.db[coll].aggregate([{"$match": match}, {"$group": group}]))
        if res:
            return {"sum": int(res[0].get("sum") or 0), "n": int(res[0].get("n") or 0)}
        return {"sum": 0, "n": 0}
    except Exception:
        total = 0
        n = 0
        for d in db.db[coll].find(match, {field: 1}):
            total += int(d.get(field) or 0)
            n += 1
        return {"sum": total, "n": n}


@router.get("/overview")
def overview(actor: Actor = Depends(require_role("ops"))) -> dict:
    gmv = _sum_field("orders", {"pay_status": "paid"}, "paid_amount", "count")
    refunds = _sum_field("refunds", {"status": "success"}, "amount", "count")
    orders_total = db.db.orders.count_documents({})
    batches = {}
    try:
        for row in db.db.orders.aggregate([{"$group": {"_id": "$batch", "n": {"$sum": 1}}}]):
            batches[str(row.get("_id") or "live")] = int(row["n"])
    except Exception:
        for b in db.db.orders.distinct("batch"):
            batches[str(b or "live")] = db.db.orders.count_documents({"batch": b})
    recent_orders = list(db.db.orders.find({}, {"buyer_name": 1, "paid_amount": 1, "status": 1, "created_at": 1, "pay_time": 1, "campus": 1, "store_ids": 1}).sort("created_at", -1).limit(6))
    stores = list(db.db.stores.find({}))
    return {
        "counts": {
            "orders_total": orders_total,
            "orders_paid": gmv["n"],
            "orders_by_batch": batches,
            "refunds_success": refunds["n"],
            "users": db.db.users.count_documents({}),
            "stores": len(stores),
            "stores_open": sum(1 for s in stores if s.get("status") == "open"),
            "skus": db.db.skus.count_documents({}),
            "skus_on_sale": db.db.skus.count_documents({"status": "on_sale"}),
            "pending_suborders": db.db.sub_orders.count_documents({"fulfill_status": "pending_delivery"}),
            "open_after_sales": db.db.after_sales.count_documents({"status": {"$in": ["pending_review", "approved", "received", "reviewing"]}}),
            "disputes_reviewing": db.db.after_sales.count_documents({"status": "reviewing"}),
            "media": db.db.media.count_documents({}),
        },
        "amounts": {
            "paid_total": gmv["sum"],
            "refunded_total": refunds["sum"],
            "net_total": gmv["sum"] - refunds["sum"],
        },
        "recent_orders": [
            {
                "order_id": o["_id"],
                "buyer_name": o.get("buyer_name"),
                "paid_amount": o.get("paid_amount"),
                "status": o.get("status"),
                "status_label": order_service.ORDER_LABELS.get(o.get("status"), o.get("status")),
                "created_at": o.get("created_at"),
                "pay_time": o.get("pay_time"),
                "campus": o.get("campus"),
                "store_ids": o.get("store_ids"),
            }
            for o in recent_orders
        ],
        "stores": [_store_public(s) for s in stores],
        "clock": _clock_payload(),
    }


def _store_public(s: dict) -> dict:
    return {
        "store_id": s["_id"],
        "name": s.get("name"),
        "campus": s.get("campus"),
        "status": s.get("status"),
        "status_label": "营业中" if s.get("status") == "open" else "暂停营业",
        "pickup_point": s.get("pickup_point"),
        "delivery_modes": list(s.get("delivery_modes") or ["pickup"]),
        "description": s.get("description"),
        "owner_id": s.get("owner_id"),
        "status_reason": s.get("status_reason"),
        "status_changed_at": s.get("status_changed_at"),
        "sku_count": db.db.skus.count_documents({"store_id": s["_id"]}),
        "pending_suborders": db.db.sub_orders.count_documents({"store_id": s["_id"], "fulfill_status": "pending_delivery"}),
        "open_after_sales": db.db.after_sales.count_documents({"store_id": s["_id"], "status": {"$in": ["pending_review", "approved", "received"]}}),
    }


@router.get("/stores")
def list_stores(actor: Actor = Depends(require_role("ops"))) -> dict:
    return {"items": [_store_public(s) for s in db.db.stores.find({}).sort("_id", 1)]}


@router.post("/stores/{store_id}/status")
def set_store_status(store_id: str, body: dict = Body(...), actor: Actor = Depends(require_role("ops"))) -> dict:
    store = db.db.stores.find_one({"_id": store_id})
    if not store:
        raise BizError(404, "STORE_NOT_FOUND", "店铺不存在")
    status = body.get("status")
    if status not in ("open", "suspended"):
        raise BizError(400, "INVALID_STATUS", "店铺状态仅支持 open（营业）或 suspended（暂停营业）")
    reason = (body.get("reason") or "").strip()
    if status == "suspended" and len(reason) < 2:
        raise BizError(400, "REASON_REQUIRED", "暂停营业须填写原因")
    if store.get("status") == status:
        return {"store": _store_public(store), "message": "店铺状态未变化", "already": True}
    now = biz_now()
    db.db.stores.update_one(
        {"_id": store_id},
        {"$set": {"status": status, "status_reason": reason or None, "status_changed_at": now, "status_changed_by": actor.name}},
    )
    audit_svc.log(
        "store", store_id, "status_change", actor=actor, from_status=store.get("status"), to_status=status, reason=reason or None,
        extra={"note": "暂停营业只阻止新交易（新结算/支付），原订单仍需继续履约与售后"},
    )
    notify_svc.notify(
        title="店铺状态变更",
        body=f"平台已将本店（{store.get('name')}）状态调整为「{'营业中' if status == 'open' else '暂停营业'}」" + (f"，原因：{reason}" if reason else "") + "。暂停营业只阻止新交易，已支付订单仍需正常交付与处理售后。",
        kind="store", link="#/m", store_ids=[store_id], ref_type="store", ref_id=store_id,
    )
    return {"store": _store_public(db.db.stores.find_one({"_id": store_id})), "message": "店铺已暂停营业：仅阻止新交易，原订单仍需处理" if status == "suspended" else "店铺已恢复营业"}


@router.get("/reconcile")
def reconcile(
    campus: str | None = None, pay_from: str | None = None, pay_to: str | None = None,
    cutoff: str | None = None, page: int = 1, size: int = 10,
    actor: Actor = Depends(require_role("ops")),
) -> dict:
    return reconcile_service.reconcile(campus, pay_from, pay_to, cutoff, page, size)


@router.get("/reconcile/orders/{order_id}")
def reconcile_order(order_id: str, cutoff: str | None = None, actor: Actor = Depends(require_role("ops"))) -> dict:
    return reconcile_service.reconcile_order_detail(order_id, cutoff)


# ---------------------------------------------------------------------------
# 业务时钟（模拟时间，用于跨日退款/截止统计复现）
# ---------------------------------------------------------------------------
def _clock_payload() -> dict:
    doc = db.db.settings.find_one({"_id": "clock"}) or {}
    fixed = doc.get("fixed_at")
    return {
        "now": biz_now(),
        "server_now": now_utc(),
        "mode": "fixed" if fixed else ("offset" if doc.get("offset_seconds") else "real"),
        "fixed_at": fixed,
        "offset_seconds": int(doc.get("offset_seconds") or 0),
        "updated_by": doc.get("updated_by"),
        "updated_at": doc.get("updated_at"),
        "timezone": "UTC+8（业务日期按 UTC+8 自然日划分）",
    }


@router.get("/clock")
def get_clock(actor: Actor = Depends(require_role("ops"))) -> dict:
    return _clock_payload()


@router.post("/clock")
def update_clock(body: dict = Body(...), actor: Actor = Depends(require_role("ops"))) -> dict:
    mode = body.get("mode")
    before = _clock_payload()
    if mode == "real":
        set_clock(None, 0, actor.name)
        reason = "恢复真实时间"
    elif mode == "fixed":
        value = body.get("value")
        if not value:
            raise BizError(400, "CLOCK_VALUE_REQUIRED", "请提供模拟时间（如 2026-12-24T10:00:00+08:00）")
        try:
            dt = parse_dt(value)
        except Exception:
            raise BizError(400, "INVALID_CLOCK_VALUE", "模拟时间格式不正确")
        set_clock(dt, 0, actor.name)
        reason = f"固定业务时间 {dt.isoformat()}"
    elif mode == "offset":
        try:
            seconds = int(body.get("offset_seconds") or 0)
        except (TypeError, ValueError):
            raise BizError(400, "INVALID_OFFSET", "偏移秒数必须为整数")
        set_clock(None, seconds, actor.name)
        reason = f"业务时间偏移 {seconds} 秒"
    else:
        raise BizError(400, "INVALID_CLOCK_MODE", "mode 仅支持 real / fixed / offset")
    audit_svc.log("clock", "clock", "set_clock", actor=actor, reason=reason, extra={"before": before.get("now").isoformat() if before.get("now") else None, "after": _clock_payload().get("now").isoformat()})
    return {**_clock_payload(), "message": reason}


# ---------------------------------------------------------------------------
# 履约统计（按店铺、支付日、履约状态；用于开学季与平日待交付量比较）
# ---------------------------------------------------------------------------
@router.get("/stats/fulfillment")
def fulfillment_stats(
    store_id: str | None = None, date_from: str | None = None, date_to: str | None = None,
    actor: Actor = Depends(require_role("ops")),
) -> dict:
    now = biz_now()
    today = now.astimezone(TZ8).strftime("%Y-%m-%d")
    date_to = (date_to or today).strip()
    if not date_from:
        date_from = (datetime.strptime(date_to, "%Y-%m-%d") - timedelta(days=13)).strftime("%Y-%m-%d")
    date_from = date_from.strip()
    try:
        start_d = datetime.strptime(date_from, "%Y-%m-%d").date()
        end_d = datetime.strptime(date_to, "%Y-%m-%d").date()
    except ValueError:
        raise BizError(400, "INVALID_DATE", "日期格式应为 YYYY-MM-DD")
    if start_d > end_d:
        raise BizError(400, "INVALID_DATE_RANGE", "开始日期不能晚于结束日期")
    if (end_d - start_d).days > 400:
        raise BizError(400, "DATE_RANGE_TOO_LARGE", "统计范围不能超过 400 天")
    stores = list(db.db.stores.find({} if not store_id else {"_id": store_id}))
    if not stores:
        raise BizError(404, "STORE_NOT_FOUND", "店铺不存在")
    days = [(start_d + timedelta(days=i)).strftime("%Y-%m-%d") for i in range((end_d - start_d).days + 1)]
    rows = []
    peak = None
    for st in stores:
        subs = list(
            db.db.sub_orders.find(
                {"store_id": st["_id"], "pay_date": {"$gte": date_from, "$lte": date_to}},
                {"pay_date": 1, "fulfill_status": 1, "paid_amount": 1},
            )
        )
        agg = defaultdict(lambda: {"total": 0, "pending_delivery": 0, "delivered": 0, "cancelled": 0, "other": 0, "paid": 0})
        for s in subs:
            d = s.get("pay_date")
            if d not in days:
                continue
            a = agg[d]
            a["total"] += 1
            a["paid"] += int(s.get("paid_amount") or 0)
            stt = s.get("fulfill_status")
            if stt in ("pending_delivery", "pending_payment"):
                a["pending_delivery"] += 1
            elif stt == "delivered":
                a["delivered"] += 1
            elif stt == "cancelled":
                a["cancelled"] += 1
            else:
                a["other"] += 1
        for d in days:
            a = agg[d]
            row = {"date": d, "store_id": st["_id"], "store_name": st.get("name"), "total": a["total"], "pending_delivery": a["pending_delivery"], "delivered": a["delivered"], "cancelled": a["cancelled"], "other": a["other"], "paid": a["paid"]}
            rows.append(row)
            if row["pending_delivery"] > 0 and (peak is None or row["pending_delivery"] > peak["pending_delivery"]):
                peak = row
    summary = {
        "days": len(days),
        "suborders": sum(r["total"] for r in rows),
        "pending_delivery": sum(r["pending_delivery"] for r in rows),
        "delivered": sum(r["delivered"] for r in rows),
        "cancelled": sum(r["cancelled"] for r in rows),
        "paid": sum(r["paid"] for r in rows),
        "peak_pending": peak,
        "avg_pending_per_day": round(sum(r["pending_delivery"] for r in rows) / max(1, len(days)), 2),
    }
    return {
        "params": {"store_id": store_id or "全部", "date_from": date_from, "date_to": date_to, "days": len(days)},
        "rows": rows,
        "days": days,
        "stores": [{"store_id": s["_id"], "name": s.get("name")} for s in stores],
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# 数据规模核验与导入批次
# ---------------------------------------------------------------------------
@router.get("/stats/data-scale")
def data_scale(actor: Actor = Depends(require_role("ops"))) -> dict:
    def cnt(coll, q=None):
        return db.db[coll].count_documents(q or {})

    by_batch = {}
    try:
        for row in db.db.orders.aggregate([{"$group": {"_id": "$batch", "n": {"$sum": 1}, "paid": {"$sum": "$paid_amount"}}}]):
            by_batch[str(row.get("_id") or "live")] = {"orders": int(row["n"]), "paid_amount": int(row.get("paid") or 0)}
    except Exception:
        for b in db.db.orders.distinct("batch"):
            by_batch[str(b or "live")] = {"orders": cnt("orders", {"batch": b}), "paid_amount": 0}
    batches = []
    for b in db.db.import_batches.find({}).sort("created_at", -1).limit(20):
        batches.append(
            {
                "batch_id": b["_id"], "kind": b.get("kind"), "description": b.get("description"), "params": b.get("params"),
                "expected": b.get("expected"), "inserted": b.get("inserted"), "rejected": b.get("rejected"),
                "reasons": b.get("reasons") or [], "created_at": b.get("created_at"), "duration_ms": b.get("duration_ms"),
            }
        )
    return {
        "counts": {
            "orders": cnt("orders"),
            "paid_orders": cnt("orders", {"pay_status": "paid"}),
            "order_lines": cnt("order_lines"),
            "sub_orders": cnt("sub_orders"),
            "refunds": cnt("refunds"),
            "refunds_success": cnt("refunds", {"status": "success"}),
            "after_sales": cnt("after_sales"),
            "stock_movements": cnt("stock_movements"),
            "users": cnt("users"),
            "skus": cnt("skus"),
            "stores": cnt("stores"),
            "media": cnt("media"),
            "notifications": cnt("notifications"),
            "audit_logs": cnt("audit_logs"),
        },
        "orders_by_batch": by_batch,
        "import_batches": batches,
        "note": "以订单为主要计数单位；相同记录的备份、缓存键与重复副本不计入。历史批次与现场新建数据按 batch 字段区分。",
    }


@router.get("/import-batches")
def list_import_batches(actor: Actor = Depends(require_role("ops"))) -> dict:
    items = []
    for b in db.db.import_batches.find({}).sort("created_at", -1).limit(50):
        items.append({k: b.get(k) for k in ("_id", "kind", "description", "params", "expected", "inserted", "rejected", "reasons", "created_at", "duration_ms")})
    return {"items": items}


# ---------------------------------------------------------------------------
# 演示场景生成（为验收用例准备干净数据，不污染台账一致性）
# ---------------------------------------------------------------------------
def _make_demo_sku(store_id: str, name: str, category: str, attrs: dict, price: int, stock_qty: int, actor: Actor) -> dict:
    store = db.db.stores.find_one({"_id": store_id})
    if not store:
        raise BizError(404, "STORE_NOT_FOUND", f"店铺 {store_id} 不存在，无法生成演示数据")
    key = sku_service.spec_key(name, attrs)
    existing = db.db.skus.find_one({"store_id": store_id, "attrs_key": key})
    if existing:
        return sku_service.sku_public(existing, store, include_cache=False)
    now = biz_now()
    sku_id = new_id("K")
    doc = {
        "_id": sku_id, "store_id": store_id, "store_name": store.get("name"), "name": name, "category": category,
        "attrs": attrs, "attrs_text": sku_service.attrs_text(attrs), "attrs_key": key, "price": price, "stock": stock_qty,
        "status": "on_sale", "media_ids": [], "sold_count": 0, "version": 1, "created_by": actor.user_id,
        "created_at": now, "updated_at": now, "updated_by": actor.name, "updated_by_id": actor.user_id, "demo": True,
    }
    db.db.skus.insert_one(doc)
    if stock_qty > 0:
        stock.record_movement(None, sku_id=sku_id, store_id=store_id, mv_type="init", qty=stock_qty, ref_id=sku_id, note="演示场景初始库存", operator=actor, idem_key=f"init:{sku_id}", at=now)
    audit_svc.log("sku", sku_id, "create_demo", actor=actor, to_status="on_sale", extra={"name": name, "price": price, "stock": stock_qty}, at=now)
    return sku_service.sku_public(db.db.skus.find_one({"_id": sku_id}), store, include_cache=False)


@router.post("/demo/scenario")
def demo_scenario(body: dict = Body(...), actor: Actor = Depends(require_role("ops"))) -> dict:
    scenario = (body.get("scenario") or "").strip()
    tag = datetime.now(TZ8).strftime("%m%d-%H%M%S")
    if scenario == "s6":
        skus = [
            _make_demo_sku("S001", "S6演示·甲店教材（60元）", "教材", {"演示批次": tag}, 6000, 1, actor),
            _make_demo_sku("S002", "S6演示·乙店耳机（40元）", "数码配件", {"演示批次": tag}, 4000, 1, actor),
        ]
        hint = "两件商品各仅余 1 件。买家将两件加入购物车并勾选“满100减10”下单支付（实付 90 元）；甲店交付后，可把业务时钟调到次日再让乙店撤销缺货。"
    elif scenario == "at03":
        skus = [
            _make_demo_sku("S003", "AT03演示·文具A（10元）", "文具", {"演示批次": tag, "编号": "A"}, 1000, 10, actor),
            _make_demo_sku("S003", "AT03演示·文具B（10元）", "文具", {"演示批次": tag, "编号": "B"}, 1000, 10, actor),
            _make_demo_sku("S003", "AT03演示·文具C（10元）", "文具", {"演示批次": tag, "编号": "C"}, 1000, 10, actor),
        ]
        hint = "三行各 10 元，勾选“满30减1”优惠后实付 29 元（优惠按固定行序分摊 0.33 / 0.33 / 0.34 元）；取消第三行应退 9.66 元，剩余净额 19.34 元。"
    elif scenario == "at01":
        skus = [
            _make_demo_sku("S001", "AT01演示·中性笔（蓝色）", "文具", {"演示批次": tag, "颜色": "蓝色"}, 3000, 6, actor),
            _make_demo_sku("S001", "AT01演示·中性笔（黑色）", "文具", {"演示批次": tag, "颜色": "黑色"}, 3000, 6, actor),
        ]
        hint = "用蓝色款以 30 元成交后，商家把蓝色款改为 35 元：历史订单仍为 30 元，新下单为 35 元，黑色款保持 30 元；用旧编辑页（旧版本号）提交会被 409 拦截。"
    elif scenario == "at07":
        skus = [_make_demo_sku("S001", "AT07演示·护眼台灯（27元）", "生活用品", {"演示批次": tag}, 2700, 10, actor)]
        hint = "购买 2 件、不使用优惠，整行实付 54 元。交付后申请整行退货：只退 54 元；破损退回可售增量为 0。"
    elif scenario == "at10":
        skus = [_make_demo_sku("S001", "AT10演示·保温杯（50元）", "生活用品", {"演示批次": tag}, 5000, 5, actor)]
        hint = "初始账面 5 件。开始盘点后若再售出 1 件，提交盘点时须按最新账面重新复点，该销售不得重复计入损耗。"
    else:
        raise BizError(400, "UNKNOWN_SCENARIO", "演示场景仅支持 s6 / at03 / at01 / at07 / at10")
    return {"scenario": scenario, "skus": skus, "hint": hint, "message": f"已生成「{scenario}」演示商品，可在买家端“逛集市”中搜索“{tag}”或按名称找到"}


@router.get("/audit")
def list_audit(
    obj_type: str | None = None, obj_id: str | None = None, limit: int = 100,
    actor: Actor = Depends(require_role("ops")),
) -> dict:
    q: dict = {}
    if obj_type:
        q["obj_type"] = obj_type
    if obj_id:
        q["obj_id"] = obj_id
    docs = list(db.db.audit_logs.find(q).sort([("at", -1), ("_id", -1)]).limit(min(200, max(1, limit))))
    items = [{k: d.get(k) for k in ("_id", "obj_type", "obj_id", "action", "from_status", "to_status", "operator_name", "role", "reason", "extra", "at")} for d in docs]
    return {"items": items, "total": db.db.audit_logs.count_documents(q)}
