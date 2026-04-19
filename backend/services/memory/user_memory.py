"""
模块: user_memory

功能描述: 用户偏好记忆管理器（借鉴 Claude Code 的设计思想）。
采用 Markdown 文件持久化用户的个性化偏好与规则，
每个用户对应一个独立的 .md 文件，全局严格限制行数与行长，
以最小的 Token 开销为 Agent 提供用户画像上下文。

设计约束（来源于面试回答中的 Claude Code 参考）:
- 最多 200 行
- 每行不超过 200 字符
- 每条记忆以 "- " 开头的 Markdown 列表格式存储
"""
import os
from typing import List, Optional
from datetime import datetime

from backend.core.config import settings
from backend.core.logger import logger


class UserMemoryStore:
    """
    用户偏好记忆存储器。

    存储路径: data/user_memory/<user_id>.md
    格式: Markdown 列表，每行一条记忆
    """

    def __init__(self):
        self.memory_dir = settings.USER_MEMORY_DIR
        self.max_lines = settings.USER_MEMORY_MAX_LINES
        self.max_line_length = settings.USER_MEMORY_MAX_LINE_LENGTH
        os.makedirs(self.memory_dir, exist_ok=True)
        logger.info(f"用户记忆存储器初始化完成，目录: {self.memory_dir}")

    def _get_file_path(self, user_id: str) -> str:
        """获取指定用户的记忆文件路径"""
        # 安全处理 user_id，防止路径注入
        safe_id = "".join(c for c in user_id if c.isalnum() or c in ("_", "-"))
        return os.path.join(self.memory_dir, f"{safe_id}.md")

    def load(self, user_id: str) -> str:
        """
        加载指定用户的完整偏好记忆文本。
        如果用户没有记忆文件，返回空字符串。

        :param user_id: 用户唯一标识
        :return: 用户偏好记忆的完整文本
        """
        file_path = self._get_file_path(user_id)
        if not os.path.exists(file_path):
            return ""
        
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            logger.debug(f"已加载用户记忆: {user_id} ({len(content)} 字符)")
            return content
        except Exception as e:
            logger.error(f"加载用户记忆失败 [{user_id}]: {str(e)}")
            return ""

    def load_entries(self, user_id: str) -> List[str]:
        """
        以列表形式加载用户的所有记忆条目。

        :param user_id: 用户唯一标识
        :return: 记忆条目列表
        """
        content = self.load(user_id)
        if not content:
            return []
        
        entries = []
        for line in content.strip().split("\n"):
            line = line.strip()
            if line.startswith("- "):
                entries.append(line[2:])  # 去掉 "- " 前缀
            elif line and not line.startswith("#"):
                entries.append(line)
        return entries

    def save(self, user_id: str, entries: List[str]) -> None:
        """
        全量保存用户记忆（覆盖写入）。
        自动执行行数和行长的硬约束。

        :param user_id: 用户唯一标识
        :param entries: 记忆条目列表
        """
        # 应用硬约束
        truncated_entries = []
        for entry in entries[:self.max_lines]:
            # 截断超长行
            if len(entry) > self.max_line_length:
                entry = entry[:self.max_line_length - 3] + "..."
            truncated_entries.append(entry)

        file_path = self._get_file_path(user_id)
        try:
            header = f"# 用户记忆 ({user_id})\n"
            header += f"# 最后更新: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
            
            lines = [f"- {entry}" for entry in truncated_entries]
            content = header + "\n".join(lines) + "\n"
            
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)
            
            logger.info(f"用户记忆已保存: {user_id} ({len(truncated_entries)} 条)")
        except Exception as e:
            logger.error(f"保存用户记忆失败 [{user_id}]: {str(e)}")

    def add_entry(self, user_id: str, entry: str) -> bool:
        """
        追加一条新的记忆条目。
        如果已达到最大行数限制，移除最早的条目（FIFO）。

        :param user_id: 用户唯一标识
        :param entry: 新的记忆内容
        :return: 是否添加成功
        """
        if not entry or not entry.strip():
            return False
        
        entry = entry.strip()
        if len(entry) > self.max_line_length:
            entry = entry[:self.max_line_length - 3] + "..."

        entries = self.load_entries(user_id)
        
        # 去重：如果已存在相同内容的记忆，不重复添加
        if entry in entries:
            logger.debug(f"用户记忆去重: {entry[:30]}...")
            return False
        
        entries.append(entry)
        
        # FIFO: 超过最大行数时移除最早的条目
        if len(entries) > self.max_lines:
            removed_count = len(entries) - self.max_lines
            entries = entries[removed_count:]
            logger.info(f"用户记忆已满，移除最早的 {removed_count} 条")

        self.save(user_id, entries)
        return True

    def remove_entry(self, user_id: str, entry_index: int) -> bool:
        """
        删除指定索引的记忆条目。

        :param user_id: 用户唯一标识
        :param entry_index: 条目索引（从 0 开始）
        :return: 是否删除成功
        """
        entries = self.load_entries(user_id)
        if 0 <= entry_index < len(entries):
            removed = entries.pop(entry_index)
            self.save(user_id, entries)
            logger.info(f"已删除用户记忆: {removed[:30]}...")
            return True
        return False

    def get_stats(self, user_id: str) -> dict:
        """获取用户记忆的统计信息"""
        entries = self.load_entries(user_id)
        content = self.load(user_id)
        return {
            "user_id": user_id,
            "entry_count": len(entries),
            "max_entries": self.max_lines,
            "total_characters": len(content),
            "file_exists": os.path.exists(self._get_file_path(user_id)),
        }
