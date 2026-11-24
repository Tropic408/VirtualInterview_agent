"""分层摘要：逐文件小摘要 → 汇总成项目摘要（第三、四步）。

和 project_scan 分开的原因：这一层会调模型、有随机性、要花钱；
那一层纯本地、可复现。分开后单测可以只测扫描，不需要 mock 模型。
"""
import asyncio
import ast
import httpx

from app.services.llm import chat

MAX_CHARS_PER_FILE = 4000
CONCURRENCY = 3          # 百炼 QPS 有限，15 个文件分 5 轮

FILE_SYSTEM = """你在为代码文件写一句话摘要，供面试官了解这个项目。
只描述这个文件「负责什么」，不要评价代码好坏，不要复述语法。不超过 60 字。"""

PROJECT_SYSTEM = """你在为一份代码项目写技术摘要，读者是准备面试的程序员本人。
要求：
1. 按「项目做什么 → 技术栈 → 核心模块 → 值得讲的工程决策」组织
2. 只依据给出的材料，不要编造没出现的模块
3. 400 字以内，不要 markdown 标题，不要客套话"""

def python_skeleton(source: str) -> str:
    """用 AST 抽 Python 文件的骨架：import + 类/函数签名。

    为什么用 ast 而不是正则：正则会被字符串里的 "class X" 骗到；
    ast 解析失败时抛 SyntaxError，可以明确降级到「取前若干行」。
    骨架的价值是它**不会编造**——签名就在代码里。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    lines: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            # ast.unparse 把节点还原成源码，省得自己拼 "import a, b"
            lines.append(ast.unparse(node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # 只取到函数体之前的部分：def foo(a, b) -> str
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else \
                     "class" if isinstance(node, ast.ClassDef) else "def"
            args = ast.unparse(node.args) if hasattr(node, "args") else ""
            ret = f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) else ""
            lines.append(f"{prefix} {node.name}({args}){ret}".strip())
    return "\n".join(lines[:120])       # 骨架也截断，防止巨型文件


async def _summarize_one(
    client: httpx.AsyncClient, root, path, sem: asyncio.Semaphore
) -> tuple[str, str]:
    """单个文件摘要。sem 控制并发数。"""
    async with sem:                        # 信号量：同时最多 CONCURRENCY 个在飞
        rel = path.relative_to(root)
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return str(rel), ""

        skeleton = python_skeleton(raw) if path.suffix == ".py" else ""
        # 骨架 + 头部：骨架给出结构，头部给出说明（docstring/注释）
        body = f"【骨架】\n{skeleton}\n\n【文件开头】\n{raw[:MAX_CHARS_PER_FILE]}"
        text = await chat(
            [{"role": "system", "content": FILE_SYSTEM},
             {"role": "user", "content": f"文件：{rel}\n\n{body}"}],
            client=client, temperature=0.0, timeout=60,
        )
        return str(rel), text.strip()

async def build_summary(client, scan_result) -> tuple[str, str]:
    """返回 (项目摘要, 确定性证据文本)。"""
    sem = asyncio.Semaphore(CONCURRENCY)

    # gather 并发跑；返回顺序与传入一致，不用担心乱序
    results = await asyncio.gather(*[
        _summarize_one(client, scan_result.root, p, sem) for p in scan_result.picked
    ])
    per_file = "\n".join(f"- {name}: {s}" for name, s in results if s)

    evidence = (
        f"【目录树】\n{scan_result.tree_text}\n\n"
        f"【文件类型】{scan_result.ext_stats}\n\n"
        f"【依赖】{scan_result.deps}"
    )

    summary = await chat(
        [{"role": "system", "content": PROJECT_SYSTEM},
         {"role": "user", "content": f"{evidence}\n\n【逐文件摘要】\n{per_file}"}],
        client=client, temperature=0.0, timeout=120,
    )
    return summary.strip(), evidence




