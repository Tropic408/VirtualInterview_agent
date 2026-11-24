"""项目结构扫描与文件筛选（分层管线的第一、二步）。

这一层完全不碰模型，做三件事：
  1. 把 zip 安全解压到临时目录
  2. 扫出目录树、文件类型分布、依赖清单
  3. 按信息密度给文件排序，挑出值得读的那 15 个

为什么单独一个文件：这部分是「确定性证据」的来源，结果要写进 evidence_json，
供画像层复用。它不应该和「调模型写摘要」混在一起——前者可复现，后者不可复现。
"""
import hashlib
import os
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import json

#无信息量或体量过大的目录，直接跳过
IGNORED_DIRS = {
    ".git", ".venv", "venv", "env", "__pycache__", "node_modules",
    ".idea", ".vscode", "dist", "build", ".mypy_cache", ".pytest_cache",
    ".tox", "site-packages", ".dsh_tmp",
}

# 二进制/大文件的扩展名黑名单。代码项目里这些文件对摘要没有帮助。
IGNORED_EXTS = {
    ".pyc", ".pyo", ".so", ".dll", ".exe", ".bin", ".zip", ".tar", ".gz",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pdf", ".mp4", ".db",
    ".sqlite", ".lock", ".woff", ".woff2", ".ttf",
}

MAX_FILE_BYTES = 1*1024*1024 #单文件超过1MB不读
MAX_SCAN_FILES = 20000 #防止zip炸弹：最多扫2万个条目
MAX_SUMMARY_FILES = 15 #进LLM的文件上限

#入口文件优先级.
ENTRY_NAMES = {"main.py", "app.py", "manage.py", "run.py", "server.py", "__main__.py"}
CONFIG_NAMES = {
    "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "Pipfile",
    "package.json", "go.mod", "pom.xml", "build.gradle", "Dockerfile",
    "docker-compose.yml", ".env.example", "Makefile",
}

def safe_extract(zip_path:Path,dest:Path):
    """解压 zip 到 dest，拒绝路径穿越。

    为什么不能用 zipfile.extractall()：
    zip 里的条目名可以是 "../../etc/passwd"。extractall 会照写不误，
    等于把任意文件写到项目目录外面去（zip slip 漏洞）。
    这里先 resolve 再确认目标仍在 dest 内，不在就跳过。
    """
    dest = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        members = zf.infolist()
        if len(members)>MAX_SCAN_FILES:
            raise RuntimeError(f"压缩包条目过多({len(members)}),疑似异常文件")
        for m in members:
            if m.is_dir():
                continue
            target = (dest/m.filename).resolve()
            # relative_to 在「不是子路径」时会抛 ValueError，正好用来判定越界
            try:
                target.relative_to(dest)
            except ValueError:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(m) as src, open(target, "wb") as out:
                out.write(src.read(MAX_FILE_BYTES)) # 单文件截断，防炸弹
#文件筛选
@dataclass
class ScanResult:
    root: Path
    tree_text: str                    # 目录树（缩进文本）
    ext_stats: dict[str, int]         # {".py": 42, ".md": 3}
    deps: dict[str, list[str]]        # {"requirements.txt": ["fastapi>=0.1", ...]}
    picked: list[Path] = field(default_factory=list)   # 送进 LLM 的文件
    fingerprint: str = ""             # 内容指纹

def _score(rel: Path,size: int)->int:
    """给文件打分，分数越高越值得读。

    权重顺序对应文档里的「信息密度」：README 讲项目是什么，
    入口文件讲怎么跑起来，配置讲依赖，剩下的按体量取大的。
    """
    name = rel.name.lower()
    score = 0
    if name.startswith("readme"):
        score += 1000
    if name in ENTRY_NAMES:
        score += 800
    if name in CONFIG_NAMES:
        score += 700
    if rel.suffix.lower() in (".md",".rst",".txt"):
        score += 200
    # 体量只作为同档位的次级依据：取 log 避免一个 10 万行文件压过一切
    score += min(int(size**0.5),300)
    if "test" in rel.name.lower():
        score -= 400
    # 数据文件/备份不参与摘要：它们不说明「项目怎么写的」
    if rel.suffix.lower() in (".json", ".bak", ".csv", ".log"):
        return -1
    if name in (".gitignore", ".dockerignore", ".editorconfig"):
        return -1
    return score

def scan(root:Path)->ScanResult:
    root = root.resolve()
    files: list[tuple[Path,int]] = []
    ext_stats: dict[str,int] = {}
    # os.walk 而不是 Path.rglob：可以在遍历时就地裁剪 dirs，
    # 避免走进 .git 这种几万文件的目录（rglob 会全遍历完再过滤）。
    for dirpath, dirnames, filenames in os.walk(root):
        # dirnames[:] = [...] 是切片赋值，它直接原地替换原列表对象内部的元素
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                size = p.stat().st_size
            except OSError:
                continue
            ext = p.suffix.lower()
            ext_stats[ext or "(无扩展名)"] = ext_stats.get(ext or "(无扩展名)", 0) + 1
            if ext in IGNORED_EXTS or size > MAX_FILE_BYTES or size == 0:
                continue
            files.append((p, size))

    # 按分数降序，只留前 MAX_SUMMARY_FILES 个
    ranked = sorted(files, key=lambda x: _score(x[0].relative_to(root), x[1]), reverse=True)
    picked = [p for p, _ in ranked[:MAX_SUMMARY_FILES]]

    return ScanResult(
        root=root,
        tree_text=_render_tree(root, files),
        ext_stats=ext_stats,
        deps=_read_deps(root),
        picked=picked,
        fingerprint=_fingerprint(root, files),
    )

