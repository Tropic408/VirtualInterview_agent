/**
 * API 客户端。
 *
 * 约定：
 * - 业务错误统一抛 ApiError（含 status 与后端 detail），视图层只处理这一种异常
 * - 走模型的接口（start / answer / chat）超时放到 180s：一次调用里可能连跑两三次 LLM
 * - 上传走 XHR 而不是 fetch，只为拿到上传进度
 */
import { getState } from './store.js';
import * as mock from './mock.js';

export class ApiError extends Error {
  constructor(message, { status = 0, detail = '', kind = 'http' } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.kind = kind; // http | network | timeout | abort
  }
}

/** 解析后端基址。挂载在 FastAPI 同源 /ui 下时用相对路径，否则默认本机 8000。 */
export function resolveBaseUrl() {
  const saved = getState().baseUrl;
  if (saved) return saved;
  if (location.protocol.startsWith('http') && location.pathname.startsWith('/ui')) return '';
  return 'http://127.0.0.1:8000';
}

export function apiLabel() {
  const s = getState();
  if (s.mock) return '演示数据（未连接后端）';
  const base = resolveBaseUrl();
  return base || location.origin;
}

const DEFAULT_TIMEOUT = 180_000;

/** 把后端的 detail（字符串或 FastAPI 校验数组）压成一句人话 */
function readableDetail(detail, status) {
  if (typeof detail === 'string' && detail.trim()) return detail.trim();
  if (Array.isArray(detail)) {
    const parts = detail
      .map((d) => {
        const loc = Array.isArray(d?.loc) ? d.loc.filter((x) => x !== 'body').join('.') : '';
        const msg = d?.msg || '';
        return loc ? `${loc}：${msg}` : msg;
      })
      .filter(Boolean);
    if (parts.length) return parts.join('；');
  }
  if (detail && typeof detail === 'object') {
    try { return JSON.stringify(detail); } catch { /* 落到下面 */ }
  }
  const fallback = {
    400: '请求无法处理',
    404: '目标不存在（会话或项目可能已被删除）',
    409: '当前状态不允许该操作',
    413: '文件超过大小上限',
    422: '请求参数未通过校验',
    500: '服务端内部错误',
    502: '模型调用失败',
    503: '后端依赖不可用',
  };
  return fallback[status] || `请求失败（HTTP ${status}）`;
}

async function parseBody(res) {
  const ct = res.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    try { return await res.json(); } catch { return null; }
  }
  const text = await res.text().catch(() => '');
  if (!text) return null;
  try { return JSON.parse(text); } catch { return { detail: text.slice(0, 400) }; }
}

async function request(path, { method = 'GET', json, timeout = DEFAULT_TIMEOUT, signal } = {}) {
  const base = resolveBaseUrl();
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort('timeout'), timeout);
  // 调用方自己的取消（路由切换）也要能中断请求
  const onOuterAbort = () => ctrl.abort('outer');
  if (signal) {
    if (signal.aborted) ctrl.abort('outer');
    else signal.addEventListener('abort', onOuterAbort, { once: true });
  }

  let res;
  try {
    res = await fetch(base + path, {
      method,
      headers: json ? { 'Content-Type': 'application/json' } : undefined,
      body: json ? JSON.stringify(json) : undefined,
      signal: ctrl.signal,
    });
  } catch (e) {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onOuterAbort);
    if (ctrl.signal.reason === 'outer' || signal?.aborted) throw new ApiError('请求已取消', { kind: 'abort' });
    if (ctrl.signal.reason === 'timeout') throw new ApiError('请求超时，模型可能响应过慢', { kind: 'timeout' });
    throw new ApiError(
      `连不上后端（${base || location.origin}）。确认服务已启动，或到设置里检查地址。`,
      { kind: 'network', detail: String(e?.message || e) },
    );
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onOuterAbort);
  }

  const body = await parseBody(res);
  if (!res.ok) {
    throw new ApiError(readableDetail(body?.detail, res.status), {
      status: res.status,
      detail: typeof body?.detail === 'string' ? body.detail : JSON.stringify(body?.detail ?? ''),
    });
  }
  return body;
}

