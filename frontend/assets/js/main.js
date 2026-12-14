/**
 * 入口：把壳（导航、主题、连接状态、设置）与路由视图接起来。
 */
import { h, icon, iconSvg, toast, openModal, confirmDialog, alertBox, setChildren } from './dom.js';
import { apiLabel, errorMessage, resolveBaseUrl } from './api.js';
import { clearAll, getState, setBaseUrl, setMock, setTheme, subscribe } from './store.js';
import { onHealth, refreshHealth, getHealth } from './health.js';
import { createRouter, navGroup } from './router.js';
import { probeList } from './views/shared.js';
import { renderHome } from './views/home.js';
import { renderProject } from './views/project.js';
import { renderInterview } from './views/interview.js';
import { renderRoom } from './views/room.js';
import { renderReport } from './views/report.js';
import { renderKnowledge } from './views/knowledge.js';
import { renderResume } from './views/resume.js';

const VIEWS = {
  home: renderHome,
  project: renderProject,
  interview: renderInterview,
  room: renderRoom,
  report: renderReport,
  knowledge: renderKnowledge,
  resume: renderResume,
};

const $ = (id) => document.getElementById(id);
const viewEl = $('view');
const titleEl = $('pageTitle');
const subEl = $('pageSub');
const actionsEl = $('pageActions');
const sidebar = $('sidebar');
const scrim = $('scrim');

/* ============================================================
   静态图标与外壳
   ============================================================ */

function hydrateIcons() {
  document.querySelectorAll('[data-icon]').forEach((node) => {
    node.innerHTML = iconSvg(node.dataset.icon, node.classList.contains('nav__icon') ? 18 : 20);
  });
  $('menuBtn').appendChild(icon('menu', 20));
  $('settingsBtn').appendChild(icon('settings', 18));
  renderThemeButton();
}

function renderThemeButton() {
  const dark = document.documentElement.getAttribute('data-theme') === 'dark';
  const btn = $('themeBtn');
  btn.replaceChildren(icon(dark ? 'sun' : 'moon', 18));
  btn.title = dark ? '切到浅色主题' : '切到深色主题';
  btn.setAttribute('aria-label', btn.title);
}

/* ---------- 导航高亮与徽标 ---------- */
function syncNav(route) {
  const group = navGroup(route.name);
  document.querySelectorAll('[data-route]').forEach((el) => {
    el.classList.toggle('is-active', el.dataset.route === group);
    if (el.dataset.route === group) el.setAttribute('aria-current', 'page');
    else el.removeAttribute('aria-current');
  });
}

function syncBadges() {
  const { projects, sessions } = getState();
  const map = { projects: projects.length, sessions: sessions.length };
  document.querySelectorAll('[data-badge]').forEach((el) => {
    const n = map[el.dataset.badge] || 0;
    el.hidden = n === 0;
    el.textContent = n > 99 ? '99+' : String(n);
  });
}

/* ---------- 移动端抽屉 ---------- */
function openDrawer() {
  sidebar.classList.add('is-open');
  scrim.hidden = false;
}
function closeDrawer() {
  sidebar.classList.remove('is-open');
  scrim.hidden = true;
}

/* ============================================================
   连接状态
   ============================================================ */

function syncConn(snap) {
  const dot = document.querySelector('.conn__dot');
  // 演示模式下没有后端可连，不能显示成「服务正常」，否则会误导
  if (getState().mock) {
    dot.dataset.state = 'mock';
    $('connTitle').textContent = '演示模式';
    $('connSub').textContent = '内置模拟数据，未连接后端';
    return;
  }
  dot.dataset.state = snap.state;
  const title = {
    ok: '服务正常',
    degraded: '部分依赖异常',
    down: '服务不可用',
    unknown: '正在连接服务…',
  }[snap.state];
  $('connTitle').textContent = title;
  const okCount = snap.data ? Object.values(snap.data.checks).filter((c) => c.ok).length : 0;
  const total = snap.data ? Object.keys(snap.data.checks).length : 0;
  $('connSub').textContent = snap.data ? `${okCount}/${total} 探针通过 · ${apiLabel()}` : apiLabel();
}

