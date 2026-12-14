/**
 * 复盘报告：四维均分、逐题矩阵、逐题回顾、导出。
 *
 * 刻意不给总分：后端 answers 表就不存总分，这里也只呈现分项，
 * 免得「表达好但技术错」和「技术对但说不清」被压成同一个数。
 */
import {
  h, icon, iconSvg, alertBox, badge, dimChip, scoreLevel, toast, skeleton,
  emptyState, copyText, downloadText, formatTime, copyable,
} from '../dom.js';
import { api, errorMessage } from '../api.js';
import { getQuestionMeta, getRichScore, getState } from '../store.js';
import {
  DIMENSIONS, aggregateDimensions, buildReportMarkdown, dimStats, radarSvg, scoreWord,
} from './shared.js';

function matrixTable(history) {
  const rows = history.map((r) => {
    const label = r.depth > 0 ? `第 ${r.seq} 题 · 追问 ${r.depth}` : `第 ${r.seq} 题`;
    return h('tr', {},
      h('td', {}, h('span', { class: 'text-xs', text: label })),
      DIMENSIONS.map((d) => {
        const v = r.score?.[d];
        return h('td', {},
          v == null
            ? h('span', { class: 'heat heat--empty', title: '未作答' }, '—')
            : h('span', { class: 'heat score', 'data-level': scoreLevel(v), title: `${d} ${v} / 5 · ${scoreWord(v)}` }, String(v)),
        );
      }),
    );
  });

  return h('div', { class: 'table-wrap' },
    h('table', { class: 'matrix' },
      h('thead', {}, h('tr', {},
        h('th', { text: '题目' }),
        DIMENSIONS.map((d) => h('th', {}, dimChip(d))),
      )),
      h('tbody', {}, rows),
    ),
  );
}

function reviewList(history, sessionId) {
  return h('div', { class: 'review' },
    history.map((r, i) => {
      const rich = getRichScore(sessionId, r.seq, r.depth);
      const meta = getQuestionMeta(sessionId, r.seq, r.depth);
      const dim = r.dimension || meta?.dimension;
      const offTopic = rich && rich.on_topic === false;
      return h('article', { class: 'review-item' },
        h('div', { class: 'review-item__head' },
          h('span', { class: 'text-xs text-muted', text: `${i + 1}.` }),
          h('strong', { class: 'text-sm', text: r.depth > 0 ? `第 ${r.seq} 题 · 追问第 ${r.depth} 层` : `第 ${r.seq} 题` }),
          r.dimension || dim ? dimChip(dim) : null,
          offTopic ? badge('跑题', 'danger', { dot: true }) : null,
          r.answer == null ? badge('未作答', 'warn') : null,
        ),
        h('p', { class: 'review-item__q', text: r.question }),
        h('div', { class: 'review-item__a', text: r.answer ?? '（没有作答）' }),
        r.score ? h('div', { class: 'row-wrap' },
          DIMENSIONS.map((d) => h('span', { class: 'chip score', 'data-level': scoreLevel(r.score[d]) },
            h('span', { text: d }),
            h('strong', { text: String(r.score[d] ?? '—') }),
          )),
        ) : null,
        r.score?.comment ? h('p', { class: 'review-item__comment', text: r.score.comment }) : null,
        rich?.evidence?.length ? h('details', { class: 'disclosure' },
          h('summary', {}, icon('quote', 14), `打分引用的项目材料（${rich.evidence.length}）`),
          h('div', { class: 'disclosure__body stack-sm' },
            rich.evidence.map((t) => h('div', { class: 'evidence' },
              h('span', { class: 'evidence__icon', html: iconSvg('link', 13) }),
              h('span', { text: t }),
            )),
          ),
        ) : null,
      );
    }),
  );
}

