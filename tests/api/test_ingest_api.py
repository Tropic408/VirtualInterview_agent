"""POST /api/ingest 接口测试（计划第 6 节）。

按当前实现断言：不支持的格式/解析错误/embedding 或 Qdrant 失败均返回 500；
空文本走 chunks=[] → embed=[] → upsert([]) 的当前行为（已知缺口，用 Mock 固定）。
"""
import uuid

import pytest

from app.api import ingest as ingest_api
from app.services.chunker import chunk_text
from main import app


def _install_ingest_mocks(
    monkeypatch,
    *,
    embed_error=None,
    ensure_error=None,
    upsert_error=None,
):
    records = {
        "embed": [],
        "ensure": [],
        "upsert": [],
    }

    async def fake_embed(texts, *, client):
        records["embed"].append((list(texts), client))
        if embed_error is not None:
            raise embed_error
        return [[float(i)] for i, _ in enumerate(texts)]

    async def fake_ensure(qdrant, name="rag_kb"):
        records["ensure"].append((qdrant, name))
        if ensure_error is not None:
            raise ensure_error

    async def fake_upsert(qdrant, doc_id, source, chunks, vectors, name="rag_kb"):
        records["upsert"].append(
            {
                "qdrant": qdrant,
                "doc_id": doc_id,
                "source": source,
                "chunks": list(chunks),
                "vectors": [list(v) for v in vectors],
                "name": name,
            }
        )
        if upsert_error is not None:
            raise upsert_error

    http_sentinel = object()
    qdrant_sentinel = object()
    monkeypatch.setattr(app.state, "http_client", http_sentinel)
    monkeypatch.setattr(app.state, "qdrant", qdrant_sentinel)
    monkeypatch.setattr(ingest_api, "embed_texts", fake_embed)
    monkeypatch.setattr(ingest_api, "ensure_collection", fake_ensure)
    monkeypatch.setattr(ingest_api, "upsert_chunks", fake_upsert)
    return records, http_sentinel, qdrant_sentinel


async def test_ingest_success_chunks_embeds_and_upserts(api_client, monkeypatch):
    """成功路径：解析 → 切块 → embedding → ensure_collection → upsert，返回 doc_id。"""
    content = "知识点：" + "内容" * 300
    expected_chunks = chunk_text(content, 500, 50)
    assert len(expected_chunks) > 1
    records, http_sentinel, qdrant_sentinel = _install_ingest_mocks(monkeypatch)

    resp = await api_client.post(
        "/api/ingest",
        files={"file": ("notes.md", content.encode("utf-8"), "text/markdown")},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"doc_id", "chunks_count", "status"}
    uuid.UUID(body["doc_id"])
    assert body["chunks_count"] == len(expected_chunks)
    assert body["status"] == "ok"

    assert records["embed"] == [(expected_chunks, http_sentinel)]
    assert records["ensure"] == [(qdrant_sentinel, "rag_kb")]
    assert len(records["upsert"]) == 1
    upsert = records["upsert"][0]
    assert upsert["qdrant"] is qdrant_sentinel
    assert upsert["doc_id"] == body["doc_id"]
    assert upsert["source"] == "notes.md"
    assert upsert["chunks"] == expected_chunks
    assert upsert["vectors"] == [[float(i)] for i in range(len(expected_chunks))]
    assert upsert["name"] == "rag_kb"


async def test_ingest_empty_text_calls_embed_and_upsert_with_empty(
    api_client, monkeypatch
):
    """空文本当前不拒绝：chunks=[] → embed([]) → upsert([]) 仍返回 200。"""
    records, http_sentinel, qdrant_sentinel = _install_ingest_mocks(monkeypatch)

    resp = await api_client.post(
        "/api/ingest", files={"file": ("empty.txt", b"", "text/plain")}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["chunks_count"] == 0
    assert body["status"] == "ok"
    assert records["embed"] == [([], http_sentinel)]
    assert records["ensure"] == [(qdrant_sentinel, "rag_kb")]
    assert len(records["upsert"]) == 1
    assert records["upsert"][0]["chunks"] == []
    assert records["upsert"][0]["vectors"] == []


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("a.exe", b"x"),
        ("bad.pdf", b"not a pdf"),
    ],
)
async def test_ingest_unsupported_or_corrupt_file_returns_500(
    api_client, monkeypatch, filename, data
):
    """不支持的格式或解析错误当前未映射，返回 500，且不继续 embedding/upsert。"""
    records, _, _ = _install_ingest_mocks(monkeypatch)

    resp = await api_client.post(
        "/api/ingest",
        files={"file": (filename, data, "application/octet-stream")},
    )

    assert resp.status_code == 500
    assert records["embed"] == []
    assert records["ensure"] == []
    assert records["upsert"] == []


async def test_ingest_embedding_failure_returns_500(api_client, monkeypatch):
    """embedding 失败返回 500，不调用 Qdrant。"""
    records, _, _ = _install_ingest_mocks(
        monkeypatch, embed_error=RuntimeError("embedding down")
    )

    resp = await api_client.post(
        "/api/ingest",
        files={"file": ("notes.md", "内容".encode("utf-8"), "text/markdown")},
    )

    assert resp.status_code == 500
    assert len(records["embed"]) == 1
    assert records["ensure"] == []
    assert records["upsert"] == []


@pytest.mark.parametrize("fail_at", ["ensure", "upsert"])
async def test_ingest_qdrant_failure_returns_500(api_client, monkeypatch, fail_at):
    """Qdrant 建集合或写入失败返回 500。"""
    if fail_at == "ensure":
        records, _, _ = _install_ingest_mocks(
            monkeypatch, ensure_error=RuntimeError("qdrant ensure down")
        )
    else:
        records, _, _ = _install_ingest_mocks(
            monkeypatch, upsert_error=RuntimeError("qdrant upsert down")
        )

    resp = await api_client.post(
        "/api/ingest",
        files={"file": ("notes.md", "内容".encode("utf-8"), "text/markdown")},
    )

    assert resp.status_code == 500
    assert len(records["embed"]) == 1
    assert len(records["ensure"]) == 1
    if fail_at == "ensure":
        assert records["upsert"] == []
    else:
        assert len(records["upsert"]) == 1
