"""
模块: dev_tools

功能描述: 面向开发者的辅助工具。
用于向 Agent 提供当前项目的开发规范、架构说明等元信息。
"""
import os
from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry


class DevGuideTool(BaseTool):
    """获取项目开发规范的手册"""

    @property
    def name(self) -> str:
        return "get_dev_standards"

    @property
    def description(self) -> str:
        return "获取 YunxiAgent 的官方开发规范。当需要了解后端架构、前端组件规范、注释标准或 Git 提交要求时调用此工具。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {},
            "required": [],
        }

    async def execute(self, **kwargs) -> str:
        # 尝试读取根目录下的 DEV_STANDARDS.md
        # 考虑到运行目录可能在 backend/ 内部或根目录，做一下路径适配
        possible_paths = [
            "DEV_STANDARDS.md",
            "../DEV_STANDARDS.md"
        ]
        
        for path in possible_paths:
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        return f.read()
                except Exception as e:
                    return f"读取规范文件失败: {str(e)}"
        
        return "错误: 未找到 DEV_STANDARDS.md 文件，请确保其位于项目根目录。"


# 仅 DEBUG/开发环境注册，生产环境不暴露内部工具
import os
if os.getenv("YUNXI_DEBUG", "").lower() in ("1", "true", "yes"):
    registry.register(DevGuideTool())
