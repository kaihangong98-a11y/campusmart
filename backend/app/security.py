"""密码哈希、JWT 与身份/角色校验依赖。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Request

from . import config, db
from .utils import BizError

PBKDF2_ITERATIONS = 120_000
ROLE_LABELS = {"buyer": "买家", "merchant": "商家", "ops": "平台运营"}


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    """PBKDF2-HMAC-SHA256 加盐哈希，返回 (salt_hex, hash_hex)。不保存明文。"""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return salt.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    if not salt_hex or not hash_hex:
        return False
    _, calc = hash_password(password, salt_hex)
    return hmac.compare_digest(calc, hash_hex)


def create_token(user: dict, role: str, store_id: str | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user["_id"],
        "username": user["username"],
        "role": role,
        "store_id": store_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=config.JWT_HOURS)).timestamp()),
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm="HS256")


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise BizError(401, "TOKEN_EXPIRED", "登录已过期，请重新登录")
    except jwt.PyJWTError:
        raise BizError(401, "TOKEN_INVALID", "登录凭证无效，请重新登录")


@dataclass
class Actor:
    user_id: str
    username: str
    name: str
    role: str
    roles: list[str] = field(default_factory=list)
    store_id: str | None = None
    store_name: str | None = None
    campus: str | None = None

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)

    def public(self) -> dict:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "name": self.name,
            "role": self.role,
            "role_label": self.role_label,
            "roles": self.roles,
            "store_id": self.store_id,
            "store_name": self.store_name,
            "campus": self.campus,
        }


def _read_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    # 媒体标签 <img>/<video> 无法带请求头，允许 ?t= 查询参数携带令牌
    return request.query_params.get("t")


def get_actor(request: Request) -> Actor:
    token = _read_token(request)
    if not token:
        raise BizError(401, "UNAUTHENTICATED", "请先登录")
    payload = decode_token(token)
    user = db.db.users.find_one({"_id": payload.get("sub")})
    if not user:
        raise BizError(401, "USER_NOT_FOUND", "账号不存在或已被停用，请重新登录")
    role = payload.get("role")
    # 每次请求都回到数据库重新校验：用户是否仍拥有该角色及店铺范围
    if role not in (user.get("roles") or []):
        raise BizError(403, "ROLE_REVOKED", "当前身份已失效，请重新选择身份登录")
    store_id = payload.get("store_id")
    store_name = None
    if role == "merchant":
        if not store_id or store_id not in (user.get("store_ids") or []):
            raise BizError(403, "STORE_SCOPE_INVALID", "当前账号不属于该店铺，请重新选择身份")
        store = db.db.stores.find_one({"_id": store_id}, {"name": 1})
        store_name = store.get("name") if store else None
    return Actor(
        user_id=user["_id"],
        username=user["username"],
        name=user.get("name") or user["username"],
        role=role,
        roles=list(user.get("roles") or []),
        store_id=store_id if role == "merchant" else None,
        store_name=store_name,
        campus=user.get("campus"),
    )


def optional_actor(request: Request) -> Actor | None:
    """可选身份：用于公开媒体读取（无令牌时仅允许公开资源）。"""
    token = _read_token(request)
    if not token:
        return None
    try:
        return get_actor(request)
    except BizError:
        return None


def require_role(*roles: str):
    def dep(actor: Actor = Depends(get_actor)) -> Actor:
        if actor.role not in roles:
            need = "、".join(ROLE_LABELS.get(r, r) for r in roles)
            raise BizError(
                403,
                "FORBIDDEN_ROLE",
                f"当前身份（{actor.role_label}）无权执行该操作，需要身份：{need}",
            )
        return actor

    return dep
