"""认证：邮箱验证码（Redis，5 分钟有效、成功即失效）、注册、登录、切换身份。"""
from __future__ import annotations

import hmac
import json
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from .. import config, db
from ..db import biz_now
from ..security import ROLE_LABELS, Actor, create_token, get_actor, hash_password, verify_password
from ..utils import BizError, USERNAME_RE, new_id, valid_email

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SendCodeIn(BaseModel):
    email: str
    purpose: str = "register"


class RegisterIn(BaseModel):
    username: str
    email: str
    password: str
    code: str
    name: Optional[str] = None
    campus: Optional[str] = None


class LoginIn(BaseModel):
    username: str
    password: str


class SwitchRoleIn(BaseModel):
    role: str
    store_id: Optional[str] = None


def _code_key(email: str) -> str:
    return f"verify:email:{email}"


def _attempts_key(email: str) -> str:
    return f"verify:attempts:{email}"


def _cooldown_key(email: str) -> str:
    return f"verify:cooldown:{email}"


def user_public(user: dict) -> dict:
    return {
        "user_id": user["_id"],
        "username": user["username"],
        "name": user.get("name") or user["username"],
        "email": user.get("email"),
        "campus": user.get("campus"),
        "roles": list(user.get("roles") or []),
        "store_ids": list(user.get("store_ids") or []),
        "created_at": user.get("created_at"),
    }


def roles_payload(user: dict) -> list[dict]:
    out = []
    store_ids = list(user.get("store_ids") or [])
    for role in user.get("roles") or []:
        if role == "merchant":
            if not store_ids:
                out.append({"role": role, "label": ROLE_LABELS[role], "store_id": None, "store_name": "（未绑定店铺）"})
            for sid in store_ids:
                store = db.db.stores.find_one({"_id": sid}, {"name": 1, "campus": 1})
                out.append(
                    {
                        "role": role,
                        "label": ROLE_LABELS[role],
                        "store_id": sid,
                        "store_name": store.get("name") if store else sid,
                        "campus": store.get("campus") if store else None,
                    }
                )
        else:
            out.append({"role": role, "label": ROLE_LABELS.get(role, role), "store_id": None, "store_name": None})
    return out


def _default_role(user: dict) -> tuple[str, str | None]:
    roles = list(user.get("roles") or [])
    if "buyer" in roles:
        return "buyer", None
    if "merchant" in roles and (user.get("store_ids") or []):
        return "merchant", user["store_ids"][0]
    if "ops" in roles:
        return "ops", None
    return (roles[0] if roles else "buyer"), None


@router.post("/send-code")
def send_code(body: SendCodeIn) -> dict:
    email = (body.email or "").strip().lower()
    if not valid_email(email):
        raise BizError(400, "INVALID_EMAIL", "邮箱格式不正确")
    if body.purpose not in ("register", "login"):
        raise BizError(400, "INVALID_PURPOSE", "验证码用途不正确")
    if body.purpose == "register" and db.db.users.find_one({"email": email}):
        raise BizError(409, "EMAIL_TAKEN", "该邮箱已注册，请直接登录")
    try:
        if db.redis_client.exists(_cooldown_key(email)):
            raise BizError(429, "TOO_FREQUENT", "验证码发送过于频繁，请稍后再试")
        code = f"{secrets.randbelow(1000000):06d}"
        db.redis_client.set(_code_key(email), json.dumps({"code": code, "purpose": body.purpose}), ex=config.CODE_TTL)
        db.redis_client.delete(_attempts_key(email))
        db.redis_client.setex(_cooldown_key(email), 30, "1")
    except RedisError:
        raise BizError(503, "CODE_SERVICE_UNAVAILABLE", "验证码服务暂时不可用，请稍后重试")
    # 模拟邮件服务：不真正发信，将邮件内容写入模拟发件箱，并在开发模式下回传验证码便于课程演示
    db.db.mock_emails.insert_one(
        {
            "_id": new_id("MAIL"),
            "to": email,
            "subject": "【学苑集市】邮箱注册验证码",
            "code": code,
            "purpose": body.purpose,
            "expires_in": config.CODE_TTL,
            "created_at": biz_now(),
        }
    )
    return {
        "sent": True,
        "email": email,
        "expires_in": config.CODE_TTL,
        "dev_code": code,
        "message": f"模拟邮件已发送至 {email}，验证码 {config.CODE_TTL // 60} 分钟内有效，验证成功即失效",
    }


