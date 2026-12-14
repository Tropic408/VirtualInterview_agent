/**
 * 演示模式：在没有后端（MySQL / Redis / Qdrant / 百炼 Key）时顶替真实接口。
 *
 * 严格照着后端契约返回，字段名与语义都不改：
 *   start / answer 返回 {question, ended, progress}，start 额外带 profile
 *   detail 返回 {session, history, current_question, progress}，history 里的 score 只有四维 + comment
 * 状态机也复用后端同一套阈值（MAX_QUESTIONS=6、MAX_DEPTH=3、LOW_SCORE=2）。
 */
import { sleep } from './dom.js';

const MAX_DEPTH = 3;
const MAX_QUESTIONS = 6;
const LOW_SCORE = 2;
const DIMENSIONS = ['正确性', '深度', '条理', '表达'];
const MOCK_KEY = 'vi.mock.sessions.v1';

/* ---------- 题池 ---------- */
const POOL = [
  {
    dimension: '正确性', source: 'project',
    text: '你的检索链路里，query 改写和向量检索的顺序是怎么定的？如果改写把原意改偏了，会在哪一层被拦住？',
  },
  {
    dimension: '深度', source: 'project',
    text: 'Qdrant 集合的向量维度是 1024。换成 1536 维的 embedding 模型时，现有数据和索引怎么迁移？期间服务要不要停？',
  },
  {
    dimension: '条理', source: 'project',
    text: '从用户上传 zip 到拿到项目摘要，中间经过哪几步？其中哪几步是确定性的、哪几步调用了模型？',
  },
  {
    dimension: '表达', source: 'interview_experience',
    text: '如果面试官说「你这个项目不就是调了个 API」，你会怎么回应？',
  },
  {
    dimension: '正确性', source: 'project',
    text: 'answers 表为什么不存总分，只存四个分项？这样设计在查询和评测上分别带来什么约束？',
  },
  {
    dimension: '深度', source: 'project',
    text: 'LangGraph 的 state 每轮整体写回一次。会话变长后写放大怎么办？哪些字段其实可以不进快照？',
  },
];

const FOLLOWUPS = {
  followup: [
    '你刚提到的「{kw}」，在你的实现里具体解决了什么问题？换一个场景还成立吗？',
    '如果把「{kw}」去掉，最先坏掉的会是哪一块？为什么？',
    '「{kw}」这个选择，代价是什么？你有没有评估过替代方案？',
  ],
  downgrade: [
    '换个更基础的角度：这块如果只用最朴素的做法（一次全量扫描），会慢在什么地方？',
    '先不谈实现细节：你怎么向一个没做过 RAG 的同事解释这一步存在的意义？',
  ],
  redirect: [
    '我们先回到原问题：{q}',
    '偏题了。回到题目本身——{q}',
  ],
};

const KEYWORDS = ['向量', '检索', '索引', '缓存', '事务', '幂等', '快照', '降级', '重试', '维度', '分层', '切块', '指纹', '状态', '并发', '一致性'];

/* ---------- 会话存储 ---------- */
function loadSessions() {
  try { return JSON.parse(localStorage.getItem(MOCK_KEY) || '{}'); } catch { return {}; }
}
function saveSessions(map) {
  try { localStorage.setItem(MOCK_KEY, JSON.stringify(map)); } catch { /* 忽略 */ }
}
let sessions = loadSessions();

function nowIso() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

/** 演示模式没有 ApiError 这个类（会循环依赖），直接造一个带 status 的普通 Error */
function notFound() {
  const err = new Error('会话不存在');
  err.name = 'ApiError';
  err.status = 404;
  return err;
}

