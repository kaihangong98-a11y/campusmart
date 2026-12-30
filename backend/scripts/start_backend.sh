#!/usr/bin/env bash
# 学苑集市 CampusMart 后端启动脚本（Ubuntu）
# 连接已有的 MongoDB 与 Redis（通过 backend/.env 或环境变量配置），并同源托管 fronted/ 前端单页应用。
#
# 用法：
#   bash scripts/start_backend.sh                 # 默认监听 0.0.0.0:8000
#   CM_PORT=8080 bash scripts/start_backend.sh    # 指定端口
#   PYTHON=/opt/venv/bin/python bash scripts/start_backend.sh
set -euo pipefail

cd "$(dirname "$0")/.."          # 切到 backend/ 目录

# 安全加载 .env（逐行解析 KEY=VALUE，不执行其中内容）
# shellcheck source=./_env.sh
. "$(dirname "$0")/_env.sh"
load_env .env

PY="${PYTHON:-python3}"
HOST="${CM_HOST:-0.0.0.0}"
PORT="${CM_PORT:-8000}"

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "未找到 Python 解释器：$PY（请先安装 python3 或设置 PYTHON 环境变量）" >&2
  exit 1
fi

echo "启动 CampusMart 后端：${HOST}:${PORT}"
echo "MongoDB: ${CM_MONGO_URI:-mongodb://127.0.0.1:27017/?replicaSet=rs0} / 库 ${CM_MONGO_DB:-campusmart}"
echo "Redis  : ${CM_REDIS_URL:-redis://127.0.0.1:6379/0}"
echo "前端目录: ${CM_FRONTEND_DIR:-$(cd ../fronted 2>/dev/null && pwd || echo '(未找到 fronted 目录)')}"

ARGS=(app.main:app --host "$HOST" --port "$PORT" --log-level "${CM_LOG_LEVEL:-info}")
# 如需追加 uvicorn 参数（例如 --proxy-headers），可通过 CM_UVICORN_ARGS 传入
if [ -n "${CM_UVICORN_ARGS:-}" ]; then
  # shellcheck disable=SC2206
  EXTRA=(${CM_UVICORN_ARGS})
  ARGS+=("${EXTRA[@]}")
fi

exec "$PY" -m uvicorn "${ARGS[@]}"
