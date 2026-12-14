/**
 * 依赖探针状态：侧栏指示灯与工作台探针卡共用同一份数据，避免两处各查一次。
 */
import { api, errorMessage } from './api.js';

let snapshot = { state: 'unknown', data: null, error: null, checkedAt: null };
const subscribers = new Set();

function emit() {
  for (const fn of subscribers) {
    try { fn(snapshot); } catch (e) { console.error(e); }
  }
}

export function onHealth(fn) {
  subscribers.add(fn);
  fn(snapshot);
  return () => subscribers.delete(fn);
}

export function getHealth() { return snapshot; }

let inflight = null;

export async function refreshHealth() {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      const data = await api.health();
      snapshot = {
        state: data.status === 'ok' ? 'ok' : data.status === 'degraded' ? 'degraded' : 'down',
        data,
        error: null,
        checkedAt: new Date(),
      };
    } catch (e) {
      snapshot = { state: 'down', data: null, error: errorMessage(e), checkedAt: new Date() };
    } finally {
      inflight = null;
      emit();
    }
    return snapshot;
  })();
  return inflight;
}