/* ---------- 打分模拟 ---------- */
function scoreAnswer(question, answer) {
  const text = answer.trim();
  const len = text.length;
  const hits = KEYWORDS.filter((k) => text.includes(k));
  const structure = /(^|\n)\s*(\d+[.、)]|[-*·]|首先|其次|最后|第一|第二)/.test(text) ? 1 : 0;
  const onTopic = len >= 12 && hits.length > 0;

  const clamp = (v) => Math.max(1, Math.min(5, Math.round(v)));
  const scores = {
    正确性: clamp(onTopic ? 2.4 + Math.min(hits.length, 3) * 0.6 : 1.6),
    深度: clamp(1.6 + Math.min(len / 90, 2.4) + (hits.length >= 3 ? 0.6 : 0)),
    条理: clamp(2.2 + structure * 1.3 + (len > 120 ? 0.6 : 0)),
    表达: clamp(2.4 + Math.min(len / 140, 1.6)),
  };

  const weak = DIMENSIONS.filter((d) => scores[d] <= 2);
  const strong = DIMENSIONS.filter((d) => scores[d] >= 4);
  const parts = [];
  if (!onTopic) parts.push('回答没有落在题目上，既没给结论也没给依据。');
  else if (strong.length) parts.push(`${strong.join('、')}表现不错：结论有依据，能说到具体机制。`);
  if (weak.length) parts.push(`${weak.join('、')}偏弱，扣分点在于缺少可验证的细节。`);
  if (!structure) parts.push('建议先给结论再分点展开，条理会明显更好。');
  parts.push(hits.length ? `能听出你提到了${hits.slice(0, 3).join('、')}，这些是加分项。` : '全程没有出现具体的技术名词，评语只能按泛泛而谈处理。');

  return {
    question_id: question.id || 'Q1',
    scores,
    on_topic: onTopic,
    comment: parts.join(''),
    evidence: [
      '【依赖】requirements.txt：fastapi、qdrant-client、langgraph、redis、pymysql',
      '【目录树】app/services/ 下按职责拆分：scanner / chunker / embedder / indexer / retriever',
      '【项目摘要】摘要先由本地结构扫描产出确定性证据，再让模型只读信息密度最高的 15 个文件',
    ].slice(0, onTopic ? 3 : 1),
  };
}

const mean = (s) => DIMENSIONS.reduce((a, d) => a + (s?.scores?.[d] || 0), 0) / 4;

/* ---------- 决策：与 app/graph/nodes.py 的 decide 同构 ---------- */
function decide(state) {
  const asked = state.asked_count;
  const depth = state.current_depth;
  const score = state.current_score;
  const exhausted = state.cursor >= state.questions.length;

  const next = () => (exhausted
    ? { next_action: 'finish', ended: true }
    : { next_action: 'next', ended: false });

  if (asked >= MAX_QUESTIONS) return { next_action: 'finish', ended: true };
  if (!score.on_topic) {
    if (!state.redirect_used) return { next_action: 'redirect', redirect_used: true, ended: false };
    return next();
  }
  if (depth >= MAX_DEPTH) return next();
  if (mean(score) <= LOW_SCORE) {
    if (!state.downgrade_used) return { next_action: 'downgrade', downgrade_used: true, ended: false };
    return next();
  }
  return { next_action: 'followup', ended: false };
}

function payload(state) {
  const cur = state.current_question;
  return {
    question: cur ? { seq: cur.seq, depth: cur.depth, dimension: cur.dimension, text: cur.text } : null,
    ended: !!state.ended,
    progress: { asked: state.asked_count, max: MAX_QUESTIONS },
  };
}

/* ---------- 对外接口 ---------- */

export async function health() {
  await sleep(260);
  const jitter = () => Math.round(2 + Math.random() * 30);
  return {
    status: 'ok',
    checks: {
      redis: { ok: true, latency_ms: jitter() },
      qdrant: { ok: true, latency_ms: jitter() },
      mysql: { ok: true, latency_ms: jitter() + 4 },
      model: { ok: true, latency_ms: jitter() + 180 },
    },
    timestamp: nowIso(),
  };
}

export async function info() {
  await sleep(80);
  return { service: 'VirtualInterview API（演示）', version: '1.0.0', collections: ['rag_kb', 'experience_kb'] };
}

