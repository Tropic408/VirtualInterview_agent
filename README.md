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

简历评判链路、Vue 前端、岗位×维度×深度的标签体系、ES 混合检索。

## 架构

```
app/api/            请求层：参数校验、错误码映射，不写业务
app/graph/          LangGraph 编排层：state 定义、节点、prompt 模板
app/services/       服务层：LLM 调用、扫描、摘要、向量化、检索、评分
Schema/             Agent 输入输出的 Pydantic 模型（结构化契约）
app/models/         SQLAlchemy 模型（MySQL）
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

依赖目前没有固化成 `requirements.txt`，按当前环境实测版本可直接装：

```bash
pip install fastapi "uvicorn[standard]" sqlalchemy pymysql redis qdrant-client \
            httpx pydantic pydantic-settings langgraph langchain-core \
            pypdf python-docx
```

## 快速开始

1. 准备外部服务：MySQL（库名 `rag_db`）、Qdrant、Redis
2. 复制 `.env.example` 为 `.env`，填三个必填项：`MYSQL_DSN`、`REDIS_URL`、`DASHSCOPE_API_KEY`
3. 启动：

   ```bash
   uvicorn main:app --reload
   ```

   首次启动会 `create_all` 建表，无需手工执行 DDL。
4. 打开 `http://127.0.0.1:8000/docs` 调试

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
- 简历只存不用，简历评判在二期