@router.post("/register")
def register(body: RegisterIn) -> dict:
    username = (body.username or "").strip()
    email = (body.email or "").strip().lower()
    password = body.password or ""
    code = (body.code or "").strip()
    if not USERNAME_RE.match(username):
        raise BizError(400, "INVALID_USERNAME", "用户名需为 2–20 位字母、数字、下划线或中文")
    if not valid_email(email):
        raise BizError(400, "INVALID_EMAIL", "邮箱格式不正确")
    if len(password) < 6:
        raise BizError(400, "WEAK_PASSWORD", "密码至少 6 位")
    if not code:
        raise BizError(400, "CODE_REQUIRED", "请输入邮箱验证码")
    if db.db.users.find_one({"username": username}):
        raise BizError(409, "USERNAME_TAKEN", "用户名已被占用，请更换")

    # 校验 Redis 中的一次性验证码：有效期 5 分钟，验证成功即失效
    try:
        raw = db.redis_client.get(_code_key(email))
        attempts = int(db.redis_client.get(_attempts_key(email)) or 0)
    except (RedisError, ValueError):
        raise BizError(503, "CODE_SERVICE_UNAVAILABLE", "验证码服务暂时不可用，请稍后重试")
    if not raw:
        raise BizError(400, "CODE_EXPIRED", "验证码不存在、已过期或已使用，请重新获取")
    if attempts >= 5:
        db.redis_client.delete(_code_key(email))
        raise BizError(429, "CODE_ATTEMPTS_EXCEEDED", "验证码错误次数过多，已失效，请重新获取")
    stored = json.loads(raw)
    if not hmac.compare_digest(str(stored.get("code")), code):
        db.redis_client.incr(_attempts_key(email))
        db.redis_client.expire(_attempts_key(email), config.CODE_TTL)
        raise BizError(400, "CODE_INVALID", "验证码不正确，请核对后重试")
    # 验证成功：立即失效（删除键），重复使用同一验证码将失败
    db.redis_client.delete(_code_key(email), _attempts_key(email))

    salt, pwd_hash = hash_password(password)
    now = biz_now()
    user_id = new_id("U")
    user = {
        "_id": user_id,
        "username": username,
        "email": email,
        "name": (body.name or "").strip() or username,
        "password_salt": salt,
        "password_hash": pwd_hash,
        "roles": ["buyer"],
        "store_ids": [],
        "campus": (body.campus or "东校区").strip() or "东校区",
        "created_at": now,
    }
    try:
        db.db.users.insert_one(user)
    except Exception as exc:
        if "duplicate" in str(exc).lower() or getattr(exc, "code", None) == 11000:
            # 唯一索引兜底：并发同名注册只创建一个账户
            if db.db.users.find_one({"username": username}):
                raise BizError(409, "USERNAME_TAKEN", "用户名已被占用，请更换")
            raise BizError(409, "EMAIL_TAKEN", "该邮箱已注册，请直接登录")
        raise
    token = create_token(user, "buyer", None)
    actor = Actor(
        user_id=user["_id"], username=user["username"], name=user.get("name") or user["username"],
        role="buyer", roles=list(user.get("roles") or []), store_id=None, campus=user.get("campus"),
    )
    return {"token": token, "user": user_public(user), "active_role": "buyer", "store_id": None, "actor": actor.public(), "available_roles": roles_payload(user)}


@router.post("/login")
def login(body: LoginIn) -> dict:
    ident = (body.username or "").strip()
    user = db.db.users.find_one({"$or": [{"username": ident}, {"email": ident.lower()}]})
    if not user or not verify_password(body.password or "", user.get("password_salt", ""), user.get("password_hash", "")):
        raise BizError(401, "LOGIN_FAILED", "用户名或密码不正确")
    role, store_id = _default_role(user)
    token = create_token(user, role, store_id)
    actor = Actor(
        user_id=user["_id"], username=user["username"], name=user.get("name") or user["username"],
        role=role, roles=list(user.get("roles") or []), store_id=store_id,
        campus=user.get("campus"),
    )
    return {
        "token": token,
        "user": user_public(user),
        "active_role": role,
        "store_id": store_id,
        "actor": actor.public(),
        "available_roles": roles_payload(user),
    }


@router.post("/switch-role")
def switch_role(body: SwitchRoleIn, actor: Actor = Depends(get_actor)) -> dict:
    """切换当前身份：重新校验账号是否拥有该角色及店铺范围，并签发新令牌。"""
    user = db.db.users.find_one({"_id": actor.user_id})
    if not user:
        raise BizError(401, "USER_NOT_FOUND", "账号不存在，请重新登录")
    role = body.role
    if role not in (user.get("roles") or []):
        raise BizError(403, "ROLE_NOT_OWNED", f"当前账号不具备「{ROLE_LABELS.get(role, role)}」身份")
    store_id = body.store_id
    if role == "merchant":
        if not store_id:
            store_ids = user.get("store_ids") or []
            if not store_ids:
                raise BizError(403, "STORE_SCOPE_INVALID", "账号未绑定任何店铺")
            store_id = store_ids[0]
        if store_id not in (user.get("store_ids") or []):
            raise BizError(403, "STORE_SCOPE_INVALID", "当前账号不属于所选店铺")
    else:
        store_id = None
    token = create_token(user, role, store_id)
    new_actor = Actor(
        user_id=user["_id"], username=user["username"], name=user.get("name") or user["username"],
        role=role, roles=list(user.get("roles") or []), store_id=store_id, campus=user.get("campus"),
    )
    if role == "merchant":
        store = db.db.stores.find_one({"_id": store_id}, {"name": 1})
        new_actor.store_name = store.get("name") if store else None
    # 切换身份记录审计，但新身份令牌不继承旧身份的任何数据缓存（前端切换后需重新拉取数据）
    db.db.audit_logs.insert_one(
        {
            "_id": new_id("AUD"),
            "obj_type": "user",
            "obj_id": user["_id"],
            "action": "switch_role",
            "from_status": actor.role,
            "to_status": role,
            "operator_id": user["_id"],
            "operator_name": actor.name,
            "role": role,
            "reason": None,
            "extra": {"store_id": store_id},
            "at": biz_now(),
        }
    )
    return {"token": token, "user": user_public(user), "active_role": role, "store_id": store_id, "actor": new_actor.public(), "available_roles": roles_payload(user)}


@router.get("/me")
def me(actor: Actor = Depends(get_actor)) -> dict:
    user = db.db.users.find_one({"_id": actor.user_id}) or {}
    return {"actor": actor.public(), "user": user_public(user), "available_roles": roles_payload(user)}
