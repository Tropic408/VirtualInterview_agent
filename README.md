# VirtualInterview

一个基于 LangGraph 的 AI 面试系统（一期）：上传项目源码 → 生成项目摘要与用户画像 → 出题官按维度提问并追问 → 打分官按四维打分 → 会话可断线恢复。

## 一期做什么、不做什么

**做**

- 项目上传：zip 解压 → 扫描（目录树 / 文件类型 / 依赖清单）→ 摘要 + 确定性证据入库，同一份项目重复上传走指纹幂等
- 用户画像：从项目摘要与证据推导技术栈、语言分布、规模、结构，拼成 prompt 里的画像段
- 多轮问答：LangGraph 编排 plan（出题）→ ask → answer（打分）→ 追问 / 下一题 / 结束
- 四维打分：正确性、深度、条理、表达，分项给分不给总分
- 面经库：15 条结构化面经整批注入出题 prompt
- 断线恢复：每轮把 state 快照写回 `interview_sessions.state_json`
- 打分评测脚本：与人工分 / 模型初评分对照，可测复现性

**不做（二期）**

简历评判链路、岗位×维度×深度的标签体系、ES 混合检索。

## 架构

```
app/api/            请求层：参数校验、错误码映射，不写业务
app/graph/          LangGraph 编排层：state 定义、节点、prompt 模板
app/services/       服务层：LLM 调用、扫描、摘要、向量化、检索、评分
app/core/           配置（Settings）与数据库连接
app/scripts/        一次性脚本：打分评测、面经导入、旧库迁移入口
Schema/             Agent 输入输出的 Pydantic 模型（结构化契约）
app/models/         SQLAlchemy 模型（MySQL）
migrations/         Alembic 迁移脚本（versions/ 下按 revision 顺序执行）
compose.yaml        本地依赖编排：MySQL / Redis / Qdrant / API
Dockerfile          API 镜像（python:3.13-slim）
frontend/           静态前端（零构建，API 挂在 /ui 下）
source/             项目文档、评分测试集、面经语料
```

一次面试的数据流：

1. `POST /api/interview/start` → `plan` 节点（画像 + 面经 → 题池）→ `ask` 节点出第一题
2. `POST /api/interview/{id}/answer` → `score` 节点（四维打分）→ 决定追问、下一题或结束
3. `GET /api/interview/{id}` → 从快照恢复历史、当前题与进度

外部依赖只在 `main.py` 的 lifespan 里建一次，挂到 `app.state`，`/health` 复用同一批连接。

## 技术栈

| 用途 | 选型 |
| --- | --- |
| Web | FastAPI 0.162 |
| 编排 | LangGraph 1.2 |
| 持久化 | MySQL + SQLAlchemy 2.1（`rag_db`） |
| 向量库 | Qdrant 1.20（集合 `rag_kb` / `experience_kb`） |
| 缓存 | Redis 8 |
| 模型 | 阿里云百炼（DashScope OpenAI 兼容端点，默认 `qwen-plus` / `text-embedding-v4`） |

依赖已固化在 `requirements.txt`（直接依赖钉死版本）：

```bash
pip install -r requirements.txt
```

## 环境变量

完整清单见 `.env.example`，复制为 `.env` 后填写：

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `MYSQL_DSN` | 是 | — | `mysql+pymysql://user:pass@host:3306/rag_db?charset=utf8mb4` |
| `REDIS_URL` | 是 | — | `redis://host:6379/0`；有密码写成 `redis://:pass@host:6379/0` |
| `DASHSCOPE_API_KEY` | 是 | — | 阿里云百炼 API Key |
| `QDRANT_URL` | 否 | `http://localhost:6333` | Qdrant HTTP 端点 |
| `LLM_BASE_URL` | 否 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 必须用 OpenAI 兼容端点，不是原生 DashScope |
| `LLM_MODEL` | 否 | `qwen-plus` | 出题与打分用的模型 |
| `EMBEDDING_MODEL` | 否 | `text-embedding-v4` | 嵌入模型（1024 维，与集合维度一致） |
| `RERANK_MODEL` | 否 | `gte-rerank-v2` | 重排模型 |
| `LOG_LEVEL` | 否 | `INFO` | DEBUG / INFO / WARNING / ERROR |
| `APP_ENV` | 否 | `dev` | 运行环境标识 |

`docker compose` 会把 `MYSQL_DSN`、`REDIS_URL`、`QDRANT_URL` 覆盖成容器内服务名（`mysql` / `redis` / `qdrant`），所以 `.env` 里填 `localhost` 也不会影响容器内互通；同一份 `.env` 可以既跑容器又跑本机直连。

## 前端

`frontend/` 是零构建的静态页面（原生 ES Module + CSS，不引框架、不依赖 CDN），由 API 直接挂在 `/ui` 下——同源调用，不需要配 CORS。

- 后端起好后打开 `http://127.0.0.1:8000/ui/`
- 也可以单独起静态服务：`python -m http.server 8765 --directory frontend`，再在页面左下角「连接设置」里把后端地址改成 `http://127.0.0.1:8000`（`main.py` 里为此加了一条只放行本机回环地址的 CORS）
- 打开 `.../?mock=1` 进入演示模式：不连后端也能把整条流程走一遍，字段与状态机照着真实接口实现，但题目与分数是内置模拟的

