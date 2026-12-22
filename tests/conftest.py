import os
import zipfile

import pytest

# 在导入任何 app 模块之前设置测试环境变量：单元测试不连接真实依赖，
# 这里只填满足 Settings 必填校验的占位值，避免读取真实 .env 中的配置与凭据
os.environ["APP_ENV"] = "test"
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/15"
os.environ["QDRANT_URL"] = "http://127.0.0.1:6333"
os.environ["MYSQL_DSN"] = (
    "mysql+pymysql://test:test@127.0.0.1:3306/virtualinterview_test?charset=utf8mb4"
)
os.environ["DASHSCOPE_API_KEY"] = "sk-test-key"


@pytest.fixture
def make_zip(tmp_path):
    """把 {归档内路径: 内容} 打包成临时 ZIP，返回路径。"""
    def _make(files: dict[str, bytes | str], name: str = "sample.zip"):
        path = tmp_path / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            for arcname, content in files.items():
                if isinstance(content, str):
                    content = content.encode("utf-8")
                zf.writestr(arcname, content)
        return path

    return _make
