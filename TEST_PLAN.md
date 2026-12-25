# VirtualInterview 自动化测试方案

## 1. 目标

覆盖项目上传、摘要缓存、用户画像、面试状态机、四维评分、追问、断线恢复、RAG、数据库迁移和 API 错误处理。默认测试不调用真实大模型，真实模型评测单独运行。

本方案以**代码当前行为**为准；第 14 节列出的已知缺口需先决策或改实现，不写成当前的通过条件。

## 2. 测试分层

| 层级 | 范围 | 外部依赖 |
| --- | --- | --- |
| 单元测试 | 纯函数、Schema、图节点 | 无 |
| 服务集成测试 | 数据库、状态保存、事务 | 测试 MySQL 或容器 |
| API 测试 | FastAPI 端点和错误码 | Mock LLM，测试数据库 |
| 端到端测试 | 上传项目到完成面试 | ASGI 进程内 + 测试 MySQL/Redis/Qdrant，模型 Mock |
| 模型评测 | 评分一致性和复现性 | 真实百炼 API |

工具使用 `pytest`、`pytest-asyncio`、`httpx.AsyncClient`、`unittest.mock` 和 `coverage.py`；MySQL、Redis、Qdrant 集成测试使用 Testcontainers 或独立测试容器。

### 2.1 测试前置与约定

- `tests/` 目录、`pytest.ini` 和 `requirements-dev.txt` 已建立（提交 `855f0ab`、`6234df6`）。`requirements-dev.txt` 包含 pytest（`>=8,<9`）、pytest-asyncio、pytest-cov、coverage、testcontainers[mysql]；`httpx` 沿用生产 `requirements.txt`，不重复列出。当前 `.venv` 实际安装 pytest 9.2.0，与 `requirements-dev.txt` 的 `<9` 约束不一致，安装前需统一版本约束。
- `app/core/db.py` 在 **import 时**用 `settings.mysql_dsn` 创建 engine。`tests/conftest.py` 已在导入 app 之前设置 `APP_ENV=test`、`REDIS_URL`、`QDRANT_URL`、`MYSQL_DSN`、`DASHSCOPE_API_KEY` 占位值，避免读取真实 `.env` 中的配置与凭据；每个测试使用独立测试库。
- 本机 3306、6379 已被现有 MySQL/Redis 占用。当前 conftest 的 `MYSQL_DSN` 仍写死为 `127.0.0.1:3306`（单元测试不建立连接，暂无影响）；服务/API 集成测试必须改为测试容器的随机端口和独立库名，不写死 compose 端口，不污染现有数据。
- 默认测试不调真实模型：在消费方模块替换函数引用（`app.graph.nodes.chat_json`、`app.services.project_summary.chat`、`app.services.generator.chat`），或替换 `app.services.llm._request`，或替换 `app.state.http_client` 为 `httpx.MockTransport`，注入固定响应。注意 `from app.services.llm import chat/chat_json` 是导入时的值绑定，直接 monkeypatch `app.services.llm.chat`/`chat_json` 不会影响已导入的引用。
- E2E 默认在进程内用 ASGI 传输层 + Mock 模型函数，依赖服务用测试容器独立端口。`compose.yaml` 的固定端口和 `.env` 不作为测试环境。模型 Mock 的注入方式在 conftest 中统一定义。
- 前端目前没有 `package.json`。前端单测需先新建 `package.json` 和测试工具链（Vitest + jsdom 等）；`store.js` 依赖浏览器全局对象。
- 测试只断言当前代码实际行为；已知缺口见第 14 节。

## 3. 目录结构

```text
tests/
├── conftest.py
├── unit/
│   ├── test_project_scan.py
│   ├── test_chunker.py
│   ├── test_parser.py
│   ├── test_profile.py
│   ├── test_schema.py
│   └── test_graph_nodes.py
├── service/
│   ├── test_project_service.py
│   ├── test_interview_service.py
│   ├── test_resume_service.py
│   ├── test_retriever_service.py
│   └── test_migrations.py
├── api/
│   ├── test_health.py
│   ├── test_project_api.py
│   ├── test_interview_api.py
│   ├── test_resume_api.py
│   ├── test_ingest_api.py
│   └── test_chat_api.py
├── e2e/
│   ├── test_project_to_interview.py
│   └── test_interview_recovery.py
└── fixtures/
    ├── demo_project.zip
    ├── traversal_project.zip
    ├── sample_resume.pdf
    └── sample_knowledge.md
```

当前已存在 `conftest.py` 和 `unit/` 下的 6 个测试文件；`service/`、`api/`、`e2e/`、`fixtures/` 按后续阶段创建。

