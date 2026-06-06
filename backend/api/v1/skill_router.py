"""
模块: skill_router

功能描述: 提供技能管理与 MCP 状态查询接口。
支持获取动态技能列表、重载技能、查看 MCP 连接状态。
"""
from fastapi import APIRouter
from backend.services.skill_manager import skill_manager
from backend.services.mcp.manager import mcp_manager
from backend.services.tool_manager import registry

router = APIRouter()

@router.get("/list", summary="获取所有语义化技能列表")
async def list_skills():
    """返回 data/skills 下所有扫描到的技能元数据"""
    return skill_manager.list_skills()

@router.post("/reload", summary="手动重载技能与 MCP")
async def reload_all():
    """触发后端重新扫描文件夹与加载 MCP 配置"""
    skill_manager.reload_skills()
    await mcp_manager.initialize_all()
    return {"status": "ok", "msg": "所有技能与 MCP 已重载"}

@router.get("/mcp/status", summary="查看 MCP 连接状态")
async def mcp_status():
    """返回当前已连接的 MCP Server 及其工具数量"""
    status = []
    for name, client in mcp_manager.clients.items():
        # 修复: MCPStdioClient 没有 .command 属性,会抛 AttributeError 500。
        # 真实启动信息在 client.process.args[0](可执行文件路径)。
        proc_args = getattr(getattr(client, "process", None), "args", None) or []
        executable = proc_args[0] if proc_args else None
        status.append({
            "name": name,
            "connected": client.process is not None,
            "tool_count": len(client.tools),
            "command": executable,
        })
    return status

@router.get("/tools", summary="查看所有已注册工具 (Schema)")
async def get_all_tools():
    """返回系统当前对模型开放的所有工具定义，含 MCP 代理工具"""
    return registry.get_schemas()
