"""用户画像层（M3）：从项目资产生成确定性画像。

字段来源分两类，这个划分决定了这个文件长什么样：

  确定性证据（依赖清单 / 文件类型 / 目录树）
      → 用 ast.literal_eval 直接还原，模型一个字都不参与
  模型摘要（summary）
      → 只当整段文本透传，不从里面抽字段

为什么坚持这条线：从自由文本里抽字段就是「编」的开始。依赖里写着
qdrant-client，那它确实用了 Qdrant；而摘要里可能出现模型脑补的「用了 Redis」。

已知限制：画像的技术栈完全来自依赖清单。根目录没有 requirements.txt /
pyproject.toml / package.json 的项目，tech_stack 为空，只能靠摘要兜底。
这条限制是有意保留的（2026-12-04 决定）：等真实项目里缺清单的比例高到
影响出题质量，再在 project_summary 里补【导入】段。
"""
import ast
import json
import re
from dataclasses import asdict, dataclass

# 包名 → 能力标签。只收本项目和常见 Python 技术栈，没命中的直接用包名，
# 不做模糊猜测（猜错比不猜更糟：出题官会照着错的技术栈问）。
TECH_HINTS = {
    "fastapi": "Web 框架（FastAPI）",
    "sqlalchemy": "ORM（SQLAlchemy）",
    "qdrant-client": "向量检索（Qdrant）",
    "langgraph": "多 Agent 编排（LangGraph）",
    "langchain-core": "LLM 应用框架（LangChain）",
    "pydantic": "数据校验（Pydantic）",
    "pydantic-settings": "配置管理（pydantic-settings）",
    "httpx": "异步 HTTP（httpx）",
    "redis": "缓存（Redis）",
    "pymysql": "MySQL（PyMySQL）",
    "python-docx": "文档解析（python-docx）",
    "pypdf": "PDF 解析（pypdf）",
    "numpy": "数值计算（NumPy）",
    "pytest": "单元测试（pytest）",
    "uvicorn": "ASGI 服务器（uvicorn）",
}

EXT_NAMES = {
    ".py": "Python", ".md": "Markdown", ".txt": "文本", ".json": "JSON",
    ".yml": "YAML", ".yaml": "YAML", ".toml": "TOML", ".sql": "SQL",
    ".js": "JavaScript", ".ts": "TypeScript", ".html": "HTML", ".css": "CSS",
}


@dataclass
class Profile:
    """一场面试开始时的画像快照。字段全部可序列化，直接进 profile_json。"""
    tech_stack: list[str]
    languages: dict[str, int]
    scale: str
    structure: list[str]
    summary: str

    def to_json(self) -> str:
        # ensure_ascii=False：中文标签直接存，数据库里可读，调试时不用在线转码
        return json.dumps(asdict(self), ensure_ascii=False)


# ---------------- 从 evidence 文本里取段落 ----------------

def _value(evidence: str, title: str) -> str:
    """取 `【title】` 后面的内容，直到下一个 `【` 或结尾。

    evidence 的格式由 project_summary.build_summary 决定：
        【目录树】\\n多行
        【文件类型】{'.py': 42}
        【依赖】{'requirements.txt': [...]}
    后两者内容跟标题在同一行，所以不能按行简单切分。
    """
    m = re.search(rf"【{title}】[ \t]*(.*?)(?=\n【|\Z)", evidence, re.S)
    return m.group(1).strip() if m else ""


def _literal(text: str) -> dict:
    """把 dict 的 repr 还原成真 dict。

    用 literal_eval 而不是 json.loads：project_scan 存的是 Python repr（单引号），
    json 解析会直接失败。literal_eval 不执行代码，安全。
    解析失败返回空 dict——画像缺一块总比接口 500 好。
    """
    try:
        value = ast.literal_eval(text)
        return value if isinstance(value, dict) else {}
    except (ValueError, SyntaxError):
        return {}


# ---------------- 各字段的推导 ----------------

_DEP_NAME = re.compile(r"^@?[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9._-]+)?")


