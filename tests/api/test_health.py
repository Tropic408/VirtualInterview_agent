"""健康检查端点测试（计划第 6 节 /health）。

覆盖四种探针结果组合（200 ok / 200 degraded / 503 unhealthy）、探针串行执行，
以及探针异常时 ok=False、latency_ms=None、error 截到 120 字符。
"""
from types import SimpleNamespace

from app.api.routes import health
from main import app


def _install_probes(
    monkeypatch,
    *,
    redis_error=None,
    qdrant_error=None,
    mysql_error=None,
    model_error=None,
):
    order = []

    class FakeRedis:
        async def ping(self):
            order.append("redis")
            if redis_error is not None:
                raise redis_error
            return True

    class FakeQdrant:
        async def get_collections(self):
            order.append("qdrant")
            if qdrant_error is not None:
                raise qdrant_error
            return SimpleNamespace(collections=[])

    def fake_mysql_ping(engine):
        order.append("mysql")
        if mysql_error is not None:
            raise mysql_error

    async def fake_model_ping(http, base_url, api_key, model_name):
        order.append("model")
        if model_error is not None:
            raise model_error

    monkeypatch.setattr(app.state, "redis", FakeRedis())
    monkeypatch.setattr(app.state, "qdrant", FakeQdrant())
    monkeypatch.setattr(app.state, "mysql_engine", object())
    monkeypatch.setattr(app.state, "http_client", object())
    monkeypatch.setattr(health, "_mysql_ping", fake_mysql_ping)
    monkeypatch.setattr(health, "_model_ping", fake_model_ping)
    return order


async def test_health_all_ok_returns_200_ok_and_probes_serially(api_client, monkeypatch):
    """四个探针全通返回 200 ok，并按 redis → qdrant → mysql → model 顺序串行。"""
    order = _install_probes(monkeypatch)

    resp = await api_client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert set(body["checks"]) == {"redis", "qdrant", "mysql", "model"}
    for check in body["checks"].values():
        assert check["ok"] is True
        assert check["latency_ms"] is not None
        assert check["latency_ms"] >= 0
        assert "error" not in check
    assert order == ["redis", "qdrant", "mysql", "model"]
    assert isinstance(body["timestamp"], str) and "T" in body["timestamp"]


async def test_health_partial_failure_returns_200_degraded(api_client, monkeypatch):
    """部分探针失败返回 200 degraded，失败探针 ok=False、latency_ms=None。"""
    _install_probes(monkeypatch, redis_error=RuntimeError("redis down"))

    resp = await api_client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["redis"] == {
        "ok": False,
        "latency_ms": None,
        "error": "redis down",
    }
    for name in ("qdrant", "mysql", "model"):
        assert body["checks"][name]["ok"] is True


async def test_health_all_fail_returns_503_unhealthy(api_client, monkeypatch):
    """四个探针全挂返回 503 unhealthy。"""
    _install_probes(
        monkeypatch,
        redis_error=RuntimeError("redis down"),
        qdrant_error=RuntimeError("qdrant down"),
        mysql_error=RuntimeError("mysql down"),
        model_error=RuntimeError("model down"),
    )

    resp = await api_client.get("/health")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "unhealthy"
    assert set(body["checks"]) == {"redis", "qdrant", "mysql", "model"}
    for check in body["checks"].values():
        assert check["ok"] is False
        assert check["latency_ms"] is None


async def test_health_probe_error_is_truncated_to_120_chars(api_client, monkeypatch):
    """探针异常信息截断到 120 字符。"""
    long_message = "x" * 200
    _install_probes(monkeypatch, model_error=RuntimeError(long_message))

    resp = await api_client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    model = body["checks"]["model"]
    assert model["ok"] is False
    assert model["latency_ms"] is None
    assert model["error"] == "x" * 120
    assert len(model["error"]) == 120
