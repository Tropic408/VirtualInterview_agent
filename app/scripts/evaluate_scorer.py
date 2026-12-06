"""打分 Agent 的 rubric 一致性评测（M4）。

两种模式：
  --mode human   与 source/评分测试集_v1.md 里的「人工分」对比
  --mode repro   与同一文档里的「模型初评分」对比，配 --repeat N 可测复现性

用法：
  python app/scripts/evaluate_scorer.py --mode human --limit 3
  python app/scripts/evaluate_scorer.py --mode repro --repeat 3

两点约定：

1) **直接用生产 prompt**（SCORER_SYSTEM / scorer_user），不另写一份。
   评测要测的是线上那个打分官，另写一套 prompt 测出来的是另一个东西，
   拿它去调 rubric 等于在错误的靶子上调参。

2) **结果只打到控制台，不落文件。**
   等 v1 闭环后再加 eval_reports/*.json——那时才有「v1 vs v1.5 逐版对比」
   的需求，现在落盘只会产生一堆没人看的中间文件。
"""
import argparse
import asyncio
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.graph.prompts import SCORER_SYSTEM, scorer_user
from app.services.llm import chat_json
from Schema.agent import ScoreResult

DIMS = ("正确性", "深度", "条理", "表达")
ROOT = Path(__file__).resolve().parents[2]
MD = ROOT / "source" / "评分测试集_v1.md"
CONCURRENCY = 3          # 与 F2 一致：百炼有 QPS 限制，3 路并发比较稳


@dataclass
class Case:
    """一条测试用例：一道题的一档回答 + 四方格分数。"""
    case_id: str                  # Q1-A
    question_id: str              # Q1
    answer: str
    model: dict[str, int]         # 文档里的「模型初评分」，96 格全有
    human: dict[str, int]         # 文档里的「人工分」，目前只有 12 格


# ---------------- 解析 Markdown ----------------

def parse_questions(md: str) -> dict[str, tuple[str, str]]:
    """解析「二、题目与项目事实」表 → {Q1: (题目, 项目事实)}。

    项目事实这一列是判「正确性」的依据，也是 scorer_user 的 project_hint。
    不解析它的话，打分官只能用通用常识判对错，会把「流畅但与项目不符」
    的回答判高——那正是这份测试集想抓的偏差。
    """
    out: dict[str, tuple[str, str]] = {}
    for line in md.splitlines():
        if not line.startswith("|"):
            continue
        # strip("|") 去掉首尾竖线后切分；Markdown 表格每行都是这个形状
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and re.fullmatch(r"Q\d+", cells[0]):
            out[cells[0]] = (cells[1], cells[2])
    return out


def parse_cases(md: str) -> list[Case]:
    """解析 24 个用例块。

    块结构固定：`**Q1-A**` 标题 → `> 引用块`（回答）→ 4 行表格。
    全部按特征匹配而不是行号，文档以后加用例不用改脚本。
    """
    # 零宽前瞻 (?=...)：只在「用例标题前」断开，不消费标题本身
    blocks = re.split(r"\n(?=\*\*Q\d+-[ABC]\*\*)", md)
    cases: list[Case] = []

    for b in blocks:
        head = re.match(r"\*\*(Q\d+)-([ABC])\*\*", b)
        if not head:
            continue
        qid, tier = head.group(1), head.group(2)

        # 回答是引用块，可能跨多行；lstrip("> ") 会把 "> " 和 ">" 都剥掉
        answer = " ".join(
            ln.lstrip("> ").strip() for ln in b.splitlines() if ln.startswith(">")
        ).strip()

        model: dict[str, int] = {}
        human: dict[str, int] = {}
        for dim, mv, hv in re.findall(
            r"^\|\s*(正确性|深度|条理|表达)\s*\|\s*(\d*)\s*\|\s*(\d*)\s*\|", b, re.M
        ):
            if mv:
                model[dim] = int(mv)
            # 人工分大量留空，空串不能当 0——那会把整份统计拉低
            if hv:
                human[dim] = int(hv)

        if answer and model:
            cases.append(Case(f"{qid}-{tier}", qid, answer, model, human))

    return cases


# ---------------- 打分 ----------------

async def score_one(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    case: Case,
    question_text: str,
    facts: str,
) -> dict[str, int]:
    """跑一次打分，返回四个分项。

    dimension 传「综合」：测试集的一条回答要同时打四个维度，
    没有单一主考维度；传「综合」让 prompt 结构保持一致，同时弱化
    「主考维度」那句对模型的引导。
    """
    async with sem:                     # 信号量：同时最多 CONCURRENCY 个在飞
        result = await chat_json(
            [
                {"role": "system", "content": SCORER_SYSTEM},
                {"role": "user", "content": scorer_user(
                    question_text=question_text,
                    answer=case.answer,
                    project_hint=facts,
                    dimension="综合",
                )},
            ],
            schema=ScoreResult,
            client=client,
            temperature=0.0,
            max_attempts=3,
        )
        return {d: getattr(result.scores, d) for d in DIMS}


