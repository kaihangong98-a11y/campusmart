"""售后（退货申请 A-FR07）、平台争议复核（A-FR09）与退款重试。"""
from __future__ import annotations

from typing import Any

from pymongo.errors import DuplicateKeyError

from .. import db
from ..db import biz_now, run_tx
from ..utils import BizError, biz_date_of, new_id
from . import audit, notify, stock
from . import order_service
from .order_service import AFTER_SALE_LABELS, _after_sale_public, _line_public, _refund_public, recalc_order_refund_state

ACTIVE_STATUSES = ("pending_review", "approved", "received", "reviewing", "rejected")
TERMINAL_STATUSES = ("refunded", "rejected_final")


def _history_entry(status: str, actor, note: str | None = None, at=None) -> dict:
    return {
        "status": status,
        "status_label": AFTER_SALE_LABELS.get(status, status),
        "at": at or biz_now(),
        "by_name": getattr(actor, "name", None) or "系统",
        "role": getattr(actor, "role", None) or "system",
        "note": note,
    }


def _link_evidence(session, as_id: str, actor, evidence_ids: list[str], store_id: str) -> list[str]:
    """把买家上传的售后凭证关联到售后单（仅本人上传、尚未关联的凭证可绑定）。"""
    linked: list[str] = []
    for mid in evidence_ids or []:
        m = db.db.media.find_one({"_id": mid}, session=session)
        if not m:
            raise BizError(400, "EVIDENCE_INVALID", f"售后凭证 {mid} 不存在")
        if m.get("acl_user_id") != actor.user_id or m.get("owner_type") not in ("after_sale_pending", "after_sale"):
            raise BizError(403, "EVIDENCE_FORBIDDEN", "只能关联本人上传的售后凭证")
        db.db.media.update_one(
            {"_id": mid},
            {"$set": {"owner_type": "after_sale", "owner_id": as_id, "acl_user_id": actor.user_id, "store_id": store_id, "visibility": "restricted"}},
            session=session,
        )
        linked.append(mid)
    return linked


def _line_snapshot(line: dict) -> dict:
    return {
        "line_id": line["_id"],
        "order_id": line["order_id"],
        "sub_id": line["sub_id"],
        "store_id": line["store_id"],
        "store_name": line["store_name"],
        "sku_id": line["sku_id"],
        "name": line.get("name_snapshot"),
        "attrs_text": line.get("attrs_text"),
        "qty": line.get("qty"),
        "unit_price": line.get("unit_price"),
        "original_amount": line.get("original_amount"),
        "discount_share": line.get("discount_share"),
        "paid_amount": line.get("paid_amount"),
        "pay_time": line.get("pay_time"),
        "delivered_at": line.get("delivered_at"),
        "delivered_by_name": line.get("delivered_by_name"),
    }


def _existing_for_apply(existing: dict) -> dict:
    if existing["status"] in TERMINAL_STATUSES:
        raise BizError(
            409,
            "AFTER_SALE_CLOSED",
            f"该订单行的售后单已终结（{AFTER_SALE_LABELS.get(existing['status'], existing['status'])}），不能重复申请；同一订单行至多一次有效退款",
            {"after_sale_id": existing["_id"], "status": existing["status"]},
        )
    return {"already": True, "after_sale_id": existing["_id"], "after_sale": existing, "message": "该订单行已有待处理的售后申请，返回原申请"}