def _dep_name(requirement: str) -> str:
    """`qdrant-client==1.9.0[grpc]` → `qdrant-client`，`@vue/cli@5` → `@vue/cli`。

    允许 scoped npm 包（@vue/cli、@types/node）：它们来自 package.json，
    首字符是 @，不能按普通包名截断。版本号、扩展标记、环境标记一律截掉。
    """
    m = _DEP_NAME.match(requirement.strip())
    return m.group(0).lower() if m else ""


def _tech_stack(deps: dict[str, list[str]]) -> list[str]:
    """依赖清单 → 能力标签列表，保序去重。

    按出现顺序而不是重要性排序：依赖清单的书写顺序本身就是作者心里的分量。
    """
    seen: set[str] = set()
    out: list[str] = []
    for items in deps.values():
        for req in items:
            name = _dep_name(req)
            if not name or name in seen:
                continue
            seen.add(name)
            out.append(TECH_HINTS.get(name, name))
    return out


# 标签以 "/" 结尾、后面跟空白 → 用「第一个 `/ `」当边界。
# 不能按空格切：目录名本身可能含空格（如 `my project/src/`），切完就只剩 `my`
_STRUCT_LINE = re.compile(r"\s*(.+?/)[ \t]")


def _structure(tree: str, limit: int = 8) -> list[str]:
    """目录树 → 一级目录名。

    tree 的格式是 `      app/api/ a.py, b.py`（缩进 + 相对路径 + 文件列表），
    取每行第一个 `/ ` 之前的全部内容当标签，再截掉第一段路径。

    不能只取「本身就是一级」的行：_render_tree 只输出**有直接文件**的目录，
    所以 `app/` 这种只有子目录的包不会单独成行，只有 `app/api/` 这类叶子行。
    取每行 label 的第一段，才能把 `app/api/` 归到 `app/` 上。
    """
    dirs: list[str] = []
    for line in tree.splitlines()[1:]:          # 首行是项目名，跳过
        m = _STRUCT_LINE.match(line)
        if not m:                               # 被截断的说明行等，跳过
            continue
        label = m.group(1)
        if label == "根目录/":
            continue
        top = label.split("/", 1)[0] + "/"
        if top not in dirs:
            dirs.append(top)
    # 按字典序而不是出现顺序：树按深度排，一级目录会被叶子顶到最后，读起来像乱序
    return sorted(dirs, key=str.lower)[:limit]


def _scale(total_files: int) -> str:
    """按文件数分档。分档本身没有理论依据，只是给 prompt 一个粗粒度提示。"""
    if total_files <= 0:
        return ""
    if total_files < 20:
        return f"小项目（{total_files} 个文件）"
    if total_files <= 80:
        return f"中等项目（{total_files} 个文件）"
    return f"较大项目（{total_files} 个文件）"


def build_profile(summary: str, evidence: str) -> Profile:
    """项目资产 → 画像。纯函数，不碰 IO、不调模型，可单测。"""
    ext_stats = _literal(_value(evidence, "文件类型"))
    deps = _literal(_value(evidence, "依赖"))
    total = sum(v for v in ext_stats.values() if isinstance(v, int))

    return Profile(
        tech_stack=_tech_stack(deps),
        languages=ext_stats,
        scale=_scale(total),
        structure=_structure(_value(evidence, "目录树")),
        summary=summary.strip(),
    )


def render_profile(profile: Profile) -> str:
    """画像 → 塞进 prompt 的那段文本。

    为什么不直接把摘要给 prompt：400 字散文里技术栈是散的，出题官得自己提炼；
    上面几行结构化信息能让它直接对准「该问什么」。摘要仍附在最后，保留上下文。
    """
    parts: list[str] = []

    if profile.tech_stack:
        parts.append("【技术栈】" + "、".join(profile.tech_stack[:12]))
    if profile.languages:
        top = sorted(profile.languages.items(), key=lambda kv: -kv[1])[:4]
        parts.append("【语言】" + "、".join(
            f"{EXT_NAMES.get(ext, ext)} {n} 个" for ext, n in top))
    if profile.scale:
        parts.append(f"【规模】{profile.scale}")
    if profile.structure:
        parts.append("【结构】" + "、".join(profile.structure))
    if profile.summary:
        parts.append("【项目摘要】" + profile.summary)

    return "\n".join(parts)
