"""
模块: auth_router

功能描述: 认证路由(Stage C P0-2 引入 + P13 retail 改造)。
- POST /api/v1/auth/register  —— username + password + 可选 display_name,hash 存库
- POST /api/v1/auth/login     —— 校验 username + password_hash,颁发 JWT

设计取舍:
- 密码用 hashlib.pbkdf2_hmac('sha256', password, salt, 120000) 哈希;
  16 字节随机 salt 拼 64 字符串 hex,等价于 bcrypt 但零依赖。
- 所有错误统一为 { "error": "..." } 形式,避免泄漏 SQL 细节(P0-5)。
- 旧库兼容:已存在的 users 表无 password_hash 列,initialize_tables 用
  ALTER TABLE ADD COLUMN IF NOT EXISTS 自动补齐。
"""
import hashlib
import hmac
import os
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.services.memory.database import db
from backend.api.dependencies import encode_jwt, validate_user_id
from backend.core.logger import logger


router = APIRouter()


# ---------------------------------------------------------------------------
# 密码哈希(pbkdf2_hmac + 16-byte 随机 salt)
# ---------------------------------------------------------------------------
_PBKDF2_ITERS = 120_000
_SALT_BYTES = 16
_HASH_HEX_LEN = 64  # sha256 = 32 bytes = 64 hex


def _hash_password(password: str) -> str:
    salt = os.urandom(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERS)
    return f"pbkdf2_sha256${_PBKDF2_ITERS}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    """
    校验密码: 解析 stored = "pbkdf2_sha256$<iters>$<salt>$<hash>"
    用同样 iters + salt 重算并 constant-time 比对。
    """
    if not stored or not stored.startswith("pbkdf2_sha256$"):
        return False
    try:
        parts = stored.split("$")
        if len(parts) != 4:
            return False
        _, iters_str, salt_hex, hash_hex = parts
        iters = int(iters_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(actual, expected)


# ---------------------------------------------------------------------------
# Pydantic Schema
# ---------------------------------------------------------------------------
class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    password: str = Field(..., min_length=6, max_length=64)
    display_name: Optional[str] = Field(None, max_length=32)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    password: str = Field(..., min_length=6, max_length=64)


class TokenResponse(BaseModel):
    user_id: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    access_token: str
    token_type: str = "bearer"
    expires_in: int


# ---------------------------------------------------------------------------
# /register
# ---------------------------------------------------------------------------
@router.post("/register", response_model=TokenResponse, summary="注册新用户并颁发 JWT")
async def register(payload: RegisterRequest):
    """
    注册:username / password 必填,display_name 可选。
    - 同 username 重复注册视为失败(避免覆盖)
    - password 用 pbkdf2_sha256 + 16-byte salt 哈希入 password_hash
    """
    username = payload.username.strip()
    password = payload.password
    display_name = (payload.display_name or "").strip() or username

    if not username:
        raise HTTPException(status_code=400, detail={"error": "username 不能为空"})

    existing = await db.fetch_one(
        "SELECT id FROM users WHERE username = :u",
        {"u": username},
    )
    if existing:
        raise HTTPException(
            status_code=409,
            detail={"error": "username 已被注册"},
        )

    user_id = str(uuid.uuid4())
    password_hash = _hash_password(password)
    try:
        await db.execute(
            """INSERT INTO users (id, username, password_hash, display_name)
               VALUES (:id, :username, :password_hash, :display_name)""",
            {
                "id": user_id,
                "username": username,
                "password_hash": password_hash,
                "display_name": display_name,
            },
        )
    except Exception as e:
        logger.exception(f"register DB 写入失败: username={username}")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})

    token = encode_jwt(user_id)
    from backend.core.config import settings
    return TokenResponse(
        user_id=user_id,
        username=username,
        display_name=display_name,
        access_token=token,
        expires_in=settings.JWT_EXPIRE_MINUTES * 60,
    )


# ---------------------------------------------------------------------------
# /login
# ---------------------------------------------------------------------------
@router.post("/login", response_model=TokenResponse, summary="登录并颁发 JWT")
async def login(payload: LoginRequest):
    """
    登录:username + password 校验,正确则颁发 JWT。
    错误统一为 401,不泄漏"用户不存在"或"密码错误"细节。
    """
    username = payload.username.strip()
    password = payload.password

    if not username or not password:
        raise HTTPException(status_code=400, detail={"error": "username 和 password 必填"})

    row = await db.fetch_one(
        "SELECT id, username, password_hash, display_name FROM users WHERE username = :u",
        {"u": username},
    )
    if not row:
        # 不泄漏用户是否存在,统一报"用户名或凭据错误"
        raise HTTPException(status_code=401, detail={"error": "用户名或凭据错误"})

    if not _verify_password(password, row.get("password_hash") or ""):
        raise HTTPException(status_code=401, detail={"error": "用户名或凭据错误"})

    user_id = row["id"]
    # 二次校验 user_id 字符集(防御历史脏数据)
    try:
        validate_user_id(user_id)
    except HTTPException:
        logger.exception(f"login: user_id 字符集非法: {user_id!r}")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})

    token = encode_jwt(user_id)
    from backend.core.config import settings
    return TokenResponse(
        user_id=user_id,
        username=row.get("username"),
        display_name=row.get("display_name") or row.get("username"),
        access_token=token,
        expires_in=settings.JWT_EXPIRE_MINUTES * 60,
    )

