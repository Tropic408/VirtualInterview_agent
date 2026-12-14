/**
 * 项目库：上传 zip → 摘要 → 本地记住 project_id，后续开面试直接复用。
 *
 * 后端只返回 { project_id, summary, cached }，画像要等开面试时才带回来，
 * 所以这里的画像只在「拿这个项目开过面试」之后才有。
 */
import {
  h, icon, iconSvg, emptyState, badge, copyable, formatTime, toast, alertBox, formatBytes,
} from '../dom.js';
import { api, errorMessage } from '../api.js';
import { addProject, getState, removeProject, subscribe } from '../store.js';
import { dropzone, sectionTitle } from './shared.js';

const MAX_ZIP_MB = 200;

function profileBlock(profile) {
  if (!profile) {
    return h('p', { class: 'text-xs text-muted', text: '画像在开面试时由后端从确定性证据推导，这里暂时没有。' });
  }
  const langs = Object.entries(profile.languages || {}).sort((a, b) => b[1] - a[1]);
  const total = langs.reduce((a, [, n]) => a + n, 0) || 1;

  return h('div', { class: 'profile-grid' },
    profile.tech_stack?.length ? h('div', { class: 'profile-row' },
      h('span', { class: 'profile-row__label', text: '技术栈（来自依赖清单）' }),
      h('div', { class: 'profile-row__value' }, profile.tech_stack.slice(0, 14).map((t) => h('span', { class: 'chip', text: t }))),
    ) : null,
    langs.length ? h('div', { class: 'profile-row' },
      h('span', { class: 'profile-row__label', text: `语言分布 · ${profile.scale || ''}` }),
      h('div', { class: 'langbar' },
        langs.slice(0, 6).map(([ext, n]) =>
          h('div', { class: 'langbar__seg', style: { width: `${(n / total) * 100}%` }, title: `${ext} ${n} 个` })),
      ),
      h('div', { class: 'lang-legend' },
        langs.slice(0, 6).map(([ext, n]) => h('span', {}, h('i'), `${ext} ${n}`)),
      ),
    ) : null,
    profile.structure?.length ? h('div', { class: 'profile-row' },
      h('span', { class: 'profile-row__label', text: '一级目录' }),
      h('div', { class: 'profile-row__value' }, profile.structure.map((s) => h('span', { class: 'chip chip--mono', text: s }))),
    ) : null,
  );
}

