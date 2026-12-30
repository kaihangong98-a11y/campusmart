"""媒体：上传、元数据与带权限校验的文件读取（商品图集、开箱视频、售后凭证）。"""
from __future__ import annotations

import mimetypes
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from .. import config, db
from ..db import biz_now
from ..security import Actor, get_actor, optional_actor
from ..services import audit
from ..utils import BizError, new_id

router = APIRouter(tags=["media"])

ALLOWED_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".svg": "image/svg+xml",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".ogg": "video/ogg",
}
PURPOSE_LABEL = {"sku": "商品图集", "after_sale": "售后凭证", "unboxing": "开箱视频/图片"}


def media_public(m: dict) -> dict:
    exists = (config.UPLOAD_DIR / m.get("stored_path", "")).is_file() if m.get("stored_path") else False
    return {
        "media_id": m["_id"],
        "kind": m.get("kind"),
        "mime": m.get("mime"),
        "title": m.get("title"),
        "original_name": m.get("original_name"),
        "size": m.get("size"),
        "owner_type": m.get("owner_type"),
        "owner_id": m.get("owner_id"),
        "visibility": m.get("visibility"),
        "seq": m.get("seq", 0),
        "source": m.get("source"),
        "url": f"/api/media/{m['_id']}",
        "available": exists,
        "created_at": m.get("created_at"),
    }


def _check_acl(actor: Actor | None, m: dict) -> tuple[bool, str]:
    if m.get("visibility") == "public":
        return True, ""
    if not actor:
        return False, "该资料为受限内容，请先登录后再访问"
    if actor.role == "ops":
        return True, ""
    if m.get("acl_user_id") and actor.user_id == m.get("acl_user_id"):
        return True, ""
    if actor.role == "merchant" and m.get("owner_type") == "after_sale" and m.get("store_id") == actor.store_id:
        return True, ""
    return False, "无权访问该受限资料"


