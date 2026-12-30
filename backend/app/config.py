"""应用配置（全部可由环境变量覆盖）。"""
import os
import pathlib

BASE_DIR = pathlib.Path(__file__).resolve().parent.parent

# MongoDB：默认连接本地单节点副本集 rs0（支持多文档事务）
MONGO_URI = os.getenv("CM_MONGO_URI", "mongodb://127.0.0.1:27017/?replicaSet=rs0")
MONGO_DB = os.getenv("CM_MONGO_DB", "campusmart")

# Redis：验证码、热门规格可售状态缓存
REDIS_URL = os.getenv("CM_REDIS_URL", "redis://127.0.0.1:6379/0")

JWT_SECRET = os.getenv("CM_JWT_SECRET", "campusmart-dev-secret-please-change")
JWT_HOURS = int(os.getenv("CM_JWT_HOURS", "168"))

# 邮箱验证码有效期（秒）
CODE_TTL = int(os.getenv("CM_CODE_TTL", "300"))
# 热门规格可售状态缓存有效期（秒）
STOCK_CACHE_TTL = int(os.getenv("CM_STOCK_CACHE_TTL", "120"))

UPLOAD_DIR = pathlib.Path(os.getenv("CM_UPLOAD_DIR", str(BASE_DIR / "uploads")))
MAX_UPLOAD_BYTES = int(os.getenv("CM_MAX_UPLOAD_BYTES", str(30 * 1024 * 1024)))

APP_NAME = "学苑集市 CampusMart"
CAMPUSES = ["东校区", "西校区", "南校区"]
