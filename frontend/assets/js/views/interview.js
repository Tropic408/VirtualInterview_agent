/**
 * 面试间入口：新建一场面试，或从本地记录恢复一场。
 */
import {
  h, icon, iconSvg, emptyState, badge, toast, alertBox, formatTime, formatBytes,
} from '../dom.js';
import { api, errorMessage } from '../api.js';
import { addProject, getState, removeSession, subscribe, upsertSession } from '../store.js';
import { dropzone, sectionTitle } from './shared.js';

const POSITION_PRESETS = [
  '后端开发（RAG / LLM 应用）',
  'Python 后端开发',
  'AI 应用工程师',
  '数据平台工程师',
  '全栈开发（Vue + FastAPI）',
];

const MAX_POSITION = 64; // interview_sessions.position 是 String(64)

export function renderInterview(ctx) {
  ctx.setTitle('面试间', '新建一场，或凭 session_id 恢复');

  /* ---------- 表单状态 ---------- */
  const state = {
    position: '',
    mode: 'project',          // project | upload | manual | none
    projectId: ctx.query.project || null,
    profileSummary: '',
    busy: false,
  };
  if (state.projectId && !getState().projects.some((p) => p.id === state.projectId)) {
    state.projectId = null;
    state.mode = 'none';
  }

  const positionInput = h('input', {
    class: 'input',
    type: 'text',
    maxlength: String(MAX_POSITION),
    placeholder: '例如：后端开发（RAG / LLM 应用）',
    value: state.position,
    id: 'positionInput',
  });
  const positionCount = h('span', { class: 'text-xs text-muted', text: `0/${MAX_POSITION}` });
  const positionErr = h('div', { class: 'field__error', hidden: true });

  positionInput.addEventListener('input', () => {
    state.position = positionInput.value;
    positionCount.textContent = `${positionInput.value.length}/${MAX_POSITION}`;
    if (positionInput.value.trim()) {
      positionErr.hidden = true;
      positionInput.classList.remove('is-invalid');
    }
  });

  const presetRow = h('div', { class: 'row-wrap' },
    POSITION_PRESETS.map((p) => h('button', {
      class: 'chip chip-btn',
      type: 'button',
      onclick: () => {
        positionInput.value = p;
        positionInput.dispatchEvent(new Event('input'));
      },
    }, p)),
  );

  /* ---------- 出题依据 ---------- */
  const modeBox = h('div', { class: 'option-list' });
  const modeExtra = h('div', {});

  const uploadDz = dropzone({
    title: '上传项目 zip',
    hint: '上传成功后自动选中这份项目',
    accept: '.zip,application/zip',
    onFile: async (file) => {
      if (!/\.zip$/i.test(file.name)) {
        toast('只接受 .zip', { type: 'warn' });
        return;
      }
      uploadDz.setBusy(true, `${file.name} · ${formatBytes(file.size)}`);
      uploadDz.setProgress(0, '上传中 0%');
      try {
        const res = await api.uploadProject(file, { onProgress: (p) => uploadDz.setProgress(p, `上传中 ${p}%`) });
        uploadDz.setProgress(null, '模型正在读项目骨架…');
        addProject({
          id: res.project_id,
          name: file.name.replace(/\.zip$/i, ''),
          summary: res.summary,
          cached: !!res.cached,
          createdAt: new Date().toISOString(),
        });
        state.projectId = res.project_id;
        state.mode = 'project';
        renderModes();
        toast(res.cached ? '命中缓存，已复用摘要' : '项目已解析', { type: 'ok' });
      } catch (e) {
        toast('上传失败', { type: 'danger', desc: errorMessage(e) });
      } finally {
        uploadDz.setBusy(false);
        uploadDz.setProgress(0, '');
      }
    },
  });

  const manualArea = h('textarea', {
    class: 'textarea',
    rows: '5',
    placeholder: '用几句话描述你的项目：做了什么、用了哪些技术、你在其中的角色。\n出题官会围绕这段描述提问。',
  });
  manualArea.addEventListener('input', () => { state.profileSummary = manualArea.value; });

  function renderModes() {
    const { projects } = getState();
    // 本地项目被清空后，选中的「用已解析的项目」会落空：退回「只按岗位问」
    if (state.mode === 'project' && !projects.length) state.mode = 'none';
    const modes = [
      {
        key: 'project',
        title: '用已解析的项目',
        desc: projects.length ? `本地有 ${projects.length} 个项目可选` : '本地还没有项目，先去「项目库」上传，或选下面两项之一',
        disabled: !projects.length,
      },
      { key: 'upload', title: '现传一个 zip', desc: '上传后回到「用已解析的项目」并自动选中' },
      { key: 'manual', title: '手写画像摘要', desc: '不传代码，直接描述项目（走 profile_summary）' },
      { key: 'none', title: '只按岗位问', desc: '不给项目上下文，出题官只依据岗位与面经出题' },
    ];

    modeBox.replaceChildren(...modes.map((m) => h('button', {
      class: `option${state.mode === m.key ? ' is-selected' : ''}`,
      type: 'button',
      disabled: m.disabled,
      style: m.disabled ? { opacity: '0.5', cursor: 'not-allowed' } : null,
      onclick: () => { state.mode = m.key; renderModes(); },
    },
      h('span', { class: 'option__radio' }),
      h('span', { class: 'option__main' },
        h('span', { class: 'option__title', text: m.title }),
        h('span', { class: 'option__desc', text: m.desc }),
      ),
    )));

    const extra = [];
    if (state.mode === 'project' && projects.length) {
      if (!projects.some((p) => p.id === state.projectId)) state.projectId = projects[0].id;
      extra.push(h('div', { class: 'field' },
        h('label', { class: 'field__label', for: 'projectSelect', text: '选择项目' }),
        h('select', {
          class: 'select',
          id: 'projectSelect',
          onchange: (e) => { state.projectId = e.target.value; },
        }, projects.map((p) => h('option', { value: p.id, selected: p.id === state.projectId }, `${p.name}（${p.id.slice(0, 8)}…）`))),
        h('div', { class: 'field__hint', text: '后端会取这份项目的摘要生成画像，并在整场面试里保持一致。' }),
      ));
    } else if (state.mode === 'upload') {
      extra.push(uploadDz.el);
    } else if (state.mode === 'manual') {
      extra.push(h('div', { class: 'field' },
        h('label', { class: 'field__label', for: 'manualProfile' }, '画像摘要', h('span', { class: 'req', text: '*' })),
        manualArea,
        h('div', { class: 'field__hint', text: '这段文本会原样进入出题 prompt。写得越具体，题目越贴近你做过的事。' }),
      ));
    } else if (state.mode === 'none') {
      extra.push(alertBox('info', '没有项目上下文', '题目会更偏通用面经，深度追问也会弱一些。适合只想练表达与条理。'));
    }
    modeExtra.replaceChildren(...extra);
  }
  renderModes();
  ctx.onCleanup(subscribe(renderModes));

  /* ---------- 提交 ---------- */
  const startBtn = h('button', { class: 'btn btn--primary btn--lg btn--block', type: 'submit' },
    icon('play', 16), h('span', { class: 'btn__label', text: '开始面试' }));
  const startHint = h('div', { class: 'text-xs text-muted text-center', text: '开始后会先跑一次出题模型，通常需要几秒。' });

  const form = h('form', {
    class: 'card starter',
    onsubmit: async (e) => {
      e.preventDefault();
      if (state.busy) return;

      const position = positionInput.value.trim();
      if (!position) {
        positionErr.textContent = '岗位不能为空';
        positionErr.hidden = false;
        positionInput.classList.add('is-invalid');
        positionInput.focus();
        return;
      }
      if (state.mode === 'manual' && !state.profileSummary.trim()) {
        toast('请先写几句画像摘要', { type: 'warn' });
        manualArea.focus();
        return;
      }

      const payload = { position };
      if (state.mode === 'project' && state.projectId) payload.project_id = state.projectId;
      if (state.mode === 'manual') payload.profile_summary = state.profileSummary.trim();

      state.busy = true;
      startBtn.disabled = true;
      startBtn.classList.add('is-loading');
      startBtn.querySelector('.btn__label').textContent = '出题官正在出题…';
      startHint.textContent = '这一次调用会连跑两次模型（出题 + 第一问），请稍候。';

      try {
        const res = await api.startInterview(payload);
        // 画像只在 start 的响应里出现一次：顺手存进项目卡片，之后不用再开一场才能看到
        if (res.profile && payload.project_id) {
          const existing = getState().projects.find((p) => p.id === payload.project_id);
          if (existing) addProject({ ...existing, profile: res.profile });
        }
        upsertSession({
          id: res.session_id,
          position,
          status: 'active',
          projectId: payload.project_id || null,
          asked: res.progress?.asked ?? 1,
          max: res.progress?.max ?? 6,
        });
        ctx.navigate(`/interview/${res.session_id}`);
      } catch (e) {
        const msg = errorMessage(e);
        if (e?.status === 404 && payload.project_id) {
          toast('项目在后端不存在', { type: 'danger', desc: '本地记录可能来自另一套数据库。换一个项目或重新上传。' });
        } else {
          toast('开面试失败', { type: 'danger', desc: msg });
        }
        startHint.textContent = msg;
      } finally {
        state.busy = false;
        startBtn.disabled = false;
        startBtn.classList.remove('is-loading');
        startBtn.querySelector('.btn__label').textContent = '开始面试';
      }
    },
  },
    h('div', { class: 'starter__group' },
      h('div', { class: 'field' },
        h('label', { class: 'field__label', for: 'positionInput' }, '目标岗位', h('span', { class: 'req', text: '*' })),
        positionInput,
        h('div', { class: 'row-between' }, positionErr, positionCount),
      ),
      presetRow,
    ),
    h('div', { class: 'starter__group' },
      h('div', { class: 'field__label', text: '出题依据' }),
      modeBox,
      modeExtra,
    ),
    h('div', { class: 'starter__group' }, startBtn, startHint),
  );

  /* ---------- 历史会话 ---------- */
  const historyBox = h('div', {});
  const renderHistory = () => {
    const { sessions, projects } = getState();
    if (!sessions.length) {
      historyBox.replaceChildren(emptyState({
        iconName: 'message',
        title: '还没有面试记录',
        desc: '左边填好岗位就能开一场。会话 id 会记在浏览器里，刷新或断线后可以接着答。',
      }));
      return;
    }
    const byId = Object.fromEntries(projects.map((p) => [p.id, p]));
    historyBox.replaceChildren(h('div', { class: 'list' },
      sessions.map((s) => {
        const project = s.projectId ? byId[s.projectId] : null;
        return h('div', { class: 'list__item' },
          h('div', { class: 'avatar', html: iconSvg('message', 16) }),
          h('button', {
            class: 'list__main',
            type: 'button',
            style: { background: 'none', border: 0, padding: 0, textAlign: 'left', cursor: 'pointer' },
            onclick: () => ctx.navigate(`/interview/${s.id}`),
          },
            h('span', { class: 'list__title', text: s.position || '未命名岗位' }),
            h('span', { class: 'list__sub', text: [project?.name, formatTime(s.updatedAt)].filter(Boolean).join(' · ') }),
          ),
          h('div', { class: 'list__aside' },
            h('span', { class: 'text-xs text-muted nowrap', text: `${s.asked ?? 0}/${s.max ?? 6}` }),
            badge(s.status === 'completed' ? '已完成' : '进行中', s.status === 'completed' ? 'ok' : 'brand', { dot: true }),
            h('button', {
              class: 'icon-btn',
              type: 'button',
              title: '从本地列表移除（服务端记录仍在）',
              'aria-label': '从本地列表移除',
              onclick: () => { removeSession(s.id); toast('已从本地列表移除', { type: 'info', timeout: 1800 }); },
            }, icon('trash', 15)),
          ),
        );
      }),
    ));
  };
  renderHistory();
  ctx.onCleanup(subscribe(renderHistory));

  /* ---------- 手动恢复 ---------- */
  const recoverInput = h('input', {
    class: 'input',
    type: 'text',
    placeholder: '粘贴 session_id',
    'aria-label': 'session_id',
  });
  const recoverForm = h('form', {
    class: 'row',
    onsubmit: (e) => {
      e.preventDefault();
      const id = recoverInput.value.trim();
      if (!id) return;
      ctx.navigate(`/interview/${encodeURIComponent(id)}`);
    },
  }, recoverInput, h('button', { class: 'btn btn--secondary', type: 'submit' }, '恢复'));

  return h('div', { class: 'split view-enter' },
    form,
    h('div', { class: 'stack' },
      h('section', { class: 'card' },
        h('div', { class: 'card__head' },
          h('div', {},
            h('h2', { text: '继续一场面试' }),
            h('p', { text: 'GET /api/interview/{id} 会把历史、当前题与进度一起恢复' }),
          ),
        ),
        h('div', { class: 'card__body stack-sm' },
          recoverForm,
          h('p', { class: 'text-xs text-muted', text: '换了浏览器或清了缓存？把 session_id 粘进来照样能接上。' }),
        ),
      ),
      h('section', { class: 'card' },
        h('div', { class: 'card__head' },
          h('div', {},
            h('h2', { text: '本机记录' }),
            h('p', { text: '只存在浏览器 localStorage 里' }),
          ),
        ),
        h('div', { class: 'card__body--tight' }, historyBox),
      ),
      h('section', { class: 'card card--pad stack-sm' },
        sectionTitle('开始之前'),
        h('ul', { class: 'stack-sm text-sm text-2', style: { paddingLeft: '1.1em', lineHeight: '1.7' } },
          h('li', { text: '一场面试最多 6 道题（含追问），同一道题最多追问 3 层。' }),
          h('li', { text: '回答跑题时，出题官会先把你拉回原题，只拉一次。' }),
          h('li', { text: '连续低分时先换个角度再问一次，仍低就直接换题。' }),
          h('li', { text: '打分只给四个分项，不给总分：总分会把「技术对但说不清」和「表达好但技术错」压成同一个数。' }),
        ),
      ),
    ),
  );
}
