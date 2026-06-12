"""
模块: memory_manager

功能描述: 会话上下文记忆管理器。
Stage B 演进: 适配 PostgreSQL 命名占位符。
"""
import uuid
import json
import os
import asyncio
from typing import List, Dict, Any, Optional

from backend.core.logger import logger
from backend.services.memory.database import db
from backend.services.memory.session_cache import session_cache
from backend.core.config import settings


class MemoryManager:
    """
    会话记忆管理器 (冷热分层模式)。
    """

    def __init__(self):
        self.data_dir = settings.DATA_DIR

    async def _async_sync_to_json(self, session_id: str):
        """[异步] JSON 备份"""
        try:
            sessions_dir = os.path.join(self.data_dir, "sessions_json")
            os.makedirs(sessions_dir, exist_ok=True)
            messages = await self.get_messages(session_id)
            json_path = os.path.join(sessions_dir, f"{session_id}.json")
            def save_json():
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(messages, f, ensure_ascii=False, indent=2)
            await asyncio.to_thread(save_json)
        except Exception as e:
            # P0-修复: 之前 except: pass 完全静默,data/sessions_json 目录
            # 权限错 / 磁盘满 / JSON 序列化失败都不会被任何人看到。
            # 改为 logger.exception,至少留 stacktrace 便于排障。
            logger.exception(f"JSON 备份失败 [{session_id[:8]}]: {e}")

    def trigger_background_tasks(self, session_id: str):
        asyncio.create_task(self._async_sync_to_json(session_id))

    async def create_session(self, user_id: str, title: str = "新会话") -> str:
        assert user_id and user_id != "guest_user", "user_id must be real, not guest"
        session_id = str(uuid.uuid4())
        await db.execute(
            "INSERT INTO users (id, username) VALUES (:id, :username) ON CONFLICT (id) DO NOTHING",
            {"id": user_id, "username": user_id}
        )
        await db.execute(
            "INSERT INTO sessions (id, user_id, title) VALUES (:id, :user_id, :title)",
            {"id": session_id, "user_id": user_id, "title": title}
        )
        await session_cache.set_messages(session_id, [])
        self.trigger_background_tasks(session_id)
        return session_id

    async def try_generate_session_title(self, session_id: str, first_prompt: str) -> None:
        clean = (first_prompt or "").strip()
        if not clean:
            return

        row = await db.fetch_one(
            "SELECT title FROM sessions WHERE id = :sid",
            {"sid": session_id}
        )
        if not row:
            return

        current_title = (row.get("title") or "").strip()
        if current_title and current_title not in ["新会话", "恢复的会话"]:
            return

        title = ""
        try:
            from backend.api.dependencies import global_zhipu_provider
            provider = global_zhipu_provider
            if provider:
                result = await provider.complete(
                    messages=[
                        {
                            "role": "system",
                            "content": "你是会话标题生成器。基于用户第一句话生成一个简短中文标题，8-16字，不要标点，不要引号。"
                        },
                        {"role": "user", "content": clean[:400]},
                    ],
                    model=settings.DEFAULT_MODEL,  # 2026-06-06: 跟随全局默认(MiniMax-M3)
                    temperature=0.2,
                    max_tokens=32,
                )
                title = (result.get("content") or "").strip()
        except Exception as e:
            logger.warning(f"LLM 生成会话标题失败: {e}")

        if not title:
            title = clean.split("\n", 1)[0][:20].strip()

        title = title.replace("\n", " ").replace('"', '').replace("'", "").strip()[:24]
        if not title:
            return

        await db.execute(
            "UPDATE sessions SET title = :title, updated_at = CURRENT_TIMESTAMP WHERE id = :sid",
            {"title": title, "sid": session_id}
        )

    async def get_messages(
        self,
        session_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """
        [异步] 取会话消息。
        - limit/offset: P0-5 防爆内存,允许前端分页拉取
        - 缓存命中时直接返回并切片(缓存本身是会话全量)
        """
        messages = await session_cache.get_messages(session_id)
        if messages is not None:
            # 缓存命中:按 limit/offset 切片
            if offset:
                messages = messages[offset:]
            if limit and len(messages) > limit:
                messages = messages[:limit]
            return messages

        logger.info(f"会话 {session_id[:8]} 缓存未命中，回源加载...")
        # P0-5: SQL 层分页,大表加索引后扫表代价可接受
        rows = await db.fetch_all(
            "SELECT id, role, content, tool_calls, tool_call_id, name, created_at FROM messages "
            "WHERE session_id = :sid ORDER BY id ASC LIMIT :lim OFFSET :off",
            {"sid": session_id, "lim": int(limit), "off": int(offset)}
        )

        messages = []
        for row in rows:
            msg = {"role": row["role"], "content": row["content"]}
            if row.get("id"):
                msg["id"] = row["id"]
            if row.get("created_at"):
                msg["created_at"] = row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"])
            if row["tool_calls"]: msg["tool_calls"] = json.loads(row["tool_calls"])
            if row["tool_call_id"]: msg["tool_call_id"] = row["tool_call_id"]
            if row["name"]: msg["name"] = row["name"]
            messages.append(msg)

        # 缓存全量,避免后续分页被切片污染
        # 只在首次拉全量(offset=0 且 limit 足够大)时回写缓存,避免覆盖更全的全量
        if offset == 0 and limit >= 100:
            try:
                await session_cache.set_messages(session_id, messages)
            except Exception:
                pass
        return messages

    async def add_message(
        self,
        user_id: str,
        session_id: str,
        role: str,
        content: Optional[str],
        tool_calls: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """
        公开消息写入入口(P0-1)。
        - user_id 必填且必须为真实用户(非 'guest_user')
        - 内部委托给 add_message_for_user 走 owner-check 路径
        """
        # P0-1: 强制 user_id 必填且真实
        assert user_id and user_id != "guest_user", "user_id must be real, not guest"
        await self.add_message_for_user(user_id, session_id, role, content, tool_calls)

    async def add_message_for_user(
        self,
        user_id: str,
        session_id: str,
        role: str,
        content: Optional[str],
        tool_calls: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """
        [owner-check 路径] 写消息 + 自动回填 session 归属 user_id。
        调用方需自行保证 user_id 已经被鉴权。
        """
        assert user_id and user_id != "guest_user", "user_id must be real, not guest"
        message = {"role": role, "content": content}
        if tool_calls:
            message["tool_calls"] = tool_calls

        tc_json = json.dumps(tool_calls) if tool_calls else None
        try:
            # 容错 + 关键修复:把 session 绑定到真实 user_id,不再写死 'guest_user'
            await db.execute(
                "INSERT INTO sessions (id, user_id, title) VALUES (:sid, :uid, '恢复的会话') ON CONFLICT (id) DO NOTHING",
                {"sid": session_id, "uid": user_id}
            )
            await db.execute(
                "INSERT INTO messages (session_id, role, content, tool_calls) VALUES (:sid, :role, :content, :tc)",
                {"sid": session_id, "role": role, "content": content, "tc": tc_json}
            )
            await db.execute(
                "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = :sid",
                {"sid": session_id}
            )

            cached_messages = await session_cache.get_messages(session_id)
            if cached_messages is not None:
                cached_messages.append(message)
                await session_cache.set_messages(session_id, cached_messages)

            self.trigger_background_tasks(session_id)
        except Exception as e:
            logger.exception(f"消息持久化失败: {e}")

    async def add_message_with_tool_result(
        self,
        user_id: str,
        session_id: str,
        tool_call_id: str,
        name: str,
        content: str
    ) -> None:
        assert user_id and user_id != "guest_user", "user_id must be real, not guest"
        message = {"role": "tool", "content": content, "tool_call_id": tool_call_id, "name": name}
        try:
            await db.execute(
                "INSERT INTO sessions (id, user_id, title) VALUES (:sid, :uid, '恢复的会话') ON CONFLICT (id) DO NOTHING",
                {"sid": session_id, "uid": user_id}
            )
            await db.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, name) VALUES (:sid, :role, :content, :tcid, :name)",
                {"sid": session_id, "role": "tool", "content": content, "tcid": tool_call_id, "name": name}
            )
            await db.execute(
                "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = :sid",
                {"sid": session_id}
            )

            cached_messages = await session_cache.get_messages(session_id)
            if cached_messages is not None:
                cached_messages.append(message)
                await session_cache.set_messages(session_id, cached_messages)

            self.trigger_background_tasks(session_id)
        except Exception as e:
            logger.exception(f"工具执行结果持久化失败: {e}")

    async def add_trace_event(
        self,
        user_id: str,
        session_id: str,
        round_num: int,
        stage: str,
        title: str,
        content: str,
        status: str = "",
    ) -> None:
        assert user_id and user_id != "guest_user", "user_id must be real, not guest"
        payload = {
            "round": round_num,
            "stage": stage,
            "title": title,
            "content": content,
            "status": status,
        }
        message = {
            "role": "trace",
            "content": json.dumps(payload, ensure_ascii=False),
            "tool_call_id": str(round_num),
            "name": stage,
        }
        try:
            await db.execute(
                "INSERT INTO sessions (id, user_id, title) VALUES (:sid, :uid, '恢复的会话') ON CONFLICT (id) DO NOTHING",
                {"sid": session_id, "uid": user_id}
            )
            await db.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, name) VALUES (:sid, :role, :content, :tcid, :name)",
                {"sid": session_id, "role": "trace", "content": message["content"], "tcid": str(round_num), "name": stage}
            )
            await db.execute(
                "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = :sid",
                {"sid": session_id}
            )

            cached_messages = await session_cache.get_messages(session_id)
            if cached_messages is not None:
                cached_messages.append(message)
                await session_cache.set_messages(session_id, cached_messages)

            self.trigger_background_tasks(session_id)
        except Exception as e:
            logger.exception(f"Trace 事件持久化失败: {e}")

    async def list_sessions(self, user_id: str) -> List[Dict[str, Any]]:
        assert user_id and user_id != "guest_user", "user_id must be real, not guest"
        rows = await db.fetch_all(
            "SELECT * FROM sessions WHERE user_id = :uid ORDER BY updated_at DESC",
            {"uid": user_id}
        )
        return rows

    async def clear_session(self, session_id: str) -> None:
        await db.execute("DELETE FROM sessions WHERE id = :sid", {"sid": session_id})
        await session_cache.clear_session(session_id)

        json_path = os.path.join(self.data_dir, "sessions_json", f"{session_id}.json")
        if os.path.exists(json_path): os.remove(json_path)

    async def clear_all_sessions(self, user_id: str) -> int:
        """批量删除某用户所有会话(原子 + 一次 HTTP),返回删除数量。
        同步清理 session_cache 与 sessions_json 备份。"""
        # 1) 拿到所有 session_id,用于清理 cache / json
        rows = await db.fetch_all(
            "SELECT id FROM sessions WHERE user_id = :uid",
            {"uid": user_id},
        )
        session_ids = [r["id"] for r in rows]

        # 2) 原子删除 DB 中的所有 messages + sessions
        deleted = await db.clear_all_sessions_for_user(user_id)

        # 3) 清理 session_cache 和 json 备份
        for sid in session_ids:
            await session_cache.clear_session(sid)
            json_path = os.path.join(self.data_dir, "sessions_json", f"{sid}.json")
            if os.path.exists(json_path):
                try:
                    os.remove(json_path)
                except OSError:
                    pass
        return deleted

    async def get_message_count(self, session_id: str) -> int:
        msgs = await session_cache.get_messages(session_id)
        if msgs is not None:
            return len(msgs)
        
        row = await db.fetch_one(
            "SELECT COUNT(*) as cnt FROM messages WHERE session_id = :sid", 
            {"sid": session_id}
        )
        return row["cnt"] if row else 0

    async def get_session_user_id(self, session_id: str) -> Optional[str]:
        row = await db.fetch_one(
            "SELECT user_id FROM sessions WHERE id = :sid",
            {"sid": session_id}
        )
        return row["user_id"] if row else None

    # =========================================================
    # P0-1 批量写入:把 ReAct loop 内 N 次单 INSERT 合并成一次
    # =========================================================
    async def add_messages_bulk(
        self,
        user_id: str,
        session_id: str,
        msgs: List[Dict[str, Any]],
    ) -> List[int]:
        """
        [异步] 批量插入 messages (P0-1 性能核心)。
        msgs 每条 dict 至少含 role/content;可选 tool_calls/tool_call_id/name。
        - 一次 INSERT INTO messages (...) VALUES (...), (...), ...
        - 返回每条的 id (用 RETURNING id),便于后续 span 关联
        - 保证 session 行存在 (ON CONFLICT DO NOTHING)
        - 写完更新 sessions.updated_at (一次)
        """
        if not msgs:
            return []

        # 1. 规范化字段
        rows: List[Dict[str, Any]] = []
        for m in msgs:
            tc = m.get("tool_calls")
            rows.append({
                "sid": session_id,
                "role": m.get("role", "assistant"),
                "content": m.get("content"),
                "tc": json.dumps(tc) if tc else None,
                "tcid": m.get("tool_call_id"),
                "name": m.get("name"),
            })

        try:
            # 2. 保证 session 行存在 (ON CONFLICT DO NOTHING,即使已存在也不报错)
            # 不再 assert guest_user — session 行已经在 create_session 时写入,
            # user_id 由 JWT 鉴权保证,极端情况 fallback guest_user 也能写。
            uid = user_id or "guest_user"
            await db.execute(
                "INSERT INTO sessions (id, user_id, title) "
                "VALUES (:sid, :uid, '恢复的会话') "
                "ON CONFLICT (id) DO NOTHING",
                {"sid": session_id, "uid": uid},
            )

            # 3. 一次 INSERT ... VALUES (...), (...), ... RETURNING id
            # 关键修复: 用 db.execute_write_with_result() 确保事务提交,
            # db.fetch_all() 只适合读操作,INSERT 走它会因缺少 session.begin() 而不提交。
            if len(rows) == 1:
                # 单条走简单路径
                r = rows[0]
                inserted = await db.execute_write(
                    "INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id, name) "
                    "VALUES (:sid, :role, :content, :tc, :tcid, :name) RETURNING id",
                    r,
                )
            else:
                # 多条 VALUES (...), (...) 一次往返
                values_sql = ",".join(
                    f"(:sid{i}, :role{i}, :content{i}, :tc{i}, :tcid{i}, :name{i})"
                    for i in range(len(rows))
                )
                params: Dict[str, Any] = {}
                for i, r in enumerate(rows):
                    params[f"sid{i}"] = r["sid"]
                    params[f"role{i}"] = r["role"]
                    params[f"content{i}"] = r["content"]
                    params[f"tc{i}"] = r["tc"]
                    params[f"tcid{i}"] = r["tcid"]
                    params[f"name{i}"] = r["name"]
                inserted = await db.execute_write(
                    f"INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id, name) "
                    f"VALUES {values_sql} RETURNING id",
                    params,
                )
            ids = [int(row["id"]) for row in inserted]

            # 4. 更新 sessions.updated_at (一次)
            await db.execute(
                "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = :sid",
                {"sid": session_id},
            )

            # 5. 追加到缓存(若存在)
            cached_messages = await session_cache.get_messages(session_id)
            if cached_messages is not None:
                cached_messages.extend(msgs)
                await session_cache.set_messages(session_id, cached_messages)

            self.trigger_background_tasks(session_id)
            logger.debug(f"add_messages_bulk 写入 {len(msgs)} 条, ids={ids}")
            return ids
        except Exception as e:
            logger.exception(f"add_messages_bulk 批量写入失败 ({len(msgs)} 条): {e}")
            return []
