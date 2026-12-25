"""RAG 服务与面经加载测试（计划第 5.3 节）。

覆盖 embedder 批量/排序/异常、Qdrant 集合与写入 payload、检索集合名与 top_k、
generator 的上下文拼装，以及 _load_experience 从 MySQL 读取并容忍脏 tags_json。
"""
import json
import uuid

import httpx
import pytest
from qdrant_client.http.models import Distance

from app.core.config import settings
from app.models.interview import ExperienceItem
from app.services import generator, retriever
from app.services.embedder import embed_texts
from app.services.indexer import ensure_collection, upsert_chunks
from app.services.interview import _load_experience


class _IndexerQdrant:
    def __init__(self, exists: bool):
        self.exists = exists
        self.exists_calls = []
        self.created = []
        self.upserted = []

    async def collection_exists(self, name):
        self.exists_calls.append(name)
        return self.exists

    async def create_collection(self, name, vectors_config):
        self.created.append((name, vectors_config))

    async def upsert(self, collection_name, points):
        self.upserted.append((collection_name, points))


class _QueryQdrant:
    def __init__(self, points=None, error=None):
        self.points = points or []
        self.error = error
        self.calls = []

    async def query_points(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        from types import SimpleNamespace

        return SimpleNamespace(points=list(self.points))


# ---------------- embedder ----------------

def _embedding_handler(recorded, *, reverse=False, truncate=False):
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        recorded.append((request, payload))
        batch = payload["input"]
        data = [{"index": i, "embedding": [float(i)]} for i in range(len(batch))]
        if truncate and data:
            data = data[:-1]
        if reverse:
            data = list(reversed(data))
        return httpx.Response(200, json={"data": data})

    return handler


async def test_embed_texts_batches_by_ten_with_dimensions_1024():
    """每批最多 10 条，dimensions=1024，并按返回的 index 排序。"""
    texts = [f"文本{i}" for i in range(12)]
    recorded = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_embedding_handler(recorded, reverse=True))
    ) as client:
        vectors = await embed_texts(texts, client=client)

    assert len(vectors) == 12
    assert [payload["input"] for _, payload in recorded] == [texts[:10], texts[10:]]
    assert all(payload["dimensions"] == 1024 for _, payload in recorded)
    assert all(payload["encoding_format"] == "float" for _, payload in recorded)
    assert all(payload["model"] == settings.embedding_model for _, payload in recorded)
    assert all(
        request.url.path.endswith("/embeddings") for request, _ in recorded
    )
    assert all(
        request.headers.get("authorization") == "Bearer sk-test-key"
        for request, _ in recorded
    )
    # 返回按 index 升序排序，而不是按接口返回顺序
    assert vectors == [[float(i)] for i in range(10)] + [[0.0], [1.0]]


async def test_embed_texts_count_mismatch_raises_runtime_error():
    """返回向量数量与输入不符时抛 RuntimeError。"""
    recorded = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_embedding_handler(recorded, truncate=True))
    ) as client:
        with pytest.raises(RuntimeError, match="数量与输入不匹配"):
            await embed_texts(["a", "b"], client=client)
    assert len(recorded) == 1


async def test_embed_texts_empty_input_returns_empty_without_request():
    """空输入直接返回 []，不发 HTTP 请求。"""
    def handler(request):
        raise AssertionError("空输入不应发起请求")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ) as client:
        assert await embed_texts([], client=client) == []


async def test_embed_texts_http_error_propagates():
    """HTTP 非 200 时 raise_for_status 将异常向上抛出。"""
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await embed_texts(["a"], client=client)


# ---------------- indexer ----------------

async def test_ensure_collection_creates_rag_kb_with_1024_cosine():
    """集合不存在时创建 rag_kb，维度 1024，距离 COSINE。"""
    qdrant = _IndexerQdrant(exists=False)

    await ensure_collection(qdrant)

    assert qdrant.exists_calls == ["rag_kb"]
    assert len(qdrant.created) == 1
    name, vectors_config = qdrant.created[0]
    assert name == "rag_kb"
    assert vectors_config.size == 1024
    assert vectors_config.distance == Distance.COSINE


async def test_ensure_collection_is_idempotent():
    """集合已存在时不重复创建。"""
    qdrant = _IndexerQdrant(exists=True)

    await ensure_collection(qdrant)

    assert qdrant.exists_calls == ["rag_kb"]
    assert qdrant.created == []


async def test_upsert_chunks_builds_payload_fields():
    """upsert_chunks 写入默认集合 rag_kb，payload 含约定的六个字段。"""
    qdrant = _IndexerQdrant(exists=True)
    chunks = ["第一块", "第二块"]
    vectors = [[0.1, 0.2], [0.3, 0.4]]

    await upsert_chunks(qdrant, "doc-1", "kb.md", chunks, vectors)

    assert len(qdrant.upserted) == 1
    collection_name, points = qdrant.upserted[0]
    assert collection_name == "rag_kb"
    assert len(points) == 2
    for i, (point, text, vector) in enumerate(zip(points, chunks, vectors)):
        uuid.UUID(str(point.id))
        assert [float(x) for x in point.vector] == vector
        assert point.payload == {
            "doc_id": "doc-1",
            "chunk_id": f"doc-1-{i}",
            "text": text,
            "source": "kb.md",
            "chunk_index": i,
            "section": "",
        }
    assert str(points[0].id) != str(points[1].id)


# ---------------- retriever ----------------

