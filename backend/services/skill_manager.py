"""
模块: skill_manager

功能描述: 语义化技能管理核心。
负责扫描 data/skills/ 目录下的文件夹式技能包，解析其中的 SKILL.md 文档，
并提取指令、元数据及配套脚本路径，供 Agent 运行时动态挂载到系统提示词中。
"""
import os
import yaml
import time
from collections import OrderedDict
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field

from backend.core.token_counter import count_tokens, truncate_to_tokens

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
    triggers: List[str] = field(default_factory=list)


@dataclass
class SkillContextCacheEntry:
    """技能上下文缓存项（TTL + LRU）"""
    content: str
    expire_at: float


class SkillManager:
    """
    语义化技能管理器。
    """

    def __init__(self):
        self.skills_dir = settings.SKILLS_DIR
        self.skills: Dict[str, SemanticSkill] = {}
        self._context_cache: "OrderedDict[str, SkillContextCacheEntry]" = OrderedDict()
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
        self._context_cache.clear()
        logger.info(f"语义化技能重载完成，当前已加载 {len(self.skills)} 个技能模块")

    def _parse_skill_file(self, skill_id: str, skill_path: str, file_path: str) -> Optional[SemanticSkill]:
        """
        解析单份 SKILL.md 文件（处理 YAML 前置元数据 + Markdown 正文）
        """
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        metadata = {}
        body = content.strip()
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                metadata_raw = parts[1]
                body = parts[2].strip()
                metadata = yaml.safe_load(metadata_raw) or {}

        abs_path = os.path.abspath(skill_path)
        body = f"\n[Skill Resource Path: {abs_path}]\n" + body

        triggers = metadata.get("triggers", []) if isinstance(metadata.get("triggers", []), list) else []
        if not triggers:
            fallback = [
                skill_id,
                metadata.get("name", ""),
                metadata.get("description", ""),
            ]
            triggers = [x.lower() for x in fallback if isinstance(x, str) and x.strip()]

        return SemanticSkill(
            id=skill_id,
            name=metadata.get("name", skill_id),
            description=metadata.get("description", ""),
            instructions=body,
            path=abs_path,
            triggers=triggers,
        )

    def get_active_prompts(self) -> str:
        """
        兼容旧逻辑：获取所有已激活技能的指令汇总。
        """
        active_parts = []
        for skill in self.skills.values():
            if skill.active:
                part = f"## Skill: {skill.name}\n{skill.instructions}\n"
                active_parts.append(part)

        if not active_parts:
            return ""

        return "\n# ADVANCED SKILLS & CAPABILITIES\n" + "\n".join(active_parts)

    def route_skills(self, user_input: str, top_k: Optional[int] = None) -> List[Tuple[SemanticSkill, int]]:
        """轻量规则路由：根据用户输入命中技能。"""
        if not settings.SKILL_ROUTING_ENABLED:
            return []

        text = (user_input or "").lower().strip()
        if not text:
            return []

        scored: List[Tuple[SemanticSkill, int]] = []
        for skill in self.skills.values():
            if not skill.active:
                continue

            score = 0
            if skill.id.lower() in text:
                score += 3
            if skill.name.lower() in text:
                score += 3
            if skill.description and any(tok in text for tok in skill.description.lower().split()[:8] if len(tok) >= 4):
                score += 1

            for trig in skill.triggers:
                trig_l = trig.lower().strip()
                if trig_l and trig_l in text:
                    score += 2

            if score >= settings.SKILL_ROUTING_MIN_SCORE:
                scored.append((skill, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        limit = top_k or settings.SKILL_ROUTING_MAX_CANDIDATES
        return scored[:limit]

    def _cache_set(self, key: str, content: str):
        expire_at = time.time() + settings.SKILL_CONTEXT_TTL_SEC
        self._context_cache[key] = SkillContextCacheEntry(content=content, expire_at=expire_at)
        self._context_cache.move_to_end(key)
        while len(self._context_cache) > settings.SKILL_CONTEXT_CACHE_MAX_ITEMS:
            self._context_cache.popitem(last=False)

    def _cache_get(self, key: str) -> Optional[str]:
        item = self._context_cache.get(key)
        if not item:
            return None
        if item.expire_at < time.time():
            self._context_cache.pop(key, None)
            return None
        self._context_cache.move_to_end(key)
        return item.content

    def load_skill_context(self, skill_id: str, scope: str = "summary", token_cap: int = 400) -> str:
        """按需加载技能上下文：summary/full/references/scripts。"""
        skill = self.skills.get(skill_id)
        if not skill:
            return ""

        cache_key = f"{skill_id}:{scope}:{token_cap}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        content = ""
        if scope in ["summary", "full"]:
            base = skill.instructions
            if scope == "summary":
                base = truncate_to_tokens(base, min(token_cap, 300))
            content += f"## Skill: {skill.name}\n{base}\n"

        skill_dir = skill.path
        if scope in ["references", "full"]:
            refs = []
            for name in ["REFERENCE.md", "REFERENCES.md", "reference.md", "references.md"]:
                p = os.path.join(skill_dir, name)
                if os.path.exists(p):
                    with open(p, "r", encoding="utf-8") as f:
                        refs.append(f"[Reference:{name}]\n" + f.read())
            if refs:
                content += "\n" + "\n\n".join(refs)

        if scope in ["scripts", "full"]:
            script_paths = []
            for folder in ["scripts", "script"]:
                fp = os.path.join(skill_dir, folder)
                if os.path.isdir(fp):
                    for root, _, files in os.walk(fp):
                        for fn in files[:20]:
                            script_paths.append(os.path.join(root, fn))
            if script_paths:
                listing = "\n".join(f"- {p}" for p in script_paths[:50])
                content += f"\n\n[Script Paths]\n{listing}\n"

        if count_tokens(content) > token_cap:
            content = truncate_to_tokens(content, token_cap)

        self._cache_set(cache_key, content)
        return content

    def build_routed_skill_block(self, user_input: str, total_token_cap: Optional[int] = None) -> Tuple[str, List[Dict[str, Any]]]:
        """根据用户输入生成技能注入块与路由明细。"""
        cap = total_token_cap or settings.SKILL_ROUTED_MAX_TOKENS_TOTAL
        routed = self.route_skills(user_input)
        if not routed:
            return "", []

        per_skill_cap = max(120, cap // max(1, len(routed)))
        parts = []
        details = []
        used = 0

        for skill, score in routed:
            scope = "summary"
            if score >= 6:
                scope = "full"
            chunk = self.load_skill_context(skill.id, scope=scope, token_cap=per_skill_cap)
            if scope == "full" and count_tokens(chunk) < per_skill_cap * 0.6:
                refs = self.load_skill_context(skill.id, scope="references", token_cap=max(120, per_skill_cap // 3))
                scripts = self.load_skill_context(skill.id, scope="scripts", token_cap=max(120, per_skill_cap // 3))
                chunk = f"{chunk}\n\n{refs}\n\n{scripts}"
                chunk = truncate_to_tokens(chunk, per_skill_cap)
            chunk_tokens = count_tokens(chunk)
            if used + chunk_tokens > cap:
                continue
            parts.append(chunk)
            used += chunk_tokens
            details.append({"id": skill.id, "name": skill.name, "score": score, "tokens": chunk_tokens, "scope": scope})

        if not parts:
            return "", details

        block = "\n# ROUTED SKILLS\n" + "\n".join(parts)
        if count_tokens(block) > cap:
            block = truncate_to_tokens(block, cap)

        return block, details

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
