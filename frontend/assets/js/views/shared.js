/**
 * 视图共用的小部件：上传区、依赖探针、四维雷达、维度统计、Markdown 导出。
 */
import { h, icon, iconSvg, formatDuration, scoreLevel } from '../dom.js';

export const DIMENSIONS = ['正确性', '深度', '条理', '表达'];

const DIM_NOTE = {
  正确性: '结论是否站得住，是否引用了项目里的事实',
  深度: '有没有说到机制与取舍，而非停在名词',
  条理: '结论先行、分点展开，层次是否清楚',
  表达: '用词是否准确、能否让对方一遍听懂',
};

export const SOURCE_LABEL = {
  project: '来自项目',
  interview_experience: '来自面经',
};

/* ============================================================
   上传区
   ============================================================ */

/**
 * 拖拽 / 点击上传。返回 { el, setProgress, setBusy, setError }。
 * 只负责选文件，校验与上传由调用方在 onFile 里做。
 */
export function dropzone({ title, hint, accept = '', onFile }) {
  const input = h('input', { type: 'file', accept, hidden: true });
  const progressWrap = h('div', { class: 'progress progress--indeterminate', hidden: true },
    h('div', { class: 'progress__bar' }));
  const progressText = h('div', { class: 'text-xs text-muted', hidden: true });

  const zone = h('div', {
    class: 'dropzone',
    role: 'button',
    tabindex: '0',
    'aria-label': title,
  },
    h('div', { class: 'dropzone__icon', html: iconSvg('upload', 22) }),
    h('div', { class: 'dropzone__title', text: title }),
    h('div', { class: 'dropzone__hint', text: hint }),
    input, progressWrap, progressText,
  );

  const open = () => { if (!zone.classList.contains('is-disabled')) input.click(); };
  zone.addEventListener('click', (e) => { if (e.target !== input) open(); });
  zone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); }
  });
  input.addEventListener('change', () => {
    const f = input.files?.[0];
    if (f) onFile(f);
    input.value = '';
  });

  let dragDepth = 0;
  zone.addEventListener('dragenter', (e) => { e.preventDefault(); dragDepth++; zone.classList.add('is-dragover'); });
  zone.addEventListener('dragover', (e) => { e.preventDefault(); });
  zone.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) zone.classList.remove('is-dragover');
  });
  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    zone.classList.remove('is-dragover');
    const f = e.dataTransfer?.files?.[0];
    if (f) onFile(f);
  });

  return {
    el: zone,
    setBusy(busy, label) {
      zone.classList.toggle('is-disabled', busy);
      progressWrap.hidden = !busy;
      progressText.hidden = !busy;
      if (label) progressText.textContent = label;
    },
    /** 0-100 的真实上传进度；传 null 回到不确定态（模型在处理） */
    setProgress(pct, label) {
      if (pct == null) {
        progressWrap.classList.add('progress--indeterminate');
        progressWrap.firstElementChild.style.width = '';
      } else {
        progressWrap.classList.remove('progress--indeterminate');
        progressWrap.firstElementChild.style.width = `${pct}%`;
      }
      if (label) progressText.textContent = label;
    },
  };
}

/* ============================================================
   依赖探针
   ============================================================ */

const PROBE_META = {
  redis: { name: 'Redis', icon: 'server', desc: '缓存连接' },
  qdrant: { name: 'Qdrant', icon: 'database', desc: '向量库' },
  mysql: { name: 'MySQL', icon: 'database', desc: '会话与打分落库' },
  model: { name: '模型', icon: 'cpu', desc: '出题 / 打分 / 追问' },
};