## 4. 单元测试

### 4.1 项目扫描和 ZIP 安全（已实现，11 个用例）

覆盖 `app/services/project_scan.py`。

- 正常 ZIP 解压到目标目录。
- `../` 路径穿越和绝对路径条目被**跳过**（不写出目标目录），不是报错；其余合法条目照常解压。
- ZIP 条目数超过 `MAX_SCAN_FILES`（20000）时抛 `RuntimeError`。
- 单文件解压截断在 `MAX_FILE_BYTES`（1 MB），是截断不是失败；当前没有总解压大小限制。
- `IGNORED_DIRS`（`.git`、`.venv`、`node_modules` 等）、`IGNORED_EXTS`、0 字节文件和超过 `MAX_FILE_BYTES` 的文件被忽略。
- 评分排序：README > 入口文件 > 配置文件 > 文档；文件名含 `test` 扣分；`.json/.bak/.csv/.log` 和 `.gitignore` 等得 `-1` 分（排在最后，不是过滤掉；只有高分文件占满 15 个名额时才被挤出）；最终只取前 `MAX_SUMMARY_FILES`（15）个。
- `_read_deps`：`requirements.txt` 去掉注释和 `-` 开头行；`pyproject.toml` 读 PEP 621 `[project].dependencies` 和 Poetry 依赖；`package.json` 合并 `dependencies` 与 `devDependencies`；只读根目录；每项最多 40 条；损坏配置吞掉异常，返回可用结果。
- 空目录 / 空 ZIP 可以返回可用结果。
- 指纹是相对路径 + 文件大小的 sha256：路径或大小变化时变化；**仅内容变化但大小不变时指纹不变**（已知取舍，不写成失效断言）。

### 4.2 文本切块和文件解析（已实现，15 个用例）

覆盖 `chunker.py` 和 `parser.py`。

- `chunk_text(text, chunk_size=500, overlap=50)`：非法 `overlap`（不在 `[0, chunk_size)`）抛 `ValueError`。
- 空文本返回 `[]`；短文本返回单块；长短文本窗口大小和重叠正确。
- 清理阶段把 CRLF/CR 规整为 LF、全角空格转成普通空格、连续制表符替换为单个空格、压缩空行。
- 切点优先取窗口后半段的换行，再依次取 `。！？，：`。
- `parse(filename, data)` 支持 pdf/docx/md/txt；不支持的扩展名、损坏文件抛 `RuntimeError`。
- DOCX 只取非空段落；PDF 逐页抽取文本；md/txt 按 UTF-8 解码并忽略无法解码字节。
- **空 txt/md 不报错，返回空字符串**；空内容的拒绝在 API 层（resume 已拒绝，ingest 未做，见第 14 节）。

### 4.3 用户画像和结构化契约（已实现，20 个用例）

- 依赖包正确映射到技术栈（去重保序）。
- 语言/文件类型统计、目录结构和项目规模（文件数 `<20` 小、`<=80` 中、其余较大）正确。
- 非法或缺失 `evidence_json` 不导致服务崩溃；`render_profile` 输出符合预期。
- `QuestionItem` 多余字段被拒、题面和 `id` 非空、`source` 只能是 `project`/`interview_experience`。
- `QuestionBatch` 题目数量 5 到 8、题目 ID 唯一；重复 ID 抛校验错误。
- `DimensionScores` 四个维度都必须存在，分数只能是 1 到 5 的整数。
- `ScoreResult`：`question_id` 和 `comment` 非空，`on_topic` 默认 True，`evidence` 默认空列表。
- `FollowUp`：`depth` 在 1 到 3 之间，`text` 非空。
- 各模型多余字段被拒绝（`extra="forbid"`）。

### 4.4 LangGraph 节点（已实现，16 个用例）

Mock `chat_json`，验证以下状态变化。

- `plan` 写入题池（截到 `MAX_QUESTIONS=6`），并重置 cursor、已问数量、深度、低分连续计数、降级/拉回标记和结束标记。
- `ask` 选择首题和下一题；`followup/downgrade/redirect` 时调追问模型，`depth` 加 1，继承 `dimension`，写入 `parent_id`、`template_id`，`asked_count` 加 1；题池耗尽时返回结束状态。
- `score` 写入四维评分；平均分 `<= LOW_SCORE(2)` 时 `low_score_streak` 加 1，否则清零。
- `decide` 的优先级（当前实现的真实规则）：
  1. `asked_count >= MAX_QUESTIONS(6)` → `finish`，`ended=True`。
  2. 回答跑题（`on_topic == False`）→ 未用过则 `redirect` 并置 `redirect_used=True`；用过则下一题（题池耗尽则结束）。
  3. `current_depth >= max_depth(3)` → 下一题（题池耗尽则结束）。
  4. 平均分 `<= 2` → 未用过则 `downgrade` 并置 `downgrade_used=True`；用过则下一题（题池耗尽则结束）。
  5. 其余情况一律 `followup`（正常/高分继续追问加深，**不是进入下一题**；低分是**降级换角度**，不是追问）。