/** 带进度的 multipart 上传 */
function upload(path, file, { onProgress, timeout = DEFAULT_TIMEOUT } = {}) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const base = resolveBaseUrl();
    xhr.open('POST', base + path);
    xhr.timeout = timeout;

    xhr.upload.addEventListener('progress', (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
    });

    xhr.addEventListener('load', () => {
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch { body = xhr.responseText ? { detail: xhr.responseText.slice(0, 400) } : null; }
      if (xhr.status >= 200 && xhr.status < 300) { resolve(body); return; }
      reject(new ApiError(readableDetail(body?.detail, xhr.status), {
        status: xhr.status,
        detail: typeof body?.detail === 'string' ? body.detail : '',
      }));
    });
    xhr.addEventListener('timeout', () => reject(new ApiError('上传超时', { kind: 'timeout' })));
    xhr.addEventListener('error', () => reject(new ApiError(
      `连不上后端（${base || location.origin}）`, { kind: 'network' })));
    xhr.addEventListener('abort', () => reject(new ApiError('上传已取消', { kind: 'abort' })));

    const fd = new FormData();
    fd.append('file', file, file.name);
    xhr.send(fd);
  });
}

const useMock = () => getState().mock;

/* ============================================================
   端点
   ============================================================ */

export const api = {
  /** GET /health —— 四探针；503 也要能读到 body */
  async health({ timeout = 12_000 } = {}) {
    if (useMock()) return mock.health();
    const base = resolveBaseUrl();
    const res = await fetch(base + '/health', { signal: AbortSignal.timeout(timeout) }).catch(() => null);
    if (!res) throw new ApiError('连不上后端', { kind: 'network' });
    const body = await parseBody(res);
    if (!body || !body.checks) throw new ApiError(readableDetail(body?.detail, res.status), { status: res.status });
    return body; // status 可能是 ok / degraded / unhealthy，但结构一致
  },

  /** GET / —— 服务信息 */
  async info() {
    if (useMock()) return mock.info();
    return request('/', { timeout: 8000 });
  },

  /** POST /api/project —— 上传项目 zip，指纹幂等 */
  async uploadProject(file, opts = {}) {
    if (useMock()) return mock.uploadProject(file, opts);
    return upload('/api/project', file, opts);
  },

  /** POST /api/ingest —— 文档切块入向量库 */
  async ingest(file, opts = {}) {
    if (useMock()) return mock.ingest(file, opts);
    return upload('/api/ingest', file, opts);
  },

  /** POST /api/chat —— 检索后生成 */
  async chat(question, opts = {}) {
    if (useMock()) return mock.chat(question, opts);
    return request('/api/chat', { method: 'POST', json: { question }, ...opts });
  },

  /** POST /api/interview/start */
  async startInterview(payload, opts = {}) {
    if (useMock()) return mock.startInterview(payload, opts);
    return request('/api/interview/start', { method: 'POST', json: payload, ...opts });
  },

  /** POST /api/interview/{id}/answer */
  async answer(sessionId, answer, opts = {}) {
    if (useMock()) return mock.answer(sessionId, answer, opts);
    return request(`/api/interview/${encodeURIComponent(sessionId)}/answer`, {
      method: 'POST', json: { answer }, ...opts,
    });
  },

  /** GET /api/interview/{id} —— 断线恢复 */
  async detail(sessionId, opts = {}) {
    if (useMock()) return mock.detail(sessionId, opts);
    return request(`/api/interview/${encodeURIComponent(sessionId)}`, { timeout: 20_000, ...opts });
  },

  /** POST /api/resume —— 只存原文，二期才评判 */
  async uploadResume(file, opts = {}) {
    if (useMock()) return mock.uploadResume(file, opts);
    return upload('/api/resume', file, opts);
  },
};

/** 把异常翻译成给用户看的一句话 */
export function errorMessage(e) {
  if (e instanceof ApiError) return e.message;
  if (e?.name === 'AbortError') return '请求已取消';
  return e?.message || '未知错误';
}
