"""
模块: skill_tools

功能描述: Skills 能力发现与按需加载工具。
用于让模型显式查询系统真实技能列表，并按需拉取技能上下文。
"""
from backend.core.interfaces.base_tool import BaseTool
from backend.services.tool_manager import registry
from backend.services.skill_manager import skill_manager


class ListLoadedSkillsTool(BaseTool):
    @property
    def name(self) -> str:
        return "list_loaded_skills"

    @property
    def description(self) -> str:
        return "列出系统当前已加载的 skills（真实列表），用于回答'你有哪些skills'。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "可选过滤关键词"}
            },
            "required": []
        }

    async def execute(self, **kwargs) -> str:
        keyword = (kwargs.get("keyword") or "").lower().strip()
        items = skill_manager.list_skills()
        if keyword:
            items = [x for x in items if keyword in (x.get("id", "").lower() + " " + x.get("name", "").lower() + " " + x.get("description", "").lower())]

        if not items:
            return "当前没有匹配的 skills。"

        lines = []
        for x in items:
            lines.append(f"- {x['id']} | {x['name']} | {x.get('description','')}")
        return "当前已加载 skills:\n" + "\n".join(lines)


class LoadSkillContextTool(BaseTool):
    @property
    def name(self) -> str:
        return "load_skill_context"

    @property
    def description(self) -> str:
        return "按需加载某个 skill 的上下文，支持 summary/full/references/scripts。"

    @property
    def parameters(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "skill_id": {"type": "string", "description": "技能ID，例如 docx/pdf"},
                "scope": {
                    "type": "string",
                    "description": "加载范围: summary/full/references/scripts",
                    "enum": ["summary", "full", "references", "scripts"],
                    "default": "summary"
                },
                "token_cap": {"type": "integer", "description": "返回上下文最大token", "default": 600}
            },
            "required": ["skill_id"]
        }

    async def execute(self, **kwargs) -> str:
        skill_id = (kwargs.get("skill_id") or "").strip()
        scope = (kwargs.get("scope") or "summary").strip()
        token_cap = int(kwargs.get("token_cap") or 600)
        if not skill_id:
            return "错误: skill_id 不能为空"

        text = skill_manager.load_skill_context(skill_id=skill_id, scope=scope, token_cap=token_cap)
        if not text:
            return f"未找到技能或无可加载内容: {skill_id}"
        return text


registry.register(ListLoadedSkillsTool())
registry.register(LoadSkillContextTool())
