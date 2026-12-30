"""商品规格服务：发布、改价（乐观锁）、上下架、规格唯一性校验、媒体关联。"""
from __future__ import annotations

from pymongo import ReturnDocument

from .. import db
from ..db import biz_now, run_tx
from ..utils import BizError, canonical_json, new_id
from . import audit, stock

STATUS_LABELS = {"draft": "草稿", "on_sale": "在售", "off_shelf": "已下架"}


def normalize_attrs(attrs) -> dict:
    if not isinstance(attrs, dict) or not attrs:
        raise BizError(400, "INVALID_ATTRS", "请至少填写一项规格属性（如 颜色=蓝色、版本=上册）")
    if len(attrs) > 4:
        raise BizError(400, "INVALID_ATTRS", "规格属性最多 4 项")
    out = {}
    for k, v in attrs.items():
        key = str(k).strip()
        val = str(v).strip()
        if not key or not val:
            raise BizError(400, "INVALID_ATTRS", "规格属性的名称和取值均不能为空")
        if len(key) > 12 or len(val) > 24:
            raise BizError(400, "INVALID_ATTRS", "规格属性名称不超过 12 字、取值不超过 24 字")
        out[key] = val
    return out


def attrs_text(attrs: dict) -> str:
    return "｜".join(f"{k}={v}" for k, v in attrs.items())


def spec_key(name: str, attrs: dict) -> str:
    return canonical_json({"name": name.strip(), "attrs": [[k, attrs[k]] for k in sorted(attrs)]})


def _validate_status(status: str) -> str:
    if status not in STATUS_LABELS:
        raise BizError(400, "INVALID_STATUS", "商品状态仅支持 draft（草稿）、on_sale（在售）、off_shelf（已下架）")
    return status


def _link_media(session, actor, sku_id: str, media_ids: list[str]) -> list[str]:
    out: list[str] = []
    for mid in media_ids:
        m = db.db.media.find_one({"_id": mid}, session=session)
        if not m:
            raise BizError(400, "MEDIA_NOT_FOUND", f"媒体 {mid} 不存在，请重新上传")
        if m.get("store_id") != actor.store_id or m.get("owner_type") not in ("sku_pending", "sku"):
            raise BizError(403, "MEDIA_FORBIDDEN", "只能关联本店上传的商品媒体")
        db.db.media.update_one(
            {"_id": mid},
            {"$set": {"owner_type": "sku", "owner_id": sku_id, "visibility": "public", "store_id": actor.store_id}},
            session=session,
        )
        out.append(mid)
    return out


def sku_public(sku: dict, store: dict | None = None, cache: dict | None = None, include_cache: bool = True) -> dict:
    out = {
        "sku_id": sku["_id"],
        "store_id": sku["store_id"],
        "store_name": (store or {}).get("name") or sku.get("store_name") or sku["store_id"],
        "store_status": (store or {}).get("status"),
        "store_campus": (store or {}).get("campus"),
        "pickup_point": (store or {}).get("pickup_point"),
        "name": sku["name"],
        "category": sku.get("category"),
        "attrs": sku.get("attrs") or {},
        "attrs_text": sku.get("attrs_text") or "",
        "price": int(sku.get("price", 0)),
        "stock": int(sku.get("stock", 0)),
        "status": sku.get("status"),
        "status_label": STATUS_LABELS.get(sku.get("status"), sku.get("status")),
        "media_ids": list(sku.get("media_ids") or []),
        "cover_media_id": (sku.get("media_ids") or [None])[0],
        "sold_count": int(sku.get("sold_count", 0)),
        "version": int(sku.get("version", 1)),
        "created_at": sku.get("created_at"),
        "updated_at": sku.get("updated_at"),
        "updated_by": sku.get("updated_by"),
    }
    if include_cache and cache is not None:
        out["stock_cache"] = {
            "cache_hit": bool(cache.get("cache_hit")),
            "source": cache.get("source"),
            "cached_stock": int(cache.get("cached_stock", out["stock"])),
            "cached_at": cache.get("cached_at"),
            "ttl_seconds": 0,
        }
    return out


def get_sku_store(sku: dict) -> dict:
    return db.db.stores.find_one({"_id": sku["store_id"]}) or {}


