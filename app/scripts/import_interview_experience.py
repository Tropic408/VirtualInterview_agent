"""面经结构化入库（阶段 F1）。

输入：rag_kb 里某份面经文档的全文（默认 test001.docx）
流程：切题 → LLM 打标（维度 / 考察意图 / 追问链）→ 写 MySQL + experience_kb
输出：interview_experiences N 条、experience_kb N 个点

幂等：id 由 uuid5(NAMESPACE, "source#seq") 决定，重跑是覆盖不是追加。
"""
import asyncio
import json
import re
import sys
import uuid
from pathlib import Path

import httpx
from qdrant_client import AsyncQdrantClient, models


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Schema.interview_experience import ExperienceTag, ExperienceTagBatch
from app.core.config import settings
from app.core.db import SessionLocal
from app.models.interview import ExperienceItem
from app.services.embedder import embed_texts
from app.services.indexer import ensure_collection
from app.services.llm import chat_json


SOURCE = "test001.docx"
RAG_COLLECTION = "rag_kb"
EXPERIENCE_COLLECTION = "experience_kb"

# 每次调用标几条：太小模型看不到同批其他题、维度标注会趋同；
# 太大则单次输出容易被截断。15 条 -> 3 次，200 条 -> 40 次。
TAG_BATCH_SIZE = 5

# 固定命名空间：换机器、换时间跑出来的 id 都一样
NS = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")

TAG_SYSTEM = """你在给一份技术面经打标，产出供模拟面试系统选用的结构化题型。

对每道题给四个字段：
1. dimension：主考维度，只能取 正确性/深度/条理/表达
   - 考"事实对不对、知不知道"→ 正确性
   - 考"为什么这么做、取舍、边界"→ 深度
   - 考"整体设计是否分得清主次"→ 条理
   - 考"表达是否清楚"→ 表达
2. intent：这道题真正想考察什么，一句话，不超过 40 字
3. followup_chain：候选人答得好时，往下追问的 2–3 个递进问题（越往后越具体）
4. tags：涉及的技术标签，2–4 个

只输出 JSON，不要解释：
{"records":[{"seq":1,"dimension":"深度","intent":"...","followup_chain":["...","..."],"tags":["RAG"]}]}
必须覆盖全部题目，seq 与输入编号一致，不能漏题。
"""

async def fetch_source_text(qdrant:AsyncQdrantClient)->str:
    """从 rag_kb 取出这份文档的全部 chunk 并按顺序拼回去。"""
    points, _ = await qdrant.scroll(
        RAG_COLLECTION,
        scroll_filter=models.Filter(must=[
            models.FieldCondition(key="source",match=models.MatchValue(value=SOURCE))
        ]),
        limit=200,
        with_payload = True,
    )
    if not points:
        raise SystemExit(f"rag_kb里找不到source={SOURCE}的数据")
    points.sort(key=lambda p: p.payload.get("chunk_index",0))
    return "\n".join(p.payload["text"] for p in points)

def split_questions(text:str)->list[str]:
    """按行首编号切题。

    面经文档常见格式是「1. xxx / 2. xxx」，用正则的零宽前瞻在编号前断开，
    切完再剥掉编号本身。同时清掉 BOM 和不换行空格——从 Word 复制来的文本
    这两样几乎必有，不清会混进题面。
    """
    text = text.replace("\ufeff","").replace("\xa0"," ")
    parts = re.split(r"(?m)^\s*(?=\d+[\.、\)])", text)
    questions = []
    for p in parts:
        p = re.sub(r"^\s*\d+[\.、\)]\s*", "", p).strip()
        p = re.sub(r"^interview_experience\s*", "", p).strip()
        if len(p) >= 4:
            questions.append(p)
    return questions

