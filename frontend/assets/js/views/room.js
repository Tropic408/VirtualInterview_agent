/**
 * 面试间：一次会话的完整交互。
 *
 * 数据口径：
 * - 历史与当前题一律以 GET /api/interview/{id} 为准（服务端快照），前端不做乐观拼接，
 *   避免「本地以为答了、服务端其实没落库」这类错位。
 * - /answer 返回的 ScoreResult 比详情里的 score 多 evidence 与 on_topic，
 *   提交时按 (seq, depth) 存进本地缓存，复盘时补回。
 */
import {
  h, icon, iconSvg, badge, dimChip, pips, scoreLevel, toast,
  copyable, formatTime, skeleton, emptyState,
} from '../dom.js';
import { api, errorMessage } from '../api.js';
import {
  getDraft, getQuestionMeta, getRichScore, getState, saveQuestionMeta, saveRichScore, setDraft, upsertSession,
} from '../store.js';
import {
  DIMENSIONS, SOURCE_LABEL, aggregateDimensions, dimStats, kvList, scoreWord,
} from './shared.js';

/* ============================================================
   消息片段
   ============================================================ */

function askMessage(row, sessionId, { isCurrent = false } = {}) {
  const depth = row.depth || 0;
  const meta = getQuestionMeta(sessionId, row.seq, depth);
  const dim = row.dimension || meta?.dimension || '';
  const source = row.source || meta?.source;

  return h('div', { class: 'msg msg--ask dim', 'data-dim': dim, 'data-depth': String(depth) },
    h('div', { class: 'avatar avatar--bot', html: iconSvg('cpu', 16) }),
    h('div', { class: 'ask' },
      h('div', { class: 'ask__head' },
        h('span', { class: 'ask__seq', text: `第 ${row.seq} 题` }),
        dimChip(dim || '未标注'),
        depth > 0 ? badge(`追问 · 第 ${depth} 层`, 'brand') : badge('首问'),
        isCurrent ? badge('待作答', 'warn', { dot: true }) : null,
        source ? h('span', { class: 'ask__source' }, icon('quote', 12), SOURCE_LABEL[source] || source) : null,
      ),
      h('p', { class: 'ask__text', text: row.question }),
      depth > 0 ? h('div', { class: 'ask__hint', text: '追问沿用父题的序号，只把层级加一 —— 答不上来可以直说，出题官会换角度。' }) : null,
    ),
  );
}

function answerMessage(row) {
  return h('div', { class: 'msg msg--answer' },
    h('div', { class: 'avatar', html: iconSvg('user', 16) }),
    h('div', { class: 'bubble', text: row.answer }),
  );
}

function scoreCard(row, sessionId) {
  const s = row.score || {};
  const rich = getRichScore(sessionId, row.seq, row.depth);
  const offTopic = rich && rich.on_topic === false;
  const evidence = rich?.evidence || [];

  return h('div', { class: 'msg msg--score' },
    h('div', { class: 'avatar avatar--bot', html: iconSvg('award', 16) }),
    h('div', { class: 'scorecard' },
      h('div', { class: 'scorecard__head' },
        h('span', { class: 'scorecard__title', text: '打分官 · 四维分项' }),
        offTopic ? badge('跑题', 'danger', { dot: true }) : null,
        row.depth > 0 ? h('span', { class: 'text-xs text-muted', text: `第 ${row.seq} 题 · 追问 ${row.depth}` })
          : h('span', { class: 'text-xs text-muted', text: `第 ${row.seq} 题` }),
      ),
      h('div', { class: 'scorecard__grid' },
        DIMENSIONS.map((d) => {
          const v = s[d];
          return h('div', { class: 'scorecell score', 'data-level': scoreLevel(v) },
            h('div', { class: 'scorecell__top' },
              h('span', { class: 'scorecell__name', text: d }),
              h('span', { class: 'scorecell__value' }, v ?? '—', h('small', { text: '/5' })),
            ),
            pips(v ?? 0),
            h('span', { class: 'scorecell__word', text: scoreWord(v) }),
          );
        }),
      ),
      s.comment ? h('p', { class: 'scorecard__comment', text: s.comment }) : null,
      evidence.length ? h('details', { class: 'disclosure' },
        h('summary', {}, icon('quote', 14), `打分引用的项目材料（${evidence.length}）`),
        h('div', { class: 'disclosure__body' },
          h('div', { class: 'scorecard__evidence' },
            evidence.map((t) => h('div', { class: 'evidence' },
              h('span', { class: 'evidence__icon', html: iconSvg('link', 13) }),
              h('span', { text: t }),
            )),
          ),
        ),
      ) : null,
    ),
  );
}

