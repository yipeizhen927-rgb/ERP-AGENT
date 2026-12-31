"""已发布的采购技能。索引、按需读取与容器同步使用同一份清单。"""
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"
PUBLISHED = {
    "inventory-optimizer", "price-comparison", "procurement-analysis",
    "report-generator", "supplier-analysis",
}


def published_file(root: Path, path: Path) -> bool:
    parts = path.relative_to(root).parts
    approved = (
        parts == ("procurement", "chart_params.md")
        or (len(parts) >= 3 and parts[0] == "procurement" and parts[1] in PUBLISHED)
    )
    return (
        approved
        and path.suffix in {".md", ".py", ".json", ".yaml", ".yml"}
        and all(not part.startswith((".", "__")) for part in parts)
        and path.is_file()
        and path.resolve() == root.resolve().joinpath(*parts)
    )


def published_guides(root: Path):
    for name in sorted(PUBLISHED):
        path = root / "procurement" / name / "SKILL.md"
        if published_file(root, path):
            yield name, path
    chart = root / "procurement" / "chart_params.md"
    if published_file(root, chart):
        yield "chart_params", chart
