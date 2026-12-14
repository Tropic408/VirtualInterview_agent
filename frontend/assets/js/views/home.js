/**
 * 工作台：服务状态 + 流程入口 + 最近会话。
 */
import { h, icon, iconSvg, emptyState, badge, formatTime, toast, skeleton } from '../dom.js';
import { apiLabel } from '../api.js';
import { getState } from '../store.js';
import { onHealth, refreshHealth } from '../health.js';
import { probeList, sectionTitle } from './shared.js';

const FLOW = [
  ['上传项目 zip', '本地扫描目录树、文件类型与依赖清单，模型只读信息密度最高的 15 个文件'],
  ['生成画像', '从确定性证据推导技术栈、语言分布、规模与结构，摘要只做上下文'],
  ['出题与追问', '出题官按维度出题，追问官按追问链往下挖，最深三层'],
  ['四维打分', '正确性 / 深度 / 条理 / 表达 分项给分，不合成总分'],
];

export function renderHome(ctx) {
  ctx.setTitle('工作台', '服务状态、流程入口与最近的面试');

  const refreshBtn = h('button', { class: 'btn btn--ghost btn--sm', type: 'button' },
    icon('refresh', 14), '刷新');
  refreshBtn.addEventListener('click', async () => {
    refreshBtn.disabled = true;
    await refreshHealth();
    refreshBtn.disabled = false;
    toast('依赖探针已刷新', { type: 'ok', timeout: 1600 });
  });

  ctx.setActions(refreshBtn);

  const probesBox = h('div', {}, skeleton(3));
  const statusFoot = h('div', { class: 'text-xs text-muted' });

  const off = onHealth((snap) => {
    probesBox.replaceChildren(
      snap.data ? probeList(snap.data.checks) : h('div', { class: 'alert alert--danger' },
        h('span', { class: 'alert__icon', html: iconSvg('alert', 18) }),
        h('div', { class: 'alert__body' },
          h('div', { class: 'alert__title', text: '拿不到探针结果' }),
          h('div', { text: snap.error || '后端未响应' }),
        ),
      ),
    );
    statusFoot.textContent = snap.checkedAt
      ? `最近检查 ${formatTime(snap.checkedAt.toISOString(), { withDate: false })} · ${apiLabel()}`
      : apiLabel();
  });
  ctx.onCleanup(off);
  refreshHealth();

  /* ---------- 最近会话 ---------- */
  const sessionsBox = h('div', {});
  const renderSessions = () => {
    const { sessions, projects } = getState();
    if (!sessions.length) {
      sessionsBox.replaceChildren(emptyState({
        iconName: 'message',
        title: '还没有面试记录',
        desc: '上传一个项目（或者直接填岗位），出题官会围绕你的项目提问。',
        action: h('a', { class: 'btn btn--primary', href: '#/interview' }, icon('play', 16), '开始第一场'),
      }));
      return;
    }
    const byId = Object.fromEntries(projects.map((p) => [p.id, p]));
    sessionsBox.replaceChildren(h('div', { class: 'list' },
      sessions.slice(0, 5).map((s) => {
        const project = s.projectId ? byId[s.projectId] : null;
        return h('button', {
          class: 'list__item',
          type: 'button',
          onclick: () => ctx.navigate(`/interview/${s.id}`),
        },
          h('div', { class: 'avatar', html: iconSvg('message', 16) }),
          h('div', { class: 'list__main' },
            h('span', { class: 'list__title', text: s.position || '未命名岗位' }),
            h('span', { class: 'list__sub', text: [project?.name, `最近更新 ${formatTime(s.updatedAt)}`].filter(Boolean).join(' · ') }),
          ),
          h('div', { class: 'list__aside' },
            h('span', { class: 'text-xs text-muted nowrap', text: `${s.asked ?? 0}/${s.max ?? 6} 题` }),
            badge(s.status === 'completed' ? '已完成' : '进行中', s.status === 'completed' ? 'ok' : 'brand', { dot: true }),
          ),
        );
      }),
    ));
  };
  renderSessions();
  const offStore = ctx.onStoreChange(renderSessions);
  ctx.onCleanup(offStore);

  /* ---------- 页面 ---------- */
  return h('div', { class: 'stack view-enter' },
    h('section', { class: 'hero' },
      h('div', { class: 'hero__body' },
        h('span', { class: 'hero__eyebrow' }, icon('layers', 14), 'LangGraph · 三角色工作流'),
        h('h2', { class: 'hero__title', text: '让项目自己开口问你' }),
        h('p', {
          class: 'hero__desc',
          text: '上传一份项目源码，出题官围绕你真实写过的代码提问，追问官顺着回答往下挖三层，打分官按四个维度给出分项分数与扣分依据。断线了也能从快照接着答。',
        }),
        h('div', { class: 'hero__actions' },
          h('a', { class: 'btn btn--primary btn--lg', href: '#/interview' }, icon('play', 16), '开始一场面试'),
          h('a', { class: 'btn btn--secondary btn--lg', href: '#/project' }, icon('upload', 16), '上传项目'),
        ),
      ),
      h('div', { class: 'hero__aside' },
        h('div', { class: 'flow' },
          FLOW.map(([t, d]) => h('div', { class: 'flow__step' },
            h('span', { class: 'flow__num' }),
            h('div', { class: 'flow__text' }, h('strong', { text: t }), h('span', { text: d })),
          )),
        ),
      ),
    ),

    h('div', { class: 'grid grid-2' },
      h('section', { class: 'card' },
        h('div', { class: 'card__head' },
          h('div', {},
            h('h2', { text: '依赖探针' }),
            h('p', { text: 'GET /health：四项全通 200，部分通 degraded，全挂 503' }),
          ),
          h('span', { class: 'badge', id: 'healthBadge' }, '实时'),
        ),
        h('div', { class: 'card__body stack-sm' }, probesBox, statusFoot),
      ),

      h('section', { class: 'card' },
        h('div', { class: 'card__head' },
          h('div', {},
            h('h2', { text: '最近的面试' }),
            h('p', { text: '会话 id 记在浏览器本地，凭 id 随时恢复' }),
          ),
          h('a', { class: 'btn btn--ghost btn--sm', href: '#/interview' }, '全部', icon('arrowRight', 14)),
        ),
        h('div', { class: 'card__body--tight' }, sessionsBox),
      ),
    ),

    h('section', { class: 'card card--pad stack-sm' },
      sectionTitle('这条链路上的其余能力'),
      h('div', { class: 'grid grid-3' },
        h('a', { class: 'card card--interactive card--tight stack-sm', href: '#/knowledge', style: { color: 'inherit' } },
          h('div', { class: 'row' }, h('span', { class: 'avatar', html: iconSvg('book', 16) }), h('strong', { text: '知识库问答' })),
          h('p', { class: 'text-sm text-muted', text: '上传 pdf / docx / md / txt，切块入 rag_kb，提问时返回带引用的回答。' }),
        ),
        h('a', { class: 'card card--interactive card--tight stack-sm', href: '#/resume', style: { color: 'inherit' } },
          h('div', { class: 'row' }, h('span', { class: 'avatar', html: iconSvg('file', 16) }), h('strong', { text: '简历存档' })),
          h('p', { class: 'text-sm text-muted', text: '一期只存原文与预览，简历评判链路在二期。' }),
        ),
        h('a', { class: 'card card--interactive card--tight stack-sm', href: '#/project', style: { color: 'inherit' } },
          h('div', { class: 'row' }, h('span', { class: 'avatar', html: iconSvg('package', 16) }), h('strong', { text: '项目资产' })),
          h('p', { class: 'text-sm text-muted', text: '同一份项目重复上传走指纹幂等，不会再花一次模型的钱。' }),
        ),
      ),
    ),
  );
}