async def test_retrieve_embeds_question_and_queries_rag_kb_top_k_5(monkeypatch):
    """检索把问题向量化后查询 rag_kb，limit=5，返回带 score 的命中。"""
    embed_calls = []

    async def fake_embed(texts, *, client):
        embed_calls.append((texts, client))
        return [[0.1, 0.2, 0.3]]

    monkeypatch.setattr(retriever, "embed_texts", fake_embed)
    qdrant = _QueryQdrant(
        points=[
            type(
                "Point",
                (),
                {
                    "score": 0.9,
                    "payload": {
                        "doc_id": "d1",
                        "chunk_id": "d1-0",
                        "text": "资料内容",
                        "source": "kb.md",
                        "chunk_index": 0,
                        "section": "",
                    },
                },
            )()
        ]
    )
    sentinel = object()

    hits = await retriever.retrieve("什么是 RAG？", client=sentinel, qdrant=qdrant)

    assert embed_calls == [(["什么是 RAG？"], sentinel)]
    assert len(qdrant.calls) == 1
    assert qdrant.calls[0] == {
        "collection_name": "rag_kb",
        "query": [0.1, 0.2, 0.3],
        "limit": 5,
        "with_payload": True,
    }
    assert hits == [
        {
            "score": 0.9,
            "doc_id": "d1",
            "chunk_id": "d1-0",
            "text": "资料内容",
            "source": "kb.md",
            "chunk_index": 0,
            "section": "",
        }
    ]


async def test_retrieve_empty_result_returns_empty_list_and_honors_top_k(monkeypatch):
    """无命中返回 []；显式 top_k 传给 Qdrant。"""
    async def fake_embed(texts, *, client):
        return [[0.5]]

    monkeypatch.setattr(retriever, "embed_texts", fake_embed)
    qdrant = _QueryQdrant(points=[])

    hits = await retriever.retrieve("未知问题", client=object(), qdrant=qdrant, top_k=3)

    assert hits == []
    assert qdrant.calls[0]["limit"] == 3
    assert qdrant.calls[0]["collection_name"] == "rag_kb"


# ---------------- generator ----------------

async def test_generate_builds_numbered_context_and_returns_llm_text(monkeypatch):
    """generator 按编号拼装资料上下文；prompt 含依据资料/无资料说明/引用要求。

    模型输出没有引用编号时原样返回，不做后置校验/补标注。
    """
    calls = []

    async def fake_chat(messages, *, client):
        calls.append((messages, client))
        return "没有引用编号的回答"

    monkeypatch.setattr(generator, "chat", fake_chat)
    sentinel = object()
    hits = [{"text": "资料A"}, {"text": "资料B"}]

    answer = await generator.generate("问题", hits, client=sentinel)

    assert answer == "没有引用编号的回答"
    assert len(calls) == 1
    messages, client = calls[0]
    assert client is sentinel
    system = messages[0]["content"]
    assert "根据用户提供的资料进行回答" in system
    assert "资料中未提及" in system
    assert "[编号]" in system
    assert messages[1]["content"] == (
        "资料：\n[1]资料A\n\n[2]资料B\n\n问题：问题"
    )


async def test_generate_without_hits_still_calls_model(monkeypatch):
    """无命中时仍调用模型，上下文为空且 system 要求无资料时说明。"""
    calls = []

    async def fake_chat(messages, *, client):
        calls.append(messages)
        return "资料中未提及"

    monkeypatch.setattr(generator, "chat", fake_chat)

    answer = await generator.generate("无资料问题", [], client=object())

    assert answer == "资料中未提及"
    assert len(calls) == 1
    assert "资料中未提及" in calls[0][0]["content"]
    assert calls[0][1]["content"] == "资料：\n\n\n问题：无资料问题"


# ---------------- 面经加载（experience_kb 不走向量检索） ----------------

def test_load_experience_maps_rows_and_tolerates_dirty_tags(db_session):
    """_load_experience 从 MySQL 读取面经，拆出 intent/tags，不带 source，脏 JSON 容错。"""
    db_session.add_all(
        [
            ExperienceItem(
                id="exp-good",
                raw_text="讲讲 Redis 持久化",
                dimension="深度",
                followup_template="追问模板",
                tags_json=json.dumps(
                    {"intent": "考察缓存", "tags": ["redis", "缓存"], "source": "redis.md"},
                    ensure_ascii=False,
                ),
            ),
            ExperienceItem(
                id="exp-dirty",
                raw_text="脏标签记录",
                dimension="正确性",
                followup_template=None,
                tags_json="{not json",
            ),
            ExperienceItem(
                id="exp-empty",
                raw_text="无标签记录",
                dimension="条理",
                followup_template="再追问",
                tags_json=None,
            ),
        ]
    )
    db_session.commit()

    records = _load_experience(db_session)

    assert len(records) == 3
    by_question = {r["question"]: r for r in records}
    good = by_question["讲讲 Redis 持久化"]
    assert good == {
        "dimension": "深度",
        "question": "讲讲 Redis 持久化",
        "intent": "考察缓存",
        "followup": "追问模板",
        "tags": ["redis", "缓存"],
    }
    dirty = by_question["脏标签记录"]
    assert dirty == {
        "dimension": "正确性",
        "question": "脏标签记录",
        "intent": "",
        "followup": "",
        "tags": [],
    }
    empty = by_question["无标签记录"]
    assert empty["intent"] == ""
    assert empty["tags"] == []
    assert empty["followup"] == "再追问"
    assert all("source" not in r for r in records)


def test_load_experience_respects_limit(db_session):
    """limit 参数限制返回条数。"""
    db_session.add_all(
        [
            ExperienceItem(
                id=f"exp-{i}",
                raw_text=f"题目{i}",
                dimension="正确性",
                tags_json="{}",
            )
            for i in range(3)
        ]
    )
    db_session.commit()

    assert len(_load_experience(db_session, limit=2)) == 2
    assert len(_load_experience(db_session)) == 3