export async function uploadProject(file, { onProgress } = {}) {
  for (let p = 0; p <= 100; p += 20) {
    onProgress?.(p);
    await sleep(110);
  }
  const summary = [
    `${file.name.replace(/\.zip$/i, '')} 是一个基于 LangGraph 的 AI 面试系统后端。`,
    '分层解析管线：本地扫描目录树 / 文件类型 / 依赖清单（零 token），再按信息密度挑 15 个文件让模型读骨架。',
    '多轮问答由 LangGraph 编排：出题 → 提问 → 打分 → 决策（追问 / 降级 / 拉回 / 下一题 / 结束）。',
    '四维分项打分（正确性、深度、条理、表达），刻意不合成总分；每轮把 state 快照写回 MySQL 以支持断线恢复。',
  ].join('\n');
  return { project_id: `demo-${Math.random().toString(36).slice(2, 10)}`, summary, cached: false };
}

export async function ingest(file, { onProgress } = {}) {
  for (let p = 0; p <= 100; p += 25) {
    onProgress?.(p);
    await sleep(100);
  }
  return { doc_id: `demo-${Math.random().toString(36).slice(2, 10)}`, chunks_count: 24 + Math.floor(Math.random() * 40), status: 'ok' };
}

export async function chat(question) {
  await sleep(900);
  return {
    answer: `围绕「${question.slice(0, 24)}」，知识库里能支撑的结论有三条：\n\n1. 摘要走分层管线，模型只读信息密度最高的文件，token 成本可控。\n2. 面试状态用 (seq, depth) 定位，追问沿用父题 seq、depth 加一，业务 id 在追问链上会重复。\n3. 打分只落四个分项，总分在查询里算，避免出现「有总分没分项」的历史脏数据。`,
    citations: [
      { source: '面试Agent项目文档与技术选型.md', chunk_id: 'c-0012', text: '项目提供「问什么」，面经结构提供「怎么问」：面经不直接切块进向量库当题库。', score: 0.8731 },
      { source: '评分测试集_v1.md', chunk_id: 'c-0041', text: '四维分项打分，不给总分；模型初评分与人工分对照看 MAE 与 ±1 内比例。', score: 0.8104 },
      { source: 'README.md', chunk_id: 'c-0007', text: '断线恢复：每轮把 state 快照写回 interview_sessions.state_json。', score: 0.7266 },
    ],
  };
}

export async function startInterview({ position, project_id, profile_summary }, { delay = 1300 } = {}) {
  await sleep(delay);
  const id = `demo-${Math.random().toString(36).slice(2, 10)}`;
  const profile = project_id ? {
    tech_stack: ['Web 框架（FastAPI）', 'ORM（SQLAlchemy）', '向量检索（Qdrant）', '多 Agent 编排（LangGraph）', '异步 HTTP（httpx）', '缓存（Redis）', 'MySQL（PyMySQL）'],
    languages: { '.py': 42, '.md': 6, '.json': 3, '.yaml': 2 },
    scale: '中等项目（53 个文件）',
    structure: ['app/', 'migrations/', 'source/'],
    summary: profile_summary || '分层解析 + LangGraph 三角色编排的 AI 面试后端。',
  } : null;

  const state = {
    session_id: id,
    position,
    profile_summary: profile_summary || (profile ? profile.summary : ''),
    questions: POOL.map((q, i) => ({ id: `Q${i + 1}`, ...q })),
    cursor: 1,
    asked_count: 1,
    current_depth: 0,
    current_question: { id: 'Q1', seq: 1, depth: 0, ...POOL[0] },
    current_score: null,
    low_score_streak: 0,
    downgrade_used: false,
    redirect_used: false,
    ended: false,
    history: [{ seq: 1, depth: 0, question: POOL[0].text, answer: null, score: null }],
    created_at: nowIso(),
    updated_at: nowIso(),
  };
  sessions[id] = state;
  saveSessions(sessions);
  return { session_id: id, ...payload(state), profile };
}