export function probeList(checks) {
  const rows = Object.entries(checks || {}).map(([key, c]) => {
    const meta = PROBE_META[key] || { name: key, icon: 'server', desc: '' };
    return h('div', { class: 'probe', 'data-ok': String(!!c?.ok) },
      h('div', { class: 'probe__icon', html: iconSvg(meta.icon, 16) }),
      h('div', { class: 'probe__main' },
        h('span', { class: 'probe__name', text: meta.name }),
        h('span', {
          class: 'probe__meta',
          text: c?.ok ? meta.desc : (c?.error || '探针失败').slice(0, 80),
          title: c?.ok ? meta.desc : c?.error || '',
        }),
      ),
      h('span', {
        class: 'probe__latency',
        text: c?.ok ? formatDuration(c.latency_ms) : '不可用',
      }),
    );
  });
  return h('div', { class: 'probes' }, rows.length ? rows : h('p', { class: 'text-muted text-sm', text: '没有探针数据' }));
}

/* ============================================================
   四维雷达
   ============================================================ */

/** values: { 正确性: 3.5, ... }，缺项按 0 处理 */
export function radarSvg(values) {
  const size = 260;
  const cx = size / 2;
  const cy = size / 2 + 4;
  const R = 78;
  const axes = [
    { key: '正确性', angle: -90 },
    { key: '深度', angle: 0 },
    { key: '条理', angle: 90 },
    { key: '表达', angle: 180 },
  ];
  const pt = (angle, r) => {
    const rad = (angle * Math.PI) / 180;
    return [cx + Math.cos(rad) * r, cy + Math.sin(rad) * r];
  };

  const rings = [1, 2, 3, 4, 5].map((lv) => {
    const pts = axes.map((a) => pt(a.angle, (R * lv) / 5).map((n) => n.toFixed(1)).join(',')).join(' ');
    return `<polygon class="radar__grid" points="${pts}"/>`;
  }).join('');

  const axisLines = axes.map((a) => {
    const [x, y] = pt(a.angle, R);
    return `<line class="radar__axis" x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}"/>`;
  }).join('');

  const polyPts = axes.map((a) => {
    const v = Math.max(0, Math.min(5, Number(values?.[a.key]) || 0));
    return pt(a.angle, (R * v) / 5).map((n) => n.toFixed(1)).join(',');
  }).join(' ');

  const dots = axes.map((a) => {
    const v = Math.max(0, Math.min(5, Number(values?.[a.key]) || 0));
    const [x, y] = pt(a.angle, (R * v) / 5);
    return `<circle class="radar__dot" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5"/>`;
  }).join('');

  const labels = axes.map((a) => {
    const [x, y] = pt(a.angle, R + 22);
    const anchor = a.angle === -90 || a.angle === 90 ? 'middle' : a.angle === 0 ? 'start' : 'end';
    const v = Number(values?.[a.key]);
    const dy = a.angle === -90 ? -4 : a.angle === 90 ? 12 : 4;
    return `<text class="radar__label" x="${x.toFixed(1)}" y="${(y + dy - 6).toFixed(1)}" text-anchor="${anchor}">${a.key}</text>` +
      `<text class="radar__value" x="${x.toFixed(1)}" y="${(y + dy + 8).toFixed(1)}" text-anchor="${anchor}">${Number.isFinite(v) ? v.toFixed(1) : '—'}</text>`;
  }).join('');

  const tpl = document.createElement('template');
  tpl.innerHTML = `<svg class="radar" viewBox="0 0 ${size} ${size + 16}" role="img" aria-label="四维均分雷达图">${rings}${axisLines}<polygon class="radar__area" points="${polyPts}"/>${dots}${labels}</svg>`;
  return tpl.content.firstElementChild;
}

/* ============================================================
   维度统计
   ============================================================ */

