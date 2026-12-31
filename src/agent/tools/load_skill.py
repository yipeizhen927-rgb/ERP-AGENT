"""
按需加载 Skill 的工具。

Skills 采用“索引 + 按需加载”：
- system prompt 只给技能清单（name/description）
- 模型命中某个技能后调用 `load_skill(name)` 取完整 SKILL.md
"""
from langchain_core.tools import tool

from ..skill_catalog import SKILLS_DIR, published_guides


@tool
def load_skill(skill_name: str) -> str:
    """加载指定技能的完整说明与步骤。

    Args:
        skill_name: 技能名称（目录名或文件名，例如 supplier-analysis、inventory-optimizer）

    Returns:
        技能完整内容（SKILL.md），未找到时返回可用技能列表。
    """
    target = (skill_name or "").strip()
    if not target:
        return "错误: skill_name 不能为空"

    available = []
    for name, path in published_guides(SKILLS_DIR):
        available.append(name)
        if name == target:
            try:
                content = path.read_text(encoding="utf-8")
            except OSError:
                return "读取技能失败"
            return f"### Skill: {path.relative_to(SKILLS_DIR)}\n\n{content}"

    return f"未找到技能 '{target}'。可用技能: {', '.join(sorted(set(available)))}"
