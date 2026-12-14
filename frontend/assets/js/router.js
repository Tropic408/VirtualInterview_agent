/**
 * 极简 hash 路由。
 *
 * 选 hash 而不是 History API：前端是静态文件，可能被 FastAPI 挂载、也可能丢到任意静态服务器，
 * hash 不需要服务端配 rewrite 规则。
 */

const ROUTES = [
  { name: 'home', pattern: /^\/home$/ },
  { name: 'report', pattern: /^\/interview\/([^/]+)\/report$/, keys: ['id'] },
  { name: 'room', pattern: /^\/interview\/([^/]+)$/, keys: ['id'] },
  { name: 'interview', pattern: /^\/interview$/ },
  { name: 'project', pattern: /^\/project$/ },
  { name: 'knowledge', pattern: /^\/knowledge$/ },
  { name: 'resume', pattern: /^\/resume$/ },
  { name: 'settings', pattern: /^\/settings$/ },
];

export function parseHash(hash) {
  const raw = (hash || '').replace(/^#/, '') || '/home';
  const [path, queryStr] = raw.split('?');
  const query = Object.fromEntries(new URLSearchParams(queryStr || ''));
  for (const r of ROUTES) {
    const m = r.pattern.exec(path);
    if (!m) continue;
    const params = {};
    (r.keys || []).forEach((k, i) => { params[k] = decodeURIComponent(m[i + 1]); });
    return { name: r.name, path, params, query };
  }
  return { name: 'notfound', path, params: {}, query };
}

/** 路由名 → 导航高亮归属（room/report 归到 interview） */
export function navGroup(name) {
  if (name === 'room' || name === 'report') return 'interview';
  return name;
}

export function createRouter({ onRoute }) {
  let current = null;

  function resolve() {
    const route = parseHash(location.hash);
    current = route;
    onRoute(route);
  }

  return {
    start() {
      window.addEventListener('hashchange', resolve);
      if (!location.hash) location.replace('#/home');
      else resolve();
    },
    /** 编程式跳转；同路径重复调用不会触发 hashchange，这里手动 resolve */
    go(path, { replace = false } = {}) {
      const target = path.startsWith('#') ? path : `#${path}`;
      if (location.hash === target) { resolve(); return; }
      if (replace) location.replace(target);
      else location.hash = target;
    },
    current: () => current,
  };
}
