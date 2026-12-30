#!/usr/bin/env python
"""初始化数据库并生成演示数据与历史订单。

示例（Ubuntu 生产/验收环境，连接 .env 或环境变量指定的 MongoDB/Redis）：
    python scripts/seed.py --reset --history 100000
    python scripts/seed.py --history 0            # 只初始化演示账号/店铺/规格/样例订单
    CM_TEST_MEMORY=1 python scripts/seed.py --history 300   # 内存模式快速自测

注意：--reset 会清空本系统使用的全部集合（campusmart 库），请勿指向含有其他数据的库。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 允许通过 backend/.env 加载配置（没有 python-dotenv 时忽略）
env_file = ROOT / ".env"
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

from app import config, db  # noqa: E402
from app import seed_data  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="学苑集市 CampusMart 数据初始化")
    parser.add_argument("--reset", action="store_true", help="清空本系统全部集合后重新初始化")
    parser.add_argument("--history", type=int, default=100000, help="历史订单数量（默认 100000；0 表示不生成）")
    parser.add_argument("--students", type=int, default=2000, help="历史学生数量（默认 2000）")
    parser.add_argument("--seed", type=int, default=20261223, help="历史数据随机种子（可复现）")
    parser.add_argument("--no-sample-order", action="store_true", help="不预置跨店待交付样例订单")
    args = parser.parse_args()

    status = db.ping()
    print("数据库连接：", json.dumps(status, ensure_ascii=False))
    if not status.get("mongo"):
        print("MongoDB 不可用，退出。请检查 CM_MONGO_URI / MongoDB 服务。", file=sys.stderr)
        sys.exit(1)
    if not status.get("memory_mode") and not status.get("redis"):
        print("警告：Redis 不可用，验证码与库存缓存功能将不可用或降级。", file=sys.stderr)

    print(f"开始初始化：reset={args.reset}, history_orders={args.history}, students={args.students}, seed={args.seed}")
    result = seed_data.seed_all(reset=args.reset, history_orders=args.history, create_sample_order=not args.no_sample_order)
    demo = result["demo"]
    hist = result["history"]
    print("\n=== 演示数据 ===")
    print(json.dumps(demo, ensure_ascii=False, indent=2, default=str))
    print("\n=== 历史数据 ===")
    print(json.dumps({k: v for k, v in hist.items() if k != "batches"}, ensure_ascii=False, default=str))
    for b, st in hist["batches"].items():
        print(f"  {b}: 订单 {st['orders']}（已支付 {st['paid_orders']}，未付款关闭 {st['closed_orders']}），行 {st['lines']}，退款 {st['refunds']}")
    print("\n=== 当前库内计数 ===")
    for c in ("users", "stores", "skus", "orders", "sub_orders", "order_lines", "refunds", "after_sales", "stock_movements", "media"):
        print(f"  {c}: {db.db[c].count_documents({})}")
    print("\n完成。演示账号口令：buyer1 / Buyer@123，shopA / Shop@123，shopB / Shop@123，shopC / Shop@123，ops / Ops@123，multi / Multi@123")


if __name__ == "__main__":
    main()
