"""
模块: mcp_manager

功能描述: MCP Server 管理中心。
负责加载配置、启动连接，并将 MCP 工具映射为 Agent 可用的工具实例。
"""
import os
import json
import asyncio
from typing import Dict, List, Any

from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry
from backend.services.mcp.client import MCPStdioClient
from backend.core.config import settings
from backend.core.logger import logger

class MCPToolProxy(BaseTool):
    """
    MCP 工具代理类。
    
    将大模型的调用指令转发给实际的 MCP Client。
    """
    def __init__(self, client: MCPStdioClient, tool_def: Dict[str, Any]):
        # 统一命名规范: mcp__[server名]__[工具名]
        self._client = client
        self._original_name = tool_def["name"]
        
        name = f"mcp__{client.name}__{self._original_name}"
        description = f"[MCP:{client.name}] {tool_def.get('description', '')}"
        
        # 处理参数 Schema
        parameters = tool_def.get("inputSchema", {"type": "object", "properties": {}})
        
        super().__init__(name, description, parameters)

    async def execute(self, **kwargs) -> Any:
        try:
            return await self._client.call_tool(self._original_name, kwargs)
        except Exception as e:
            return f"MCP调用失败: {str(e)}"


class MCPManager:
    """
    MCP 管理器。
    """
    def __init__(self, config_path: str = None):
        if not config_path:
            config_path = os.path.join(settings.DATA_DIR, "mcp_settings.json")
        self.config_path = config_path
        self.clients: Dict[str, MCPStdioClient] = {}
        self.processes: Dict[str, asyncio.subprocess.Process] = {}

    async def initialize_all(self):
        """
        根据配置文件初始化所有 MCP 连接
        """
        if not os.path.exists(self.config_path):
            logger.warning(f"MCP 配置文件不存在: {self.config_path}")
            return

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
            
            servers = config.get("mcpServers", {})
            for name, srv_config in servers.items():
                await self._connect_server(name, srv_config)
                    
        except Exception as e:
            logger.error(f"加载 MCP 配置异常: {str(e)}")

    async def _consume_stderr(self, name: str, stderr: asyncio.StreamReader):
        """
        后台消费子进程的 stderr，防止缓冲区写满导致进程卡死，并记录异常日志。
        P3-修复: 不用 at_eof() 预检,readline 收到 b"" 即 EOF,避免与其他
        协程抢同一 StreamReader 触发 readuntil 互斥锁(Python 3.9.6 BPO)。
        """
        try:
            while True:
                line = await stderr.readline()
                if not line:
                    break
                logger.warning(f"[MCP:{name}:stderr] {line.decode().strip()}")
        except Exception as e:
            logger.debug(f"消费 MCP [{name}] stderr 异常: {e}")

    async def _connect_server(self, name: str, config: Dict[str, Any]):
        """
        与单个 MCP Server 建立标准 IO 连接。
        """
        try:
            command = config.get("command")
            args = config.get("args", [])
            env = {**os.environ, **config.get("env", {})}

            # 启动子进程
            process = await asyncio.create_subprocess_exec(
                command,
                *args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            
            pid = process.pid
            logger.info(f"启动 MCP Server [{name}] (PID: {pid})")

            # 启动 stderr 消费协程，防止进程阻塞
            asyncio.create_task(self._consume_stderr(name, process.stderr))

            # 封装客户端
            client = MCPStdioClient(process, name=name)
            await client.initialize()

            self.clients[name] = client
            self.processes[name] = process
            
            # 自动映射工具到全局注册表
            for t_def in client.tools:
                proxy_tool = MCPToolProxy(client, t_def)
                registry.register(proxy_tool)

        except Exception as e:
            logger.error(f"连接 MCP Server [{name}] 失败: {str(e)}")

    async def stop_all(self):
        """
        断开所有 MCP 连接并回收子进程资源。
        """
        for name, client in self.clients.items():
            try:
                logger.info(f"正在断开 MCP Server [{name}]...")
                await client.close()
                
                # 强制检查进程是否已退出
                process = self.processes.get(name)
                if process and process.returncode is None:
                    logger.warning(f"MCP Server [{name}] (PID: {process.pid}) 未能正常退出，强制终止...")
                    process.terminate()
                    await asyncio.sleep(0.5)
                    if process.returncode is None:
                        process.kill()
                        
            except Exception as e:
                logger.warning(f"关闭 MCP Server [{name}] 时出错: {str(e)}")
        
        self.clients.clear()
        self.processes.clear()
        logger.info("所有 MCP 资源已清理完毕")


# 全局单例
mcp_manager = MCPManager()
