"""POST /api/chat 接口测试（计划第 6 节）。

通过 httpx.MockTransport 模拟百炼 embedding / chat 接口，用内存假 Qdrant 验证：
成功返回 answer + citations（text 截 128 字、score 保留 4 位）、检索走 rag_kb + top_k=5、
无命中仍调用生成、模型或检索失败当前返回 500。
"""
import json
from types import SimpleNamespace

import httpx
from main import app


class _FakeQdrant:
    def __init__(self, points=None, error=None):
        self.points = points or []
        self.error = error
        self.calls = []

    async def query_points(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(points=list(self.points))


def _make_http(recorded, *, answer="回答[1]", chat_status=200, embed_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        recorded.append((request.url.path, payload))
        if request.url.path.endswith("/embeddings"):
            if embed_status != 200:
                return httpx.Response(embed_status, json={"error": "embed failed"})
            return httpx.Response(
                200,
                json={"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]},
            )
        if request.url.path.endswith("/chat/completions"):
            if chat_status != 200:
                return httpx.Response(chat_status, json={"error": "llm failed"})
            return httpx.Response(
                200, json={"choices": [{"message": {"content": answer}}]}
            )
        return httpx.Response(404)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _point(score, payload):
    return SimpleNamespace(score=score, payload=payload)


async def test_chat_success_returns_answer_and_citations(
    api_client, monkeypatch
):
    """成功路径：检索 rag_kb（top_k=5），citations 截断文本并保留 4 位分数。"""
    p1 = _point(
        0.1234567,
        {
            "doc_id": "d1",
            "chunk_id": "d1-0",
            "text": "甲" * 200,
            "source": "kb.md",
            "chunk_index": 0,
            "section": "",
        },
    )
    p2 = _point(
        0.5,
        {
            "doc_id": "d2",
            "chunk_id": "d2-0",
            "text": "乙" * 10,
            "source": "faq.md",
            "chunk_index": 0,
            "section": "FAQ",
        },
    )
    qdrant = _FakeQdrant(points=[p1, p2])
    recorded = []
    http_client = _make_http(recorded, answer="回答[1]")
    try:
        monkeypatch.setattr(app.state, "http_client", http_client)
        monkeypatch.setattr(app.state, "qdrant", qdrant)
        resp = await api_client.post(
            "/api/chat", json={"question": "什么是 RAG？"}
        )
    finally:
        await http_client.aclose()

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"answer", "citations"}
    assert body["answer"] == "回答[1]"
    assert body["citations"] == [
        {
            "source": "kb.md",
            "chunk_id": "d1-0",
            "text": "甲" * 128,
            "score": 0.1235,
        },
        {
            "source": "faq.md",
            "chunk_id": "d2-0",
            "text": "乙" * 10,
            "score": 0.5,
        },
    ]

    assert qdrant.calls == [
        {
            "collection_name": "rag_kb",
            "query": [0.1, 0.2, 0.3],
            "limit": 5,
            "with_payload": True,
        }
    ]
    assert len(recorded) == 2
    assert recorded[0][0].endswith("/embeddings")
    assert recorded[0][1]["input"] == ["什么是 RAG？"]
    assert recorded[0][1]["dimensions"] == 1024
    assert recorded[1][0].endswith("/chat/completions")
    messages = recorded[1][1]["messages"]
    system = messages[0]["content"]
    user = messages[1]["content"]
    assert "资料中未提及" in system
    assert "问题：什么是 RAG？" in user
    assert "[1]" + "甲" * 200 in user
    assert "[2]" + "乙" * 10 in user


async def test_chat_with_no_hits_still_generates_answer(api_client, monkeypatch):
    """检索无命中时 citations 为 []，仍调用生成模型并返回回答。"""
    qdrant = _FakeQdrant(points=[])
    recorded = []
    http_client = _make_http(recorded, answer="资料中未提及")
    try:
        monkeypatch.setattr(app.state, "http_client", http_client)
        monkeypatch.setattr(app.state, "qdrant", qdrant)
        resp = await api_client.post(
            "/api/chat", json={"question": "未知问题"}
        )
    finally:
        await http_client.aclose()

    assert resp.status_code == 200
    body = resp.json()
    assert body == {"answer": "资料中未提及", "citations": []}
    assert qdrant.calls[0]["collection_name"] == "rag_kb"
    assert qdrant.calls[0]["limit"] == 5
    assert len(recorded) == 2
    assert recorded[1][0].endswith("/chat/completions")
    messages = recorded[1][1]["messages"]
    assert "资料中未提及" in messages[0]["content"]
    assert "问题：未知问题" in messages[1]["content"]


async def test_chat_llm_failure_returns_500(api_client, monkeypatch):
    """生成模型失败（HTTP 500 → LLMError）当前未映射，返回 500。"""
    qdrant = _FakeQdrant(
        points=[_point(0.9, {"chunk_id": "c1", "text": "内容", "source": "kb.md"})]
    )
    recorded = []
    http_client = _make_http(recorded, chat_status=500)
    try:
        monkeypatch.setattr(app.state, "http_client", http_client)
        monkeypatch.setattr(app.state, "qdrant", qdrant)
        resp = await api_client.post(
            "/api/chat", json={"question": "问题"}
        )
    finally:
        await http_client.aclose()

    assert resp.status_code == 500
    assert len(recorded) == 2
    assert recorded[1][0].endswith("/chat/completions")


async def test_chat_retrieval_failure_returns_500(api_client, monkeypatch):
    """向量检索失败当前未映射，返回 500，且不会继续调用生成模型。"""
    qdrant = _FakeQdrant(error=RuntimeError("qdrant down"))
    recorded = []
    http_client = _make_http(recorded)
    try:
        monkeypatch.setattr(app.state, "http_client", http_client)
        monkeypatch.setattr(app.state, "qdrant", qdrant)
        resp = await api_client.post(
            "/api/chat", json={"question": "问题"}
        )
    finally:
        await http_client.aclose()

    assert resp.status_code == 500
    assert len(recorded) == 1
    assert recorded[0][0].endswith("/embeddings")
    assert len(qdrant.calls) == 1


async def test_chat_missing_question_returns_422(api_client):
    """缺少 question 字段返回 422。"""
    resp = await api_client.post("/api/chat", json={})

    assert resp.status_code == 422
