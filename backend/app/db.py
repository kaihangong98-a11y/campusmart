"""数据库连接（MongoDB + Redis）、索引、事务与业务时钟。"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pymongo
import redis
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import OperationFailure, PyMongoError

from . import config
from .utils import BizError, now_utc

# CM_TEST_MEMORY=1：使用内存替身（mongomock + fakeredis）运行，不依赖外部数据库，
# 仅用于无数据库环境下的演示/自测；正式环境（Ubuntu + MongoDB/Redis）保持默认值 0。
MEMORY_MODE = os.getenv("CM_TEST_MEMORY") == "1"

if MEMORY_MODE:
    import fakeredis
    import mongomock

    client = mongomock.MongoClient(tz_aware=True)
    db = client[config.MONGO_DB]
    redis_client = fakeredis.FakeRedis(decode_responses=True)
    _TX_ENABLED: bool | None = False
else:
    client = MongoClient(
        config.MONGO_URI,
        tz_aware=True,
        serverSelectionTimeoutMS=4000,
        connectTimeoutMS=4000,
    )
    db = client[config.MONGO_DB]

    redis_client = redis.Redis.from_url(
        config.REDIS_URL,
        decode_responses=True,
        socket_timeout=2.0,
        socket_connect_timeout=2.0,
    )

    # 是否支持多文档事务（MongoDB 副本集）。单机部署时自动降级为条件更新 + 幂等补偿。
    _TX_ENABLED = None


def tx_enabled(refresh: bool = False) -> bool:
    global _TX_ENABLED
    if MEMORY_MODE:
        return False
    if _TX_ENABLED is None or refresh:
        try:
            hello = client.admin.command("hello")
            _TX_ENABLED = bool(hello.get("setName"))
        except Exception:
            _TX_ENABLED = False
    return bool(_TX_ENABLED)


def run_tx(fn, retries: int = 4):
    """在事务中执行 fn(session)；不支持事务时退化为直接执行（仅单文档原子性）。

    捕获瞬时冲突（WriteConflict / TransientTransactionError）并重试整个事务。
    """
    if not tx_enabled():
        return fn(None)
    last_exc = None
    for _ in range(retries):
        with client.start_session() as session:
            try:
                with session.start_transaction():
                    return fn(session)
            except OperationFailure as exc:
                if exc.has_error_label("TransientTransactionError") or exc.has_error_label(
                    "UnknownTransactionCommitResult"
                ):
                    last_exc = exc
                    time.sleep(0.02)
                    continue
                raise
            except PyMongoError as exc:  # pragma: no cover - 保护性重试
                last_exc = exc
                time.sleep(0.02)
                continue
    raise BizError(409, "CONCURRENT_CONFLICT", "并发操作冲突，请稍后重试") from last_exc


def ping() -> dict:
    out = {"mongo": False, "redis": False, "transactions": False, "memory_mode": MEMORY_MODE,
           "mongo_error": None, "redis_error": None}
    if MEMORY_MODE:
        out.update({"mongo": True, "redis": True, "transactions": False})
        return out
    try:
        client.admin.command("ping")
        out["mongo"] = True
        out["transactions"] = tx_enabled(refresh=True)
    except Exception as exc:  # pragma: no cover
        out["mongo_error"] = str(exc)[:200]
    try:
        redis_client.ping()
        out["redis"] = True
    except Exception as exc:  # pragma: no cover
        out["redis_error"] = str(exc)[:200]
    return out


# ---------------------------------------------------------------------------
# 业务时钟：支持“模拟时间”（跨日退款/截止统计场景可复现）
# ---------------------------------------------------------------------------
_clock_lock = threading.Lock()
_clock_cache: dict = {"loaded_at": 0.0, "fixed_at": None, "offset_seconds": 0}


def _load_clock(force: bool = False) -> dict:
    with _clock_lock:
        if not force and time.time() - _clock_cache["loaded_at"] < 0.8:
            return _clock_cache
        try:
            doc = db.settings.find_one({"_id": "clock"}) or {}
        except Exception:
            doc = {}
        _clock_cache["fixed_at"] = doc.get("fixed_at")
        _clock_cache["offset_seconds"] = doc.get("offset_seconds", 0) or 0
        _clock_cache["loaded_at"] = time.time()
        return _clock_cache


def biz_now() -> datetime:
    c = _load_clock()
    if c["fixed_at"]:
        dt = c["fixed_at"]
    else:
        dt = datetime.now(timezone.utc) + timedelta(seconds=c["offset_seconds"])
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def set_clock(fixed_at: datetime | None = None, offset_seconds: int = 0, updated_by: str = "") -> dict:
    fixed_at = fixed_at.astimezone(timezone.utc) if fixed_at else None
    db.settings.update_one(
        {"_id": "clock"},
        {
            "$set": {
                "fixed_at": fixed_at,
                "offset_seconds": int(offset_seconds),
                "updated_by": updated_by,
                "updated_at": now_utc(),
            }
        },
        upsert=True,
    )
    _load_clock(force=True)
    return {"fixed_at": fixed_at, "offset_seconds": int(offset_seconds), "now": biz_now()}


# ---------------------------------------------------------------------------
# 索引
# ---------------------------------------------------------------------------
def ensure_indexes() -> None:
    db.users.create_index("username", unique=True, name="uniq_username")
    db.users.create_index("email", unique=True, name="uniq_email")

    db.stores.create_index([("status", ASCENDING), ("campus", ASCENDING)], name="store_status_campus")

    db.skus.create_index(
        [("store_id", ASCENDING), ("attrs_key", ASCENDING)], unique=True, name="uniq_store_spec"
    )
    db.skus.create_index([("store_id", ASCENDING), ("status", ASCENDING)], name="sku_store_status")
    db.skus.create_index([("status", ASCENDING), ("category", ASCENDING)], name="sku_status_category")

    # 交易主单
    db.orders.create_index(
        [("buyer_id", ASCENDING), ("submit_id", ASCENDING)], unique=True, name="uniq_buyer_submit"
    )
    db.orders.create_index([("pay_status", ASCENDING), ("pay_time", DESCENDING)], name="order_paystatus_paytime")
    db.orders.create_index([("campus", ASCENDING), ("pay_time", DESCENDING)], name="order_campus_paytime")
    db.orders.create_index([("buyer_id", ASCENDING), ("created_at", DESCENDING)], name="order_buyer_created")
    db.orders.create_index([("pay_date", ASCENDING)], name="order_paydate")
    db.orders.create_index([("batch", ASCENDING)], name="order_batch")
    db.orders.create_index([("status", ASCENDING), ("created_at", DESCENDING)], name="order_status_created")

    # 店铺子单
    db.sub_orders.create_index([("order_id", ASCENDING)], name="sub_order")
    db.sub_orders.create_index(
        [("store_id", ASCENDING), ("pay_date", ASCENDING), ("fulfill_status", ASCENDING)],
        name="sub_store_paydate_status",
    )
    db.sub_orders.create_index([("store_id", ASCENDING), ("fulfill_status", ASCENDING), ("created_at", DESCENDING)], name="sub_store_status_created")
    db.sub_orders.create_index([("pickup_code", ASCENDING)], name="sub_pickup_code")

    # 订单行
    db.order_lines.create_index([("order_id", ASCENDING)], name="line_order")
    db.order_lines.create_index([("sub_id", ASCENDING)], name="line_sub")
    db.order_lines.create_index([("buyer_id", ASCENDING), ("created_at", DESCENDING)], name="line_buyer_created")
    db.order_lines.create_index(
        [("store_id", ASCENDING), ("pay_date", ASCENDING), ("fulfill_status", ASCENDING)],
        name="line_store_paydate_status",
    )
    db.order_lines.create_index([("sku_id", ASCENDING), ("created_at", DESCENDING)], name="line_sku_created")

    # 退款（每行至多一条有效退款记录；重试仅更新同一条记录）
    db.refunds.create_index("idem_key", unique=True, name="uniq_refund_idem")
    db.refunds.create_index("line_id", unique=True, name="uniq_refund_line")
    db.refunds.create_index([("order_id", ASCENDING)], name="refund_order")
    db.refunds.create_index([("store_id", ASCENDING), ("created_at", DESCENDING)], name="refund_store_created")
    db.refunds.create_index([("created_at", DESCENDING)], name="refund_created")

    # 售后单（同一行至多一张售后单）
    db.after_sales.create_index("line_id", unique=True, name="uniq_aftersale_line")
    db.after_sales.create_index([("store_id", ASCENDING), ("status", ASCENDING)], name="aftersale_store_status")
    db.after_sales.create_index([("buyer_id", ASCENDING), ("created_at", DESCENDING)], name="aftersale_buyer_created")
    db.after_sales.create_index([("status", ASCENDING)], name="aftersale_status")

    # 库存变动
    db.stock_movements.create_index("idem_key", unique=True, sparse=True, name="uniq_movement_idem")
    db.stock_movements.create_index([("sku_id", ASCENDING), ("created_at", ASCENDING)], name="mv_sku_created")
    db.stock_movements.create_index([("store_id", ASCENDING), ("created_at", DESCENDING)], name="mv_store_created")
    db.stock_movements.create_index([("ref_order_id", ASCENDING)], name="mv_order")
    db.stock_movements.create_index([("ref_line_id", ASCENDING)], name="mv_line")

    # 盘点
    db.stocktakes.create_index([("store_id", ASCENDING), ("created_at", DESCENDING)], name="st_store_created")
    db.stocktakes.create_index([("sku_id", ASCENDING), ("status", ASCENDING)], name="st_sku_status")

    # 媒体
    db.media.create_index([("owner_type", ASCENDING), ("owner_id", ASCENDING)], name="media_owner")

    # 通知（收件人可为用户、店铺、角色）
    db.notifications.create_index([("recipients.user_ids", ASCENDING), ("created_at", DESCENDING)], name="notif_users")
    db.notifications.create_index([("recipients.store_ids", ASCENDING), ("created_at", DESCENDING)], name="notif_stores")
    db.notifications.create_index([("recipients.roles", ASCENDING), ("created_at", DESCENDING)], name="notif_roles")

    # 审计与状态历史
    db.audit_logs.create_index([("obj_type", ASCENDING), ("obj_id", ASCENDING), ("at", ASCENDING)], name="audit_obj")
    db.audit_logs.create_index([("at", DESCENDING)], name="audit_at")

    # 支付尝试
    db.payments.create_index([("order_id", ASCENDING), ("created_at", DESCENDING)], name="pay_order")
    db.payments.create_index([("buyer_id", ASCENDING), ("created_at", DESCENDING)], name="pay_buyer")

    # 交付记录
    db.deliveries.create_index([("sub_id", ASCENDING), ("at", DESCENDING)], name="deliv_sub")
    db.deliveries.create_index([("order_id", ASCENDING)], name="deliv_order")
    db.deliveries.create_index([("store_id", ASCENDING), ("at", DESCENDING)], name="deliv_store")

    db.import_batches.create_index([("kind", ASCENDING)], name="batch_kind")
    db.media.create_index([("acl_user_id", ASCENDING)], name="media_acl_user")