def _fingerprint(root: Path, files: list[tuple[Path, int]]) -> str:
    """文件相对路径 + 大小的 sha256。

    为什么不用全文件内容 hash：几十个文件全部读一遍来算 hash，
    和直接解析的成本差不多，而「路径+大小」已经能挡住 99% 的误判
    （改了内容的文件大小通常也会变）。真改了一个字节但大小不变的情况，
    最坏结果是拿到旧摘要，可以接受。
    """
    h = hashlib.sha256()
    for p, size in sorted(files, key=lambda x: str(x[0])):
        h.update(f"{p.relative_to(root)}:{size}\n".encode())
    return h.hexdigest()


def _render_tree(root: Path, files: list[tuple[Path, int]], max_lines: int = 80) -> str:
    """把文件列表渲染成「按目录分组」的缩进文本。

    为什么不输出完整目录树：中型项目动辄上千文件，全树塞进 prompt 要几千 token，
    而且绝大部分是噪音。这里按目录聚合——每个目录只列前 6 个文件名 + 省略计数，
    再限制总行数，保证这段 evidence 永远停留在几百 token 的量级。

    参数用 files（已过滤的 (路径, 大小) 列表）而不是重新遍历磁盘：
    复用 scan() 已经走过的那一遍，避免同一份目录被 walk 两次。
    """
    # 先按「文件所在目录」分组。rel.parent 是相对 root 的目录，
    # 用 Path 作 key 而不是字符串，排序时能按层级比较。
    by_dir: dict[Path, list[str]] = {}
    for p, _size in files:
        rel = p.relative_to(root)
        by_dir.setdefault(rel.parent, []).append(rel.name)

    lines = [f"{root.name}/"]
    # 按「目录深度、再按路径字典序」排：浅的先出，同级按字母，
    # 这样读起来是从上到下的结构，不会出现子目录跑到父目录前面。
    for d in sorted(by_dir, key=lambda x: (len(x.parts), str(x))):
        names = sorted(by_dir[d])
        indent = "  " * (len(d.parts) + 1)
        # 用相对路径而不是目录名：两个同名目录（如 api 和 web/api）
        # 只显示名字会分不清谁是谁
        label = "根目录/" if str(d) == "." else f"{d.as_posix()}/"
        shown = names[:6]
        more = len(names) - len(shown)
        body = ", ".join(shown) + (f" …等{more}个" if more > 0 else "")
        lines.append(f"{indent}{label} {body}")
        if len(lines) >= max_lines:
            lines.append(f"{indent}…（目录过多，已截断）")
            break
    return "\n".join(lines)


def _read_deps(root: Path, max_items: int = 40) -> dict[str, list[str]]:
    """读依赖清单，返回 {文件名: [依赖, ...]}。

    为什么专门读这几种文件：它们是「这个项目用了什么技术栈」的**确定性来源**。
    模型摘要可能编造"用了 Redis"，但 requirements.txt 里的包名不会——这正是
    文档里「摘要 + 确定性证据」分工的落点：摘要管"在干什么"，依赖管"确实有什么"。

    v1 只读根目录：不递归找子包里的 package.json，等真遇到 monorepo 再做。
    """
    deps: dict[str, list[str]] = {}

    # --- requirements.txt ---
    req = root / "requirements.txt"
    if req.is_file():
        items: list[str] = []
        for raw in req.read_text(encoding="utf-8", errors="ignore").splitlines():
            # 去掉行尾注释再判空，否则 "# 说明" 会被当成依赖
            line = raw.split("#", 1)[0].strip()
            # 跳过 --index-url / -e / -r 这类 pip 指令，它们不是包名
            if line and not line.startswith("-"):
                items.append(line)
        if items:
            deps["requirements.txt"] = items[:max_items]

    # --- pyproject.toml ---
    pyproject = root / "pyproject.toml"
    if pyproject.is_file() and tomllib is not None:
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8", errors="ignore"))
            # PEP 621 风格：[project] dependencies
            items = list(data.get("project", {}).get("dependencies", []))
            # Poetry 风格：依赖是 dict 的键，值是版本约束
            items += list(data.get("tool", {}).get("poetry", {}).get("dependencies", {}))
            if items:
                deps["pyproject.toml"] = items[:max_items]
        except (tomllib.TOMLDecodeError, OSError):
            # 配置文件写坏了不应该让整条管线失败——依赖只是辅助证据，
            # 缺了摘要照样能生成
            pass

    # --- package.json ---
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="ignore"))
            items = list(data.get("dependencies", {})) + list(data.get("devDependencies", {}))
            if items:
                deps["package.json"] = items[:max_items]
        except (json.JSONDecodeError, OSError):
            pass

    return deps












