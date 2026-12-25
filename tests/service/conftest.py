import pytest


@pytest.fixture(autouse=True)
def _clean_database(db_cleanup):
    """服务层测试统一依赖测试数据库；每个用例前后清空表。"""
    yield