def create_sku(actor, data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not (2 <= len(name) <= 60):
        raise BizError(400, "INVALID_NAME", "商品名称需为 2–60 个字")
    category = (data.get("category") or "").strip()
    if not (1 <= len(category) <= 12):
        raise BizError(400, "INVALID_CATEGORY", "请选择商品分类")
    attrs = normalize_attrs(data.get("attrs"))
    price = data.get("price")
    stock_qty = data.get("stock")
    if not isinstance(price, int) or isinstance(price, bool) or price <= 0:
        raise BizError(400, "INVALID_PRICE", "价格必须为正数（以分计，且大于 0）")
    if not isinstance(stock_qty, int) or isinstance(stock_qty, bool) or stock_qty < 0:
        raise BizError(400, "INVALID_STOCK", "库存必须为非负整数")
    status = _validate_status(data.get("status") or "on_sale")
    media_ids = list(data.get("media_ids") or [])
    if len(media_ids) > 9:
        raise BizError(400, "TOO_MANY_MEDIA", "商品图集最多 9 项")
    key = spec_key(name, attrs)
    now = biz_now()

    def _tx(session) -> dict:
        if db.db.skus.find_one({"store_id": actor.store_id, "attrs_key": key}, session=session):
            raise BizError(409, "DUPLICATE_SPEC", "同一店铺下已存在同名同规格的商品，请修改规格属性或直接编辑已有规格", {"spec": f"{name}（{attrs_text(attrs)}）"})
        sku_id = new_id("K")
        locked = _link_media(session, actor, sku_id, media_ids)
        doc = {
            "_id": sku_id,
            "store_id": actor.store_id,
            "store_name": actor.store_name,
            "name": name,
            "category": category,
            "attrs": attrs,
            "attrs_text": attrs_text(attrs),
            "attrs_key": key,
            "price": price,
            "stock": stock_qty,
            "status": status,
            "media_ids": locked,
            "sold_count": 0,
            "version": 1,
            "created_by": actor.user_id,
            "created_at": now,
            "updated_at": now,
            "updated_by": actor.name,
            "updated_by_id": actor.user_id,
        }
        db.db.skus.insert_one(doc, session=session)
        if stock_qty > 0:
            stock.record_movement(
                session, sku_id=sku_id, store_id=actor.store_id, mv_type="init", qty=stock_qty, ref_id=sku_id,
                note="新建规格初始库存", operator=actor, idem_key=f"init:{sku_id}", at=now,
            )
        audit.log("sku", sku_id, "create", actor=actor, to_status=status, extra={"price": price, "stock": stock_qty, "name": name, "attrs_text": attrs_text(attrs)}, at=now, session=session)
        return {"sku_id": sku_id}

    res = run_tx(_tx)
    sku = db.db.skus.find_one({"_id": res["sku_id"]})
    return {"sku": sku_public(sku, get_sku_store(sku), include_cache=False), "message": "商品规格已发布" if status == "on_sale" else "商品已保存为草稿"}


def _stale_error(current: dict) -> BizError:
    return BizError(
        409,
        "STALE_VERSION",
        f"该规格已被他人修改（最新价格 ¥{int(current['price']) / 100:.2f}，库存 {int(current['stock'])} 件，版本 v{int(current.get('version', 1))}），"
        "你页面上的数据已过期，不能直接覆盖；已为你返回最新数据，请核对后再决定是否继续提交",
        {"current": sku_public(current, get_sku_store(current), include_cache=False)},
    )


def update_sku(actor, sku_id: str, data: dict) -> dict:
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise BizError(400, "VERSION_REQUIRED", "缺少版本号 version（编辑页加载时的规格版本），请刷新后重试")

    def _tx(session) -> dict:
        sku = db.db.skus.find_one({"_id": sku_id}, session=session)
        if not sku:
            raise BizError(404, "SKU_NOT_FOUND", "商品规格不存在")
        if sku["store_id"] != actor.store_id:
            raise BizError(403, "FORBIDDEN_STORE", "只能修改本店商品")
        if int(sku.get("version", 1)) != version:
            raise _stale_error(sku)

        now = biz_now()
        set_fields: dict = {}
        notes: list[str] = []
        cache_dirty = False

        name = sku["name"]
        if data.get("name") is not None:
            name = str(data["name"]).strip()
            if not (2 <= len(name) <= 60):
                raise BizError(400, "INVALID_NAME", "商品名称需为 2–60 个字")
        attrs = sku.get("attrs") or {}
        if data.get("attrs") is not None:
            attrs = normalize_attrs(data["attrs"])
        key = spec_key(name, attrs)
        if key != sku.get("attrs_key"):
            dup = db.db.skus.find_one({"store_id": actor.store_id, "attrs_key": key, "_id": {"$ne": sku_id}}, session=session)
            if dup:
                raise BizError(409, "DUPLICATE_SPEC", "同款同规格已存在，不能重复创建规格")
            set_fields.update({"name": name, "attrs": attrs, "attrs_text": attrs_text(attrs), "attrs_key": key})
            notes.append("名称/规格调整")

        price = int(sku["price"])
        if data.get("price") is not None:
            new_price = data["price"]
            if not isinstance(new_price, int) or isinstance(new_price, bool) or new_price <= 0:
                raise BizError(400, "INVALID_PRICE", "价格必须为正数（以分计，且大于 0）")
            if new_price != price:
                set_fields["price"] = new_price
                notes.append(f"价格 ¥{price / 100:.2f} → ¥{new_price / 100:.2f}")
                price = new_price
                cache_dirty = True

        stock_qty = int(sku["stock"])
        if data.get("stock") is not None:
            new_stock = data["stock"]
            if not isinstance(new_stock, int) or isinstance(new_stock, bool) or new_stock < 0:
                raise BizError(400, "INVALID_STOCK", "库存必须为非负整数")
            if new_stock != stock_qty:
                if int(sku.get("sold_count", 0)) > 0:
                    raise BizError(
                        409,
                        "STOCK_EDIT_NOT_ALLOWED",
                        "该规格已有成交记录，不能直接改写库存数量；请使用“库存盘点”以盘盈/盘亏方式调整，保证台账可追溯",
                        {"current": sku_public(sku, get_sku_store(sku), include_cache=False)},
                    )
                set_fields["stock"] = new_stock
                notes.append(f"库存 {stock_qty} → {new_stock}")
                stock_qty = new_stock
                cache_dirty = True

        status = sku["status"]
        if data.get("status") is not None:
            new_status = _validate_status(data["status"])
            if new_status != status:
                if new_status == "on_sale" and price <= 0:
                    raise BizError(400, "INVALID_PRICE", "价格非正，不能上架")
                set_fields["status"] = new_status
                notes.append(f"状态 {STATUS_LABELS.get(status, status)} → {STATUS_LABELS.get(new_status, new_status)}")
                status = new_status
                cache_dirty = True

        if data.get("category") is not None:
            cat = str(data["category"]).strip()
            if not (1 <= len(cat) <= 12):
                raise BizError(400, "INVALID_CATEGORY", "分类名称不正确")
            if cat != sku.get("category"):
                set_fields["category"] = cat
                notes.append("分类调整")

        if data.get("media_ids") is not None:
            media_ids = list(data["media_ids"])
            if len(media_ids) > 9:
                raise BizError(400, "TOO_MANY_MEDIA", "商品图集最多 9 项")
            if media_ids != list(sku.get("media_ids") or []):
                locked = _link_media(session, actor, sku_id, media_ids)
                set_fields["media_ids"] = locked
                notes.append("图集更新")

        set_fields.update({"updated_at": now, "updated_by": actor.name, "updated_by_id": actor.user_id})
        upd = db.db.skus.find_one_and_update(
            {"_id": sku_id, "version": version},
            {"$set": set_fields, "$inc": {"version": 1}},
            session=session,
            return_document=ReturnDocument.AFTER,
        )
        if not upd:
            cur = db.db.skus.find_one({"_id": sku_id}, session=session)
            raise _stale_error(cur)

        if "stock" in set_fields:
            stock.record_movement(
                session, sku_id=sku_id, store_id=actor.store_id, mv_type="adjust", qty=stock_qty - int(sku["stock"]),
                ref_id=sku_id, note=f"未售出规格手工调整库存：{sku['stock']} → {stock_qty}", operator=actor, idem_key=None, at=now,
            )
        audit.log(
            "sku", sku_id, "update", actor=actor, from_status=sku["status"], to_status=status,
            extra={"changes": notes, "old_price": int(sku["price"]), "new_price": price, "from_version": version, "to_version": version + 1},
            at=now, session=session,
        )
        return {"updated": True, "cache_dirty": cache_dirty, "changes": notes}

    res = run_tx(_tx)
    if res.get("cache_dirty"):
        stock.invalidate_stock([sku_id])
    sku = db.db.skus.find_one({"_id": sku_id})
    return {
        "sku": sku_public(sku, get_sku_store(sku), include_cache=False),
        "changes": res["changes"],
        "message": "保存成功" + ("：" + "；".join(res["changes"]) if res["changes"] else "（无变化）"),
    }
