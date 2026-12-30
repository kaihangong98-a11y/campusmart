#!/usr/bin/env python
"""生成《测试与优化报告》第六节“优化前后对照”的可复现实测数据（内存模式，无需 MongoDB/Redis）。

测量内容：
  1) 分店对账（A-FR08）：同一批历史订单、同一统计范围/统计时点下
     - 优化前（基线）：逐单循环查询该单的成功退款（N+1 次查询），在应用层汇总；
     - 优化后（现实现）：reconcile_service.reconcile —— 一次查出范围内订单，退款按订单号 $in 分批查询。
     输出：数据库查询次数、平均耗时(ms)、订单数、实收/净额，并校验两者结果一致。
  2) 商品可售状态缓存：同一规格、同一进程
     - 未命中（每次先删除 Redis 键，走 MongoDB 回填并写缓存）；
     - 命中（键存在，直接从 Redis 读取）。
     输出：平均耗时(ms)、缓存来源。

用法：CM_TEST_MEMORY=1 python scripts/bench_report.py [--orders 2000] [--rounds 15]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("CM_TEST_MEMORY", "1")

from app import db, seed_data  # noqa: E402
from app.services import reconcile_service, stock  # noqa: E402
from app.utils import TZ8, day_end_utc, day_start_utc, ensure_aware, parse_dt  # noqa: E402


def _baseline_reconcile(pay_from: str, pay_to: str, cutoff: str) -> dict:
    """优化前基线：逐单查询成功退款（N+1），再在应用层汇总。统计时点与现实现保持一致。"""
    start = day_start_utc(pay_from)
    end = day_end_utc(pay_to)
    cutoff_utc = parse_dt(cutoff)
    orders = list(db.db.orders.find({"pay_status": "paid", "pay_time": {"$gte": start, "$lt": end}}))
    paid_total = 0
    cum_total = 0
    for o in orders:
        paid_total += int(o.get("paid_amount", 0))
        refs = list(db.db.refunds.find({"order_id": o["_id"], "status": "success"}))
        for r in refs:
            if ensure_aware(r["created_at"]) <= cutoff_utc:
                cum_total += int(r["amount"])
    return {"order_count": len(orders), "paid_total": paid_total, "cum_refund_total": cum_total, "net_total": paid_total - cum_total}


def bench_reconcile(rounds: int):
    # 取历史数据中“已支付订单最多的自然月”作为对账范围（接口单次范围上限 400 天）
    month_counts: dict[str, int] = {}
    for o in db.db.orders.find({"pay_status": "paid", "pay_date": {"$ne": None}}, {"pay_date": 1}):
        m = str(o["pay_date"])[:7]
        month_counts[m] = month_counts.get(m, 0) + 1
    month = max(month_counts, key=month_counts.get)
    pay_from, pay_to = f"{month}-01", f"{month}-31"
    # 校验该月最后一天（兼容 30/31 天）
    from datetime import datetime
    import calendar

    y, mo = int(month[:4]), int(month[5:7])
    pay_to = f"{month}-{calendar.monthrange(y, mo)[1]:02d}"
    cutoff = (day_end_utc(pay_to).astimezone(TZ8)).isoformat()

    t0 = time.perf_counter()
    cur = reconcile_service.reconcile(None, pay_from, pay_to, cutoff, page=1, size=10)
    t_cur_first = (time.perf_counter() - t0) * 1000

    cur_times = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        cur = reconcile_service.reconcile(None, pay_from, pay_to, cutoff, page=1, size=50)
        cur_times.append((time.perf_counter() - t0) * 1000)

    base_times = []
    base = None
    for _ in range(rounds):
        t0 = time.perf_counter()
        base = _baseline_reconcile(pay_from, pay_to, cutoff)
        base_times.append((time.perf_counter() - t0) * 1000)

    total = cur["pagination"]["total"] if isinstance(cur.get("pagination"), dict) else cur.get("total")
    summary = cur["summary"]
    same = (
        base["order_count"] == total
        and base["paid_total"] == summary["paid_total"]
        and base["cum_refund_total"] == summary["cum_refund_total"]
        and base["net_total"] == summary["net_total"]
    )
    return {
        "range": {"pay_from": pay_from, "pay_to": pay_to, "cutoff": cutoff},
        "orders_in_range": total,
        "rounds": rounds,
        "baseline": {
            "queries_per_request": "1（订单）+ N（逐单退款）= 1 + 订单数",
            "avg_ms": round(sum(base_times) / len(base_times), 2),
            "min_ms": round(min(base_times), 2),
            "max_ms": round(max(base_times), 2),
            "result": {"paid_total": base["paid_total"], "cum_refund_total": base["cum_refund_total"], "net_total": base["net_total"]},
        },
        "optimized": {
            "queries_per_request": "2（订单 1 次 + 退款按 2000 单 $in 分批 1 次）",
            "first_call_ms": round(t_cur_first, 2),
            "avg_ms": round(sum(cur_times) / len(cur_times), 2),
            "min_ms": round(min(cur_times), 2),
            "max_ms": round(max(cur_times), 2),
            "result": {"paid_total": summary["paid_total"], "cum_refund_total": summary["cum_refund_total"], "net_total": summary["net_total"]},
        },
        "consistent": same,
    }


def bench_cache(rounds: int = 300):
    sku = db.db.skus.find_one({"status": "on_sale", "stock": {"$gt": 0}, "demo": {"$ne": True}})
    key = stock.stock_key(sku["_id"])

    # 预热一次：删除键后首次读取回填缓存，第二次读取才命中
    db.redis_client.delete(key)
    stock.get_stock_cached(sku)
    hit = stock.get_stock_cached(sku)
    assert hit["cache_hit"] is True and hit["source"] == "redis"

    def measure(clear_first: bool) -> dict:
        times = []
        payload = None
        for _ in range(rounds):
            if clear_first:
                db.redis_client.delete(key)
            t0 = time.perf_counter()
            payload = stock.get_stock_cached(sku)
            times.append((time.perf_counter() - t0) * 1000)
        return {
            "avg_ms": round(sum(times) / len(times), 4),
            "p95_ms": round(sorted(times)[int(len(times) * 0.95) - 1], 4),
            "cache_hit": payload["cache_hit"],
            "source": payload["source"],
        }

    miss = measure(clear_first=True)
    hit_res = measure(clear_first=False)
    ttl = db.redis_client.ttl(key)
    return {
        "sku_id": sku["_id"],
        "sku_name": sku.get("name"),
        "rounds": rounds,
        "key": key,
        "ttl_seconds": ttl,
        "cache_miss": miss,
        "cache_hit": hit_res,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orders", type=int, default=2000)
    ap.add_argument("--rounds", type=int, default=15)
    args = ap.parse_args()

    t0 = time.time()
    seed = seed_data.seed_all(reset=True, history_orders=args.orders, create_sample_order=False)
    print(f"已生成内存数据：历史订单 {seed['history']['orders']}，耗时 {round(time.time() - t0, 1)} s")

    rep = {
        "generated_at": db.biz_now().isoformat(),
        "mode": "memory（mongomock + fakeredis，仅供可复现基准；正式环境为 Ubuntu + MongoDB + Redis）",
        "dataset": {
            "history_orders": args.orders,
            "users": db.db.users.count_documents({}),
            "orders": db.db.orders.count_documents({}),
            "order_lines": db.db.order_lines.count_documents({}),
            "refunds": db.db.refunds.count_documents({}),
        },
        "reconcile": bench_reconcile(args.rounds),
        "stock_cache": bench_cache(),
    }
    out = ROOT / "reports" / "bench.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(rep, ensure_ascii=False, indent=2))
    print(f"\n已写入 {out}")

    # 供《测试与优化报告》使用的结论提示
    r = rep["reconcile"]
    c = rep["stock_cache"]
    print("\n结论摘要：")
    print(f"  对账：订单 {r['orders_in_range']} 笔，优化前 {r['baseline']['avg_ms']} ms → 优化后 {r['optimized']['avg_ms']} ms，结果一致={r['consistent']}")
    print(f"  缓存：未命中 {c['cache_miss']['avg_ms']} ms → 命中 {c['cache_hit']['avg_ms']} ms，TTL={c['ttl_seconds']}s")


if __name__ == "__main__":
    main()
