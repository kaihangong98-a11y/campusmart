"""FastAPI 应用入口：中间件、异常处理、路由注册、启动初始化。"""
from __future__ import annotations

import json
import logging
import os
import traceback
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config, db
from .routers import after_sales, auth, cart, catalog, media, merchant, notifications, ops, orders
from .utils import BizError, ensure_aware, now_utc

logger = logging.getLogger("campusmart")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _clean(value):
    """把 datetime 统一序列化为带时区的 ISO 字符串（UTC），避免前端按本地时间误解析。"""
    if isinstance(value, datetime):
        return ensure_aware(value).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


class AppJSONResponse(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(_clean(content), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    for sub in ("sku", "after_sale", "unboxing", "seed"):
        (config.UPLOAD_DIR / sub).mkdir(parents=True, exist_ok=True)
    status = db.ping()
    if status.get("mongo"):
        try:
            db.ensure_indexes()
            logger.info("MongoDB 索引已就绪（transactions=%s, memory_mode=%s）", status.get("transactions"), status.get("memory_mode"))
        except Exception as exc:  # pragma: no cover
            logger.warning("创建索引失败：%s", exc)
    else:
        logger.warning("MongoDB 暂不可用：%s", status.get("mongo_error"))
    if not status.get("redis"):
        logger.warning("Redis 暂不可用：%s", status.get("redis_error"))
    yield


app = FastAPI(
    title=config.APP_NAME + " API",
    version="1.0.0",
    description="校园跨店集市：选购核价、跨店支付、自提交付、缺货撤销、退货售后、平台争议复核、分店对账、库存盘点。",
    default_response_class=AppJSONResponse,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(BizError)
async def biz_error_handler(request: Request, exc: BizError):
    return AppJSONResponse(status_code=exc.status, content={"code": exc.code, "message": exc.message, "data": exc.data})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    errors = []
    for e in exc.errors():
        errors.append({"loc": [str(x) for x in e.get("loc", [])], "msg": str(e.get("msg")), "type": e.get("type")})
    return AppJSONResponse(status_code=422, content={"code": "VALIDATION_ERROR", "message": "请求参数格式不正确，请检查后重试", "data": {"errors": errors}})


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    messages = {404: "接口不存在", 405: "请求方法不被支持"}
    return AppJSONResponse(
        status_code=exc.status_code,
        content={"code": f"HTTP_{exc.status_code}", "message": messages.get(exc.status_code, str(exc.detail)), "data": None},
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.error("Unhandled error on %s %s: %s\n%s", request.method, request.url.path, exc, traceback.format_exc())
    return AppJSONResponse(status_code=500, content={"code": "INTERNAL_ERROR", "message": "服务器内部错误，请稍后重试", "data": None})


@app.get("/api/health", tags=["meta"])
def health() -> dict:
    status = db.ping()
    return {"ok": bool(status.get("mongo") and status.get("redis")), **status, "biz_time": db.biz_now()}


@app.get("/api/meta", tags=["meta"])
def meta() -> dict:
    """公开元信息：当前业务时间、运行模式（供前端顶栏与登录页展示）。"""
    status = db.ping()
    clock_doc = db.db.settings.find_one({"_id": "clock"}) or {}
    clock_mode = "fixed" if clock_doc.get("fixed_at") else ("offset" if clock_doc.get("offset_seconds") else "real")
    return {
        "app_name": config.APP_NAME,
        "biz_time": db.biz_now(),
        "server_time": now_utc(),
        "clock_mode": clock_mode,
        "campuses": config.CAMPUSES,
        "memory_mode": bool(status.get("memory_mode")),
        "transactions": bool(status.get("transactions")),
        "db_ok": bool(status.get("mongo")),
        "redis_ok": bool(status.get("redis")),
        "api_version": "1.0.0",
    }


for r in (auth.router, catalog.router, cart.router, orders.router, media.router, notifications.router, merchant.router, after_sales.router, ops.router):
    app.include_router(r)

# 托管前端单页应用（fronted/ 目录；可用环境变量 CM_FRONTEND_DIR 覆盖）。
# 所有 /api/* 路由先于静态挂载注册，因此不会被静态文件拦截。
_FRONTEND_DIR = Path(os.environ.get("CM_FRONTEND_DIR") or (Path(__file__).resolve().parents[2] / "fronted"))
if _FRONTEND_DIR.is_dir():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
