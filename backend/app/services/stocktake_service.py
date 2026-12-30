"""库存盘点（A-FR10）：期初 + 期间变动 = 当前账面；提交带原因的差异调整并保留差额。"""
from __future__ import annotations

from .. import db
from ..db import biz_now, run_tx
from ..utils import BizError, biz_date_of, new_id
from . import audit, stock
from .order_service import MOVEMENT_LABELS

NON_ADJ_TYPES = ("sale", "restock_cancel", "restock_return", "damage")


def _period_movements(session, st: dict) -> list[dict]:
    """盘点开始之后、且不属于本盘点单自身调整的库存变动。

    以台账全局单调序号 seq 圈定范围（时间戳为毫秒精度，快速连续操作可能相同）；
    兼容旧数据时退回按开始时间过滤。
    """
    start_seq = st.get("start_seq")
    if start_seq is not None:
        q = {"sku_id": st["sku_id"], "store_id": st["store_id"], "seq": {"$gt": int(start_seq)}}
    else:
        q = {"sku_id": st["sku_id"], "store_id": st["store_id"], "created_at": {"$gte": st["start_at"]}}
    mvs = list(db.db.stock_movements.find(q, session=session).sort([("seq", 1), ("created_at", 1)]))
    return [m for m in mvs if m.get("ref_id") != st["_id"]]


def _mv_public(m: dict) -> dict:
    return {
        "movement_id": m["_id"],
        "type": m.get("type"),
        "type_label": MOVEMENT_LABELS.get(m.get("type"), m.get("type")),
        "qty": m.get("qty"),
        "note": m.get("note"),
        "created_at": m.get("created_at"),
        "biz_date": m.get("biz_date"),
        "ref_order_id": m.get("ref_order_id"),
        "ref_line_id": m.get("ref_line_id"),
        "operator_name": m.get("operator_name"),
    }


def _build_detail(st: dict, sku: dict | None, period: list[dict]) -> dict:
    start = int(st.get("start_stock", 0))
    sales = sum(int(m["qty"]) for m in period if m.get("type") in ("sale", "restock_cancel", "restock_return", "count_loss", "count_gain"))
    expected_book = start + sales
    current_book = int(sku.get("stock", 0)) if sku else expected_book
    sold_qty = sum(-int(m["qty"]) for m in period if m.get("type") == "sale")
    restock_qty = sum(int(m["qty"]) for m in period if m.get("type") in ("restock_cancel", "restock_return"))
    return {
        "stocktake_id": st["_id"],
        "store_id": st["store_id"],
        "sku_id": st["sku_id"],
        "sku_name": st.get("sku_name"),
        "attrs_text": st.get("attrs_text"),
        "status": st.get("status"),
        "status_label": "待确认" if st.get("status") == "pending" else "已确认",
        "start_stock": start,
        "start_at": st.get("start_at"),
        "period_movements": [_mv_public(m) for m in period],
        "period_summary": {
            "sold_qty": sold_qty,
            "restock_qty": restock_qty,
            "net_change": sales,
            "count": len(period),
        },
        "expected_book": expected_book,
        "current_book": current_book,
        "physical_qty": st.get("physical_qty"),
        "book_before": st.get("book_before"),
        "diff": st.get("diff"),
        "reason": st.get("reason"),
        "movement_id": st.get("movement_id"),
        "created_by_name": st.get("created_by_name"),
        "created_at": st.get("created_at"),
        "confirmed_by_name": st.get("confirmed_by_name"),
        "confirmed_at": st.get("confirmed_at"),
    }


def get_stocktake(actor, st_id: str) -> dict:
    st = db.db.stocktakes.find_one({"_id": st_id})
    if not st:
        raise BizError(404, "STOCKTAKE_NOT_FOUND", "盘点单不存在")
    if actor.role == "merchant" and st["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能查看本店盘点单")
    sku = db.db.skus.find_one({"_id": st["sku_id"]})
    return _build_detail(st, sku, _period_movements(None, st))


