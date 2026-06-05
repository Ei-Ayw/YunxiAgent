"""
模块: auth_router

功能描述: 认证路由(Stage C P0-2 引入)。
- POST /api/v1/auth/register  —— 注册新用户(写入 users 表,返回 JWT)
- POST /api/v1/auth/login     —— 用 username 颁发 JWT(简化版,生产应加密码哈希)

设计取舍:
- 当前后端 users 表无 password 列,登录采用"凭 username 颁发 token"的简化策略,
  适用于内部 demo / 单元测试。生产前必须接入 password_hash + 限流。
- 所有错误统一为 { "error": "..." } 形式,避免泄漏 SQL 细节(P0-5)。
"""
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.services.memory.database import db
from backend.api.dependencies import encode_jwt, validate_user_id
from backend.core.logger import logger


router = APIRouter()


# ---------------------------------------------------------------------------
# Pydantic Schema
# ---------------------------------------------------------------------------
class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)


class TokenResponse(BaseModel):
    user_id: str
    username: Optional[str] = None
    access_token: str
    token_type: str = "bearer"
    expires_in: int


# ---------------------------------------------------------------------------
# /register
# ---------------------------------------------------------------------------
@router.post("/register", response_model=TokenResponse, summary="注册新用户并颁发 JWT")
async def register(payload: RegisterRequest):
    """注册:username 必填;同 username 重复注册视为失败(避免覆盖)。"""
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail={"error": "username 不能为空"})

    # 检查是否已存在同 username 的用户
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
    try:
        await db.execute(
            "INSERT INTO users (id, username) VALUES (:id, :username)",
            {"id": user_id, "username": username},
        )
    except Exception as e:
        # P0-5:错误原文收敛,只 logger.exception 详情
        logger.exception(f"register DB 写入失败: username={username}")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})

    token = encode_jwt(user_id)
    from backend.core.config import settings
    return TokenResponse(
        user_id=user_id,
        username=username,
        access_token=token,
        expires_in=settings.JWT_EXPIRE_MINUTES * 60,
    )


# ---------------------------------------------------------------------------
# /login
# ---------------------------------------------------------------------------
@router.post("/login", response_model=TokenResponse, summary="登录并颁发 JWT")
async def login(payload: LoginRequest):
    """
    简化版登录:仅凭 username 即可拿到 token(用于联调/测试)。
    生产前必须改成 username + password 校验。
    """
    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail={"error": "username 不能为空"})

    row = await db.fetch_one(
        "SELECT id, username FROM users WHERE username = :u",
        {"u": username},
    )
    if not row:
        # P0-5:不泄漏"用户不存在"还是"密码错误",统一表述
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
        access_token=token,
        expires_in=settings.JWT_EXPIRE_MINUTES * 60,
    )