def apply_after_sale(actor, line_id: str, reason: str, evidence_ids: list[str] | None = None) -> dict:
    reason = (reason or "").strip()
    if len(reason) < 2:
        raise BizError(400, "REASON_REQUIRED", "请填写退货原因（至少 2 个字）")
    if evidence_ids is None:
        evidence_ids = []
    if not isinstance(evidence_ids, list):
        raise BizError(400, "EVIDENCE_INVALID", "凭证列表格式不正确")

    line = db.db.order_lines.find_one({"_id": line_id})
    if not line:
        raise BizError(404, "LINE_NOT_FOUND", "订单行不存在")
    if line["buyer_id"] != actor.user_id:
        raise BizError(403, "FORBIDDEN", "只能为本人订单申请售后")

    existing = db.db.after_sales.find_one({"line_id": line_id})
    if existing:
        return _existing_for_apply(existing)

    if line["fulfill_status"] not in ("delivered", "completed"):
        label = order_service.LINE_LABELS.get(line["fulfill_status"], line["fulfill_status"])
        raise BizError(
            409,
            "LINE_NOT_DELIVERED",
            f"仅已交付的订单行可申请退货（当前状态：{label}）；未交付的缺货商品由商家撤销后直接退款",
            {"fulfill_status": line["fulfill_status"]},
        )
    if line.get("refund_status") == "refunded" or int(line.get("refunded_amount") or 0) > 0:
        raise BizError(409, "LINE_REFUNDED", "该订单行已退款，不能再次申请")

    now = biz_now()

    def _tx(session) -> dict:
        again = db.db.after_sales.find_one({"line_id": line_id}, session=session)
        if again:
            return {"existing": again}
        cur_line = db.db.order_lines.find_one({"_id": line_id}, session=session)
        if cur_line["fulfill_status"] not in ("delivered", "completed"):
            raise BizError(409, "LINE_NOT_DELIVERED", "订单行状态已变化，当前不可申请退货", {"fulfill_status": cur_line["fulfill_status"]})
        as_id = new_id("AS")
        doc = {
            "_id": as_id,
            "order_id": line["order_id"],
            "line_id": line_id,
            "sub_id": line["sub_id"],
            "store_id": line["store_id"],
            "store_name": line["store_name"],
            "buyer_id": actor.user_id,
            "buyer_name": actor.name,
            "campus": line.get("campus"),
            "reason": reason,
            "evidence_ids": [],
            "status": "pending_review",
            "apply_amount": int(line["paid_amount"]),
            "refund_amount": int(line["paid_amount"]),
            "conclusion": None,
            "reject_reason": None,
            "inspection": None,
            "inspection_note": None,
            "applied_at": now,
            "reviewed_at": None,
            "reviewed_by": None,
            "reviewed_by_name": None,
            "approved_at": None,
            "received_at": None,
            "received_by": None,
            "received_by_name": None,
            "refunded_at": None,
            "refund_id": None,
            "appeal": None,
            "review": None,
            "history": [_history_entry("pending_review", actor, "买家提交退货申请")],
            "line_snapshot": _line_snapshot(line),
            "created_at": now,
            "updated_at": now,
        }
        db.db.after_sales.insert_one(doc, session=session)
        linked = _link_evidence(session, as_id, actor, evidence_ids, line["store_id"])
        if linked:
            db.db.after_sales.update_one({"_id": as_id}, {"$set": {"evidence_ids": linked}}, session=session)
            doc["evidence_ids"] = linked
        db.db.order_lines.update_one({"_id": line_id}, {"$set": {"after_sale_id": as_id, "after_sale_status": "pending_review"}}, session=session)
        audit.log(
            "after_sale", as_id, "apply", actor=actor, to_status="pending_review",
            extra={"order_id": line["order_id"], "line_id": line_id, "refund_amount": int(line["paid_amount"]), "reason": reason},
            at=now, session=session,
        )
        audit.log("order_line", line_id, "after_sale_apply", actor=actor, from_status=cur_line["fulfill_status"], to_status=cur_line["fulfill_status"], extra={"after_sale_id": as_id}, at=now, session=session)
        notify.notify(
            title="新的退货申请待审核",
            body=f"订单 {line['order_id']} 的「{line['name_snapshot']}（{line['attrs_text']}）」申请退货，原因：{reason}。请在“售后处理”中审核。",
            kind="after_sale", link=f"#/m/aftersales/{as_id}", store_ids=[line["store_id"]], ref_type="after_sale", ref_id=as_id, session=session,
        )
        notify.notify(
            title="退货申请已提交",
            body=f"「{line['name_snapshot']}（{line['attrs_text']}）」的退货申请已提交，等待商家审核。预计可退 ¥{int(line['paid_amount']) / 100:.2f}（按原实付）。",
            kind="after_sale", link=f"#/after-sales/{as_id}", user_ids=[actor.user_id], ref_type="after_sale", ref_id=as_id, session=session,
        )
        return {"created": as_id, "after_sale": doc}

    try:
        res = run_tx(_tx)
    except DuplicateKeyError:
        existing = db.db.after_sales.find_one({"line_id": line_id})
        if existing:
            return _existing_for_apply(existing)
        raise
    if res.get("existing"):
        return _existing_for_apply(res["existing"])
    return {"already": False, "after_sale_id": res["created"], "after_sale": res["after_sale"], "message": "退货申请已提交，等待商家审核"}


def _load_as_for_merchant(actor, as_id: str, session=None) -> dict:
    as_doc = db.db.after_sales.find_one({"_id": as_id}, session=session)
    if not as_doc:
        raise BizError(404, "AFTER_SALE_NOT_FOUND", "售后单不存在")
    if actor.role == "merchant" and as_doc["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能处理本店售后单")
    return as_doc


