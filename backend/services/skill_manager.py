"""
模块: skill_manager

功能描述: 语义化技能管理核心。
负责扫描 data/skills/ 目录下的文件夹式技能包，解析其中的 SKILL.md 文档，
并提取指令、元数据及配套脚本路径，供 Agent 运行时动态挂载到系统提示词中。
"""
import os
import yaml
from typing import List, Dict, Any, Optional
from dataclasses import dataclass

from backend.core.config import settings
from backend.core.logger import logger


@dataclass
class SemanticSkill:
    """语义化技能数据结构"""
    id: str                  # 文件夹名
    name: str                # YAML 中的 name
    description: str         # YAML 中的 描述
    instructions: str        # SKILL.md 中的正文
    path: str                # 技能物理根目录
    active: bool = True      # 是否激活


class SkillManager:
    """
    语义化技能管理器。
    """

    def __init__(self):
        self.skills_dir = settings.SKILLS_DIR
        self.skills: Dict[str, SemanticSkill] = {}
        self.reload_skills()

    def reload_skills(self):
        """
        全量重新扫描技能目录，实现热重载。
        """
        if not os.path.exists(self.skills_dir):
            os.makedirs(self.skills_dir, exist_ok=True)
            return

        new_skills = {}
        # 遍历 data/skills 下的所有子目录
        for entry in os.scandir(self.skills_dir):
            if entry.is_dir():
                skill_id = entry.name
                skill_path = entry.path
                skill_file = os.path.join(skill_path, "SKILL.md")
                
                if os.path.exists(skill_file):
                    try:
                        skill_obj = self._parse_skill_file(skill_id, skill_path, skill_file)
                        if skill_obj:
                            new_skills[skill_id] = skill_obj
                    except Exception as e:
                        logger.error(f"解析技能 {skill_id} 失败: {str(e)}")

        self.skills = new_skills
        logger.info(f"语义化技能重载完成，当前已加载 {len(self.skills)} 个技能模块")

    def _parse_skill_file(self, skill_id: str, skill_path: str, file_path: str) -> Optional[SemanticSkill]:
        """
        解析单份 SKILL.md 文件（处理 YAML 前置元数据 + Markdown 正文）
        """
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        # 处理 YAML Front-matter (格式: --- \n yaml \n --- \n content)
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                metadata_raw = parts[1]
                body = parts[2].strip()
                
                metadata = yaml.safe_load(metadata_raw)
                
                # 增强：注入绝对路径，帮助 Agent 定位脚本
                abs_path = os.path.abspath(skill_path)
                body = f"\n[Skill Resource Path: {abs_path}]\n" + body
                
                return SemanticSkill(
                    id=skill_id,
                    name=metadata.get("name", skill_id),
                    description=metadata.get("description", ""),
                    instructions=body,
                    path=abs_path
                )
        return None

    def get_active_prompts(self) -> str:
        """
        获取所有已激活技能的指令汇总，用于注入系统 Prompt。
        """
        active_parts = []
        for skill in self.skills.values():
            if skill.active:
                part = f"## Skill: {skill.name}\n{skill.instructions}\n"
                active_parts.append(part)
        
        if not active_parts:
            return ""
            
        return "\n# ADVANCED SKILLS & CAPABILITIES\n" + "\n".join(active_parts)

    def list_skills(self) -> List[Dict[str, Any]]:
        """供前端展示的列表"""
        return [
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "active": s.active,
                "path": s.path
            }
            for s in self.skills.values()
        ]


# 全局单例
skill_manager = SkillManager()
