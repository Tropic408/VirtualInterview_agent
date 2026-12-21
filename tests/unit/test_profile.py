import pytest

from app.services.profile import (
    Profile,
    _dep_name,
    _scale,
    _structure,
    _tech_stack,
    build_profile,
    render_profile,
)

EVIDENCE = """【目录树】
demo/
      app/ main.py
      app/api/ a.py, b.py
      docs/ readme.md
【文件类型】{'.py': 3, '.md': 1, '.txt': 0}
【依赖】{'requirements.txt': ['fastapi==0.1', 'qdrant-client>=1.0', 'unknownpkg==2.0']}
"""


def test_build_profile_from_evidence():
    p = build_profile("  做一个面试系统  ", EVIDENCE)
    assert p.tech_stack == ["Web 框架（FastAPI）", "向量检索（Qdrant）", "unknownpkg"]
    assert p.languages == {".py": 3, ".md": 1, ".txt": 0}
    assert p.scale == "小项目（4 个文件）"
    assert p.structure == ["app/", "docs/"]
    assert p.summary == "做一个面试系统"
    assert p.to_json()


def test_dep_name_handles_versions_and_scoped_npm():
    assert _dep_name("qdrant-client>=1.9.0[grpc]") == "qdrant-client"
    assert _dep_name("@vue/cli@5") == "@vue/cli"
    assert _dep_name("") == ""


def test_tech_stack_dedupes_preserving_order():
    deps = {
        "requirements.txt": ["fastapi==0.1", "FastAPI>=1", "httpx==0.28"],
        "package.json": ["fastapi"],
    }
    assert _tech_stack(deps) == ["Web 框架（FastAPI）", "异步 HTTP（httpx）"]


def test_structure_ignores_root_and_limits_to_eight():
    lines = ["proj/"] + [f"      dir{i}/ f{i}.py" for i in range(10)]
    lines.append("      根目录/ main.py")
    assert _structure("\n".join(lines)) == [f"dir{i}/" for i in range(8)]


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, ""),
        (1, "小项目（1 个文件）"),
        (19, "小项目（19 个文件）"),
        (20, "中等项目（20 个文件）"),
        (80, "中等项目（80 个文件）"),
        (81, "较大项目（81 个文件）"),
    ],
)
def test_scale(count, expected):
    assert _scale(count) == expected


def test_build_profile_tolerates_invalid_evidence():
    p = build_profile("summary", "garbage evidence")
    assert p == Profile(
        tech_stack=[], languages={}, scale="", structure=[], summary="summary"
    )


def test_render_profile_contains_sections_and_handles_empty():
    p = Profile(
        tech_stack=["Web 框架（FastAPI）"],
        languages={".py": 10, ".md": 2},
        scale="小项目（12 个文件）",
        structure=["app/"],
        summary="摘要",
    )
    text = render_profile(p)
    assert "【技术栈】Web 框架（FastAPI）" in text
    assert "Python 10 个" in text and "Markdown 2 个" in text
    assert "【规模】小项目（12 个文件）" in text
    assert "【结构】app/" in text
    assert "【项目摘要】摘要" in text
    assert render_profile(Profile([], {}, "", [], "")) == ""
