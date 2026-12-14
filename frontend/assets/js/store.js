/**
 * 本地状态：用户偏好 + 前端侧的会话/项目缓存。
 *
 * 后端没有「列表会话」「列表项目」的端点（v1 只提供按 id 查），
 * 所以历史会话与已解析项目只能由前端记住 id —— 这是有意为之的取舍：
 * 换浏览器/清缓存会丢列表，但服务端数据不丢，凭 session_id 仍可恢复。
 */

const KEY = 'vi.store.v1';

const DEFAULTS = {
  baseUrl: null,        // null 表示自动推断
  mock: false,          // 无后端时的演示模式
  projects: [],         // [{id, name, summary, profile, cached, createdAt}]
  sessions: [],         // [{id, position, status, projectId, updatedAt, asked, max, createdAt}]
  drafts: {},           // sessionId -> 未提交的输入
  richScores: {},       // sessionId -> { "seq:depth": ScoreResult }
  questionMeta: {},     // sessionId -> { "seq:depth": {dimension, source} }
  docs: [],             // 已入向量库的文档 [{id, name, chunks, createdAt}]
  resumes: [],          // 已存档的简历 [{id, name, charCount, preview, createdAt}]
  lastSessionId: null,
};

function read() {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { ...DEFAULTS };
    const parsed = JSON.parse(raw);
    return { ...DEFAULTS, ...(parsed && typeof parsed === 'object' ? parsed : {}) };
  } catch {
    return { ...DEFAULTS };
  }
}

let state = read();
const listeners = new Set();

function persist() {
  try {
    localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    // 配额满或隐私模式：内存态继续可用，只是不落盘
  }
}

function commit(next) {
  state = next;
  persist();
  for (const fn of listeners) {
    try { fn(state); } catch (e) { console.error(e); }
  }
}

/* ---------- 读取 ---------- */
export function getState() { return state; }

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function get(key) { return state[key]; }

/* ---------- 偏好 ---------- */
export function setBaseUrl(url) {
  commit({ ...state, baseUrl: url ? url.replace(/\/+$/, '') : null });
}

export function setMock(on) {
  commit({ ...state, mock: !!on });
}

export function setTheme(theme) {
  try { localStorage.setItem('vi.theme', theme); } catch { /* 忽略 */ }
  document.documentElement.setAttribute('data-theme', theme);
}

/* ---------- 项目 ---------- */
export function addProject(p) {
  const rest = state.projects.filter((x) => x.id !== p.id);
  commit({ ...state, projects: [{ ...p, createdAt: p.createdAt || new Date().toISOString() }, ...rest].slice(0, 30) });
}

export function removeProject(id) {
  commit({ ...state, projects: state.projects.filter((p) => p.id !== id) });
}

export function getProject(id) {
  return state.projects.find((p) => p.id === id) || null;
}

/* ---------- 会话 ---------- */
export function upsertSession(s) {
  const prev = state.sessions.find((x) => x.id === s.id);
  const merged = {
    ...prev,
    ...s,
    createdAt: prev?.createdAt || s.createdAt || new Date().toISOString(),
    updatedAt: s.updatedAt || new Date().toISOString(),
  };
  const rest = state.sessions.filter((x) => x.id !== s.id);
  const sessions = [merged, ...rest]
    .sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)))
    .slice(0, 50);
  commit({ ...state, sessions, lastSessionId: s.id });
}

export function removeSession(id) {
  const sessions = state.sessions.filter((s) => s.id !== id);
  const richScores = { ...state.richScores };
  const questionMeta = { ...state.questionMeta };
  const drafts = { ...state.drafts };
  delete richScores[id];
  delete questionMeta[id];
  delete drafts[id];
  commit({
    ...state,
    sessions,
    richScores,
    questionMeta,
    drafts,
    lastSessionId: state.lastSessionId === id ? (sessions[0]?.id || null) : state.lastSessionId,
  });
}

export function getSession(id) {
  return state.sessions.find((s) => s.id === id) || null;
}

/* ---------- 草稿 ---------- */
export function setDraft(sessionId, text) {
  if (!sessionId) return;
  if (!text) {
    if (!(sessionId in state.drafts)) return;
    const drafts = { ...state.drafts };
    delete drafts[sessionId];
    commit({ ...state, drafts });
    return;
  }
  commit({ ...state, drafts: { ...state.drafts, [sessionId]: text } });
}

export function getDraft(sessionId) {
  return state.drafts[sessionId] || '';
}

/* ---------- 富分数缓存 ----------
   /answer 返回的 ScoreResult 带 evidence 与 on_topic，而 GET 详情里的 score 只有四维 + comment。
   这里按 (seq, depth) 把完整结果存下来，刷新后复盘仍能看到证据与跑题标记。 */
export function saveRichScore(sessionId, seq, depth, score) {
  if (!sessionId || !score) return;
  const perSession = { ...(state.richScores[sessionId] || {}) };
  perSession[`${seq}:${depth}`] = score;
  commit({ ...state, richScores: { ...state.richScores, [sessionId]: perSession } });
}

export function getRichScore(sessionId, seq, depth) {
  return state.richScores[sessionId]?.[`${seq}:${depth}`] || null;
}

/* ---------- 题目元信息缓存 ----------
   GET 详情的 history 只给 seq / depth / question / answer / score，没有 dimension 与 source；
   而 start / answer 返回的当前题是带这两个字段的。这里按 (seq, depth) 补一份，
   刷新后追问链上的维度标签才不会掉。 */
export function saveQuestionMeta(sessionId, seq, depth, meta) {
  if (!sessionId || !meta) return;
  const key = `${seq}:${depth}`;
  const perSession = { ...(state.questionMeta[sessionId] || {}) };
  if (perSession[key]?.dimension === meta.dimension && perSession[key]?.source === meta.source) return;
  perSession[key] = { dimension: meta.dimension || '', source: meta.source || '' };
  commit({ ...state, questionMeta: { ...state.questionMeta, [sessionId]: perSession } });
}

export function getQuestionMeta(sessionId, seq, depth) {
  return state.questionMeta[sessionId]?.[`${seq}:${depth}`] || null;
}

/* ---------- 文档与简历（后端没有列表端点，同样只在本地记） ---------- */
export function addDoc(doc) {
  const rest = state.docs.filter((d) => d.id !== doc.id);
  commit({ ...state, docs: [{ ...doc, createdAt: doc.createdAt || new Date().toISOString() }, ...rest].slice(0, 50) });
}

export function removeDoc(id) {
  commit({ ...state, docs: state.docs.filter((d) => d.id !== id) });
}

export function addResume(r) {
  const rest = state.resumes.filter((x) => x.id !== r.id);
  commit({ ...state, resumes: [{ ...r, createdAt: r.createdAt || new Date().toISOString() }, ...rest].slice(0, 20) });
}

export function removeResume(id) {
  commit({ ...state, resumes: state.resumes.filter((x) => x.id !== id) });
}

/* ---------- 维护 ---------- */
export function clearAll() {
  commit({ ...DEFAULTS, baseUrl: state.baseUrl, mock: state.mock });
}

export function exportJSON() {
  return JSON.stringify(state, null, 2);
}
