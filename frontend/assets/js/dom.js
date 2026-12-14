/**
 * DOM 与通用 UI 工具：超文本函数、Toast、弹窗、骨架屏、格式化。
 * 不依赖任何框架，整站只通过这里构造节点。
 */
import { icon, iconSvg } from './icons.js';

// 视图层统一从 dom.js 取图标，省得每个文件都多写一行 import
export { icon, iconSvg };

/* ============================================================
   超文本函数
   ============================================================ */

/**
 * h('div', {class:'x', onclick: fn}, child, [children], 'text')
 * - `text` 走 textContent；`html` 只用于本项目内的静态标记（图标），不要传用户输入
 * - 以 on 开头的函数属性自动注册事件
 */
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (props && (typeof props !== 'object' || props.nodeType || Array.isArray(props))) {
    children.unshift(props);
    props = null;
  }
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class' || k === 'className') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') {
      el.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (k === 'value' || k === 'checked' || k === 'disabled' || k === 'selected') {
      el[k] = v;
    } else {
      el.setAttribute(k, v === true ? '' : String(v));
    }
  }
  append(el, children);
  return el;
}

export function append(parent, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false || child === true) continue;
    parent.appendChild(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return parent;
}

export function frag(...children) {
  return append(document.createDocumentFragment(), children);
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function setChildren(node, ...children) {
  clear(node);
  return append(node, children);
}

/* ============================================================
   Toast
   ============================================================ */

const TOAST_ICONS = { ok: 'check', warn: 'alert', danger: 'alert', info: 'info' };

/**
 * @param {string} title
 * @param {{type?:'ok'|'warn'|'danger'|'info', desc?:string, timeout?:number, action?:{label:string, onClick:Function}}} opts
 */
export function toast(title, opts = {}) {
  const { type = 'info', desc, timeout = 4200, action } = opts;
  const root = document.getElementById('toastRoot');
  if (!root) return () => {};

  const closeBtn = h('button', { class: 'toast__close', type: 'button', 'aria-label': '关闭' }, icon('x', 14));
  const node = h('div', { class: `toast toast--${type}`, role: type === 'danger' ? 'alert' : 'status' },
    h('span', { class: 'toast__icon', html: iconSvg(TOAST_ICONS[type] || 'info', 18) }),
    h('div', { class: 'toast__body' },
      h('div', { class: 'toast__title', text: title }),
      desc ? h('div', { class: 'toast__desc', text: desc }) : null,
      action ? h('button', {
        class: 'btn btn--soft btn--sm',
        type: 'button',
        style: { marginTop: '8px' },
        onclick: () => { action.onClick(); dismiss(); },
      }, action.label) : null,
    ),
    closeBtn,
  );

  let timer = null;
  function dismiss() {
    if (!node.isConnected) return;
    clearTimeout(timer);
    node.classList.add('is-leaving');
    node.addEventListener('animationend', () => node.remove(), { once: true });
    // 动画被 reduced-motion 关闭时兜底移除
    setTimeout(() => node.remove(), 400);
  }
  closeBtn.addEventListener('click', dismiss);

  // 同一时刻最多保留 4 条，避免错误风暴盖满屏幕
  while (root.children.length >= 4) root.firstElementChild.remove();
  root.appendChild(node);
  if (timeout > 0) timer = setTimeout(dismiss, timeout);
  return dismiss;
}

/* ============================================================
   弹窗
   ============================================================ */

/**
 * 打开一个模态框。返回 { close, root }。
 * - Esc 关闭、点击遮罩关闭、焦点在弹窗内循环、关闭后焦点回到触发元素
 */
export function openModal({ title, body, footer, wide = false, onClose, dismissible = true }) {
  const root = document.getElementById('modalRoot');
  const opener = document.activeElement;

  const dialog = h('div', {
    class: `modal${wide ? ' modal--wide' : ''}`,
    role: 'dialog',
    'aria-modal': 'true',
    'aria-label': title,
  },
    h('div', { class: 'modal__head' },
      h('h2', { text: title }),
      h('button', { class: 'icon-btn', type: 'button', 'aria-label': '关闭', onclick: () => close() }, icon('x', 18)),
    ),
    h('div', { class: 'modal__body' }, body),
    footer ? h('div', { class: 'modal__foot' }, footer) : null,
  );

  const backdrop = h('div', { class: 'modal-backdrop' }, dialog);

  function onKey(e) {
    if (e.key === 'Escape' && dismissible) { e.stopPropagation(); close(); return; }
    if (e.key !== 'Tab') return;
    const focusables = dialog.querySelectorAll(
      'a[href], button:not(:disabled), textarea, input, select, [tabindex]:not([tabindex="-1"])'
    );
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  function close() {
    if (!backdrop.isConnected) return;
    document.removeEventListener('keydown', onKey, true);
    backdrop.remove();
    if (opener && typeof opener.focus === 'function') opener.focus();
    onClose?.();
  }

  backdrop.addEventListener('mousedown', (e) => {
    if (e.target === backdrop && dismissible) close();
  });
  document.addEventListener('keydown', onKey, true);

  root.appendChild(backdrop);
  // 优先聚焦第一个输入框，没有就聚焦关闭按钮
  const firstInput = dialog.querySelector('input:not([type="hidden"]), textarea, select');
  (firstInput || dialog.querySelector('button'))?.focus();

  return { close, root: dialog };
}

/** 确认框：Promise<boolean> */
export function confirmDialog({ title, message, confirmText = '确认', danger = false }) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const { close } = openModal({
      title,
      body: h('p', { class: 'text-2', text: message, style: { lineHeight: '1.7' } }),
      footer: [
        h('button', { class: 'btn btn--ghost', type: 'button', onclick: () => { done(false); close(); } }, '取消'),
        h('button', {
          class: `btn ${danger ? 'btn--danger' : 'btn--primary'}`,
          type: 'button',
          onclick: () => { done(true); close(); },
        }, confirmText),
      ],
      onClose: () => done(false),
    });
  });
}

