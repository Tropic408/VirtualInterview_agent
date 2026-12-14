from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from qdrant_client import AsyncQdrantClient
import redis.asyncio as aioredis

from app.api.routes import health
from app.api.chat import router as chat_router
from app.api.ingest import router as ingest_router
from app.api.project import router as project_router
from app.api.interview import router as interview_router
from app.api.resume import router as resume_router

from app.core.config import settings
from app.core.db import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 各依赖连接只建一次，注入 app.state，/health 复用（不每次新建）
    app.state.redis = aioredis.from_url(
        settings.redis_url, socket_timeout=2, decode_responses=True
    )
    app.state.qdrant = AsyncQdrantClient(url=settings.qdrant_url, timeout=2)
    app.state.http_client = httpx.AsyncClient(timeout=httpx.Timeout(2.0))
    app.state.mysql_engine = engine
    yield

    # 关闭：每个 client 用各自的异步关闭方法
    await app.state.redis.aclose()
    await app.state.qdrant.close()
    await app.state.http_client.aclose()
    app.state.mysql_engine.dispose()

app = FastAPI(title="VirtualInterview API", lifespan=lifespan)

# 前端是纯静态文件（frontend/），挂在 /ui 下与 API 同源：
# 同源就不需要 CORS，浏览器直接打开 http://127.0.0.1:8000/ui/ 即可。
# 下面的 CORS 只为「前端单独起在别的端口」的开发方式兜底，只放行本机回环地址。
FRONTEND_DIR = Path(__file__).parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="ui")

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 集合名目前散在各调用处（ingest.py 的 "rag_kb"、indexer.ensure_collection 的默认值、
# import_interview_experience.py 的两个常量），没有集中配置；这里列的是服务实际写入的两个。
# 改集合名时这几处要一起改。
APP_VERSION = "1.0.0"
COLLECTIONS = ("rag_kb", "experience_kb")


@app.get("/")
async def root():
    """服务信息。只报静态事实，不探测依赖——探活是 /health 的职责。"""
    return {
        "service": app.title,
        "version": APP_VERSION,
        "collections": list(COLLECTIONS),
    }


app.include_router(health.router)
app.include_router(chat_router)
app.include_router(ingest_router)
app.include_router(project_router)
app.include_router(interview_router)
app.include_router(resume_router)