def review_after_sale(actor, as_id: str, decision: str, reason: str | None = None) -> dict:
    """商家审核：同意（转待退货）/ 拒绝（须说明原因，买家可申请平台复核）。"""
    if decision not in ("approve", "reject"):
        raise BizError(400, "INVALID_DECISION", "审核结论仅支持 approve（同意）或 reject（拒绝）")
    reason = (reason or "").strip()
    if decision == "reject" and len(reason) < 2:
        raise BizError(400, "REASON_REQUIRED", "拒绝退货须说明原因")

    def _tx(session) -> dict:
        as_doc = _load_as_for_merchant(actor, as_id, session)
        if as_doc["status"] != "pending_review":
            raise BizError(409, "INVALID_AFTER_SALE_STATE", f"当前售后状态为「{AFTER_SALE_LABELS.get(as_doc['status'], as_doc['status'])}」，不能审核", {"status": as_doc["status"]})
        now = biz_now()
        line = db.db.order_lines.find_one({"_id": as_doc["line_id"]}, session=session)
        if decision == "approve":
            new_status = "approved"
            db.db.after_sales.update_one(
                {"_id": as_id},
                {"$set": {"status": new_status, "reviewed_at": now, "reviewed_by": actor.user_id, "reviewed_by_name": actor.name, "approved_at": now, "conclusion": "同意退货，等待买家退回商品", "updated_at": now, "refund_amount": int(line["paid_amount"])},
                 "$push": {"history": _history_entry(new_status, actor, "商家审核同意退货，待买家退回商品", now)}},
                session=session,
            )
            line_status = "approved"
            buyer_body = f"商家已同意「{as_doc['line_snapshot'].get('name')}」的退货申请，请按约定方式退回商品。商家确认收到退货后按原实付 ¥{int(line['paid_amount']) / 100:.2f} 退款。"
            title = "退货申请已通过"
        else:
            new_status = "rejected"
            db.db.after_sales.update_one(
                {"_id": as_id},
                {"$set": {"status": new_status, "reviewed_at": now, "reviewed_by": actor.user_id, "reviewed_by_name": actor.name, "reject_reason": reason, "conclusion": "拒绝退货", "updated_at": now},
                 "$push": {"history": _history_entry(new_status, actor, f"商家拒绝退货：{reason}", now)}},
                session=session,
            )
            line_status = "rejected"
            buyer_body = f"商家拒绝了「{as_doc['line_snapshot'].get('name')}」的退货申请，原因：{reason}。如不认可，可申请平台复核。"
            title = "退货申请被拒绝"
        db.db.order_lines.update_one({"_id": as_doc["line_id"]}, {"$set": {"after_sale_status": line_status}}, session=session)
        audit.log(
            "after_sale", as_id, "merchant_review", actor=actor, from_status="pending_review", to_status=new_status,
            reason=reason or None, extra={"decision": decision}, at=now, session=session,
        )
        notify.notify(
            title=title, body=buyer_body, kind="after_sale", link=f"#/after-sales/{as_id}",
            user_ids=[as_doc["buyer_id"]], ref_type="after_sale", ref_id=as_id, session=session,
        )
        return {"status": new_status}

    res = run_tx(_tx)
    return {"after_sale_id": as_id, "status": res["status"], "status_label": AFTER_SALE_LABELS.get(res["status"])}


def receive_return(actor, as_id: str, inspection: str, note: str | None = None) -> dict:
    """商家确认收到退货并记录验收结论：完好 → 增加可售；破损 → 保留凭证、记录处置、不增加可售。"""
    if inspection not in ("good", "damaged"):
        raise BizError(400, "INVALID_INSPECTION", "验收结论仅支持 good（完好可再售）或 damaged（破损不可售）")
    note = (note or "").strip() or None
    restocked = False

    def _tx(session) -> dict:
        nonlocal restocked
        as_doc = _load_as_for_merchant(actor, as_id, session)
        if as_doc["status"] != "approved":
            raise BizError(409, "INVALID_AFTER_SALE_STATE", f"当前售后状态为「{AFTER_SALE_LABELS.get(as_doc['status'], as_doc['status'])}」，只有“待退货”状态才能确认收货", {"status": as_doc["status"]})
        now = biz_now()
        line = db.db.order_lines.find_one({"_id": as_doc["line_id"]}, session=session)
        qty = int(line["qty"])
        if inspection == "good":
            db.db.skus.update_one({"_id": line["sku_id"]}, {"$inc": {"stock": qty}, "$set": {"updated_at": now}}, session=session)
            stock.record_movement(
                session, sku_id=line["sku_id"], store_id=line["store_id"], mv_type="restock_return", qty=qty,
                ref_order_id=line["order_id"], ref_line_id=line["_id"], ref_id=as_id,
                note=f"退货验收完好，入库可再售（售后单 {as_id}）", operator=actor, idem_key=f"restock_return:{line['_id']}", at=now,
            )
            restocked = True
            conclusion = "确认收到退货，验收完好，已回补可售库存"
        else:
            # 破损：不增加可售数，仅记录处置
            stock.record_movement(
                session, sku_id=line["sku_id"], store_id=line["store_id"], mv_type="damage", qty=0,
                ref_order_id=line["order_id"], ref_line_id=line["_id"], ref_id=as_id,
                note=f"破损退货：保留凭证并记录处置，不增加可售数（售后单 {as_id}）{('：' + note) if note else ''}",
                operator=actor, idem_key=f"damage:{line['_id']}", at=now,
            )
            conclusion = "确认收到退货，验收破损，不增加可售库存"

        db.db.after_sales.update_one(
            {"_id": as_id},
            {"$set": {"status": "received", "received_at": now, "received_by": actor.user_id, "received_by_name": actor.name, "inspection": inspection, "inspection_note": note, "conclusion": conclusion, "updated_at": now},
             "$push": {"history": _history_entry("received", actor, conclusion + (f"（{note}）" if note else ""), now)}},
            session=session,
        )
        db.db.order_lines.update_one({"_id": line["_id"]}, {"$set": {"after_sale_status": "received"}}, session=session)
        audit.log(
            "after_sale", as_id, "receive_return", actor=actor, from_status="approved", to_status="received",
            reason=note, extra={"inspection": inspection, "restock_qty": qty if inspection == "good" else 0}, at=now, session=session,
        )
        audit.log(
            "order_line", line["_id"], "return_received", actor=actor, from_status="delivered", to_status="delivered",
            extra={"inspection": inspection, "restock_qty": qty if inspection == "good" else 0}, at=now, session=session,
        )
        notify.notify(
            title="商家已收到退货",
            body=(
                f"商家已收到「{line['name_snapshot']}」的退货，验收结论：{'完好，可再售' if inspection == 'good' else '破损，不可再售（不增加可售库存）'}。"
                f"退款金额 ¥{int(line['paid_amount']) / 100:.2f} 将由商家确认后退回。"
            ),
            kind="after_sale", link=f"#/after-sales/{as_id}", user_ids=[as_doc["buyer_id"]], ref_type="after_sale", ref_id=as_id, session=session,
        )
        return {"restocked": inspection == "good"}

    res = run_tx(_tx)
    if restocked:
        line = db.db.order_lines.find_one({"_id": db.db.after_sales.find_one({"_id": as_id})["line_id"]}, {"sku_id": 1})
        if line:
            stock.invalidate_stock([line["sku_id"]])
    return {"after_sale_id": as_id, "status": "received", "status_label": AFTER_SALE_LABELS["received"], "restocked": bool(res.get("restocked")), "message": "已确认收货" + ("，可售库存已回补" if res.get("restocked") else "，破损退货不增加可售库存")}


