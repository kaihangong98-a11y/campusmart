"""变更历史与操作审计。"""
from __future__ import annotations

from .. import db
from ..utils import new_id
from ..db import biz_now


def log(
    obj_type: str,
    obj_id: str,
    action: str,
    actor=None,
    from_status: str | None = None,
    to_status: str | None = None,
    reason: str | None = None,
    extra: dict | None = None,
    at=None,
    session=None,
) -> str:
    """记录关键操作：对象、原状态、新状态、执行人、时间、原因。"""
    log_id = new_id("AUD")
    doc = {
        "_id": log_id,
        "obj_type": obj_type,
        "obj_id": obj_id,
        "action": action,
        "from_status": from_status,
        "to_status": to_status,
        "operator_id": getattr(actor, "user_id", None) or "system",
        "operator_name": getattr(actor, "name", None) or "系统",
        "role": getattr(actor, "role", None) or "system",
        "reason": reason,
        "extra": extra or {},
        "at": at or biz_now(),
    }
    db.db.audit_logs.insert_one(doc, session=session)
    return log_id
