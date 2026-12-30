"""站内通知：按当前身份（用户 / 店铺 / 角色）拉取，支持已读标记。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import db
from ..security import Actor, get_actor
from ..utils import BizError

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _visible_query(actor: Actor) -> dict:
    ors: list[dict] = [{"recipients.user_ids": actor.user_id}, {"recipients.roles": actor.role}]
    if actor.role == "merchant" and actor.store_id:
        ors.append({"recipients.store_ids": actor.store_id})
    return {"$or": ors, "read_by": {"$ne": actor.user_id}}


@router.get("")
def list_notifications(actor: Actor = Depends(get_actor)) -> dict:
    q = _visible_query(actor)
    unread = db.db.notifications.count_documents(q)
    docs = list(db.db.notifications.find(q).sort([("created_at", -1), ("_id", -1)]).limit(50))
    items = []
    for d in docs:
        items.append(
            {
                "notification_id": d["_id"],
                "title": d.get("title"),
                "body": d.get("body"),
                "kind": d.get("kind"),
                "link": d.get("link"),
                "ref_type": d.get("ref_type"),
                "ref_id": d.get("ref_id"),
                "created_at": d.get("created_at"),
                "read": actor.user_id in (d.get("read_by") or []),
            }
        )
    return {"items": items, "unread": unread}


@router.post("/{notification_id}/read")
def mark_read(notification_id: str, actor: Actor = Depends(get_actor)) -> dict:
    doc = db.db.notifications.find_one({"_id": notification_id})
    if not doc:
        raise BizError(404, "NOTIFICATION_NOT_FOUND", "通知不存在")
    vis = _visible_query(actor)
    ok = db.db.notifications.find_one({"_id": notification_id, **vis})
    if not ok and actor.user_id not in (doc.get("read_by") or []):
        raise BizError(403, "FORBIDDEN", "无权操作该通知")
    db.db.notifications.update_one({"_id": notification_id}, {"$addToSet": {"read_by": actor.user_id}})
    return {"ok": True, "unread": db.db.notifications.count_documents(_visible_query(actor))}


@router.post("/read-all")
def mark_all_read(actor: Actor = Depends(get_actor)) -> dict:
    q = _visible_query(actor)
    res = db.db.notifications.update_many(q, {"$addToSet": {"read_by": actor.user_id}})
    return {"ok": True, "updated": res.modified_count, "unread": 0}
