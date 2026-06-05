"""
模块: user_router

功能描述: 用户管理与个人中心 API。
Stage B-4 适配: 全部迁移为 async + :name 占位符（原 SQLite ? + 位置参数已弃用）。
"""
import os
import uuid
import shutil
from typing import List, Optional
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from pydantic import BaseModel

from backend.services.memory.database import db
from backend.core.config import settings
from backend.core.logger import logger

router = APIRouter()


class UserSchema(BaseModel):
    """用户摘要模型"""
    id: str
    username: str
    avatar_path: Optional[str] = None
    created_at: Optional[str] = None


class UserUpdateSchema(BaseModel):
    username: Optional[str] = None
    config_json: Optional[str] = None
    api_key: Optional[str] = None
    preferred_model: Optional[str] = None


@router.get("/list", response_model=List[UserSchema], summary="获取所有用户列表")
async def list_users():
    """返回活跃用户列表，按创建时间倒序。"""
    rows = await db.fetch_all(
        "SELECT id, username, avatar_path, created_at::text AS created_at "
        "FROM users ORDER BY created_at DESC"
    )
    return rows


@router.post("/create", response_model=UserSchema, summary="创建新用户")
async def create_user(username: str = Form(...)):
    """创建一个具备独立隔离空间的新用户，返回完整用户对象。"""
    user_id = str(uuid.uuid4())
    await db.execute(
        "INSERT INTO users (id, username) VALUES (:id, :username)",
        {"id": user_id, "username": username},
    )
    row = await db.fetch_one(
        "SELECT id, username, avatar_path, created_at::text AS created_at "
        "FROM users WHERE id = :id",
        {"id": user_id},
    )
    if not row:
        raise HTTPException(status_code=500, detail="用户创建后读取失败")
    return row


@router.post("/{user_id}/avatar", summary="上传用户头像")
async def upload_avatar(user_id: str, file: UploadFile = File(...)):
    """保存头像到 data/avatars，并将相对 URL 写回 users 表。"""
    avatar_dir = os.path.join(settings.DATA_DIR, "avatars")
    os.makedirs(avatar_dir, exist_ok=True)

    ext = os.path.splitext(file.filename or "")[1] or ".png"
    filename = f"{user_id}{ext}"
    file_path = os.path.join(avatar_dir, filename)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    avatar_url = f"/data/avatars/{filename}"
    await db.execute(
        "UPDATE users SET avatar_path = :path WHERE id = :id",
        {"path": avatar_url, "id": user_id},
    )
    return {"status": "ok", "avatar_url": avatar_url}


@router.get("/{user_id}/profile", summary="获取用户详细配置")
async def get_user_profile(user_id: str):
    """获取单个用户资料，不存在时 404。"""
    row = await db.fetch_one(
        "SELECT id, username, avatar_path, created_at::text AS created_at "
        "FROM users WHERE id = :id",
        {"id": user_id},
    )
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    return row


@router.put("/{user_id}/profile", summary="更新用户信息")
async def update_user(user_id: str, data: UserUpdateSchema):
    """按字段按需更新用户名 / API Key / 默认模型 / 个性化配置。"""
    updated = False
    if data.username is not None:
        await db.execute(
            "UPDATE users SET username = :username WHERE id = :id",
            {"username": data.username, "id": user_id},
        )
        updated = True
    if data.api_key is not None:
        await db.execute(
            "UPDATE users SET api_key = :api_key WHERE id = :id",
            {"api_key": data.api_key, "id": user_id},
        )
        logger.info(f"[{user_id}] API Key 已更新")
        updated = True
    if data.preferred_model is not None:
        await db.execute(
            "UPDATE users SET preferred_model = :pm WHERE id = :id",
            {"pm": data.preferred_model, "id": user_id},
        )
        updated = True
    if data.config_json is not None:
        # 当前 schema 无 config_json 列,预留占位:若后续加列,解除下方注释
        # await db.execute(
        #     "UPDATE users SET config_json = :cfg WHERE id = :id",
        #     {"cfg": data.config_json, "id": user_id},
        # )
        logger.info(f"[{user_id}] config_json 更新暂未启用 DB 列,跳过")
        updated = True
    return {"status": "ok" if updated else "noop"}