function thinkingBlock(elapsedSec) {
  return h('div', { class: 'thinking', role: 'status', 'aria-live': 'polite' },
    h('div', { class: 'avatar avatar--bot', html: iconSvg('cpu', 16) }),
    h('div', { class: 'thinking__body' },
      h('div', { class: 'thinking__title' },
        '打分官正在评分，出题官在准备下一题',
        h('span', { class: 'dots' }, h('i'), h('i'), h('i')),
      ),
      h('div', { class: 'thinking__sub', text: `一次请求里连跑两个模型 · 已等待 ${elapsedSec}s` }),
    ),
  );
}

/* ============================================================
   视图
   ============================================================ */

export function renderRoom(ctx) {
  const sessionId = ctx.params.id;
  ctx.setTitle('面试间', '会话加载中…');

  const stream = h('div', { class: 'stream', id: 'stream' }, skeleton(4, { block: true }));
  const composerHost = h('div', {});
  const sideHost = h('aside', { class: 'room__side' });

  const root = h('div', { class: 'room view-enter' },
    h('div', { class: 'room__main' }, stream, composerHost),
    sideHost,
  );

  let detail = null;
  let pending = false;
  let pendingTimer = null;

  const scrollToBottom = () => {
    requestAnimationFrame(() => { stream.scrollTop = stream.scrollHeight; });
  };

  /* ---------- 侧栏 ---------- */
  function renderSide() {
    if (!detail) { sideHost.replaceChildren(skeleton(3)); return; }
    const answered = detail.history.filter((r) => r.answer != null);
    const asked = detail.progress?.asked ?? detail.history.length;
    const max = detail.progress?.max ?? 6;
    const project = detail.session.project_id
      ? getState().projects.find((p) => p.id === detail.session.project_id)
      : null;

    sideHost.replaceChildren(
      h('section', { class: 'card side-card' },
        h('div', { class: 'side-card__title' }, '进度', h('span', { class: 'text-xs text-muted', text: '含追问' })),
        h('div', { class: 'progress-ring' },
          h('div', {},
            h('div', { class: 'progress-ring__num' }, String(asked), h('small', { text: ` / ${max}` })),
            h('div', { class: 'progress-ring__label', text: detail.session.status === 'completed' ? '已封顶，面试结束' : '已出问题数' }),
          ),
        ),
        h('div', { class: 'steps', role: 'img', 'aria-label': `已问 ${asked} 题，上限 ${max} 题` },
          Array.from({ length: max }, (_, i) => h('span', {
            class: `step${i < asked - (detail.session.status === 'completed' ? 0 : 1) ? ' is-done' : ''}${i === asked - 1 && detail.session.status !== 'completed' ? ' is-current' : ''}`,
          })),
        ),
      ),

      h('section', { class: 'card side-card' },
        h('div', { class: 'side-card__title' }, '四维表现',
          h('span', { class: 'text-xs text-muted', text: `${answered.length} 次评分` })),
        answered.length
          ? dimStats(aggregateDimensions(detail.history))
          : h('p', { class: 'text-xs text-muted', text: '答完第一题后，这里会给出每个维度的均分。分项呈现，不合成总分。' }),
      ),

      h('section', { class: 'card side-card' },
        h('div', { class: 'side-card__title' }, '会话'),
        kvList([
          ['岗位', detail.session.position || '—', detail.session.position],
          ['状态', detail.session.status === 'completed' ? '已完成' : '进行中'],
          ['项目', project ? project.name : (detail.session.project_id ? '（不在本机记录里）' : '无')],
          ['更新于', formatTime(detail.session.updated_at)],
        ]),
        h('div', { class: 'row' }, copyable(detail.session.id, `${detail.session.id.slice(0, 12)}…`)),
      ),

      h('section', { class: 'card side-card' },
        h('div', { class: 'side-card__title' }, '追问规则'),
        h('ul', { class: 'text-xs text-muted', style: { paddingLeft: '1.1em', lineHeight: '1.75', display: 'grid', gap: '4px' } },
          h('li', { text: '一道题最多追问 3 层，到顶就换题' }),
          h('li', { text: '跑题先拉回一次，再跑题直接换题' }),
          h('li', { text: '均分 ≤ 2 先降级换个角度，仍低就换题' }),
          h('li', { text: '总题量封顶 6 道（含追问）' }),
        ),
      ),
    );
  }

  /* ---------- 输入区 ---------- */
  function renderComposer() {
    const canAnswer = detail && detail.session.status === 'active' && detail.current_question;
    if (!canAnswer) {
      composerHost.replaceChildren(h('div', { class: 'composer' },
        h('div', { class: 'composer__lock' }, icon('check', 16),
          h('span', { text: detail?.session.status === 'completed' ? '这场面试已结束，可以去复盘。' : '当前没有待回答的题目。' })),
      ));
      return;
    }

    const q = detail.current_question;
    const textarea = h('textarea', {
      class: 'composer__input',
      placeholder: '写下你的回答。先给结论，再分点展开；不确定的地方直接说不确定。',
      'aria-label': '你的回答',
      disabled: pending,
    });
    textarea.value = getDraft(sessionId);

    const counter = h('span', { text: `${textarea.value.length} 字` });
    const submitBtn = h('button', { class: 'btn btn--primary', type: 'submit', disabled: pending },
      icon('send', 15), h('span', { class: 'btn__label', text: '提交回答' }));

    const autoGrow = () => {
      textarea.style.height = 'auto';
      textarea.style.height = `${Math.min(textarea.scrollHeight, 320)}px`;
    };
    textarea.addEventListener('input', () => {
      autoGrow();
      counter.textContent = `${textarea.value.length} 字`;
      setDraft(sessionId, textarea.value);
    });
    textarea.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        form.requestSubmit();
      }
    });

    const form = h('form', {
      class: 'composer',
      onsubmit: async (e) => {
        e.preventDefault();
        const text = textarea.value.trim();
        if (!text || pending) return;
        await submitAnswer(text, q);
      },
    },
      h('div', { class: 'row-between' },
        h('span', { class: 'text-xs text-muted' },
          `正在回答：第 ${q.seq} 题`, q.depth > 0 ? ` · 追问第 ${q.depth} 层` : '',
          q.dimension ? ` · 考察${q.dimension}` : ''),
      ),
      textarea,
      h('div', { class: 'composer__foot' },
        h('div', { class: 'composer__meta' },
          counter,
          h('span', {}, h('kbd', { class: 'kbd', text: 'Ctrl' }), ' + ', h('kbd', { class: 'kbd', text: 'Enter' }), ' 提交'),
        ),
        submitBtn,
      ),
    );

    composerHost.replaceChildren(form);
    if (!pending) requestAnimationFrame(() => { autoGrow(); textarea.focus(); });
  }

  /* ---------- 提交 ---------- */
  async function submitAnswer(text, question) {
    pending = true;
    setDraft(sessionId, '');
    const started = Date.now();
    const thinkingHost = h('div', { class: 'msg' }, thinkingBlock(0));
    stream.appendChild(thinkingHost);
    const tick = setInterval(() => {
      const block = thinkingHost.firstElementChild;
      if (block) block.replaceWith(thinkingBlock(Math.round((Date.now() - started) / 1000)));
      stream.scrollTop = stream.scrollHeight;
    }, 1000);
    pendingTimer = tick;

    renderComposer(); // 立刻禁用输入
    scrollToBottom();

    try {
      const res = await api.answer(sessionId, text);
      // 完整的 ScoreResult（含 evidence / on_topic）只在这一个响应里，先存下来
      saveRichScore(sessionId, question.seq ?? 1, question.depth ?? 0, res.score);
      if (res.question) {
        saveQuestionMeta(sessionId, res.question.seq, res.question.depth ?? 0, {
          dimension: res.question.dimension, source: res.question.source,
        });
      }
      const session = getState().sessions.find((s) => s.id === sessionId);
      upsertSession({
        id: sessionId,
        position: detail?.session?.position || session?.position,
        projectId: detail?.session?.project_id || session?.projectId,
        status: res.ended ? 'completed' : 'active',
        asked: res.progress?.asked ?? session?.asked,
        max: res.progress?.max ?? session?.max,
      });
      clearInterval(tick);
      pending = false;
      // 以服务端快照为准重绘：分数挂到哪道题、下一题是什么，都不该由前端猜
      await load({ silent: true });
    } catch (e) {
      thinkingHost.remove();
      clearInterval(tick);
      pending = false;
      setDraft(sessionId, text); // 回答别丢，放回输入框
      renderComposer();
      const msg = errorMessage(e);
      toast('提交失败', { type: 'danger', desc: msg, timeout: 7000 });
      if (e?.status === 409) {
        // 会话已结束 / 没有待答题：以服务端为准重新拉一次
        await load({ silent: true });
      }
    } finally {
      clearInterval(tick);
      pendingTimer = null;
      pending = false;
    }
  }

  /* ---------- 主渲染 ---------- */
  function render() {
    if (!detail) return;

    const nodes = [];
    const { session, history, current_question: current } = detail;

    nodes.push(h('div', { class: 'sysmsg' },
      h('span', { class: 'sysmsg__icon', html: iconSvg('target', 16) }),
      h('div', {},
        h('strong', { text: `岗位：${session.position || '未指定'}` }),
        h('div', { class: 'text-xs text-muted', text: '出题官围绕项目提问，追问官顺着回答往下挖，打分官按四个维度给分。' }),
      ),
    ));

    // history 已按 (seq, depth) 排好；answer 为 null 的那条就是当前待答题
    const rows = [...history];
    const lastRow = rows[rows.length - 1];
    if (current && (!lastRow || lastRow.answer != null || lastRow.depth !== current.depth)) {
      rows.push({
        seq: current.seq, depth: current.depth, dimension: current.dimension,
        question: current.text, source: current.source, answer: null, score: null,
      });
    }

    rows.forEach((row, i) => {
      const isCurrent = row.answer == null && i === rows.length - 1;
      nodes.push(askMessage(row, sessionId, { isCurrent }));
      if (row.answer != null) {
        nodes.push(answerMessage(row));
        if (row.score) nodes.push(scoreCard(row, sessionId));
      }
    });

    if (session.status === 'completed' || !current) {
      const answered = history.filter((r) => r.answer != null).length;
      nodes.push(h('div', { class: 'finale' },
        h('div', { class: 'finale__icon', html: iconSvg('award', 26) }),
        h('div', { class: 'finale__title', text: '面试结束' }),
        h('p', { class: 'finale__desc', text: `一共 ${history.length} 道题，你回答了 ${answered} 道。复盘里有每个维度的均分、逐题分数与扣分点评。` }),
        h('div', { class: 'finale__actions' },
          h('a', { class: 'btn btn--primary', href: `#/interview/${encodeURIComponent(sessionId)}/report` }, icon('barChart', 16), '查看复盘'),
          h('a', { class: 'btn btn--secondary', href: '#/interview' }, icon('plus', 16), '再来一场'),
        ),
      ));
    }

    stream.replaceChildren(...nodes);
    renderComposer();
    renderSide();
    scrollToBottom();
  }

  /* ---------- 加载 ---------- */
  async function load({ silent = false } = {}) {
    try {
      const data = await api.detail(sessionId, { signal: ctx.signal });
      detail = data;
      // 当前题带着 dimension / source，history 里没有：趁现在补进本地缓存
      const cur = data.current_question;
      if (cur) {
        saveQuestionMeta(sessionId, cur.seq, cur.depth ?? 0, { dimension: cur.dimension, source: cur.source });
      }
      const session = getState().sessions.find((s) => s.id === sessionId);
      upsertSession({
        id: sessionId,
        position: data.session.position,
        projectId: data.session.project_id,
        status: data.session.status,
        asked: data.progress?.asked ?? data.history.length,
        max: data.progress?.max ?? 6,
        updatedAt: data.session.updated_at,
      });
      ctx.setTitle(data.session.position || '面试间', `会话 ${sessionId.slice(0, 8)}… · ${data.history.length} 道题`);
      ctx.setActions(
        h('a', { class: 'btn btn--secondary btn--sm', href: `#/interview/${encodeURIComponent(sessionId)}/report` },
          icon('barChart', 14), '复盘'),
        h('button', {
          class: 'btn btn--ghost btn--sm',
          type: 'button',
          title: '重新从服务端拉取快照',
          onclick: () => load().then(() => toast('已同步最新状态', { type: 'ok', timeout: 1600 })),
        }, icon('refresh', 14), '同步'),
      );
      render();
    } catch (e) {
      if (e?.kind === 'abort') return;
      if (!silent) {
        const notFound = e?.status === 404;
        root.replaceChildren(h('div', { class: 'card card--pad' },
          emptyState({
            iconName: notFound ? 'search' : 'alert',
            title: notFound ? '找不到这场面试' : '加载失败',
            desc: notFound
              ? '后端没有这个 session_id 的记录。如果它是别的数据库里的会话，这里恢复不了。'
              : errorMessage(e),
            action: h('div', { class: 'row-wrap', style: { justifyContent: 'center' } },
              h('a', { class: 'btn btn--primary', href: '#/interview' }, icon('arrowLeft', 15), '回到面试间'),
              !notFound ? h('button', { class: 'btn btn--secondary', type: 'button', onclick: () => load() }, icon('refresh', 15), '重试') : null,
            ),
          }),
        ));
        ctx.setTitle('面试间', notFound ? '会话不存在' : '加载失败');
      }
      toast('加载面试失败', { type: 'danger', desc: errorMessage(e) });
    }
  }

  ctx.onCleanup(() => { if (pendingTimer) clearInterval(pendingTimer); });
  load();

  return root;
}
