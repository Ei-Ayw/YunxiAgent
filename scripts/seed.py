#!/usr/bin/env python3
"""
P2-AAA2: 幂等 seed 脚本 — 首次启动时给本地 dev 灌入 demo user + sample skill。
用法: python3 scripts/seed.py
"""
import asyncio
import sys
import os
import uuid
from pathlib import Path

# 把项目根加进 sys.path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.services.memory.database import db


DEMO_USER_ID = "demo_user_001"
DEMO_USER_NAME = "演示用户"
DEMO_SESSION_TITLE = "👋 欢迎使用 YunxiAgent"


async def seed_user_and_session():
    print("🚀 开始 seed...")
    await db.initialize_tables()

    # 1. demo user (idempotent: ON CONFLICT DO NOTHING)
    try:
        await db.execute(
            "INSERT INTO users (id, username) VALUES (:id, :username) ON CONFLICT (id) DO NOTHING",
            {"id": DEMO_USER_ID, "username": DEMO_USER_NAME},
        )
        print(f"  ✅ user: {DEMO_USER_ID} ({DEMO_USER_NAME})")
    except Exception as e:
        print(f"  ⚠️  user: {e}")

    # 2. 一个示例 session
    demo_session_id = f"session_{DEMO_USER_ID}_welcome"
    try:
        await db.execute(
            "INSERT INTO sessions (id, user_id, title) VALUES (:sid, :uid, :title) ON CONFLICT (id) DO NOTHING",
            {"sid": demo_session_id, "uid": DEMO_USER_ID, "title": DEMO_SESSION_TITLE},
        )
        # 灌一条欢迎消息
        await db.execute(
            "INSERT INTO messages (session_id, role, content) VALUES (:sid, 'assistant', :content) ON CONFLICT DO NOTHING",
            {
                "sid": demo_session_id,
                "content": "你好!这是 YunxiAgent 的演示会话。试试在右下角输入消息开始对话。",
            },
        )
        print(f"  ✅ session: {demo_session_id[:24]}…")
    except Exception as e:
        print(f"  ⚠️  session: {e}")

    print("\n✨ Seed 完成!前端会自动加载 demo_user_001 的会话列表。\n")


if __name__ == "__main__":
    asyncio.run(seed_user_and_session())
