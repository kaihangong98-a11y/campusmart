#!/usr/bin/env bash
# 学苑集市 CampusMart 数据初始化脚本（Ubuntu）
# 连接 backend/.env 中配置的 MongoDB（并可选校验 Redis），创建索引与演示/历史数据。
#
# 用法：
#   bash scripts/seed.sh --reset --history 100000     # 清空本系统集合后重建，并生成 10 万笔历史订单（推荐首次部署）
#   bash scripts/seed.sh --reset --history 0          # 只初始化演示账号/店铺/规格/样例订单
#   bash scripts/seed.sh --reset --history 20000 --students 500
#
# 警告：--reset 会清空 CM_MONGO_DB 库中本系统使用的全部集合，请不要指向存放其他数据的库。
set -euo pipefail

cd "$(dirname "$0")/.."

# 安全加载 .env（逐行解析 KEY=VALUE，不执行其中内容）
# shellcheck source=./_env.sh
. "$(dirname "$0")/_env.sh"
load_env .env

PY="${PYTHON:-python3}"
exec "$PY" -u scripts/seed.py "$@"
