"""
模块: system_tools

功能描述: 基础系统工具集。
包含日期时间获取、系统命令执行等核心技能。
"""
import datetime
import subprocess
import os
from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry


class DateTimeTool(BaseTool):
    """获取当前系统时间的工具"""

    @property
    def name(self) -> str:
        return "get_system_time"

    @property
    def description(self) -> str:
        return "获取服务器当前的精确日期和时间。进入需要时间感知或排期的对话时非常有用。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {},
            "required": [],
        }

    async def execute(self, **kwargs) -> str:
        now = datetime.datetime.now()
        return f"当前系统时间为: {now.strftime('%Y-%m-%d %H:%M:%S')}"


class SystemShellTool(BaseTool):
    """执行系统 Shell 命令的工具 (当前为演示版，生产环境需加固)"""

    @property
    def name(self) -> str:
        return "execute_shell"

    @property
    def description(self) -> str:
        return "在服务器终端执行指定的 Shell 命令并返回输出结果。可用于查看目录、检索系统状态等。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "要执行的 Shell 命令, 例如 'ls -l' (Linux) 或 'dir' (Windows)",
                }
            },
            "required": ["command"],
        }

    async def execute(self, **kwargs) -> str:
        command = kwargs.get("command")
        if not command:
            return "错误: 未提供命令"

        try:
            # 使用 subprocess 执行命令
            # shell=True 在 Windows 下支持更多指令，但有注入风险
            process = subprocess.Popen(
                command,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='gbk' if os.name == 'nt' else 'utf-8' # Windows 适配
            )
            stdout, stderr = process.communicate(timeout=10)

            if process.returncode == 0:
                return f"指令执行成功:\n{stdout}"
            else:
                return f"指令执行失败 (返回码 {process.returncode}):\n{stderr}"
        except Exception as e:
            return f"执行过程中发生异常: {str(e)}"


# 导入时自动注册到全局注册器
import os # 补全导入
registry.register(DateTimeTool())
registry.register(SystemShellTool())