async def tag_questions(client:httpx.AsyncClient,questions:list[str])->list[ExperienceTag]:
    """分批打标，任何一批 seq 不完整就整体失败。

    为什么分批：一次性输出 15 条约 1200-2000 token，接近服务端默认上限，
    被截断后 JSON 不完整，重试 3 次大概率仍失败。分批后单批输出可控，
    失败时只损失该批，且报错能定位到具体批次。
    """
    records:list[ExperienceTag] = []
    total_batches = (len(questions)-1)//TAG_BATCH_SIZE + 1

    for start in range(0,len(questions),TAG_BATCH_SIZE):
        chunk = questions[start:start+TAG_BATCH_SIZE]
        # 编号用全局序号（start 偏移），模型回的 seq 才能直接对上 questions 下标
        listing ="\n".join(f"{start+i}. {q}" for i,q in enumerate(chunk,1))

        part = await chat_json(
            [
                {"role":"system","content":TAG_SYSTEM},
                {"role":"user","content":f"共{len(chunk)}道题:\n{listing}"},
            ],
            schema=ExperienceTagBatch,
            client=client,
            temperature=0.0,
            max_attempts=3,
        )

        # 逐批校验 seq：只比总数不够。15 条里重复两条、漏掉两条，总数依然对得上，
        # 但后面 questions[seq-1] 会取到错题。
        expected = set(range(start+1,start+1+len(chunk)))
        got = {r.seq for r in part.records}
        if got != expected:
            raise SystemExit(
                f"第{start//TAG_BATCH_SIZE+1}批 seq 不匹配："
                f"缺{sorted(expected-got)}，多{sorted(got-expected)}"
            )

        records.extend(part.records)
        print(f"  批次 {start//TAG_BATCH_SIZE+1}/{total_batches} 完成（{len(part.records)} 条）")

    records.sort(key=lambda r: r.seq)
    return records

async def persist(
        client:httpx.AsyncClient,
        qdrant:AsyncQdrantClient,
        questions:list[str],
        records:list[ExperienceTag],
)->None:
    # 逐批 seq 校验已在 tag_questions 完成，这里只做最后一道数量兜底
    if len(records) != len(questions):
        raise SystemExit(f"打标条数{len(records)}与题目数{len(questions)}不一致，未写入")
    # 向量文本用「考察意图 + 原题」：只嵌题目的话，"你最引以为傲的项目"这种
    # 泛问题会跟任何查询都高相似，加上意图能拉开区分度
    embed_texts_in = [f"{r.intent}\n{questions[r.seq-1]}" for r in records]
    vectors = await embed_texts(embed_texts_in,client=client)

    await ensure_collection(qdrant,EXPERIENCE_COLLECTION)

    db = SessionLocal()
    try:
        points = []
        for r, vec in zip(records, vectors):
            # MySQL 表的 id、MySQL 的 point_id、Qdrant 点的 id、payload 里的 experience_id 和 template_id 全都用这同一个 eid
            eid = str(uuid.uuid5(NS,f"{SOURCE}#{r.seq}"))
            q_text = questions[r.seq-1]
            # merge：主键存在就更新，不存在就插入，等价于 upsert
            db.merge(ExperienceItem(
                id=eid,
                point_id=eid,
                raw_text=q_text,
                dimension=r.dimension,
                followup_template="->".join(r.followup_chain),
                tags_json=json.dumps(
                    {"source":SOURCE,"intent":r.intent,"tags":r.tags},
                    ensure_ascii=False,
                )
            ))

            points.append(models.PointStruct(
                id = eid,
                vector=vec,
                payload={
                    "experience_id":eid,
                    "seq":r.seq,
                    "dimension":r.dimension,
                    "intent":r.intent,
                    "template_id":eid,
                    "text":q_text,
                    "source":SOURCE,
                },
            ))
        db.commit()
        await qdrant.upsert(EXPERIENCE_COLLECTION,points=points)
    finally:
        db.close()

    print(f"已写入{len(records)}条面经")
    for r in records:
        print(f"[{r.dimension}]{questions[r.seq-1][:40]}...->{len(r.followup_chain)}层追问")

async def main()->None:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0,connect=5.0)) as client:
            qdrant = AsyncQdrantClient(url=settings.qdrant_url)
            try:
                text = await fetch_source_text(qdrant)
                questions = split_questions(text)
                total_batches = (len(questions)-1)//TAG_BATCH_SIZE + 1
                print(f"切出{len(questions)}道题，分{total_batches}批打标")
                records = await tag_questions(client,questions)
                print(f"打标完成{len(records)}条")
                await persist(client,qdrant,questions,records)
            finally:
                await qdrant.close()

if __name__=="__main__":
        asyncio.run(main())