def _apply_return_refund_success(session, line: dict, as_doc: dict, refund: dict, actor, now, prev_status: str, order_id: str | None = None) -> dict:
    """退货退款成功后的统一记账：订单行、售后单、主单净额、审计、通知。"""
    db.db.order_lines.update_one(
        {"_id": line["_id"]},
        {"$set": {"refunded_amount": int(refund["amount"]), "refund_status": "refunded", "refund_id": refund["_id"], "after_sale_status": "refunded"}},
        session=session,
    )
    db.db.after_sales.update_one(
        {"_id": as_doc["_id"]},
        {"$set": {"status": "refunded", "refunded_at": now, "refund_id": refund["_id"], "refund_amount": int(refund["amount"]), "conclusion": "退货退款完成，按原实付金额退回", "updated_at": now},
         "$push": {"history": _history_entry("refunded", actor, f"退款 ¥{int(refund['amount']) / 100:.2f} 已退回（原实付）", now)}},
        session=session,
    )
    order_state = recalc_order_refund_state(session, line["order_id"], now)
    audit.log(
        "after_sale", as_doc["_id"], "refund", actor=actor, from_status=prev_status, to_status="refunded",
        extra={"refund_id": refund["_id"], "amount": int(refund["amount"]), "kind": "return"}, at=now, session=session,
    )
    audit.log(
        "refund", refund["_id"], "success", actor=actor, to_status="success",
        extra={"order_id": line["order_id"], "line_id": line["_id"], "amount": int(refund["amount"]), "kind": "return", "after_sale_id": as_doc["_id"]}, at=now, session=session,
    )
    audit.log(
        "order", line["order_id"], "refund_applied", actor=actor, to_status=order_state["status"],
        extra={"refunded_total": order_state["refunded_total"], "net_amount": order_state["net_amount"]}, at=now, session=session,
    )
    notify.notify(
        title="退货退款已完成",
        body=(
            f"订单 {line['order_id']} 的「{line['name_snapshot']}（{line['attrs_text']}）」退货已完成，按原实付退款 ¥{int(refund['amount']) / 100:.2f}。"
            f"主单实收 ¥{order_state['paid_amount'] / 100:.2f}，已退 ¥{order_state['refunded_total'] / 100:.2f}，净额 ¥{order_state['net_amount'] / 100:.2f}。"
        ),
        kind="refund", link=f"#/orders/{line['order_id']}", user_ids=[line["buyer_id"]], ref_type="order", ref_id=line["order_id"], session=session,
    )
    return order_state