export async function answer(sessionId, text, { delay = 1500 } = {}) {
  const state = sessions[sessionId];
  if (!state) throw notFound();
  await sleep(delay);

  const answered = state.current_question;
  const score = scoreAnswer(answered, text);
  state.current_score = score;

  const row = state.history.find((r) => r.seq === answered.seq && r.depth === answered.depth);
  if (row) {
    row.answer = text;
    row.score = { ...score.scores, comment: score.comment };
  }

  const decision = decide(state);
  if (decision.redirect_used) state.redirect_used = true;
  if (decision.downgrade_used) state.downgrade_used = true;

  if (decision.next_action === 'finish') {
    state.ended = true;
    state.current_question = null;
  } else if (decision.next_action === 'next') {
    const q = state.questions[state.cursor];
    state.cursor += 1;
    state.asked_count += 1;
    state.current_depth = 0;
    state.current_question = { id: q.id, seq: state.cursor, depth: 0, ...q };
    state.history.push({ seq: state.cursor, depth: 0, question: q.text, answer: null, score: null });
  } else {
    const depth = state.current_depth + 1;
    const kw = KEYWORDS.find((k) => text.includes(k)) || '这个设计';
    const tpl = FOLLOWUPS[decision.next_action][(depth + state.asked_count) % FOLLOWUPS[decision.next_action].length];
    const text2 = tpl.replace('{kw}', kw).replace('{q}', answered.text);
    state.asked_count += 1;
    state.current_depth = depth;
    state.current_question = {
      id: answered.id, seq: answered.seq, depth, dimension: answered.dimension,
      source: answered.source, text: text2,
    };
    state.history.push({ seq: answered.seq, depth, question: text2, answer: null, score: null });
  }

  state.updated_at = nowIso();
  saveSessions(sessions);
  return { score, ...payload(state) };
}

export async function detail(sessionId) {
  await sleep(220);
  const state = sessions[sessionId];
  if (!state) throw notFound();
  return {
    session: {
      id: state.session_id,
      position: state.position,
      status: state.ended ? 'completed' : 'active',
      project_id: null,
      updated_at: state.updated_at,
    },
    history: state.history,
    current_question: state.ended ? null : {
      id: state.current_question.id,
      seq: state.current_question.seq,
      depth: state.current_question.depth,
      dimension: state.current_question.dimension,
      text: state.current_question.text,
      source: state.current_question.source,
      parent_id: null,
      template_id: null,
    },
    progress: { asked: state.history.length, max: MAX_QUESTIONS },
  };
}

export async function uploadResume(file, { onProgress } = {}) {
  for (let p = 0; p <= 100; p += 25) {
    onProgress?.(p);
    await sleep(90);
  }
  const preview = '张三 · 后端开发工程师\n\n教育背景\n某大学 计算机科学与技术 本科\n\n项目经历\nVirtualInterview —— 基于 LangGraph 的模拟面试系统\n· 设计分层解析管线，token 成本下降约 70%\n· 用 LangGraph 编排出题 / 打分 / 追问三个角色\n\n技能\nPython、FastAPI、MySQL、Redis、Qdrant、Docker';
  return {
    resume_id: `demo-${Math.random().toString(36).slice(2, 10)}`,
    filename: file.name,
    char_count: preview.length + 820,
    preview,
  };
}

/** 演示模式下的会话列表（真实后端没有这个端点，仅用于演示） */
export function listMockSessions() {
  return Object.values(sessions).map((s) => ({
    id: s.session_id,
    position: s.position,
    status: s.ended ? 'completed' : 'active',
    asked: s.history.length,
    max: MAX_QUESTIONS,
    updatedAt: s.updated_at,
    createdAt: s.created_at,
  }));
}

export function dropMockSession(id) {
  delete sessions[id];
  saveSessions(sessions);
}
