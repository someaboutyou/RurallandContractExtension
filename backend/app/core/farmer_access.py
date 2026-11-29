# -*- coding: utf-8 -*-
"""农户扫码门户（免登录）的受限会话令牌。

与登录态 JWT 的隔离是本模块的生死线：

- **独立密钥**：``HMAC-SHA256(jwt_secret_key, "farmer-portal:v1")`` 派生。
  即使主密钥泄露/被猜签（见 docs/接口越权访问安全审计报告-2026-10-09.md），
  也伪造不出农户令牌；反之农户令牌在 ``get_current_user`` 处必然验签失败。
- **独立请求头 X-Farmer-Token**：绝不走 ``Authorization``，避免与
  ``oauth2_scheme``/``TokenDep`` 共用解析入口——两个体系共用一个入口，
  将来任何人在 get_current_user 里"顺手"支持字符串 sub 就会全线越权。
- **三重断言**：验签 + aud + typ，缺一不可，失败统一 401 不区分原因。

令牌只够定位一户（sub = contractor_uid），没有角色/权限概念。
⛔ 农户令牌不允许出现在任何业务接口；新增公开接口必须显式挂
``require_farmer_view_session`` 依赖，且绝不复用 get_current_user。
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.core.config import settings

FARMER_TOKEN_HEADER = "X-Farmer-Token"
FARMER_TOKEN_TYP = "farmer_view"
FARMER_TOKEN_AUD = "farmer-portal"
#: 会话寿命：够看完一户 + 提一批纠错。关页即失效（前端存 sessionStorage）。
FARMER_SESSION_MINUTES = 30

_KDERIV_INFO = b"farmer-portal:v1"


def _farmer_secret() -> str:
    return hmac.new(
        settings.jwt_secret_key.encode("utf-8"), _KDERIV_INFO, hashlib.sha256
    ).hexdigest()


def create_farmer_token(
    *,
    contractor_uid: str,
    cbfbm: str,
    viewer_name: str,
    via: str,
    role: str = "head",
    member_uid: str | None = None,
) -> tuple[str, int]:
    """签发农户会话。返回 (token, 有效分钟数)。

    viewer_name 是 OCR 识别到的姓名（仅用于界面展示与人工核对，不参与鉴权）。
    role/member_uid 标识"户主本人 / 家庭成员"视角——member_uid 是随机 uid，
    非敏感，用于 profile 里标出"本人"与家庭成员定位。
    """
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=FARMER_SESSION_MINUTES)
    payload = {
        "typ": FARMER_TOKEN_TYP,
        "aud": FARMER_TOKEN_AUD,
        "sub": contractor_uid,
        "cbfbm": cbfbm,
        "nm": viewer_name,
        "via": via,
        "role": role if role in ("head", "member") else "head",
        "mid": member_uid,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": expire,
    }
    token = jwt.encode(payload, _farmer_secret(), algorithm="HS256")
    return token, FARMER_SESSION_MINUTES


def decode_farmer_token(token: str) -> dict[str, Any]:
    """校验并返回载荷；任何失败抛 jwt.InvalidTokenError 子类（调用方统一转 401）。

    ⛔ 不要吞异常细节返回给前端——文案统一"登录状态无效"。
    """
    payload: dict[str, Any] = jwt.decode(
        token,
        _farmer_secret(),
        algorithms=["HS256"],
        audience=FARMER_TOKEN_AUD,
    )
    if payload.get("typ") != FARMER_TOKEN_TYP:
        raise jwt.InvalidTokenError("token type mismatch")
    sub = payload.get("sub")
    if not sub or not isinstance(sub, str):
        raise jwt.InvalidTokenError("missing subject")
    return payload


def hash_id_no(id_no: str) -> str:
    """证号 → 可聚合的哈希（审计用，不存明文）。取前 32 hex 足够按天聚合。"""
    salted = f"farmer-portal:{settings.jwt_secret_key}:{(id_no or '').strip().upper()}"
    return hashlib.sha256(salted.encode("utf-8")).hexdigest()[:32]