def refund_after_sale(actor, as_id: str, simulate_fail: bool = False) -> dict:
    """商家在确认收到退货后退款（按原实付整行退款）。同一行至多一条退款记录，重试复用原记录。"""
    def _tx(session) -> dict:
        as_doc = _load_as_for_merchant(actor, as_id, session)
        line = db.db.order_lines.find_one({"_id": as_doc["line_id"]}, session=session)
        now = biz_now()
        refund = db.db.refunds.find_one({"line_id": line["_id"]}, session=session)
        if refund and refund["status"] == "success":
            return {"ok": True, "already": True, "refund_id": refund["_id"]}
        if as_doc["status"] not in ("received", "refunded"):
            raise BizError(409, "INVALID_AFTER_SALE_STATE", f"当前售后状态为「{AFTER_SALE_LABELS.get(as_doc['status'], as_doc['status'])}」，须先确认收到退货才能退款", {"status": as_doc["status"]})
        if as_doc["status"] == "refunded" and refund:
            return {"ok": True, "already": True, "refund_id": refund["_id"]}

        amount = int(line["paid_amount"])
        if not refund:
            refund = {
                "_id": new_id("R"),
                "order_id": line["order_id"],
                "line_id": line["_id"],
                "sub_id": line["sub_id"],
                "store_id": line["store_id"],
                "store_name": line["store_name"],
                "buyer_id": line["buyer_id"],
                "buyer_name": line.get("buyer_name"),
                "amount": amount,
                "kind": "return",
                "status": "failed" if simulate_fail else "success",
                "after_sale_id": as_id,
                "reason": as_doc.get("reason"),
                "idem_key": f"return:{line['_id']}",
                "attempt": 1,
                "created_at": now,
                "biz_date": biz_date_of(now),
                "pay_date": line.get("pay_date"),
                "operator_id": actor.user_id,
                "operator_name": actor.name,
                "note": "模拟退款失败：未冲减净额，可重试" if simulate_fail else "退货退款：按原实付金额整行退回",
            }
            db.db.refunds.insert_one(refund, session=session)
        else:
            # 之前的失败记录重试
            if simulate_fail:
                return {"ok": False, "already": False, "refund_id": refund["_id"]}
            db.db.refunds.update_one(
                {"_id": refund["_id"], "status": {"$ne": "success"}},
                {"$set": {"status": "success", "retried_at": now, "operator_id": actor.user_id, "operator_name": actor.name, "note": "重试退款成功"},
                 "$inc": {"attempt": 1}},
                session=session,
            )
            refund = db.db.refunds.find_one({"_id": refund["_id"]}, session=session)

        if refund["status"] == "failed":
            db.db.order_lines.update_one({"_id": line["_id"]}, {"$set": {"refund_status": "failed", "refund_id": refund["_id"]}}, session=session)
            db.db.after_sales.update_one(
                {"_id": as_id},
                {"$set": {"updated_at": now}, "$push": {"history": _history_entry("received", actor, "模拟退款失败：未冲减净额，售后单保持“已收到退货”，可重试退款", now)}},
                session=session,
            )
            audit.log("after_sale", as_id, "refund_failed", actor=actor, from_status="received", to_status="received", reason="模拟退款失败", extra={"refund_id": refund["_id"], "amount": amount}, at=now, session=session)
            notify.notify(
                title="退款处理中（模拟退款失败）",
                body=f"订单 {line['order_id']} 的退货退款 ¥{amount / 100:.2f} 暂未到账，商家将重试退款；期间主单净额暂不冲减。",
                kind="warn", link=f"#/orders/{line['order_id']}", user_ids=[line["buyer_id"]], ref_type="order", ref_id=line["order_id"], session=session,
            )
            return {"ok": False, "already": False, "refund_id": refund["_id"]}

        _apply_return_refund_success(session, line, as_doc, refund, actor, now, prev_status=as_doc["status"], order_id=line["order_id"])
        return {"ok": True, "already": False, "refund_id": refund["_id"]}

    res = run_tx(_tx)
    refund = db.db.refunds.find_one({"_id": res["refund_id"]})
    out = {
        "after_sale_id": as_id,
        "ok": bool(res.get("ok")),
        "already": bool(res.get("already")),
        "refund": _refund_public(refund) if refund else None,
        "status": db.db.after_sales.find_one({"_id": as_id})["status"],
    }
    if not res.get("ok"):
        raise BizError(
            402,
            "REFUND_FAILED",
            "模拟退款失败：退款未成功，未冲减主单净额；售后单保持“已收到退货”，可稍后重试退款",
            out,
        )
    out["message"] = "该售后单已退款，返回原退款结果，未重复退款" if res.get("already") else "退款成功，已按原实付金额退回"
    return out