function openHealthModal() {
  const body = h('div', { class: 'stack' });
  const modal = openModal({
    title: '依赖探针',
    body,
    footer: [
      h('button', {
        class: 'btn btn--ghost',
        type: 'button',
        onclick: () => openSettingsModal(),
      }, icon('settings', 15), '连接设置'),
      h('button', { class: 'btn btn--primary', type: 'button', onclick: () => modal.close() }, '知道了'),
    ],
  });
  const off = onHealth((snap) => {
    setChildren(body,
      snap.data ? probeList(snap.data.checks) : alertBox('danger', '拿不到探针结果', snap.error || '后端未响应'),
      h('p', { class: 'text-xs text-muted', text: `GET /health · 当前地址：${apiLabel()}` }),
    );
  });
  refreshHealth();
  // 弹窗关闭后不再订阅
  const observer = new MutationObserver(() => {
    if (!modal.root.isConnected) { off(); observer.disconnect(); }
  });
  observer.observe($('modalRoot'), { childList: true });
}

/* ============================================================
   设置
   ============================================================ */

function openSettingsModal() {
  const state = getState();
  const urlInput = h('input', {
    class: 'input',
    type: 'url',
    placeholder: resolveBaseUrl() || 'http://127.0.0.1:8000',
    value: state.baseUrl || '',
  });
  const urlHint = h('div', { class: 'field__hint' });
  const testResult = h('div', {});

  const updateHint = () => {
    const v = urlInput.value.trim();
    urlHint.textContent = v
      ? `请求会发到 ${v.replace(/\/+$/, '')}`
      : `留空则自动推断：当前为 ${resolveBaseUrl() || location.origin}（前端挂载在 /ui 下时用同源）`;
  };
  urlInput.addEventListener('input', updateHint);
  updateHint();

  const mockToggle = h('input', { type: 'checkbox', checked: state.mock });
  mockToggle.addEventListener('change', () => {
    setMock(mockToggle.checked);
    toast(mockToggle.checked ? '已切到演示数据' : '已切回真实后端', { type: 'info', timeout: 2000 });
    refreshHealth();
    renderRoute(router.current()); // 顶部的演示横幅要跟着出现/消失
  });

  const modal = openModal({
    title: '连接设置',
    body: h('div', { class: 'settings' },
      h('div', { class: 'settings__block' },
        h('div', { class: 'settings__title', text: '后端地址' }),
        h('div', { class: 'field' }, urlInput, urlHint),
        h('div', { class: 'row-wrap' },
          h('button', {
            class: 'btn btn--secondary btn--sm',
            type: 'button',
            onclick: async () => {
              setBaseUrl(urlInput.value.trim() || null);
              setChildren(testResult, h('div', { class: 'row text-sm text-muted' }, h('span', { class: 'spinner' }), '正在测试连接…'));
              const snap = await refreshHealth();
              setChildren(testResult, snap.data
                ? alertBox(snap.state === 'ok' ? 'ok' : 'warn',
                  snap.state === 'ok' ? '连接正常' : '连接成功，但有依赖异常',
                  Object.entries(snap.data.checks).map(([k, c]) => `${k} ${c.ok ? '✓' : '✗'}`).join(' · '))
                : alertBox('danger', '连不上', snap.error || '后端未响应'));
            },
          }, icon('activity', 14), '保存并测试'),
          h('button', {
            class: 'btn btn--ghost btn--sm',
            type: 'button',
            onclick: () => { urlInput.value = ''; setBaseUrl(null); updateHint(); toast('已恢复自动推断', { type: 'info', timeout: 1800 }); },
          }, '恢复默认'),
        ),
        testResult,
      ),

      h('div', { class: 'settings__block' },
        h('div', { class: 'settings__title', text: '演示模式' }),
        h('label', { class: 'switch' },
          mockToggle,
          h('span', { class: 'switch__track' }),
          h('span', { class: 'text-sm', text: '不连后端，用内置的模拟数据走完整流程' }),
        ),
        h('p', { class: 'text-xs text-muted', text: '模拟数据严格照着后端契约返回，状态机也用同一套阈值（6 题封顶、追问 3 层、均分 ≤ 2 降级）。用来看界面和交互，不代表真实模型水平。' }),
      ),

      h('div', { class: 'settings__block' },
        h('div', { class: 'settings__title', text: '本机数据' }),
        h('p', { class: 'text-xs text-muted', text: '项目、会话 id、草稿与分数缓存都只存在浏览器里。清空不影响服务端数据。' }),
        h('div', { class: 'row-wrap' },
          h('button', {
            class: 'btn btn--danger btn--sm',
            type: 'button',
            onclick: async () => {
              const ok = await confirmDialog({
                title: '清空本机记录？',
                message: '会删掉本地记住的项目、会话 id、草稿和分数缓存。服务端数据不受影响，但之后要凭 session_id 手动恢复面试。',
                confirmText: '清空',
                danger: true,
              });
              if (!ok) return;
              clearAll();
              toast('本机记录已清空', { type: 'ok' });
              modal.close();
            },
          }, icon('trash', 14), '清空本机记录'),
        ),
      ),
    ),
    footer: [h('button', { class: 'btn btn--primary', type: 'button', onclick: () => modal.close() }, '完成')],
  });
}