- 达到最大追问深度或最大题数后结束；跑题时拉回一次。
- 非法 JSON 会由 `chat_json` 重试（默认 `max_attempts=2`），重试失败抛出 `LLMError`；HTTP 错误不重试。

## 5. 服务层测试（未开始）

### 5.1 项目上传和缓存

- 首次上传执行扫描和摘要生成。
- 相同 ZIP 二次上传返回 `cached=True`，且 `build_summary` 调用次数为 0。
- 不同项目生成不同 `project_id` / 指纹。
- 模型失败或数据库提交失败时异常向上抛出，不留下已提交的项目记录（当前实现靠 `finally: db.close()` 回滚，不是显式 rollback）。
- **并发上传相同指纹当前不保证去重**（指纹只有普通索引、先查后插），属已知缺口，不作为当前通过用例。

性能测试记录 P50、P95 和最大耗时，并同时记录 `cache_hit` 和模型调用次数（建议性日志字段，非当前门禁）：`project_upload.elapsed_ms`、`project_upload.cache_hit`、`project_upload.summary_llm_called`。

### 5.2 面试会话服务

- 支持三种开场方式：`project_id`（读 Project 并生成画像写入 `profile_json`）、手写 `profile_summary`、两者都没有（空画像）。
- `project_id` 不存在抛 `LookupError`。
- 首题、回答、评分和追问正确落库；题目按 `(session_id, seq, depth)` 定位（业务 id 不落库，追问链上业务 id 可重复）；答案关联到“被回答的那道题”，不是新题。
- 状态机按 4.4 的真实规则测试：低分降级一次、跑题拉回一次、最大深度、最大题数、题池耗尽、自然结束；结束时 `status="completed"`。
- 已结束会话不能继续回答（抛 `ValueError`）；没有当前题也抛 `ValueError`。
- LLM 失败发生在持久化之前，答案、评分和 `state_json` 都不落库；数据库写入失败时事务回滚。
- `state_json` 恢复后当前题、进度和历史一致；`detail` 的 outerjoin 让未回答的当前题也出现在 history 中（answer/score 为 None）。
- **重复提交幂等当前未实现**（无幂等键或唯一约束，每次成功 answer 都会新增 Answer）。需先决策：拒绝（409）、覆盖还是允许重复；实现后再补“重复提交不产生重复答案”用例。

### 5.3 简历、笔记与 RAG

- 简历支持格式、>10 MB 返回 413、空请求体 400、空解析结果 400、数据库异常回滚并返回 500；响应 `preview` 只截前 200 字，不返回全文。
- embedding：每批 10 条、`dimensions=1024`、按返回的 `index` 排序、返回数量与输入不符抛 `RuntimeError`、空输入返回 `[]`。
- Qdrant `ensure_collection` 幂等（默认 `rag_kb`，大小 1024，COSINE）；`upsert_chunks` payload 含 `doc_id`、`chunk_id`、`text`、`source`、`chunk_index`、`section`。
- 检索：`/api/chat` 走 `rag_kb`（集合名硬编码），`top_k=5`，返回带 `score` 的命中，空结果返回 `[]`。
- **`experience_kb` 不走向量检索**：开场时 `_load_experience(limit=30)` 从 MySQL 读面经并注入 `experience_records`（`tags_json` 脏数据要容错），单独测这条加载路径。
- 生成：prompt 要求依据资料、无资料时说明、末尾用 `[编号]` 标注引用；引用编号没有后置校验，测试只验证上下文拼装和 mock 返回，不假定模型一定会标注。

## 6. API 测试（未开始）

使用 FastAPI 测试客户端并替换外部依赖。当前各模块错误映射不一致，先按**实际响应**断言：