def retry_refund(actor, refund_id: str) -> dict:
    """商家重试失败退款：复用原退款记录（同一行至多一条），不新增退款、不重复回补库存。"""
    pre = db.db.refunds.find_one({"_id": refund_id})
    if not pre:
        raise BizError(404, "REFUND_NOT_FOUND", "退款记录不存在")
    if actor.role == "merchant" and pre["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能处理本店退款记录")
    if pre["status"] == "success":
        return {"already": True, "refund": _refund_public(pre), "order_id": pre["order_id"], "message": "该退款已成功，返回原结果，未产生新退款"}

    def _tx(session) -> dict:
        r = db.db.refunds.find_one({"_id": refund_id}, session=session)
        if r["status"] == "success":
            return {"already": True, "sku_id": None}
        now = biz_now()
        upd = db.db.refunds.update_one(
            {"_id": refund_id, "status": {"$ne": "success"}},
            {"$set": {"status": "success", "retried_at": now, "operator_id": actor.user_id, "operator_name": actor.name, "note": (r.get("note") or "") + "；重试退款成功"},
             "$inc": {"attempt": 1}},
            session=session,
        )
        if upd.modified_count == 0:
            return {"already": True, "sku_id": None}
        r = db.db.refunds.find_one({"_id": refund_id}, session=session)
        line = db.db.order_lines.find_one({"_id": r["line_id"]}, session=session)
        if r["kind"] == "cancel":
            db.db.order_lines.update_one(
                {"_id": line["_id"]},
                {"$set": {"refunded_amount": int(r["amount"]), "refund_status": "refunded", "refund_id": refund_id}},
                session=session,
            )
            order_state = recalc_order_refund_state(session, r["order_id"], now)
            audit.log("refund", refund_id, "retry_success", actor=actor, from_status="failed", to_status="success", extra={"order_id": r["order_id"], "amount": int(r["amount"]), "kind": "cancel"}, at=now, session=session)
            audit.log("order", r["order_id"], "refund_applied", actor=actor, to_status=order_state["status"], extra={"refunded_total": order_state["refunded_total"], "net_amount": order_state["net_amount"]}, at=now, session=session)
            notify.notify(
                title="缺货撤销退款已到账（重试成功）",
                body=f"订单 {r['order_id']} 的缺货撤销退款 ¥{int(r['amount']) / 100:.2f} 已退回。主单净额 ¥{order_state['net_amount'] / 100:.2f}。",
                kind="refund", link=f"#/orders/{r['order_id']}", user_ids=[r["buyer_id"]], ref_type="order", ref_id=r["order_id"], session=session,
            )
            return {"already": False, "sku_id": None}
        # 退货退款
        as_doc = db.db.after_sales.find_one({"_id": r.get("after_sale_id")}, session=session)
        _apply_return_refund_success(session, line, as_doc, r, actor, now, prev_status=as_doc["status"], order_id=line["order_id"])
        return {"already": False, "sku_id": None}

    res = run_tx(_tx)
    refund = db.db.refunds.find_one({"_id": refund_id})
    return {
        "already": bool(res.get("already")),
        "refund": _refund_public(refund),
        "order_id": refund["order_id"],
        "message": "该退款已成功，返回原结果" if res.get("already") else "重试退款成功，未新增退款记录",
    }


def appeal_after_sale(actor, as_id: str, reason: str, evidence_ids: list[str] | None = None) -> dict:
    """买家对商家拒绝不服，申请平台复核。"""
    reason = (reason or "").strip()
    if len(reason) < 2:
        raise BizError(400, "REASON_REQUIRED", "请填写异议理由（至少 2 个字）")
    evidence_ids = evidence_ids or []
    if not isinstance(evidence_ids, list):
        raise BizError(400, "EVIDENCE_INVALID", "凭证列表格式不正确")

    def _tx(session) -> dict:
        as_doc = db.db.after_sales.find_one({"_id": as_id}, session=session)
        if not as_doc:
            raise BizError(404, "AFTER_SALE_NOT_FOUND", "售后单不存在")
        if as_doc["buyer_id"] != actor.user_id:
            raise BizError(403, "FORBIDDEN", "只能对本人的售后单提出异议")
        if as_doc["status"] != "rejected":
            raise BizError(409, "INVALID_AFTER_SALE_STATE", f"当前售后状态为「{AFTER_SALE_LABELS.get(as_doc['status'], as_doc['status'])}」，只有被拒绝的申请可申请平台复核", {"status": as_doc["status"]})
        now = biz_now()
        linked = _link_evidence(session, as_id, actor, evidence_ids, as_doc["store_id"])
        all_evidence = list(as_doc.get("evidence_ids") or [])
        for mid in linked:
            if mid not in all_evidence:
                all_evidence.append(mid)
        appeal = {"reason": reason, "evidence_ids": linked, "at": now, "by_name": actor.name, "status": "pending"}
        db.db.after_sales.update_one(
            {"_id": as_id},
            {"$set": {"status": "reviewing", "appeal": appeal, "evidence_ids": all_evidence, "updated_at": now},
             "$push": {"history": _history_entry("reviewing", actor, f"买家申请平台复核：{reason}", now)}},
            session=session,
        )
        db.db.order_lines.update_one({"_id": as_doc["line_id"]}, {"$set": {"after_sale_status": "reviewing"}}, session=session)
        audit.log("after_sale", as_id, "appeal", actor=actor, from_status="rejected", to_status="reviewing", reason=reason, extra={"store_id": as_doc["store_id"]}, at=now, session=session)
        notify.notify(
            title="售后争议待复核",
            body=f"买家对订单 {as_doc['order_id']} 的售后拒绝提出异议：{reason}。请平台运营复核。",
            kind="dispute", link=f"#/ops/disputes/{as_id}", roles=["ops"], ref_type="after_sale", ref_id=as_id, session=session,
        )
        notify.notify(
            title="买家已申请平台复核",
            body=f"订单 {as_doc['order_id']} 的售后申请被买家提出异议，平台复核期间请保留相关凭证。",
            kind="dispute", link=f"#/m/aftersales/{as_id}", store_ids=[as_doc["store_id"]], ref_type="after_sale", ref_id=as_id, session=session,
        )
        return {"ok": True}

    run_tx(_tx)
    return {"after_sale_id": as_id, "status": "reviewing", "status_label": AFTER_SALE_LABELS["reviewing"], "message": "已提交平台复核，复核结果将通知双方"}


