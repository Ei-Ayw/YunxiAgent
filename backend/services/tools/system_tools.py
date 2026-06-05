"""
模块: system_tools

功能描述: 基础系统工具集。
包含日期时间获取等安全工具。

[SECURITY P0 修复] SystemShellTool 已彻底删除。
原 execute_shell 工具暴露任意 shell 给 LLM 调用,等同于裸 RCE。
任何 prompt 都能读 users.api_key、dump PG、装 cron。
删除后 LLM 只能调用其他受控工具(MCP / 内置白名单工具)。
若日后确有服务器命令需求,需实现:
  1. 硬编码命令白名单 (e.g. {"ls", "cat <whitelisted-path>", "wc"})
  2. shell=False + subprocess.run([...])
  3. uid 命名空间/chroot 隔离
  4. 每次调用经过人工审批
并经过安全评审后重新引入。
"""
import datetime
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


# 导入时自动注册到全局注册器 (仅安全的 DateTimeTool)
registry.register(DateTimeTool())
