"""project_scan 单元测试。

覆盖 safe_extract 的安全解压边界，以及 scan 的过滤、优先级、依赖解析和指纹计算。
"""
import json
from pathlib import Path

import pytest

from app.services import project_scan
from app.services.project_scan import MAX_SCAN_FILES, MAX_SUMMARY_FILES, scan, safe_extract


def test_safe_extract_normal_zip(make_zip, tmp_path):
    """正常 ZIP 按原目录结构解压到目标目录。"""
    zip_path = make_zip({"src/main.py": "print('hi')"})
    dest = tmp_path / "dest"
    dest.mkdir()
    safe_extract(zip_path, dest)
    assert (dest / "src" / "main.py").read_text(encoding="utf-8") == "print('hi')"


def test_safe_extract_skips_traversal_and_absolute_entries(make_zip, tmp_path):
    """路径穿越（../）和绝对路径条目必须被跳过，只解出合法文件。"""
    zip_path = make_zip(
        {"../evil.txt": "x", "/abs.txt": "y", "ok.txt": "ok"}
    )
    dest = tmp_path / "dest"
    dest.mkdir()
    safe_extract(zip_path, dest)
    assert (dest / "ok.txt").read_text(encoding="utf-8") == "ok"
    assert not (tmp_path / "evil.txt").exists()
    written = [p for p in dest.rglob("*") if p.is_file()]
    assert written == [dest / "ok.txt"]


def test_safe_extract_rejects_too_many_members(make_zip, tmp_path, monkeypatch):
    """条目数超过 MAX_SCAN_FILES 时拒绝整个压缩包，防止条目爆炸。"""
    monkeypatch.setattr(project_scan, "MAX_SCAN_FILES", 2)
    zip_path = make_zip({"a.txt": "a", "b.txt": "b", "c.txt": "c"})
    with pytest.raises(RuntimeError, match="条目过多"):
        safe_extract(zip_path, tmp_path / "dest")


def test_safe_extract_truncates_single_file(make_zip, tmp_path, monkeypatch):
    """单个文件超过 MAX_FILE_BYTES 时，只取前 N 字节写入目标文件。"""
    monkeypatch.setattr(project_scan, "MAX_FILE_BYTES", 4)
    zip_path = make_zip({"big.txt": "abcdefghij"})
    dest = tmp_path / "dest"
    dest.mkdir()
    safe_extract(zip_path, dest)
    assert (dest / "big.txt").read_text(encoding="utf-8") == "abcd"


def test_scan_ignores_dirs_exts_and_empty_files(tmp_path):
    """扫描时过滤 .git、node_modules、二进制扩展名和空文件。"""
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
    (tmp_path / "empty.txt").write_text("", encoding="utf-8")
    (tmp_path / "logo.png").write_bytes(b"png")
    (tmp_path / "main.py").write_text("print('hi')", encoding="utf-8")
    (tmp_path / "README.md").write_text("# demo", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "app.py").write_text("x", encoding="utf-8")

    result = scan(tmp_path)

    assert ".git" not in result.tree_text
    assert "node_modules" not in result.tree_text
    assert "logo.png" not in result.tree_text
    assert "empty.txt" not in result.tree_text
    names = [p.name for p in result.picked]
    assert "README.md" in names
    assert "main.py" in names
    assert "app.py" in names
    assert "logo.png" not in names


def test_scan_prioritizes_readme_entry_and_configs(tmp_path):
    """README、依赖清单和入口文件优先级最高；data.json 在 15 个名额满时被挤出。

    当前评分中 requirements.txt 同时命中配置(+700)与 .txt 文档(+200)加分，
    因此排在只命中入口(+800)的 main.py 之前。
    """
    (tmp_path / "README.md").write_text("# readme", encoding="utf-8")
    (tmp_path / "main.py").write_text("print(1)", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi==0.1", encoding="utf-8")
    (tmp_path / "data.json").write_text("{}", encoding="utf-8")
    for i in range(20):
        (tmp_path / f"mod_{i:02d}.py").write_text("x" * (10 + i), encoding="utf-8")

    result = scan(tmp_path)

    names = [p.name for p in result.picked]
    assert len(names) == MAX_SUMMARY_FILES == 15
    assert names[:3] == ["README.md", "requirements.txt", "main.py"]
    # data.json 分数为 -1，在高分文件占满 15 个时被挤出
    assert "data.json" not in names


def test_scan_parses_root_dependency_files(tmp_path):
    """提取根目录 requirements/pyproject/package.json 的依赖，忽略注释和 -e/-r。"""
    (tmp_path / "requirements.txt").write_text(
        "# comment\nfastapi>=0.1\n-e .\n-r other.txt\n\nrequests==2.0 # trailing\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["httpx>=0.28"]\n\n'
        '[tool.poetry.dependencies]\npydantic = "^2"\n',
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        json.dumps(
            {"dependencies": {"vue": "^3"}, "devDependencies": {"vitest": "^1"}}
        ),
        encoding="utf-8",
    )

    deps = scan(tmp_path).deps

    assert deps["requirements.txt"] == ["fastapi>=0.1", "requests==2.0"]
    assert deps["pyproject.toml"] == ["httpx>=0.28", "pydantic"]
    assert deps["package.json"] == ["vue", "vitest"]


def test_scan_reads_deps_only_from_root(tmp_path):
    """只读取根目录依赖文件，子目录里的 package.json 不参与汇总。"""
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "package.json").write_text(
        '{"dependencies": {"vue": "^3"}}', encoding="utf-8"
    )
    assert scan(tmp_path).deps == {}


def test_scan_tolerates_corrupt_configs_and_empty_dir(tmp_path):
    """损坏的 TOML/JSON 不应中断扫描；空目录返回空结果。"""
    (tmp_path / "pyproject.toml").write_text("not = [toml", encoding="utf-8")
    (tmp_path / "package.json").write_text("{bad json", encoding="utf-8")
    result = scan(tmp_path)
    assert result.deps == {}

    empty = tmp_path / "empty"
    empty.mkdir()
    empty_result = scan(empty)
    assert empty_result.deps == {}
    assert empty_result.picked == []
    assert empty_result.ext_stats == {}


def test_scan_caps_dependency_items_at_forty(tmp_path):
    """每个依赖文件最多记录 40 个条目。"""
    (tmp_path / "requirements.txt").write_text(
        "\n".join(f"pkg{i}==1.0" for i in range(50)), encoding="utf-8"
    )
    assert len(scan(tmp_path).deps["requirements.txt"]) == 40


def test_scan_fingerprint_uses_path_and_size(tmp_path):
    """指纹只依赖相对路径和文件大小：同大小改内容不变，大小变化才变。"""
    root = tmp_path / "proj"
    root.mkdir()
    target = root / "a.txt"
    target.write_text("abc", encoding="utf-8")
    first = scan(root).fingerprint
    assert scan(root).fingerprint == first

    target.write_text("xyz", encoding="utf-8")  # 内容变了，大小不变
    assert scan(root).fingerprint == first

    target.write_text("abcd", encoding="utf-8")  # 大小变了
    assert scan(root).fingerprint != first