export function renderProject(ctx) {
  ctx.setTitle('项目库', '上传源码 zip，拿到可复用的项目摘要与画像');

  const resultBox = h('div', {});

  const dz = dropzone({
    title: '把项目 zip 拖到这里，或点击选择',
    hint: `单个 zip · 建议不含 node_modules / .venv / .git · 上限 ${MAX_ZIP_MB} MB`,
    accept: '.zip,application/zip',
    onFile: async (file) => {
      if (!/\.zip$/i.test(file.name)) {
        toast('只接受 .zip', { type: 'warn', desc: '后端按 zip 解压，其它格式请先打包。' });
        return;
      }
      if (file.size > MAX_ZIP_MB * 1024 * 1024) {
        toast('文件过大', { type: 'warn', desc: `${formatBytes(file.size)}，超过 ${MAX_ZIP_MB} MB。` });
        return;
      }

      dz.setBusy(true, `${file.name} · ${formatBytes(file.size)}`);
      dz.setProgress(0, '上传中 0%');
      const started = Date.now();
      try {
        const res = await api.uploadProject(file, {
          onProgress: (p) => dz.setProgress(p, `上传中 ${p}%`),
        });
        dz.setProgress(null, '模型正在读项目骨架…');
        const proj = {
          id: res.project_id,
          name: file.name.replace(/\.zip$/i, ''),
          summary: res.summary,
          cached: !!res.cached,
          createdAt: new Date().toISOString(),
        };
        addProject(proj);
        const secs = ((Date.now() - started) / 1000).toFixed(1);
        resultBox.replaceChildren(alertBox(
          res.cached ? 'info' : 'ok',
          res.cached ? '指纹命中，直接复用了已有摘要' : '项目解析完成',
          `${proj.name} · project_id ${res.project_id} · 用时 ${secs}s${res.cached ? ' · 这次没有调用模型' : ''}`,
        ));
        toast(res.cached ? '命中缓存，未重复解析' : '项目已入库', { type: 'ok', timeout: 2600 });
      } catch (e) {
        resultBox.replaceChildren(alertBox('danger', '解析失败', errorMessage(e)));
        toast('项目解析失败', { type: 'danger', desc: errorMessage(e) });
      } finally {
        dz.setBusy(false);
        dz.setProgress(0, '');
      }
    },
  });

  /* ---------- 项目列表 ---------- */
  const listBox = h('div', {});
  const renderList = () => {
    const { projects } = getState();
    if (!projects.length) {
      listBox.replaceChildren(emptyState({
        iconName: 'package',
        title: '还没有项目资产',
        desc: '上传一个 zip 之后，摘要会缓存在这里，之后开面试不用再传一次。',
      }));
      return;
    }
    listBox.replaceChildren(h('div', { class: 'grid grid-2' },
      projects.map((p) => h('article', { class: 'card project-card' },
        h('div', { class: 'project-card__head' },
          h('span', { class: 'avatar avatar--lg', html: iconSvg('package', 18) }),
          h('div', { style: { flex: '1', minWidth: '0' } },
            h('div', { class: 'project-card__name truncate', text: p.name, title: p.name }),
            h('div', { class: 'project-card__id', text: `${formatTime(p.createdAt)} · ${p.id}` }),
          ),
          p.cached ? badge('缓存命中', 'info') : badge('新解析', 'ok'),
        ),
        h('p', { class: 'project-card__summary clamp-3', text: p.summary || '（没有摘要）', title: p.summary || '' }),
        profileBlock(p.profile),
        h('div', { class: 'row-wrap' },
          h('a', { class: 'btn btn--primary btn--sm', href: `#/interview?project=${encodeURIComponent(p.id)}` },
            icon('play', 14), '用它开一场面试'),
          copyable(p.id, `${p.id.slice(0, 12)}…`),
          h('span', { class: 'spacer' }),
          h('button', {
            class: 'btn btn--ghost btn--sm',
            type: 'button',
            title: '只从本机列表移除，服务端数据不受影响',
            onclick: () => { removeProject(p.id); toast('已从本地列表移除', { type: 'info', timeout: 2000 }); },
          }, icon('trash', 14), '移除'),
        ),
      )),
    ));
  };
  renderList();
  ctx.onCleanup(subscribe(renderList));

  return h('div', { class: 'stack view-enter' },
    h('section', { class: 'card card--pad stack' },
      h('div', { class: 'row-between' },
        h('div', {},
          h('h2', { text: '上传项目' }),
          h('p', { class: 'text-sm text-muted', text: 'POST /api/project · 同一份项目按指纹幂等，重复上传不会重复调模型' }),
        ),
      ),
      dz.el,
      resultBox,
      h('div', { class: 'grid grid-3' },
        h('div', { class: 'stack-sm' },
          h('div', { class: 'row' }, icon('search', 15), h('strong', { class: 'text-sm', text: '零 token 的部分先做' })),
          h('p', { class: 'text-xs text-muted', text: '目录树、文件类型统计、依赖清单由本地扫描产出，是确定性证据；模型只读信息密度最高的 15 个文件。' }),
        ),
        h('div', { class: 'stack-sm' },
          h('div', { class: 'row' }, icon('trash', 15), h('strong', { class: 'text-sm', text: '自动跳过的内容' })),
          h('p', { class: 'text-xs text-muted', text: '.git / .venv / node_modules 等目录，二进制与大文件，超过 1 MB 的单文件；压缩包超过 2 万条目会被拒绝。' }),
        ),
        h('div', { class: 'stack-sm' },
          h('div', { class: 'row' }, icon('target', 15), h('strong', { class: 'text-sm', text: '画像只认证据' })),
          h('p', { class: 'text-xs text-muted', text: '技术栈来自依赖清单，不从摘要里猜。根目录没有依赖清单的项目，技术栈会为空。' }),
        ),
      ),
    ),

    h('section', { class: 'stack' },
      sectionTitle('已解析的项目'),
      listBox,
    ),
  );
}
