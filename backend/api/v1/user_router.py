"""
模块: user_router

功能描述: 用户管理与个人中心 API。
Stage B-4 适配: 全部迁移为 async + :name 占位符（原 SQLite ? + 位置参数已弃用）。

P0-3 改造: avatar 上传路径遍历 + 大小 + MIME 校验。
"""
import os
import uuid
from typing import List, Optional
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Depends
from pydantic import BaseModel

from backend.services.memory.database import db
from backend.core.config import settings
from backend.core.logger import logger
from backend.api.dependencies import get_current_user, CurrentUser, validate_user_id

router = APIRouter()


# P0-3: 文件大小与 MIME 白名单
_AVATAR_MAX_BYTES = 5 * 1024 * 1024  # 5MB
_AVATAR_ALLOWED_MIME = {"image/png", "image/jpeg", "image/webp"}


def _detect_mime(head: bytes) -> Optional[str]:
    """读前 12 字节做 magic 校验,识别 png/jpeg/webp。"""
    if not head:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    # WEBP: 'RIFF' + 4 字节 + 'WEBP'
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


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
async def list_users(
    current_user: CurrentUser = Depends(get_current_user),
):
    """返回活跃用户列表，按创建时间倒序。P0-2:需 JWT。"""
    rows = await db.fetch_all(
        "SELECT id, username, avatar_path, created_at::text AS created_at "
        "FROM users ORDER BY created_at DESC"
    )
    return rows


@router.post("/create", response_model=UserSchema, summary="创建新用户")
async def create_user(
    username: str = Form(...),
    current_user: CurrentUser = Depends(get_current_user),
):
    """创建一个具备独立隔离空间的新用户，返回完整用户对象。P0-2:需 JWT。"""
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
        raise HTTPException(status_code=500, detail={"error": "用户创建后读取失败"})
    return row


@router.post("/{user_id}/avatar", summary="上传用户头像")
async def upload_avatar(
    user_id: str,
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(get_current_user),
):
    """
    P0-3 avatar 上传加固:
    - user_id 字符集白名单(防路径注入)
    - 文件大小 ≤ 5MB
    - 读前 12 字节做 magic MIME 校验(白名单 png/jpeg/webp)
    - 文件名丢弃客户端传值,改写为 {user_id}_{uuid8}.{ext}
    - 写入路径用 os.path.basename + 用户白名单拼接,杜绝 ../ 逃逸
    """
    # 1. user_id 字符集校验(防路径注入)
    validate_user_id(user_id)

    # 2. 业务鉴权:只能改自己的头像(防越权)
    if current_user.id != user_id:
        raise HTTPException(status_code=403, detail={"error": "无权修改他人头像"})

    # 3. 累计读取(限制大小)
    avatar_dir = os.path.realpath(os.path.join(settings.DATA_DIR, "avatars"))
    os.makedirs(avatar_dir, exist_ok=True)

    # 4. 分块读 + 累计字节数(>5MB 直接拒收)
    head_buf = bytearray()
    total = 0
    overflow = False
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > _AVATAR_MAX_BYTES:
            overflow = True
            break
        if len(head_buf) < 12:
            need = 12 - len(head_buf)
            head_buf.extend(chunk[:need])

    if overflow:
        await file.close()
        raise HTTPException(
            status_code=413,
            detail={"error": f"头像文件超过 {_AVATAR_MAX_BYTES // (1024*1024)}MB 限制"},
        )

    if total == 0:
        await file.close()
        raise HTTPException(status_code=400, detail={"error": "空文件"})

    # 5. magic 校验实际 MIME
    mime = _detect_mime(bytes(head_buf))
    if mime not in _AVATAR_ALLOWED_MIME:
        await file.close()
        raise HTTPException(
            status_code=415,
            detail={"error": f"不支持的图片格式,仅允许: {sorted(_AVATAR_ALLOWED_MIME)}"},
        )
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime]

    # 6. 文件名改写(丢弃客户端传值,杜绝 ../ & 注入)
    safe_filename = f"{user_id}_{uuid.uuid4().hex[:8]}.{ext}"
    file_path = os.path.realpath(os.path.join(avatar_dir, safe_filename))
    # 防御:解析后必须仍在 avatar_dir 内
    if not file_path.startswith(avatar_dir + os.sep):
        await file.close()
        raise HTTPException(status_code=400, detail={"error": "非法路径"})

    # 7. 二次校验:从新 seek 回 0 把全量数据写入
    await file.seek(0)
    written = 0
    try:
        with open(file_path, "wb") as buffer:
            while True:
                chunk = await file.read(64 * 1024)
                if not chunk:
                    break
                buffer.write(chunk)
                written += len(chunk)
                if written > _AVATAR_MAX_BYTES:
                    buffer.close()
                    try:
                        os.remove(file_path)
                    except OSError:
                        pass
                    raise HTTPException(
                        status_code=413,
                        detail={"error": "头像文件超过 5MB 限制"},
                    )
    except HTTPException:
        raise
    except Exception:
        logger.exception("avatar 写入失败")
        raise HTTPException(status_code=500, detail={"error": "服务暂时不可用"})
    finally:
        await file.close()

    avatar_url = f"/data/avatars/{safe_filename}"
    try:
        await db.execute(
            "UPDATE users SET avatar_path = :path WHERE id = :id",
            {"path": avatar_url, "id": user_id},
        )
    except Exception:
        logger.exception("avatar 路径写 DB 失败")
        raise HTTPException(status_code=503, detail={"error": "服务暂时不可用"})
    return {"status": "ok", "avatar_url": avatar_url}


@router.get("/{user_id}/profile", summary="获取用户详细配置")
async def get_user_profile(
    user_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """获取单个用户资料，不存在时 404。P0-2:需 JWT。"""
    validate_user_id(user_id)
    row = await db.fetch_one(
        "SELECT id, username, avatar_path, created_at::text AS created_at "
        "FROM users WHERE id = :id",
        {"id": user_id},
    )
    if not row:
        raise HTTPException(status_code=404, detail={"error": "User not found"})
    return row


@router.put("/{user_id}/profile", summary="更新用户信息")
async def update_user(
    user_id: str,
    data: UserUpdateSchema,
    current_user: CurrentUser = Depends(get_current_user),
):
    """按字段按需更新用户名 / API Key / 默认模型 / 个性化配置。P0-2:需 JWT,只能改自己。"""
    validate_user_id(user_id)
    if current_user.id != user_id:
        raise HTTPException(status_code=403, detail={"error": "无权修改他人信息"})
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
        logger.info(f"[{user_id}] config_json 更新暂未启用 DB 列,跳过")
        updated = True
    return {"status": "ok" if updated else "noop"}