| 端点 | 现状与断言 |
| --- | --- |
| `/health` | 200 ok / 200 degraded / 503 unhealthy；探针串行；探针异常时 `ok=False`、`latency_ms=None`、`error` 截到 120 字符 |
| `/api/project` | 成功 200 `{project_id, summary, cached}`；缺文件 422；非 ZIP `BadZipFile` → 500；模型 `LLMError` → 500（未映射）；数据库失败 → 500；路径穿越条目被静默跳过，不报错 |
| `/api/interview/start` | 成功 200 `{session_id, question, ended, progress, profile}`；`position` 空或缺失 422；项目不存在 404；`LLMError` 502 |
| `/api/interview/{id}/answer` | 成功 200 `{score, question, ended, progress}`；空 `answer` 422；会话不存在 404；已结束或没有当前题 409；`LLMError` 502 |
| `/api/interview/{id}` | 成功 200 `{session, history, current_question, progress}`；不存在 404 |
| `/api/ingest` | 没有显式异常映射：不支持的格式或解析错误 500；空文本走 `chunks=[] → embed=[] → upsert([])`（用 Mock 固定其行为）；embedding/Qdrant 失败 500 |
| `/api/chat` | 成功 200 `{answer, citations[{source, chunk_id, text 前 128 字, score 保留 4 位}]}`；无命中也可以调生成；模型或检索失败当前 500 |
| `/api/resume` | 成功 200 `{resume_id, filename, char_count, preview}`；不支持的格式、空文件、空解析结果 400；>10 MB 413；数据库异常 500 |

**注意**：统一为 502 或 4xx 的错误映射尚未实现（project、ingest、chat 会返回 500）。如果决定统一，先改实现再改断言。

## 7. 数据库迁移测试（未开始）

使用临时 MySQL（独立端口和库名）验证 Alembic，不碰本机现有数据。

- 空数据库执行 `alembic upgrade head` 成功，`alembic current` 与 head 一致。
- 旧版本数据库升级后数据仍在：`0001` 条件建表；`0002` 补 `project_id`、`state_json` 和索引；`0003` 补 `resumes` 表并把 `ix_interview_sessions_project_id` 重命名为 `ix_project_id`。
- 已存在的表、列、索引不会重复创建。
- 缺失的 `resumes` 表可以补建。
- 历史 `documents` 表不会被自动删除（`env.py` 的 `include_object` 忽略数据库独有的反射表）。
- 重复执行升级保持幂等。
- `0003` downgrade 只反向改索引名、保留 `resumes` 数据；`0001`/`0002` 的 downgrade 是空操作。
- ORM 和数据库结构没有意外差异（`documents` 被排除在外）。

## 8. 端到端场景（未开始）

### 8.1 项目到面试完成

```text
上传 ZIP → 生成摘要 → 重复上传命中缓存 → 创建面试
→ 提交回答 → 评分 → 追问/降级/换题 → 达到题数或题池上限
→ 查询详情 → 验证历史和评分完整
```

验收要求：串行上传同一指纹只保留一条项目记录；缓存命中时摘要模型不调用（并发不保证，见第 14 节）；`questions` 与 `answers` 对应；每道已回答题有四维评分；结束后回答返回 409。模型调用使用 Mock；E2E 在进程内用 ASGI 客户端 + Mock，依赖服务用测试容器独立端口。

### 8.2 模型失败恢复

开始面试后让评分模型失败，接口返回 502，会话仍保留失败前的当前题和 `state_json`；再次提交回答后应能继续，且不会产生重复历史记录（失败前没有持久化）。开场模型失败时返回 502，且不留下会话记录（整体回滚）。

## 9. 模型评测（脚本已有，测试未自动化）

`app/scripts/evaluate_scorer.py` 作为独立评测任务，执行人工分对照（`--mode human`）、模型初评分对照（`--mode repro`）和跨轮复现性评测（`--repeat N`）。统计 MAE、偏差、完全一致率、±1 分比例、分维度波动和每格不稳定数。该任务在 Prompt 变化时运行，不放入每次提交的快速回归。

脚本当前**只打印到控制台，不落盘**（代码注释已注明待加 `eval_reports`）。若要求保留最近一次结果，需先实现写文件（如 JSON/报告），再纳入第 13 节门禁。

默认测试使用固定 Mock，避免 API 费用、网络波动和模型随机性。

## 10. 前端测试（未开始）

前端当前没有 `package.json` 和测试工具链，需要先新建（Vitest + jsdom 或等价工具）。第一阶段测试 `api.js` 和 `store.js`：请求参数、超时、错误转换（`ApiError` 的 http/network/timeout/abort 类型）、本地面试/项目/会话缓存、草稿恢复、进度计算（stub 浏览器全局对象）。第二阶段使用 Playwright 覆盖健康检查、项目上传、缓存提示、创建面试、提交回答、评分显示、断线恢复、知识库问答和简历上传。

## 11. 执行命令

前提：安装测试依赖（`pip install -r requirements-dev.txt`，已建），并在导入 app 前设置测试环境变量（`tests/conftest.py` 已处理）。当前仅 `pytest tests/unit -q` 可运行，服务/API 目录待后续阶段创建。