/* ============================================================
   路由 → 视图
   ============================================================ */

let cleanupFns = [];
let routeController = null;

function runCleanups() {
  cleanupFns.forEach((fn) => { try { fn(); } catch (e) { console.error(e); } });
  cleanupFns = [];
  routeController?.abort();
  routeController = null;
}

function renderRoute(route) {
  runCleanups();
  closeDrawer();
  syncNav(route);
  window.scrollTo(0, 0);

  const render = VIEWS[route.name];
  setChildren(actionsEl);

  if (!render) {
    setChildren(titleEl, '页面不存在');
    setChildren(subEl, route.path);
    setChildren(viewEl, h('div', { class: 'card card--pad view-enter' },
      h('div', { class: 'empty' },
        h('div', { class: 'empty__icon', html: iconSvg('search', 24) }),
        h('div', { class: 'empty__title', text: '没有这个页面' }),
        h('div', { class: 'empty__desc', text: `路径 ${route.path} 没有对应的视图。` }),
        h('a', { class: 'btn btn--primary', href: '#/home' }, '回到工作台'),
      ),
    ));
    return;
  }

  routeController = new AbortController();
  const ctx = {
    params: route.params,
    query: route.query,
    signal: routeController.signal,
    navigate: (path) => router.go(path),
    setTitle(title, sub) {
      setChildren(titleEl, title);
      setChildren(subEl, sub || '');
      document.title = `${title} · VirtualInterview`;
    },
    setActions(...nodes) { setChildren(actionsEl, nodes); },
    onCleanup(fn) { if (fn) cleanupFns.push(fn); },
    onStoreChange(fn) {
      const off = subscribe(fn);
      cleanupFns.push(off);
      return off;
    },
  };

  const node = render(ctx);
  const mockBanner = getState().mock
    ? h('div', { class: 'alert alert--warn', style: { marginBottom: 'var(--sp-4)' } },
      h('span', { class: 'alert__icon', html: iconSvg('info', 18) }),
      h('div', { class: 'alert__body' },
        h('div', { class: 'alert__title', text: '演示模式：这里的数据是内置模拟的' }),
        h('div', { text: '没有连接后端。流程、字段与状态机照着真实接口实现，但题目与分数不代表模型水平。' }),
      ),
      h('button', { class: 'btn btn--secondary btn--sm', type: 'button', onclick: openSettingsModal }, '连接后端'),
    )
    : null;
  setChildren(viewEl, mockBanner, node);
  viewEl.focus({ preventScroll: true });
}

const router = createRouter({ onRoute: renderRoute });

/* ============================================================
   启动
   ============================================================ */

function boot() {
  hydrateIcons();

  // 允许用 ?mock=1 直接进演示模式（发给别人看界面时最省事）
  const params = new URLSearchParams(location.search);
  if (params.get('mock') === '1' && !getState().mock) setMock(true);

  $('themeBtn').addEventListener('click', () => {
    const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    setTheme(next);
    renderThemeButton();
  });
  $('settingsBtn').addEventListener('click', openSettingsModal);
  $('connBtn').addEventListener('click', openHealthModal);
  $('menuBtn').addEventListener('click', openDrawer);
  scrim.addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

  // 顶栏滚动到内容下面时补一条分隔线
  window.addEventListener('scroll', () => {
    $('topbar').classList.toggle('is-stuck', window.scrollY > 8);
  }, { passive: true });

  subscribe(syncBadges);
  syncBadges();
  onHealth(syncConn);
  // 切换演示模式 / 改后端地址时，侧栏指示也要立刻跟上
  subscribe(() => syncConn(getHealth()));
  refreshHealth();

  // 页面可见时每 45 秒刷新一次探针；切到后台就停
  setInterval(() => { if (document.visibilityState === 'visible') refreshHealth(); }, 45_000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refreshHealth();
  });

  router.start();
}

// 模块脚本默认 defer，DOM 已就绪；保险起见再判一次
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();

// 全局兜底：任何未捕获的 Promise 拒绝都不该静默吞掉
window.addEventListener('unhandledrejection', (e) => {
  if (e.reason?.kind === 'abort') return;
  console.error(e.reason);
  toast('出了点问题', { type: 'danger', desc: errorMessage(e.reason), timeout: 6000 });
});
