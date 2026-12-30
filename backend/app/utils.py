"""通用工具：ID、金额（以分计）、时间（统一业务时区 UTC+8）、异常。"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

# 统一业务时区：中国标准时间 UTC+8（无夏令时，避免 Windows 缺少 tzdata）
TZ8 = timezone(timedelta(hours=8))


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:14]}"


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def ensure_aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def biz_date_of(dt: datetime) -> str:
    """业务日期 YYYY-MM-DD（按 UTC+8 划分自然日）。"""
    return ensure_aware(dt).astimezone(TZ8).strftime("%Y-%m-%d")


def day_start_utc(date_str: str) -> datetime:
    """业务日期当日 00:00（UTC+8）对应的 UTC 时刻。"""
    y, m, d = [int(x) for x in date_str.split("-")]
    return datetime(y, m, d, tzinfo=TZ8).astimezone(timezone.utc)


def day_end_utc(date_str: str) -> datetime:
    return day_start_utc(date_str) + timedelta(days=1)


def parse_dt(value: Any) -> datetime:
    """解析 ISO 字符串/时间戳为 UTC 时刻；不带时区的按 UTC+8 解释。"""
    if isinstance(value, datetime):
        return ensure_aware(value)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ8)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def fmt_local(dt: datetime | None) -> str:
    if not dt:
        return ""
    return ensure_aware(dt).astimezone(TZ8).strftime("%Y-%m-%d %H:%M:%S")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fa5]{2,20}$")


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email or ""))


class BizError(Exception):
    """业务异常：统一转换为 {code, message, data} 响应。"""

    def __init__(self, status: int, code: str, message: str, data: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.data = data