```bash
pytest tests/unit -q
pytest tests/unit tests/service tests/api -q
pytest tests -q --cov=app --cov-report=term-missing
python -m app.scripts.evaluate_scorer --mode human
python -m app.scripts.evaluate_scorer --mode repro --repeat 3
```

## 12. 阶段验收标准

### 第一阶段（已完成）

测试脚手架、测试依赖和单元测试已落地：`tests/conftest.py`、`pytest.ini`、`requirements-dev.txt`，以及项目扫描、ZIP 安全、切块、解析、画像、Schema、LangGraph 节点与 LLM 重试共 62 个用例，超过原定 30 到 40 个目标。`pytest tests/unit -q` 全部通过。

### 第二阶段（未开始）

完成面试服务、事务、API 错误码、会话恢复、简历、RAG 和面经加载测试；整体覆盖率目标 75% 以上，核心服务模块（`app/services`、`app/graph`）达到 85% 以上。用例数在现有 62 个基础上按服务/API 实际覆盖面补齐（原“累计 60 到 80”已低于现状，不再适用）。

### 第三阶段（未开始）

完成 Docker、Alembic、完整面试流程、异常恢复、缓存性能和前端关键页面测试，目标增加 10 到 15 条集成或端到端用例。

## 13. CI 门禁

- Python 语法检查通过（如 `compileall`）。
- 单元测试和 API 测试全部通过。
- 整体覆盖率不低于 75%，核心业务模块不低于 85%。
- 缓存命中时摘要模型调用次数为 0。
- 面试状态机主流程通过（按第 4.4 节实际规则）。
- Alembic 能在空数据库成功升级。
- 真实模型评测单独保留最近一次结果——**待评测脚本支持落盘后启用**；当前由人工运行并记录控制台输出。

## 14. 已知实现缺口（写用例前需决策，不纳入当前通过条件）

1. `answers`、`questions` 没有幂等键或唯一约束：重复提交会新增 Answer。需决定拒绝（409）、覆盖还是允许。
2. `Project.fingerprint` 只有普通索引：并发上传相同指纹可能创建重复项目。需加唯一约束或冲突处理。
3. 错误映射不统一：`project`、`ingest`、`chat` 没有捕获 `LLMError`、`BadZipFile` 等，会返回 500。是否统一为 502/4xx 待定。
4. `ingest` 对空文本和空 chunks 没有校验，embedding 空列表后仍调用 upsert。需补拒绝逻辑或明确行为。
5. `evaluate_scorer.py` 不保存结果，需增加落盘。
6. 仓库已具备 `tests/`、`requirements-dev.txt`、pytest 配置；仍缺前端 `package.json` 和测试工具链，由前端测试阶段补。
7. 指纹只包含相对路径和文件大小，内容变化但大小不变时不会失效（已知取舍）。
8. `parser` 对空 txt/md 返回空字符串；resume 已在 API 层拒绝，ingest 未拒绝。

## 15. 当前实现进度

| 计划章节 | 状态 | 用例数 / 说明 |
| --- | --- | --- |
| 4.1 项目扫描和 ZIP 安全 | 已完成 | `tests/unit/test_project_scan.py`，11 |
| 4.2 文本切块和文件解析 | 已完成 | `test_chunker.py` 9 + `test_parser.py` 6，共 15 |
| 4.3 用户画像和结构化契约 | 已完成 | `test_profile.py` 12 + `test_schema.py` 8，共 20 |
| 4.4 LangGraph 节点 | 已完成 | `test_graph_nodes.py`，16（含 `chat_json` 重试与错误处理 4） |
| 5 服务层测试 | 未开始 | 待建 `tests/service/` 与测试容器 |
| 6 API 测试 | 未开始 | 待建 `tests/api/` |
| 7 数据库迁移测试 | 未开始 | 待建 `tests/service/test_migrations.py` |
| 8 端到端场景 | 未开始 | 待建 `tests/e2e/` |
| 9 模型评测 | 脚本已有，未自动化 | `app/scripts/evaluate_scorer.py` 可人工运行，不落盘 |
| 10 前端测试 | 未开始 | 尚无 `package.json` 和测试工具链 |
| 11 执行命令 | 部分可用 | `pytest tests/unit -q` 通过；服务/API 命令因目录未建暂不可运行 |
| 12 第一阶段验收 | 已完成 | 62 个单元用例全部通过 |
| 12 第二、三阶段 | 未开始 | — |
| 13 CI 门禁 | 未配置 | 仓库暂无 CI 配置文件，目前仅手动运行 |
