"""库存变动台账与 Redis 可售状态缓存。

- Redis 只用于“热门规格可售状态”的加速展示，键值来源为 MongoDB 的 skus 记录；
- 交易（支付、取消、退货、盘点）一律以 MongoDB 条件更新为准，从不读取缓存值；
- 库存/状态/价格变化后主动删除缓存键，下次读取按主记录回填；
  并设置较短有效期（默认 120 秒），避免异常情况下的旧值长期驻留。
"""
from __future__ import annotations

import json
from datetime import datetime

from pymongo import ReturnDocument
from redis.exceptions import RedisError

from .. import config, db
from ..db import biz_now
from ..utils import biz_date_of, new_id
from ..services import audit

CACHE_PREFIX = "stock:sku:"


def stock_key(sku_id: str) -> str:
    return f"{CACHE_PREFIX}{sku_id}"


def cache_payload(sku: dict) -> dict:
    return {
        "sku_id": sku["_id"],
        "stock": int(sku.get("stock", 0)),
        "price": int(sku.get("price", 0)),
        "status": sku.get("status"),
        "version": sku.get("version", 1),
        "cached_at": biz_now().isoformat(),
    }


def get_stock_cached(sku: dict) -> dict:
    """读取可售状态：优先 Redis，未命中则按 MongoDB 回填。返回带 cache_hit 的结果。"""
    key = stock_key(sku["_id"])
    current_stock = int(sku.get("stock", 0))
    try:
        raw = db.redis_client.get(key)
        if raw:
            payload = json.loads(raw)
            cached_stock = int(payload.get("stock", 0))
            payload["cache_hit"] = True
            payload["stock"] = current_stock          # 展示仍以主记录当前值为准
            payload["cached_stock"] = cached_stock    # 缓存中的值（可能因失效延迟而略旧）
            payload["source"] = "redis"
            return payload
    except (RedisError, ValueError):
        pass
    payload = cache_payload(sku)
    try:
        db.redis_client.setex(key, config.STOCK_CACHE_TTL, json.dumps(payload, ensure_ascii=False))
    except RedisError:
        pass
    payload["cache_hit"] = False
    payload["cached_stock"] = payload["stock"]
    payload["source"] = "mongo"
    return payload


def invalidate_stock(sku_ids) -> int:
    """主动失效：删除给定规格的缓存键。"""
    keys = [stock_key(s) for s in set(sku_ids) if s]
    if not keys:
        return 0
    try:
        return int(db.redis_client.delete(*keys))
    except RedisError:
        return 0


def record_movement(
    session,
    *,
    sku_id: str,
    store_id: str,
    mv_type: str,
    qty: int,
    ref_order_id: str | None = None,
    ref_line_id: str | None = None,
    ref_id: str | None = None,
    note: str | None = None,
    operator=None,
    idem_key: str | None = None,
    at: datetime | None = None,
) -> dict:
    """写入一条库存变动记录。qty 为有符号整数：出库为负，入库为正。"""
    now = at or biz_now()
    # 全局单调序号：用于盘点时精确圈定“盘点开始之后”的变动（毫秒级时间戳可能相同）
    ct = db.db.counters.find_one_and_update(
        {"_id": "stock_movement_seq"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
        session=session,
    )
    doc = {
        "_id": new_id("M"),
        "seq": int(ct["seq"]),
        "sku_id": sku_id,
        "store_id": store_id,
        "type": mv_type,
        "qty": int(qty),
        "ref_order_id": ref_order_id,
        "ref_line_id": ref_line_id,
        "ref_id": ref_id,
        "note": note,
        "idem_key": idem_key,
        "operator_id": getattr(operator, "user_id", None) or "system",
        "operator_name": getattr(operator, "name", None) or "系统",
        "created_at": now,
        "biz_date": biz_date_of(now),
    }
    if idem_key:
        # 先查后写：事务内重复插入会中止整个事务，因此必须先判断幂等键是否已存在
        existing = db.db.stock_movements.find_one({"idem_key": idem_key}, session=session)
        if existing:
            return existing
        try:
            db.db.stock_movements.insert_one(doc, session=session)
        except Exception as exc:  # 唯一键冲突：幂等键已存在，说明已记录过同一业务事件
            if "duplicate key" in str(exc).lower() or getattr(exc, "code", None) == 11000:
                return db.db.stock_movements.find_one({"idem_key": idem_key}, session=session) or doc
            raise
    else:
        db.db.stock_movements.insert_one(doc, session=session)
    return doc


def audit_stock(actor, sku_id, action, reason=None, extra=None, session=None):
    audit.log("sku", sku_id, action, actor=actor, reason=reason, extra=extra, session=session)