@router.post("/api/media/upload")
async def upload_media(
    file: UploadFile = File(...),
    purpose: str = Form(...),
    title: str | None = Form(None),
    owner_id: str | None = Form(None),
    actor: Actor = Depends(get_actor),
) -> dict:
    if purpose not in PURPOSE_LABEL:
        raise BizError(400, "INVALID_PURPOSE", "媒体用途仅支持 sku（商品图集）、after_sale（售后凭证）、unboxing（开箱记录）")
    if purpose == "sku" and actor.role != "merchant":
        raise BizError(403, "FORBIDDEN_ROLE", "只有商家可以上传商品图集")
    if purpose in ("after_sale", "unboxing") and actor.role != "buyer":
        raise BizError(403, "FORBIDDEN_ROLE", "只有买家可以上传售后凭证或开箱记录")

    ext = Path(file.filename or "").suffix.lower()
    mime = ALLOWED_EXT.get(ext)
    if not mime:
        raise BizError(400, "INVALID_MEDIA_TYPE", "仅支持图片（png/jpg/webp/gif/svg）或视频（mp4/webm/mov/ogg）")
    ctype = (file.content_type or "").lower()
    if ctype and not (ctype.startswith("image/") or ctype.startswith("video/")):
        raise BizError(400, "INVALID_MEDIA_TYPE", "文件内容类型不是图片或视频")

    if purpose == "unboxing":
        if not owner_id:
            raise BizError(400, "ORDER_REQUIRED", "开箱记录须关联订单号")
        order = db.db.orders.find_one({"_id": owner_id})
        if not order:
            raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
        if order["buyer_id"] != actor.user_id:
            raise BizError(403, "FORBIDDEN", "只能为本人订单上传开箱记录")
        if order.get("pay_status") != "paid":
            raise BizError(409, "ORDER_NOT_PAID", "只有已支付订单可以上传开箱记录")

    media_id = new_id("MD")
    subdir = {"sku": "sku", "after_sale": "after_sale", "unboxing": "unboxing"}[purpose]
    target_dir = config.UPLOAD_DIR / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{media_id}_{uuid.uuid4().hex[:6]}{ext}"
    target = target_dir / stored_name
    size = 0
    chunks: list[bytes] = []
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > config.MAX_UPLOAD_BYTES:
            raise BizError(413, "MEDIA_TOO_LARGE", f"文件过大，单个媒体不超过 {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
        chunks.append(chunk)
    with open(target, "wb") as f:
        for c in chunks:
            f.write(c)

    now = biz_now()
    owner_type = {"sku": "sku_pending", "after_sale": "after_sale_pending", "unboxing": "order_unboxing"}[purpose]
    store_id = actor.store_id if purpose == "sku" else None
    acl_user = actor.user_id if purpose in ("after_sale", "unboxing") else None
    if purpose == "sku":
        seq_q = {"owner_type": "sku_pending", "store_id": actor.store_id}
    elif purpose == "after_sale":
        seq_q = {"owner_type": "after_sale_pending", "acl_user_id": actor.user_id}
    else:
        seq_q = {"owner_type": "order_unboxing", "owner_id": owner_id}
    seq = db.db.media.count_documents(seq_q)
    doc = {
        "_id": media_id,
        "owner_type": owner_type,
        "owner_id": owner_id if purpose == "unboxing" else None,
        "kind": "video" if mime.startswith("video/") else "image",
        "mime": mime,
        "title": (title or "").strip() or (PURPOSE_LABEL[purpose]),
        "original_name": file.filename,
        "stored_path": f"{subdir}/{stored_name}",
        "size": size,
        "seq": int(seq) + 1,
        "visibility": "public" if purpose == "sku" else "restricted",
        "store_id": store_id,
        "acl_user_id": acl_user,
        "uploaded_by": actor.user_id,
        "uploader_name": actor.name,
        "source": "用户上传",
        "status": "ok",
        "created_at": now,
    }
    db.db.media.insert_one(doc)
    return {"media": media_public(doc), "message": f"{PURPOSE_LABEL[purpose]}已上传"}


@router.get("/api/media/{media_id}")
def get_media(media_id: str, request: Request):
    m = db.db.media.find_one({"_id": media_id})
    if not m:
        return JSONResponse(status_code=404, content={"code": "MEDIA_NOT_FOUND", "message": "该媒体记录不存在"})
    actor = optional_actor(request)
    ok, msg = _check_acl(actor, m)
    if not ok:
        if actor is None:
            return JSONResponse(status_code=401, content={"code": "MEDIA_AUTH_REQUIRED", "message": msg})
        return JSONResponse(status_code=403, content={"code": "MEDIA_FORBIDDEN", "message": msg})
    path = config.UPLOAD_DIR / (m.get("stored_path") or "")
    if not path.is_file():
        # 媒体失效：给出明确提示，前端可继续展示其他可用信息
        return JSONResponse(
            status_code=404,
            content={"code": "MEDIA_UNAVAILABLE", "message": "该资料暂时无法加载（文件缺失或存储不可用），不影响查看其他信息", "media_id": media_id},
        )
    return FileResponse(path, media_type=m.get("mime") or mimetypes.guess_type(str(path))[0] or "application/octet-stream", headers={"Cache-Control": "private, max-age=60"})


@router.get("/api/media/{media_id}/meta")
def get_media_meta(media_id: str, request: Request) -> dict:
    m = db.db.media.find_one({"_id": media_id})
    if not m:
        raise BizError(404, "MEDIA_NOT_FOUND", "该媒体记录不存在")
    actor = optional_actor(request)
    ok, msg = _check_acl(actor, m)
    if not ok:
        raise BizError(401 if actor is None else 403, "MEDIA_FORBIDDEN", msg)
    return {"media": media_public(m)}


@router.get("/api/orders/{order_id}/media")
def list_order_media(order_id: str, actor: Actor = Depends(get_actor)) -> dict:
    order = db.db.orders.find_one({"_id": order_id}, {"buyer_id": 1})
    if not order:
        raise BizError(404, "ORDER_NOT_FOUND", "订单不存在")
    if actor.role == "buyer" and order["buyer_id"] != actor.user_id:
        raise BizError(403, "FORBIDDEN", "只能查看本人订单的开箱记录")
    if actor.role == "merchant":
        raise BizError(403, "FORBIDDEN", "开箱记录仅买家本人与平台可查看")
    docs = list(db.db.media.find({"owner_type": "order_unboxing", "owner_id": order_id}).sort("created_at", 1))
    return {"items": [media_public(m) for m in docs]}