def start_stocktake(actor, sku_id: str) -> dict:
    sku = db.db.skus.find_one({"_id": sku_id})
    if not sku:
        raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
    if sku["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能盘点本店商品")
    existing = db.db.stocktakes.find_one({"sku_id": sku_id, "store_id": actor.store_id, "status": "pending"})
    if existing:
        detail = get_stocktake(actor, existing["_id"])
        detail["already"] = True
        detail["message"] = "该规格已有一张待确认的盘点单，已为你打开"
        return detail

    now = biz_now()
    st_id = new_id("ST")

    def _tx(session):
        again = db.db.stocktakes.find_one({"sku_id": sku_id, "store_id": actor.store_id, "status": "pending"}, session=session)
        if again:
            return {"existing": again["_id"]}
        fresh = db.db.skus.find_one({"_id": sku_id}, session=session)
        ct = db.db.counters.find_one({"_id": "stock_movement_seq"}, session=session)
        start_seq = int(ct["seq"]) if ct else 0
        db.db.stocktakes.insert_one(
            {
                "_id": st_id,
                "store_id": actor.store_id,
                "store_name": actor.store_name,
                "sku_id": sku_id,
                "sku_name": fresh["name"],
                "attrs_text": fresh.get("attrs_text"),
                "start_stock": int(fresh.get("stock", 0)),
                "start_at": now,
                "start_seq": start_seq,
                "status": "pending",
                "physical_qty": None,
                "book_before": None,
                "diff": None,
                "reason": None,
                "movement_id": None,
                "created_by": actor.user_id,
                "created_by_name": actor.name,
                "created_at": now,
                "confirmed_by": None,
                "confirmed_by_name": None,
                "confirmed_at": None,
            },
            session=session,
        )
        audit.log(
            "stocktake", st_id, "start", actor=actor, to_status="pending",
            extra={"sku_id": sku_id, "start_stock": int(fresh.get("stock", 0))}, at=now, session=session,
        )
        return {"id": st_id}

    res = run_tx(_tx)
    detail = get_stocktake(actor, res.get("existing") or res.get("id"))
    detail["already"] = bool(res.get("existing"))
    detail["message"] = "盘点已开始：请核对实物后填写实盘数" if not res.get("existing") else "已打开待确认的盘点单"
    return detail


def confirm_stocktake(actor, st_id: str, physical_qty, based_on_book_qty, reason: str | None = None) -> dict:
    try:
        physical_qty = int(physical_qty)
        based_on_book_qty = int(based_on_book_qty)
    except (TypeError, ValueError):
        raise BizError(400, "INVALID_QTY", "实盘数与账面基准数必须为非负整数")
    if physical_qty < 0:
        raise BizError(400, "INVALID_QTY", "实盘数不能为负数")
    reason = (reason or "").strip()

    def _tx(session) -> dict:
        st = db.db.stocktakes.find_one({"_id": st_id}, session=session)
        if not st:
            raise BizError(404, "STOCKTAKE_NOT_FOUND", "盘点单不存在")
        if st["store_id"] != actor.store_id:
            raise BizError(403, "FORBIDDEN_STORE", "只能盘点本店商品")
        if st["status"] == "confirmed":
            return {"already": True, "sku_id": None}
        sku = db.db.skus.find_one({"_id": st["sku_id"]}, session=session)
        if not sku:
            raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
        current_book = int(sku.get("stock", 0))
        period = _period_movements(session, st)

        # 盘点期间发生新交易：账面量已变化，必须按最新账面重新实物复点
        if based_on_book_qty != current_book:
            raise BizError(
                409,
                "STOCK_CHANGED",
                f"盘点期间发生新的交易，账面数量已由 {based_on_book_qty} 变为 {current_book}，请按最新账面量重新实物复点后再提交（该期间销售不重复计入损耗）",
                {"stocktake": _build_detail(st, sku, period), "submitted_book_qty": based_on_book_qty, "physical_qty_input": physical_qty},
            )
        diff = physical_qty - current_book
        if diff != 0 and len(reason) < 2:
            raise BizError(400, "REASON_REQUIRED", "存在盘点差异，提交调整须填写原因（至少 2 个字）")

        now = biz_now()
        movement_id = None
        set_fields = {
            "status": "confirmed",
            "physical_qty": physical_qty,
            "book_before": current_book,
            "diff": diff,
            "reason": reason or None,
            "confirmed_by": actor.user_id,
            "confirmed_by_name": actor.name,
            "confirmed_at": now,
        }
        if diff != 0:
            mv_type = "count_loss" if diff < 0 else "count_gain"
            upd = db.db.skus.update_one(
                {"_id": sku["_id"], "stock": current_book},
                {"$set": {"stock": physical_qty, "updated_at": now}},
                session=session,
            )
            if upd.modified_count == 0:
                cur = db.db.skus.find_one({"_id": sku["_id"]}, session=session)
                raise BizError(409, "STOCK_CHANGED", "账面数量在提交瞬间发生变化，请刷新后重新复点", {"current_book": int(cur.get("stock", 0))})
            mv = stock.record_movement(
                session,
                sku_id=sku["_id"],
                store_id=st["store_id"],
                mv_type=mv_type,
                qty=diff,
                ref_id=st_id,
                note=f"盘点调整（{('盘亏' if diff < 0 else '盘盈')} {abs(diff)} 件）：{reason}",
                operator=actor,
                idem_key=f"count:{st_id}",
                at=now,
            )
            movement_id = mv["_id"]
        set_fields["movement_id"] = movement_id
        db.db.stocktakes.update_one({"_id": st_id, "status": "pending"}, {"$set": set_fields}, session=session)
        audit.log(
            "stocktake", st_id, "confirm", actor=actor, from_status="pending", to_status="confirmed", reason=reason or None,
            extra={"sku_id": sku["_id"], "book_before": current_book, "physical_qty": physical_qty, "diff": diff, "movement_id": movement_id},
            at=now, session=session,
        )
        return {"already": False, "sku_id": sku["_id"], "diff": diff}

    res = run_tx(_tx)
    if res.get("sku_id"):
        stock.invalidate_stock([res["sku_id"]])
    detail = get_stocktake(actor, st_id)
    detail["already"] = bool(res.get("already"))
    if res.get("already"):
        detail["message"] = "该盘点单已确认，返回原结果，未重复调整库存"
    else:
        d = res["diff"]
        detail["message"] = "盘点已确认：账实相符，无差异" if d == 0 else f"盘点已确认：{'盘亏' if d < 0 else '盘盈'} {abs(d)} 件，已写入库存变动台账"
    return detail


