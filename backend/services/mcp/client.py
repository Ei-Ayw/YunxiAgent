"""
模块: mcp_client

功能描述: 自定义 MCP (Model Context Protocol) stdio 客户端。
基于 JSON-RPC 2.0 协议过标准输入输出与外部 Tool Server 通讯。
"""
import asyncio
import json
import sys
from typing import Dict, List, Any, Optional
from backend.core.logger import logger

class MCPStdioClient:
    """
    MCP stdio 客户端实现。
    通过已经启动的子进程的 stdin/stdout 进行 JSON-RPC 交互。
    """

    def __init__(self, process: asyncio.subprocess.Process, name: str):
        self.name = name
        self.process = process
        self._request_id = 1
        self._pending_requests: Dict[int, asyncio.Future] = {}
        self.tools: List[Dict[str, Any]] = []
        
        # 开启后台读取任务
        asyncio.create_task(self._listen_stdout())
        asyncio.create_task(self._listen_stderr())

    async def initialize(self):
        """进行协议初始化握手并获取工具列表"""
        # 1. 发送 initialize 请求
        # 参考 MCP 规范，这里可以发送能力协商。目前简化处理。
        init_params = {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "YunxiAgent-Client", "version": "1.0.0"}
        }
        await self._send_request("initialize", init_params)
        
        # 2. 发送 initialized 通知
        await self._send_notification("notifications/initialized")
        
        # 3. 获取工具列表
        self.tools = await self.list_tools()
        logger.info(f"MCP Server [{self.name}] 初始化完成，获取到 {len(self.tools)} 个工具")

    async def list_tools(self) -> List[Dict[str, Any]]:
        """调用 tools/list 方法"""
        response = await self._send_request("tools/list")
        if response and "tools" in response:
            return response["tools"]
        return []

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        """调用 tools/call 方法"""
        params = {
            "name": name,
            "arguments": arguments
        }
        response = await self._send_request("tools/call", params)
        if response and "content" in response:
            texts = [c.get("text", "") for c in response["content"] if c.get("type") == "text"]
            return "\n".join(texts)
        return str(response)

    async def close(self):
        """关闭连接 (不主动杀进程，由 manager 负责进程回收)"""
        for future in self._pending_requests.values():
            if not future.done():
                future.cancel()
        self._pending_requests.clear()

    async def _send_request(self, method: str, params: Dict[str, Any] = None) -> Any:
        if not self.process or self.process.stdin.at_eof():
            raise Exception(f"MCP Server [{self.name}] 链接已断开")

        req_id = self._request_id
        self._request_id += 1
        
        request = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {}
        }
        
        future = asyncio.get_running_loop().create_future()
        self._pending_requests[req_id] = future
        
        msg = (json.dumps(request) + "\n").encode("utf-8")
        self.process.stdin.write(msg)
        await self.process.stdin.drain()
        
        try:
            return await asyncio.wait_for(future, timeout=30.0)
        except asyncio.TimeoutError:
            if req_id in self._pending_requests:
                del self._pending_requests[req_id]
            raise Exception(f"MCP 请求 '{method}' 超时 (30s)")

    async def _send_notification(self, method: str, params: Dict[str, Any] = None):
        """发送 JSON-RPC 通知 (无 id)"""
        if not self.process or self.process.stdin.at_eof():
            return
            
        notification = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {}
        }
        msg = (json.dumps(notification) + "\n").encode("utf-8")
        self.process.stdin.write(msg)
        await self.process.stdin.drain()

    async def _listen_stdout(self):
        """解析来自 Server 的 JSON-RPC 消息"""
        while self.process and not self.process.stdout.at_eof():
            line = await self.process.stdout.readline()
            if not line: break
            
            try:
                data = json.loads(line.decode("utf-8"))
                if "id" in data:
                    req_id = data["id"]
                    if req_id in self._pending_requests:
                        future = self._pending_requests.pop(req_id)
                        if "error" in data:
                            future.set_exception(Exception(f"MCP Error: {data['error']}"))
                        else:
                            future.set_result(data.get("result"))
            except:
                pass

    async def _listen_stderr(self):
        """转发 Server 的错误日志"""
        while self.process and not self.process.stderr.at_eof():
            line = await self.process.stderr.readline()
            if not line: break
            msg = line.decode("utf-8").strip()
            if msg:
                logger.debug(f"[MCP-Stderr:{self.name}] {msg}")
