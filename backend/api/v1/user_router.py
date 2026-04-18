"""
模块: user_router

功能描述: 用户管理与个人中心 API。
支持多用户创建、头像上传、个性化配置管理。
"""
import os
import uuid
import json
import shutil
from typing import List, Optional
from fastapi import APIRouter, Depends, UploadFile, File, Form
from pydantic import BaseModel

from backend.services.memory.database import db
from backend.core.config import settings
from backend.core.logger import logger

router = APIRouter()


class UserSchema(BaseModel):
    id: str
    username: str
    avatar_path: Optional[str] = None
    created_at: str


class UserUpdateSchema(BaseModel):
    username: Optional[str] = None
    config_json: Optional[str] = None


@router.get("/list", response_model=List[UserSchema], summary="获取所有用户列表")
async def list_users():
    """获取本地存储的所有活跃用户"""
    return db.fetch_all("SELECT id, username, avatar_path, created_at FROM users ORDER BY created_at DESC")


@router.post("/create", response_model=UserSchema, summary="创建新用户")
async def create_user(username: str = Form(...)):
    """创建一个具备独立隔离空间的新用户"""
    user_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO users (id, username) VALUES (?, ?)",
        (user_id, username)
    )
    return db.fetch_one("SELECT * FROM users WHERE id = ?", (user_id,))


@router.post("/{user_id}/avatar", summary="上传用户头像")
async def upload_avatar(user_id: str, file: UploadFile = File(...)):
    """处理用户头像上传并返回静态资源 URL"""
    avatar_dir = os.path.join(settings.DATA_DIR, "avatars")
    
    # 保持唯一文件名
    ext = os.path.splitext(file.filename)[1]
    filename = f"{user_id}{ext}"
    file_path = os.path.join(avatar_dir, filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    
    # 更新数据库路径
    avatar_url = f"/data/avatars/{filename}"
    db.execute("UPDATE users SET avatar_path = ? WHERE id = ?", (avatar_url, user_id))
    
    return {"status": "ok", "avatar_url": avatar_url}


@router.get("/{user_id}/profile", summary="获取用户详细配置")
async def get_user_profile(user_id: str):
    """获取用户资料与加密后的配置信息"""
    user = db.fetch_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not user:
        return {"error": "User not found"}
    return user


@router.put("/{user_id}/profile", summary="更新用户信息")
async def update_user(user_id: str, data: UserUpdateSchema):
    """更新名称或个性化 LLM 配置"""
    if data.username:
        db.execute("UPDATE users SET username = ? WHERE id = ?", (data.username, user_id))
    
    if data.config_json:
        db.execute("UPDATE users SET config_json = ? WHERE id = ?", (data.config_json, user_id))
        
    return {"status": "ok"}