/* ============================================================
   骨架屏 / 空态 / 提示条
   ============================================================ */

export function skeleton(lines = 3, opts = {}) {
  const { title = true, block = false } = opts;
  return h('div', { class: 'stack-sm', 'aria-hidden': 'true' },
    title ? h('div', { class: 'skeleton skeleton-title' }) : null,
    block ? h('div', { class: 'skeleton skeleton-block' }) : null,
    Array.from({ length: lines }, (_, i) =>
      h('div', { class: 'skeleton skeleton-line', style: { width: `${100 - i * 12}%` } })),
  );
}

export function emptyState({ iconName = 'inbox', title, desc, action }) {
  return h('div', { class: 'empty' },
    h('div', { class: 'empty__icon', html: iconSvg(iconName, 24) }),
    h('div', { class: 'empty__title', text: title }),
    desc ? h('div', { class: 'empty__desc', text: desc }) : null,
    action || null,
  );
}

const ALERT_ICONS = { info: 'info', ok: 'check', warn: 'alert', danger: 'alert' };

export function alertBox(type, title, desc, extra) {
  return h('div', { class: `alert alert--${type}`, role: type === 'danger' ? 'alert' : undefined },
    h('span', { class: 'alert__icon', html: iconSvg(ALERT_ICONS[type] || 'info', 18) }),
    h('div', { class: 'alert__body' },
      title ? h('div', { class: 'alert__title', text: title }) : null,
      desc ? h('div', { text: desc }) : null,
      extra || null,
    ),
  );
}

/* ============================================================
   小部件
   ============================================================ */

export function badge(text, variant = '', extra = {}) {
  const { dot = false, ...rest } = extra;
  return h('span', {
    class: `badge${variant ? ` badge--${variant}` : ''}${dot ? ' badge--dot' : ''}`,
    ...rest,
  }, text);
}

export function dimChip(dimension) {
  return h('span', { class: 'dim-chip dim', 'data-dim': dimension || '' }, dimension || '未标注');
}

/** 1–5 分的刻度条。level 由分数推导：1-2 低、3 中、4-5 高。 */
export function scoreLevel(v) {
  if (v == null) return 'mid';
  return v <= 2 ? 'low' : v === 3 ? 'mid' : 'high';
}

export function pips(value, max = 5) {
  const level = scoreLevel(value);
  return h('span', { class: 'pips score', 'data-level': level, role: 'img', 'aria-label': `${value} / ${max}` },
    Array.from({ length: max }, (_, i) => h('i', { class: `pip${i < value ? ' is-on' : ''}` })),
  );
}

/** 可复制的等宽文本（id、地址等） */
export function copyable(text, label) {
  const btn = h('button', { type: 'button', title: '复制', 'aria-label': `复制 ${label || text}` }, icon('copy', 13));
  btn.addEventListener('click', async (e) => {
    e.stopPropagation();
    const ok = await copyText(text);
    toast(ok ? '已复制' : '复制失败', { type: ok ? 'ok' : 'danger', desc: ok ? undefined : '浏览器拒绝了剪贴板访问' , timeout: 1800 });
  });
  return h('span', { class: 'copyable' }, h('span', { text: label || text }), btn);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // 非安全上下文（http 局域网）下 clipboard API 不可用，退回老办法
    try {
      const ta = h('textarea', { value: text, style: { position: 'fixed', opacity: '0' } });
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch { return false; }
  }
}

export function downloadText(filename, text, mime = 'text/markdown;charset=utf-8') {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  const a = h('a', { href: url, download: filename });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ============================================================
   格式化
   ============================================================ */

export function formatBytes(n) {
  if (!n && n !== 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

/** 后端时间是 naive ISO（服务器本地时区），解析失败时原样返回 */
export function formatTime(iso, { withDate = true } = {}) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, '0');
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (!withDate) return time;
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  if (sameDay) return `今天 ${time}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return `昨天 ${time}`;
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${time}`;
}

export function formatDuration(ms) {
  if (ms == null) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  return `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`;
}

export function shortId(id, head = 8) {
  if (!id) return '—';
  return id.length <= head + 3 ? id : `${id.slice(0, head)}…`;
}

export function uid() {
  return (crypto.randomUUID?.() || `id-${Date.now()}-${Math.random().toString(36).slice(2)}`);
}

/** 转义后用于拼接进 innerHTML 的文本（仅在不得不拼字符串时使用） */
export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

export function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}
