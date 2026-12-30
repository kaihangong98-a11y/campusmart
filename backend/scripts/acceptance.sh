#!/usr/bin/env bash
# 学苑集市 CampusMart 自动化验收脚本（AT01–AT10、S1–S6、权限隔离、媒体/缓存、对账/规模）
# 针对“运行中的后端”执行，默认连接 http://127.0.0.1:8000，执行结束后自动恢复业务时钟。
#
# 用法：
#   bash scripts/acceptance.sh
#   bash scripts/acceptance.sh --base http://127.0.0.1:8000
# 建议：在刚执行过 seed --reset 的干净数据上运行，避免购物车/订单等残留状态影响部分用例。
set -euo pipefail

cd "$(dirname "$0")/.."

# 安全加载 .env（逐行解析 KEY=VALUE，不执行其中内容）
# shellcheck source=./_env.sh
. "$(dirname "$0")/_env.sh"
load_env .env

PY="${PYTHON:-python3}"
exec "$PY" -u scripts/acceptance_test.py "$@"