/** rows: [{dimension, avg, count}] */
export function dimStats(rows) {
  return h('div', { class: 'dim-stats' },
    rows.map((r) => h('div', { class: 'dimstat dim score', 'data-dim': r.dimension, 'data-level': scoreLevel(r.avg) },
      h('div', { class: 'dimstat__top' },
        h('span', { class: 'dimstat__name' },
          h('span', { class: 'dim-chip', 'data-dim': r.dimension, style: { height: '18px', padding: '0 6px' } }, r.dimension),
          h('span', { class: 'text-xs text-muted', text: `${r.count} 次评分` }),
        ),
        h('span', { class: 'dimstat__value' }, r.avg == null ? '—' : r.avg.toFixed(1), h('small', { text: ' / 5' })),
      ),
      h('div', { class: 'dimstat__bar' },
        h('div', { class: 'dimstat__fill', style: { width: `${((r.avg || 0) / 5) * 100}%` } })),
      h('div', { class: 'dimstat__note', text: DIM_NOTE[r.dimension] || '' }),
    )),
  );
}

/** 汇总已答记录 → 每个维度的均分 */
export function aggregateDimensions(history) {
  return DIMENSIONS.map((d) => {
    const vals = (history || [])
      .map((r) => r?.score?.[d])
      .filter((v) => typeof v === 'number');
    const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
    return { dimension: d, avg, count: vals.length, values: vals };
  });
}

export function scoreWord(v) {
  if (v == null) return '未评分';
  if (v <= 1) return '明显不足';
  if (v === 2) return '待加强';
  if (v === 3) return '基本达标';
  if (v === 4) return '良好';
  return '优秀';
}

/* ============================================================
   复盘导出
   ============================================================ */

export function buildReportMarkdown({ session, history, projectName }) {
  const dims = aggregateDimensions(history);
  const answered = history.filter((r) => r.answer != null);
  const lines = [];
  lines.push(`# 面试复盘 · ${session.position || '未命名岗位'}`);
  lines.push('');
  lines.push(`- 会话：\`${session.id}\``);
  if (projectName) lines.push(`- 项目：${projectName}`);
  lines.push(`- 状态：${session.status === 'completed' ? '已完成' : '进行中'}`);
  lines.push(`- 题目：${history.length} 道（已答 ${answered.length} 道）`);
  if (session.updated_at) lines.push(`- 更新时间：${session.updated_at}`);
  lines.push('');
  lines.push('## 四维均分');
  lines.push('');
  lines.push('| 维度 | 均分 | 评分次数 |');
  lines.push('| --- | --- | --- |');
  dims.forEach((d) => lines.push(`| ${d.dimension} | ${d.avg == null ? '—' : d.avg.toFixed(2)} | ${d.count} |`));
  lines.push('');
  lines.push('> 分项呈现，不合成总分：总分会把「表达好但技术错」和「技术对但说不清」压成同一个数。');
  lines.push('');
  lines.push('## 逐题回顾');
  lines.push('');
  history.forEach((r, i) => {
    const title = r.depth > 0 ? `第 ${r.seq} 题 · 追问 ${r.depth}` : `第 ${r.seq} 题`;
    lines.push(`### ${i + 1}. ${title}`);
    lines.push('');
    lines.push(`**问**：${r.question}`);
    lines.push('');
    lines.push(r.answer != null ? `**答**：${r.answer}` : '**答**：（未作答）');
    lines.push('');
    if (r.score) {
      lines.push(`**评分**：${DIMENSIONS.map((d) => `${d} ${r.score[d] ?? '—'}`).join(' · ')}`);
      if (r.score.comment) {
        lines.push('');
        lines.push(`**点评**：${r.score.comment}`);
      }
    }
    lines.push('');
  });
  return lines.join('\n');
}

/* ============================================================
   其它
   ============================================================ */

export function sectionTitle(text, extra) {
  return h('div', { class: 'section-title' }, text, extra || null);
}

export function kvList(pairs) {
  return h('div', { class: 'kv' },
    pairs.filter(Boolean).map(([k, v, title]) =>
      h('div', { class: 'kv__row' },
        h('span', { class: 'kv__k', text: k }),
        h('span', { class: 'kv__v', text: v, title: title || String(v) }),
      )),
  );
}

export function iconLabel(iconName, text, size = 14) {
  return h('span', { class: 'row', style: { gap: '5px' } }, icon(iconName, size), h('span', { text }));
}
