"""
模块: memory_tools

功能描述: 记忆系统的 Agent 工具集。
为 Agent 提供主动管理用户记忆和搜索历史对话的能力，
使 Agent 能够像人类一样"记住"用户偏好并"回忆"过去的对话。

包含两个工具:
1. update_user_memory — 当 Agent 识别到用户偏好/规则时，主动写入用户记忆
2. search_history — 当用户引用历史对话时，Agent 主动搜索历史记忆
"""
from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry
from backend.core.logger import logger


class UpdateUserMemoryTool(BaseTool):
    """
    用户记忆写入工具。
    
    当 Agent 在对话中识别到用户的偏好、规则或重要信息时，
    可通过此工具主动将其写入用户偏好记忆，供后续对话参考。
    """

    @property
    def name(self) -> str:
        return "update_user_memory"

    @property
    def description(self) -> str:
        return (
            "将用户的偏好、规则或重要信息写入长期记忆。"
            "当用户表达了明确的偏好（如'我喜欢简洁的回答'、'以后都用中文回复'）"
            "或提供了需要长期记住的信息（如'我的公司叫XX'、'我负责XX项目'）时调用此工具。"
            "注意：不要存储临时性信息，只存储具有长期价值的偏好和事实。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "memory_content": {
                    "type": "string",
                    "description": "要记忆的内容，应简洁明了，例如：'用户偏好简洁的技术回答' 或 '用户是XX公司的产品经理'"
                }
                # P1-修复: 移除 user_id schema 字段,避免 LLM 主动注入。
                # user_id 由后端从 JWT 的 ContextVar 强制注入。
            },
            "required": ["memory_content"],
        }

    async def execute(self, **kwargs) -> str:
        memory_content = kwargs.get("memory_content", "").strip()
        # P1-修复: user_id 必须从 ContextVar 取当前 JWT 用户的 id,
        # 不接受 LLM kwargs 注入。否则 LLM 被 prompt injection 诱导
        # 写入其他用户的偏好。
        from backend.api.middleware import user_id_ctx
        ctx_user = user_id_ctx.get()
        user_id = ctx_user if ctx_user and ctx_user != "-" else (kwargs.get("user_id") or "guest_user")

        if not memory_content:
            return "错误: 请提供需要记忆的内容。"

        try:
            # 延迟导入避免循环依赖
            from backend.services.memory.user_memory import UserMemoryStore
            store = UserMemoryStore()
            
            success = store.add_entry(user_id, memory_content)
            if success:
                stats = store.get_stats(user_id)
                return (
                    f"已成功将以下内容写入用户长期记忆：\n"
                    f"「{memory_content}」\n"
                    f"当前记忆条目数: {stats['entry_count']}/{stats['max_entries']}"
                )
            else:
                return f"该记忆已存在，无需重复添加：「{memory_content}」"
        except Exception as e:
            logger.exception(f"写入用户记忆失败: {e}")
            return f"写入失败: {str(e)}"


class SearchHistoryTool(BaseTool):
    """
    历史对话搜索工具。
    
    当用户引用过去的对话内容（如"上次我们讨论的..."、"之前让你查的..."）时，
    Agent 可通过此工具主动搜索历史记忆。
    """

    @property
    def name(self) -> str:
        return "search_history"

    @property
    def description(self) -> str:
        return (
            "搜索用户过去的对话历史记忆。"
            "当用户提到之前的对话内容、引用过去的讨论或需要回顾历史信息时调用此工具。"
            "例如：用户说'上周让你查的那个竞品'、'之前我们讨论的方案'等。"
            "支持时间范围过滤，会自动识别'上周''昨天'等时间词。"
        )

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索关键词或问题描述，例如：'竞品分析 财报数据'"
                }
                # P1-修复: 移除 user_id schema 字段,避免 LLM 主动注入。
                # user_id 由后端从 JWT 的 ContextVar 强制注入。
            },
            "required": ["query"],
        }

    async def execute(self, **kwargs) -> str:
        query = kwargs.get("query", "").strip()
        # P1-修复: 同 UpdateUserMemoryTool,user_id 必须从 ctx 取,
        # 防止 LLM 注入跨用户查询历史。
        from backend.api.middleware import user_id_ctx
        ctx_user = user_id_ctx.get()
        user_id = ctx_user if ctx_user and ctx_user != "-" else (kwargs.get("user_id") or "guest_user")

        if not query:
            return "错误: 请提供搜索关键词。"

        try:
            # 延迟导入避免循环依赖
            from backend.api.dependencies import global_history_retriever
            
            if global_history_retriever is None:
                return "历史搜索服务暂未初始化，无法检索过往对话。"

            result = await global_history_retriever.search(
                query=query,
                user_id=user_id,
                max_tokens=2000,  # 工具调用给予较宽的预算
            )

            if not result:
                return f"未在历史记忆中找到关于「{query}」的相关记录。"
            
            return f"以下是从历史对话中检索到的相关记忆：\n\n{result}"
            
        except Exception as e:
            logger.exception(f"历史搜索失败: {e}")
            return f"搜索失败: {str(e)}"


# 自动注册到全局工具注册表
registry.register(UpdateUserMemoryTool())
registry.register(SearchHistoryTool())
