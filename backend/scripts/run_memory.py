#!/usr/bin/env python
"""无数据库环境的本地演示/自测启动器（mongomock + fakeredis 内存替身）。

用法：
    CM_TEST_MEMORY=1 python scripts/run_memory.py            # 默认生成 400 笔历史订单，便于快速演示
    CM_TEST_MEMORY=1 python scripts/run_memory.py --history 2000
正式环境（Ubuntu + MongoDB/Redis）请使用 scripts/start_backend.sh，不要使用本脚本。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["CM_TEST_MEMORY"] = "1"

import uvicorn  # noqa: E402

from app import db, seed_data  # noqa: E402
from app.main import app  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--history", type=int, default=int(os.getenv("CM_SEED_HISTORY", "400")))
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print("[memory mode] 初始化内存数据库（mongomock + fakeredis）…")
    db.ensure_indexes()
    res = seed_data.seed_all(reset=True, history_orders=args.history)
    print("[memory mode] 演示数据：", {k: v for k, v in res["demo"].items() if k != "sample_order"})
    print("[memory mode] 历史数据：", {k: v for k, v in res["history"].items() if k != "batches"}, res["history"]["batches"])
    print("[memory mode] 注意：进程退出后数据丢失，仅供界面预览与自动化自测；正式环境请连接 MongoDB + Redis。")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
