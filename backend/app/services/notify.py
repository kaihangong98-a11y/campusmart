"""站内通知：可发送给指定用户、指定店铺（商家）或角色（如平台运营）。"""
from __future__ import annotations

from .. import db
from ..db import biz_now
from ..utils import new_id


def notify(
    title: str,
    body: str,
    kind: str = "info",
    link: str | None = None,
    user_ids: list[str] | None = None,
    store_ids: list[str] | None = None,
    roles: list[str] | None = None,
    ref_type: str | None = None,
    ref_id: str | None = None,
    session=None,
) -> str:
    nid = new_id("N")
    doc = {
        "_id": nid,
        "title": title,
        "body": body,
        "kind": kind,
        "link": link,
        "recipients": {
            "user_ids": user_ids or [],
            "store_ids": store_ids or [],
            "roles": roles or [],
        },
        "read_by": [],
        "ref_type": ref_type,
        "ref_id": ref_id,
        "created_at": biz_now(),
    }
    db.db.notifications.insert_one(doc, session=session)
    return nid