def ops_review_dispute(actor, as_id: str, decision: str, reason: str) -> dict:
    """平台运营复核：改判同意（沿用原申请与金额，转回待退货）/ 维持拒绝。"""
    if decision not in ("overturn", "uphold"):
        raise BizError(400, "INVALID_DECISION", "复核结论仅支持 overturn（改判同意退货）或 uphold（维持拒绝）")
    reason = (reason or "").strip()
    if len(reason) < 2:
        raise BizError(400, "REASON_REQUIRED", "请填写复核理由（至少 2 个字）")

    # 复核人不得同时作为涉事店铺经办人（在事务外先做一次检查，事务内再校验一次）
    as_pre = db.db.after_sales.find_one({"_id": as_id})
    if not as_pre:
        raise BizError(404, "AFTER_SALE_NOT_FOUND", "售后单不存在")
    _assert_reviewer_independent(actor, as_pre["store_id"])

    def _tx(session) -> dict:
        as_doc = db.db.after_sales.find_one({"_id": as_id}, session=session)
        if as_doc["status"] != "reviewing":
            raise BizError(409, "INVALID_AFTER_SALE_STATE", f"当前售后状态为「{AFTER_SALE_LABELS.get(as_doc['status'], as_doc['status'])}」，不在平台复核环节", {"status": as_doc["status"]})
        _assert_reviewer_independent(actor, as_doc["store_id"])
        now = biz_now()
        review = {
            "reviewer_id": actor.user_id,
            "reviewer_name": actor.name,
            "decision": decision,
            "decision_label": "改判：同意退货" if decision == "overturn" else "维持拒绝",
            "reason": reason,
            "at": now,
        }
        line = db.db.order_lines.find_one({"_id": as_doc["line_id"]}, session=session)
        if decision == "overturn":
            new_status = "approved"
            db.db.after_sales.update_one(
                {"_id": as_id},
                {"$set": {
                    "status": new_status, "review": review, "approach": "overturn", "reviewed_at": as_doc.get("reviewed_at"), "approved_at": now,
                    "conclusion": "平台复核改判：同意退货（沿用原申请与金额，转回待退货环节）", "updated_at": now,
                    # 原拒绝意见 reject_reason、 refund_amount 保留不变
                }, "$push": {"history": _history_entry(new_status, actor, f"平台复核改判同意退货，转回待退货；理由：{reason}", now)}},
                session=session,
            )
            line_status = "approved"
            audit_action = "ops_overturn"
            buyer_title = "平台复核结果：改判同意退货"
            buyer_body = f"您对订单 {as_doc['order_id']} 的售后异议已复核：改判同意退货，沿用原申请与退款金额 ¥{int(as_doc['refund_amount']) / 100:.2f}，请退回商品，待商家确认收货后退款。复核理由：{reason}"
            store_body = f"订单 {as_doc['order_id']} 的售后申请经平台复核改判为同意退货，售后单转回“待退货”，请按流程处理。复核理由：{reason}"
        else:
            new_status = "rejected_final"
            db.db.after_sales.update_one(
                {"_id": as_id},
                {"$set": {"status": new_status, "review": review, "approach": "uphold", "conclusion": "平台复核：维持商家拒绝", "updated_at": now},
                 "$push": {"history": _history_entry(new_status, actor, f"平台复核维持拒绝；理由：{reason}", now)}},
                session=session,
            )
            line_status = "rejected_final"
            audit_action = "ops_uphold"
            buyer_title = "平台复核结果：维持拒绝"
            buyer_body = f"您对订单 {as_doc['order_id']} 的售后异议经复核：维持商家拒绝，原拒绝意见“{as_doc.get('reject_reason') or ''}”保留。复核理由：{reason}。本售后单已终结。"
            store_body = f"订单 {as_doc['order_id']} 的售后争议经平台复核维持拒绝，原拒绝意见保留。复核理由：{reason}"
        db.db.order_lines.update_one({"_id": as_doc["line_id"]}, {"$set": {"after_sale_status": line_status}}, session=session)
        audit.log(
            "after_sale", as_id, audit_action, actor=actor, from_status="reviewing", to_status=new_status, reason=reason,
            extra={"store_id": as_doc["store_id"], "refund_amount": int(as_doc["refund_amount"]), "kept_reject_reason": as_doc.get("reject_reason")},
            at=now, session=session,
        )
        notify.notify(title=buyer_title, body=buyer_body, kind="dispute", link=f"#/after-sales/{as_id}", user_ids=[as_doc["buyer_id"]], ref_type="after_sale", ref_id=as_id, session=session)
        notify.notify(title="平台复核结果", body=store_body, kind="dispute", link=f"#/m/aftersales/{as_id}", store_ids=[as_doc["store_id"]], ref_type="after_sale", ref_id=as_id, session=session)
        return {"status": new_status}

    res = run_tx(_tx)
    return {
        "after_sale_id": as_id,
        "status": res["status"],
        "status_label": AFTER_SALE_LABELS.get(res["status"]),
        "message": "复核完成：改判同意退货，售后单已转回待退货（未立即退款，未生成新售后单）" if res["status"] == "approved" else "复核完成：维持拒绝，双方意见与退款金额均保持不变",
    }