def list_stocktakes(actor, page: int = 1, size: int = 10) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    q = {"store_id": actor.store_id}
    total = db.db.stocktakes.count_documents(q)
    docs = list(db.db.stocktakes.find(q).sort([("created_at", -1)]).skip((page - 1) * size).limit(size))
    items = []
    for st in docs:
        sku = db.db.skus.find_one({"_id": st["sku_id"]}, {"stock": 1})
        items.append(
            {
                "stocktake_id": st["_id"],
                "sku_id": st["sku_id"],
                "sku_name": st.get("sku_name"),
                "attrs_text": st.get("attrs_text"),
                "status": st.get("status"),
                "status_label": "待确认" if st.get("status") == "pending" else "已确认",
                "start_stock": st.get("start_stock"),
                "current_book": int(sku.get("stock", 0)) if sku else None,
                "physical_qty": st.get("physical_qty"),
                "diff": st.get("diff"),
                "reason": st.get("reason"),
                "created_at": st.get("created_at"),
                "confirmed_at": st.get("confirmed_at"),
                "created_by_name": st.get("created_by_name"),
                "confirmed_by_name": st.get("confirmed_by_name"),
            }
        )
    return {"items": items, "total": total, "page": page, "size": size, "pages": (total + size - 1) // size}


def list_inventory(actor, sku_id: str, limit: int = 50) -> dict:
    sku = db.db.skus.find_one({"_id": sku_id})
    if not sku:
        raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
    if sku["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能查看本店商品库存")
    mvs = list(db.db.stock_movements.find({"sku_id": sku_id}).sort([("created_at", -1)]).limit(min(200, max(1, limit))))
    totals = {"sale_qty": 0, "restock_qty": 0, "loss_qty": 0, "gain_qty": 0}
    for m in db.db.stock_movements.find({"sku_id": sku_id}, {"type": 1, "qty": 1}):
        t = m.get("type")
        if t == "sale":
            totals["sale_qty"] += -int(m["qty"])
        elif t in ("restock_cancel", "restock_return"):
            totals["restock_qty"] += int(m["qty"])
        elif t == "count_loss":
            totals["loss_qty"] += -int(m["qty"])
        elif t == "count_gain":
            totals["gain_qty"] += int(m["qty"])
    return {
        "sku": {"sku_id": sku["_id"], "name": sku["name"], "attrs_text": sku.get("attrs_text"), "stock": int(sku.get("stock", 0)), "price": sku.get("price"), "status": sku.get("status")},
        "totals": totals,
        "movements": [_mv_public(m) for m in mvs],
    }
