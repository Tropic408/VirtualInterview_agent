import httpx
import pytest
import pytest_asyncio


@pytest.fixture(autouse=True)
def _clean_database(db_cleanup):
    """API 测试统一使用独立测试库；每个用例前后清空表。"""
    yield


@pytest_asyncio.fixture
async def api_client(db_cleanup, db_session_factory, monkeypatch):
    """进程内 ASGI 测试客户端。

    - 依赖注入 get_session 覆盖为测试库会话；
    - project 路由直接导入的 SessionLocal 替换为测试库 sessionmaker；
    - raise_app_exceptions=False 让未映射异常以 500 响应返回，便于断言当前错误码。
    """
    from main import app
    from app.core.db import get_session
    from app.api import project as project_api

    monkeypatch.setattr(project_api, "SessionLocal", db_session_factory)

    def override_get_session():
        db = db_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_session] = override_get_session
    # 不关心外部依赖的用例拿到占位对象；需要时由用例用 monkeypatch 覆盖
    app.state.http_client = object()
    app.state.qdrant = None
    app.state.redis = None
    app.state.mysql_engine = None

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_session, None)
