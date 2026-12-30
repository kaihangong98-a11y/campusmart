#!/usr/bin/env bash
# 安全加载 backend/.env：逐行解析 KEY=VALUE 并导出，不执行文件中的任何命令。
# 供 seed.sh / start_backend.sh / acceptance.sh 复用：
#   . "$(dirname "$0")/_env.sh"
#   load_env .env

load_env() {
  local file="${1:-.env}"
  [ -f "$file" ] || return 0

  local line key val
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    # 跳过空行与注释
    case "$line" in ''|\#*) continue ;; esac
    # 只接受 KEY=VALUE 形式的行，其余静默忽略
    case "$line" in *=*) ;; *) continue ;; esac

    key="${line%%=*}"
    val="${line#*=}"
    key="$(printf '%s' "$key" | tr -d '[:space:]')"
    case "$key" in ''|*[!A-Za-z0-9_]*) continue ;; esac

    # 去掉值两侧空白
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    # 去掉成对的单/双引号
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac

    export "$key=$val"
  done < "$file"

  # 常见误写检测：把命令原文写进了值里（如 CM_JWT_SECRET=openssl rand -hex 32）
  case "${CM_JWT_SECRET:-}" in
    *" "*|*openssl*|*rand\ -hex*)
      echo "⚠️  .env 中 CM_JWT_SECRET 似乎是把命令写成了值：${CM_JWT_SECRET}" >&2
      echo "    请改为实际密钥：CM_JWT_SECRET=$(openssl rand -hex 32 2>/dev/null || echo '<运行 openssl rand -hex 32 后的结果>')" >&2
      echo "    （密钥中不能有空格；改完需重启后端）" >&2
      ;;
  esac
}