def _assert_reviewer_independent(actor, store_id: str) -> None:
    if actor.role == "merchant":
        raise BizError(403, "FORBIDDEN_ROLE", "商家不能复核本店或他店的售后争议")
    user = db.db.users.find_one({"_id": actor.user_id}, {"store_ids": 1}) or {}
    store = db.db.stores.find_one({"_id": store_id}, {"owner_id": 1}) or {}
    if store_id in (user.get("store_ids") or []) or store.get("owner_id") == actor.user_id:
        raise BizError(403, "REVIEWER_CONFLICT", "复核人不得同时作为涉事店铺经办人")


# ---------------------------------------------------------------------------
# 查询视图
# ---------------------------------------------------------------------------
def _actions_for(as_doc: dict, actor) -> dict:
    st = as_doc["status"]
    if actor.role == "buyer":
        return {"can_appeal": st == "rejected", "can_apply": False, "can_review": False, "can_receive": False, "can_refund": False}
    if actor.role == "merchant":
        return {
            "can_review": st == "pending_review",
            "can_receive": st == "approved",
            "can_refund": st in ("received",) or (st == "refunded" and False),
            "can_appeal": False,
        }
    if actor.role == "ops":
        return {"can_review_dispute": st == "reviewing", "can_appeal": False, "can_review": False, "can_receive": False, "can_refund": False}
    return {}


def after_sale_detail(actor, as_id: str) -> dict:
    as_doc = db.db.after_sales.find_one({"_id": as_id})
    if not as_doc:
        raise BizError(404, "AFTER_SALE_NOT_FOUND", "售后单不存在")
    if actor.role == "buyer" and as_doc["buyer_id"] != actor.user_id:
        raise BizError(403, "FORBIDDEN", "无权查看他人的售后单")
    if actor.role == "merchant" and as_doc["store_id"] != actor.store_id:
        raise BizError(403, "FORBIDDEN_STORE", "只能查看本店售后单")

    order = db.db.orders.find_one({"_id": as_doc["order_id"]}, {"_id": 1, "buyer_name": 1, "pay_time": 1, "pay_date": 1, "campus": 1}) or {}
    line = db.db.order_lines.find_one({"_id": as_doc["line_id"]}) or {}
    refund = db.db.refunds.find_one({"line_id": as_doc["line_id"]}) if as_doc.get("refund_id") or as_doc["status"] in ("received", "refunded") else None
    if refund is None and as_doc["status"] in ("received", "refunded"):
        refund = db.db.refunds.find_one({"after_sale_id": as_id})
    media = list(db.db.media.find({"owner_type": "after_sale", "owner_id": as_id}).sort("seq", 1))
    delivery = db.db.deliveries.find_one({"sub_id": as_doc["sub_id"], "line_ids": as_doc["line_id"]})
    logs = list(
        db.db.audit_logs.find({"$or": [{"obj_type": "after_sale", "obj_id": as_id}, {"obj_type": "refund", "obj_id": {"$in": [refund["_id"]] if refund else ["-"]}}]}).sort("at", 1)
    )
    out = _after_sale_public(as_doc)
    out.update(
        {
            "order": {"order_id": order.get("_id"), "buyer_name": order.get("buyer_name"), "pay_time": order.get("pay_time"), "pay_date": order.get("pay_date"), "campus": order.get("campus")},
            "line": _line_public(line) if line else None,
            "refund": _refund_public(refund) if refund else None,
            "media": [
                {"media_id": m["_id"], "kind": m.get("kind"), "title": m.get("title"), "mime": m.get("mime"), "seq": m.get("seq"), "source": m.get("source")}
                for m in media
            ],
            "delivery": {"delivery_id": delivery["_id"], "at": delivery.get("at"), "operator_name": delivery.get("operator_name"), "mode": delivery.get("mode"), "pickup_verified": delivery.get("pickup_verified")} if delivery else None,
            "audit": [
                {"at": lg.get("at"), "action": lg.get("action"), "from_status": lg.get("from_status"), "to_status": lg.get("to_status"), "operator_name": lg.get("operator_name"), "role": lg.get("role"), "reason": lg.get("reason")}
                for lg in logs
            ],
            "actions": _actions_for(as_doc, actor),
        }
    )
    return out


def list_after_sales(actor, status: str | None = None, page: int = 1, size: int = 10) -> dict:
    page = max(1, int(page))
    size = min(50, max(1, int(size)))
    q: dict[str, Any] = {}
    if actor.role == "buyer":
        q["buyer_id"] = actor.user_id
    elif actor.role == "merchant":
        q["store_id"] = actor.store_id
    if status and status != "all":
        if status == "active":
            q["status"] = {"$in": ["pending_review", "approved", "received", "reviewing"]}
        elif status == "dispute":
            q["status"] = "reviewing"
        else:
            q["status"] = status
    if actor.role == "ops" and status == "disputes_todo":
        q["status"] = "reviewing"
    total = db.db.after_sales.count_documents(q)
    docs = list(db.db.after_sales.find(q).sort([("created_at", -1), ("_id", -1)]).skip((page - 1) * size).limit(size))
    items = []
    for a in docs:
        item = _after_sale_public(a)
        item["created_at"] = a.get("created_at")
        items.append(item)
    return {"items": items, "total": total, "page": page, "size": size, "pages": (total + size - 1) // size}