def summarize(pairs: list[tuple[int, int]]) -> dict:
    """(预测, 参考) 序列 → MAE / 偏差 / 一致率。

    偏差 = mean(预测 - 参考)，符号有意义：
      正 → 模型系统性给高（rubric 偏松）
      负 → 模型系统性给低（rubric 偏严）
    文档里强调「偏差方向比偏差大小更重要」，说的就是这个数。
    """
    diffs = [p - r for p, r in pairs]
    return {
        "n": len(pairs),
        "mae": round(statistics.fmean(abs(d) for d in diffs), 3),
        "bias": round(statistics.fmean(diffs), 3),
        "exact": sum(1 for d in diffs if d == 0) / len(diffs),
        "within1": sum(1 for d in diffs if abs(d) <= 1) / len(diffs),
    }


# ---------------- 主流程 ----------------

async def run(mode: str, repeat: int, limit: int | None) -> None:
    md = MD.read_text(encoding="utf-8")
    questions = parse_questions(md)
    cases = parse_cases(md)
    if limit:
        cases = cases[:limit]

    print(f"解析：{len(questions)} 道题、{len(cases)} 条用例；模式={mode}，轮数={repeat}")

    sem = asyncio.Semaphore(CONCURRENCY)
    started = time.time()

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=5.0)) as client:
        runs: list[dict[str, dict[str, int]]] = []
        for i in range(repeat):
            print(f"  第 {i + 1}/{repeat} 轮…")
            got = await asyncio.gather(*[
                score_one(client, sem, c, questions[c.question_id][0],
                          questions[c.question_id][1])
                for c in cases
            ])
            # gather 的返回顺序与传入一致，可以直接 zip case_id
            runs.append(dict(zip([c.case_id for c in cases], got)))

    # 多轮取众数作为「本次评测的模型分」。取众数而不是均值：
    # 分数是 1–5 的序数，均值可能落在 3.5 这种不存在的档位上。
    final = {
        cid: {d: statistics.mode([r[cid][d] for r in runs]) for d in DIMS}
        for cid in runs[0]
    }

    ref_key = "human" if mode == "human" else "model"
    per_dim: dict[str, list[tuple[int, int]]] = {d: [] for d in DIMS}
    details: list[dict] = []
    for c in cases:
        for d in DIMS:
            ref = getattr(c, ref_key).get(d)
            if ref is None:
                continue
            pred = final[c.case_id][d]
            per_dim[d].append((pred, ref))
            details.append({"case": c.case_id, "dim": d,
                            "pred": pred, "ref": ref, "diff": pred - ref})

    print(f"\n耗时 {time.time() - started:.1f}s")
    print(f"\n{'维度':<6}{'n':>4}{'MAE':>8}{'偏差':>8}{'完全一致':>10}{'±1内':>8}")
    for d, pairs in per_dim.items():
        if not pairs:
            continue
        s = summarize(pairs)
        print(f"{d:<6}{s['n']:>4}{s['mae']:>8.2f}{s['bias']:>+8.2f}"
              f"{s['exact'] * 100:>9.1f}%{s['within1'] * 100:>8.1f}%")

    if not details:
        print("\n没有可对照的数据：人工分为空。请先在测试集里标注人工分。")
        return

    print("\n误差最大的 5 条：")
    for w in sorted(details, key=lambda x: -abs(x["diff"]))[:5]:
        print(f"  {w['case']:<7}{w['dim']}  模型={w['pred']} 参考={w['ref']} 差={w['diff']:+d}")

    # 复现性：同一格在多轮之间是否变过。只统计，不参与对齐
    if repeat > 1:
        unstable = {
            cid: {d: max(r[cid][d] for r in runs) - min(r[cid][d] for r in runs)
                  for d in DIMS}
            for cid in runs[0]
        }
        bad = {cid: v for cid, v in unstable.items() if any(x > 0 for x in v.values())}
        print(f"\n复现性：{len(bad)}/{len(unstable)} 条在 {repeat} 轮里出现过波动")
        for cid, v in list(bad.items())[:5]:
            print(f"  {cid}: {v}")


def main() -> None:
    ap = argparse.ArgumentParser(description="打分 Agent rubric 一致性评测")
    ap.add_argument("--mode", choices=("human", "repro"), default="human",
                    help="human=比人工分；repro=比文档初评分并测复现性")
    ap.add_argument("--repeat", type=int, default=1,
                    help="同一批跑几次；>1 时额外输出跨轮波动")
    ap.add_argument("--limit", type=int, default=None,
                    help="只跑前 N 条，调试用（如 3）")
    args = ap.parse_args()
    asyncio.run(run(args.mode, args.repeat, args.limit))


if __name__ == "__main__":
    main()