export function renderReport(ctx) {
  const sessionId = ctx.params.id;
  ctx.setTitle('复盘', '加载中…');

  const body = h('div', { class: 'stack' }, h('div', { class: 'card card--pad' }, skeleton(4, { block: true })));
  const root = h('div', { class: 'report view-enter' }, body);

  async function load() {
    try {
      const detail = await api.detail(sessionId, { signal: ctx.signal });
      const { session, history } = detail;
      const answered = history.filter((r) => r.answer != null);
      const dims = aggregateDimensions(history);
      const project = session.project_id
        ? getState().projects.find((p) => p.id === session.project_id)
        : null;
      const radarValues = Object.fromEntries(dims.map((d) => [d.dimension, d.avg ?? 0]));

      ctx.setTitle(`复盘 · ${session.position || '面试'}`, `${history.length} 道题 · 已答 ${answered.length} 道`);

      const md = () => buildReportMarkdown({ session, history, projectName: project?.name });

      ctx.setActions(
        h('button', {
          class: 'btn btn--secondary btn--sm',
          type: 'button',
          onclick: async () => {
            const ok = await copyText(md());
            toast(ok ? '复盘已复制到剪贴板' : '复制失败', { type: ok ? 'ok' : 'danger', timeout: 2000 });
          },
        }, icon('copy', 14), '复制 Markdown'),
        h('button', {
          class: 'btn btn--primary btn--sm',
          type: 'button',
          onclick: () => {
            downloadText(`面试复盘-${(session.position || '面试').replace(/[\\/:*?"<>|]/g, '_')}.md`, md());
            toast('已导出 Markdown', { type: 'ok', timeout: 2000 });
          },
        }, icon('download', 14), '导出'),
      );

      if (!history.length) {
        body.replaceChildren(h('div', { class: 'card card--pad' },
          emptyState({
            iconName: 'barChart',
            title: '这场面试还没有内容',
            desc: '先答一道题，复盘才有东西可看。',
            action: h('a', { class: 'btn btn--primary', href: `#/interview/${encodeURIComponent(sessionId)}` }, '回到面试间'),
          }),
        ));
        return;
      }

      body.replaceChildren(
        h('section', { class: 'card report__head' },
          h('div', {},
            h('h2', { class: 'report__title', text: session.position || '未命名岗位' }),
            h('div', { class: 'report__meta' },
              h('span', {}, icon('list', 13), `${history.length} 道题 · 已答 ${answered.length}`),
              h('span', {}, icon('clock', 13), `更新于 ${formatTime(session.updated_at)}`),
              project ? h('span', {}, icon('package', 13), project.name) : null,
              h('span', {}, icon('activity', 13), session.status === 'completed' ? '已完成' : '进行中'),
            ),
          ),
          h('div', { class: 'row-wrap' },
            copyable(session.id, `${session.id.slice(0, 12)}…`),
            h('a', { class: 'btn btn--secondary btn--sm', href: `#/interview/${encodeURIComponent(sessionId)}` },
              icon('arrowLeft', 14), '回到面试间'),
          ),
        ),

        alertBox('info', '为什么不给总分',
          '四个维度衡量的是不同的东西：把「技术对但说不清」和「表达好但技术错」压成一个数，扣分点就没了。分项呈现，弱项才看得见。'),

        h('div', { class: 'grid grid-2' },
          h('section', { class: 'card card--pad stack' },
            h('div', { class: 'row-between' },
              h('h3', { text: '四维均分' }),
              h('span', { class: 'text-xs text-muted', text: '1–5 分，越高越好' }),
            ),
            dimStats(dims),
          ),
          h('section', { class: 'card card--pad stack' },
            h('div', { class: 'row-between' },
              h('h3', { text: '能力形状' }),
              h('span', { class: 'text-xs text-muted', text: '越靠外越强' }),
            ),
            h('div', { class: 'radar-wrap' }, radarSvg(radarValues)),
            h('p', { class: 'text-xs text-muted text-center', text: answered.length ? '基于已作答的题目，虚线处为 1–5 的刻度' : '还没有评分数据' }),
          ),
        ),

        h('section', { class: 'card' },
          h('div', { class: 'card__head' },
            h('div', {},
              h('h2', { text: '逐题矩阵' }),
              h('p', { text: '同一道题（含追问链）在四个维度上的得分' }),
            ),
          ),
          h('div', { class: 'card__body--tight' }, matrixTable(history)),
        ),

        h('section', { class: 'card' },
          h('div', { class: 'card__head' },
            h('div', {},
              h('h2', { text: '逐题回顾' }),
              h('p', { text: '问题、你的回答、分项分数与扣分点评' }),
            ),
          ),
          h('div', { class: 'card__body' }, reviewList(history, sessionId)),
        ),
      );
    } catch (e) {
      if (e?.kind === 'abort') return;
      body.replaceChildren(h('div', { class: 'card card--pad' },
        emptyState({
          iconName: 'alert',
          title: '复盘加载失败',
          desc: errorMessage(e),
          action: h('div', { class: 'row-wrap', style: { justifyContent: 'center' } },
            h('button', { class: 'btn btn--primary', type: 'button', onclick: () => load() }, icon('refresh', 15), '重试'),
            h('a', { class: 'btn btn--secondary', href: '#/interview' }, '回到面试间'),
          ),
        }),
      ));
      ctx.setTitle('复盘', '加载失败');
    }
  }

  load();
  return root;
}