页面覆盖全部端点：项目上传、知识库问答、面试开场 / 作答 / 断线恢复、简历存档、依赖探针。历史会话与项目 id 记在浏览器 localStorage 里（后端没有列表端点），换浏览器时凭 `session_id` 手动恢复。

## 本地部署

需要 Docker Compose 和阿里云百炼 API Key。首次启动会构建 API 容器、启动 MySQL / Redis / Qdrant，并在 API 启动前执行数据库迁移。

1. 复制环境变量模板并填入 `DASHSCOPE_API_KEY`：

   ```bash
   cp .env.example .env
   ```

2. 启动整套服务：

   ```bash
   docker compose up --build
   ```

3. 打开 `http://127.0.0.1:8000/docs`，查看 `http://127.0.0.1:8000/health` 的依赖探针。

Compose 使用本地演示凭据，端口会映射到宿主机。只用于本机开发，不要将这些凭据用于共享或生产环境。数据库、Redis 和 Qdrant 数据保存在 Compose 命名卷中。停止服务用 `docker compose down`，要连数据一起清除时才使用 `docker compose down -v`。

如果想在本机运行 Python API（需要 Python 3.12+，API 镜像基于 3.13），也可以只用 Compose 启动依赖服务：

```bash
docker compose up -d mysql redis qdrant
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn main:app --reload
```

本机 API 使用 `.env.example` 中的 `localhost` 连接配置。迁移必须先于 API 启动完成。

## 数据库迁移

数据库结构由 Alembic 版本化管理。应用启动不再自动调用 `create_all`，避免多个 API 副本同时改表，也避免应用代码静默改变数据库结构。

```bash
# 查看当前版本
alembic current

# 将数据库升级到项目当前版本
alembic upgrade head

# 查看迁移历史
alembic history

# 创建后续迁移草稿，再检查并手工修订生成的文件
alembic revision --autogenerate -m "describe schema change"
```

新数据库执行 `alembic upgrade head` 会创建缺少的表并记录版本。之前由 `create_all` 和 `app/scripts/migrate_m1.py` 初始化的数据库，也执行同一条命令即可接入迁移历史；现有表和数据会保留，缺失的会话列会由迁移补齐。请在迁移前备份重要数据。未来新增或修改字段时，应提交新的迁移文件，并在部署 API 前运行 `alembic upgrade head`。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/project` | 上传项目 zip，返回 `project_id` + 摘要（指纹幂等） |
| POST | `/api/ingest` | 上传 pdf/docx/md/txt，切块 + 向量化写入 `rag_kb` |
| POST | `/api/chat` | 检索 `rag_kb` 后生成回答，返回 `answer` + `citations` |
| POST | `/api/interview/start` | 开一场面试，返回第一题 |
| POST | `/api/interview/{id}/answer` | 提交一轮回答，返回四维分数与下一题 |
| GET | `/api/interview/{id}` | 断线恢复：历史、当前题、进度 |
| POST | `/api/resume` | 上传简历，只存原文文本（二期做简历评判用） |
| GET | `/health` | 四探针健康检查：全通 200 / 部分通 200 / 全挂 503 |
| GET | `/` | 服务信息：服务名、版本、写入的两个集合名（不探测依赖） |

## 一次完整流程

```bash
# 1. 上传项目（zip），拿到 project_id
curl -F "file=@project.zip" http://127.0.0.1:8000/api/project

# 2. 开始面试：给了 project_id 就用项目摘要生成画像
curl -X POST http://127.0.0.1:8000/api/interview/start \
     -H "Content-Type: application/json" \
     -d '{"position":"后端开发（RAG / LLM 应用）","project_id":"<上一步的 id>"}'

# 3. 回答，拿回四维分数与下一题
curl -X POST http://127.0.0.1:8000/api/interview/<session_id>/answer \
     -H "Content-Type: application/json" \
     -d '{"answer":"..."}'

# 4. 断线后恢复
curl http://127.0.0.1:8000/api/interview/<session_id>
```

## 打分评测

测试集在 `source/评分测试集_v1.md`：8 道题 × 3 档回答，每条用例带四维的「模型初评分」与「人工分」。

```bash
# 与人工分对照
python -m app.scripts.evaluate_scorer --mode human

# 与模型初评分对照，重复 3 轮看复现性（同一 prompt 多次跑的分差）
python -m app.scripts.evaluate_scorer --mode repro --repeat 3

# 只跑前 3 条，调试用
python -m app.scripts.evaluate_scorer --limit 3
```

输出四维的 MAE、偏差（模型 − 参考）、完全一致率、±1 内比例，以及误差最大的用例和跨轮波动。

## 已知限制

- 面经是**整批**注入 prompt（15 条约 1.1K token），没有按维度检索挑选
- `rag_kb` 检索只服务于 `/api/chat` 这个示例端点，尚未接入面试流程
- 没有自动化测试；改动靠评测脚本和手工 e2e 验证
- `requirements.txt` 只钉直接依赖，传递依赖交给 pip 解析，换机器重装可能出现小版本漂移
- 简历只存不用，简历评判在二期
