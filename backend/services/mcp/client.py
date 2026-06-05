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
    MCP (模型上下文协议) 客户端实现。
    
    知识点：
    1. 什么是 MCP？它是一个通用的“AI 插槽”协议，让 AI 能直接指挥外部工具。
    2. 通信方式：通过 stdio（控制台的输入输出流）来指挥另一个程序，不需要网络，速度极快。
    """

    def __init__(self, process: asyncio.subprocess.Process, name: str):
        self.name = name           # 这个 Server 的名字（比如：GoogleSearch）
        self.process = process     # 启动好的子进程对象（这就是我们要遥控的那个程序）
        self._request_id = 1       # 请求 ID 计数器，每个请求都有一个唯一的“号码牌”
        
        # 异步请求账本：
        # key 是 ID，value 是 Future 对象。
        # 就像你去餐馆点餐，服务员给你一个“取餐号”（ID），并让你回座位等着（Future）。
        # 当后厨做好了，叫你的号，你才站起来拿饭。
        self._pending_requests: Dict[int, asyncio.Future] = {}
        self.tools: List[Dict[str, Any]] = [] # 存储从 Server 获取到的工具列表
        
        # 为什么要开启后台任务？
        # 因为我们不知道 Server 什么时候会说话。
        # 所以必须开两个"耳朵"（协程）一直听着，不能让主程序卡住。
        asyncio.create_task(self._listen_stdout())  # 听"正常话"（结果）
        # P3-修复: 删除本地的 _listen_stderr。stderr 的消费由 manager._consume_stderr
        # 统一处理(打 logger.warning 级别),重复消费会撞 StreamReader 的 readuntil 互斥锁,
        # 抛 RuntimeError("readuntil() called while another coroutine is already waiting")。

    async def initialize(self):
        """
        进行协议初始化握手。
        知识点：MCP 协议规定，必须先握手（协商版本）才能干活。
        """
        # 第一步：打招呼（initialize）
        init_params = {
            "protocolVersion": "2024-11-05", # 告诉对方我用的版本号
            "capabilities": {},
            "clientInfo": {"name": "YunxiAgent-Client", "version": "1.0.0"}
        }
        await self._send_request("initialize", init_params)
        
        # 第二步：通知对方，我准备好了（initialized）
        # 知识点：notification 是“通知”，不需要对方回复，所以没有 ID。
        await self._send_notification("notifications/initialized")
        
        # 第三步：伸手要工具（list_tools）
        self.tools = await self.list_tools()
        logger.info(f"MCP Server [{self.name}] 初始化完成，获取到 {len(self.tools)} 个工具")

    async def list_tools(self) -> List[Dict[str, Any]]:
        """向 Server 索要它能干的所有活（工具列表）"""
        response = await self._send_request("tools/list")
        if response and "tools" in response:
            return response["tools"]
        return []

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        """
        下达指令：让 Server 执行某个具体的工具。
        :param name: 工具名，如 "search_google"
        :param arguments: 参数，如 {"query": "今日头条"}
        """
        params = {
            "name": name,
            "arguments": arguments
        }
        # 知识点：所有的业务调用，本质上都是通过 _send_request 发出的
        response = await self._send_request("tools/call", params)
        if response and "content" in response:
            # 提取结果里的文本部分
            texts = [c.get("text", "") for c in response["content"] if c.get("type") == "text"]
            return "\n".join(texts)
        return str(response)

    async def close(self):
        """优雅关闭：清理还没拿到的“外卖”订单"""
        for future in self._pending_requests.values():
            if not future.done():
                future.cancel() # 取消所有还在等的请求
        self._pending_requests.clear()

    async def _send_request(self, method: str, params: Dict[str, Any] = None) -> Any:
        """
        发送一个"需要回复"的请求。
        重点：异步匹配逻辑
        P3-修复: 移除 self.process.stdin.at_eof() 预检——stdin 是 StreamWriter,
        没有 at_eof() 属性,会抛 AttributeError。process 自身的 None 检查足够。
        """
        if not self.process:
            raise Exception(f"MCP Server [{self.name}] 链接已断开")

        # 1. 领个号
        req_id = self._request_id
        self._request_id += 1
        
        # 2. 构造符合 JSON-RPC 2.0 规范的数据包
        request = {
            "jsonrpc": "2.0",
            "id": req_id,       # 必须带 ID，不然对方不知道回给谁
            "method": method,
            "params": params or {}
        }
        
        # 3. 创建一个 Future (空凭证)
        # Future 就像是一个还没填结果的信封。
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        
        # 4. 登记到账本里
        self._pending_requests[req_id] = future
        
        # 5. 把 JSON 转成字符串，末尾加个换行符 \n (协议要求)，然后发给子进程
        msg = (json.dumps(request) + "\n").encode("utf-8")
        self.process.stdin.write(msg)
        await self.process.stdin.drain() # 确保数据真的发出去，而不是卡在缓冲区
        
        # 6. 原地等待这个“信封”被填满
        # 这里会暂停执行，把 CPU 让出来。
        # 直到后台的 _listen_stdout 收到回复并执行 future.set_result()
        try:
            return await asyncio.wait_for(future, timeout=30.0) # 30秒没回就超时
        except asyncio.TimeoutError:
            self._pending_requests.pop(req_id, None)
            raise Exception(f"MCP 请求 '{method}' 超时 (30s)")

    async def _send_notification(self, method: str, params: Dict[str, Any] = None):
        """
        发送一个"不需要回复"的通知。
        就像打声招呼就走，所以不需要 ID，也不需要 Future。
        P3-修复: 移除 stdin.at_eof() 预检(StreamWriter 无此属性)。
        """
        if not self.process:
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
        """
        后台监控：一直盯着 Server 的嘴巴（stdout）看。
        这是整个异步交互的"心脏"。
        P3-修复: 不用 at_eof() 预检,readline 收到 b"" 即 EOF,避免与 stderr 协程互撞。
        """
        while self.process:
            try:
                line = await self.process.stdout.readline()
            except Exception as e:
                logger.warning(f"[MCP-Stdout:{self.name}] 读取异常: {e}")
                break
            if not line: break
            
            try:
                # 收到一条 JSON 消息
                data = json.loads(line.decode("utf-8"))
                
                # 检查这条消息是不是我们要的“回信”
                if "id" in data:
                    req_id = data["id"]
                    # 去账本里查这个 ID 是谁在等
                    if req_id in self._pending_requests:
                        future = self._pending_requests.pop(req_id)
                        
                        # 如果对方说出错了
                        if "error" in data:
                            future.set_exception(Exception(f"MCP Error: {data['error']}"))
                        else:
                            # 【关键】把结果填进信封！
                            # 此时，原本在那边 await 的 _send_request 就会瞬间苏醒并拿到结果
                            future.set_result(data.get("result"))
            except Exception as e:
                logger.exception(f"解析 MCP [{self.name}] 消息失败: {e}")

    # P3-修复: _listen_stderr 已删除。stderr 消费统一由 manager._consume_stderr 处理,
    # 避免同一 StreamReader 被两个协程并发 readline 触发 Python 3.9.6 的
    # readuntil 互斥检查,抛 RuntimeError。
