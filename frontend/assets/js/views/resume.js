/**
 * 简历存档：v1 只存原文文本，不做评判（整条链路在二期）。
 */
import {
  h, icon, iconSvg, alertBox, emptyState, toast, formatBytes, formatTime, copyable,
} from '../dom.js';
import { api, errorMessage } from '../api.js';
import { addResume, getState, removeResume, subscribe } from '../store.js';
import { dropzone, sectionTitle } from './shared.js';

const MAX_MB = 10; // 与后端 MAX_RESUME_BYTES 一致

export function renderResume(ctx) {
  ctx.setTitle('简历存档', '只存原文文本，简历评判在二期');

  const result = h('div', {});
  const dz = dropzone({
    title: '把简历拖到这里，或点击选择',
    hint: `pdf / docx / md / txt · 单个上限 ${MAX_MB} MB`,
    accept: '.pdf,.docx,.md,.txt',
    onFile: async (file) => {
      if (file.size > MAX_MB * 1024 * 1024) {
        toast('文件过大', { type: 'warn', desc: `${formatBytes(file.size)}，后端上限是 ${MAX_MB} MB（HTTP 413）。` });
        return;
      }
      dz.setBusy(true, `${file.name} · ${formatBytes(file.size)}`);
      dz.setProgress(0, '上传中 0%');
      try {
        const res = await api.uploadResume(file, { onProgress: (p) => dz.setProgress(p, `上传中 ${p}%`) });
        dz.setProgress(null, '解析中…');
        addResume({
          id: res.resume_id,
          name: res.filename || file.name,
          charCount: res.char_count,
          preview: res.preview,
        });
        result.replaceChildren(alertBox('ok', '已存档',
          `${res.filename} · 解析出 ${res.char_count} 字 · resume_id ${res.resume_id}`));
        toast('简历已存档', { type: 'ok', timeout: 2400 });
      } catch (e) {
        const msg = errorMessage(e);
        result.replaceChildren(alertBox('danger', '存档失败', msg));
        toast('存档失败', { type: 'danger', desc: msg });
      } finally {
        dz.setBusy(false);
        dz.setProgress(0, '');
      }
    },
  });

  const listBox = h('div', {});
  const renderList = () => {
    const { resumes } = getState();
    if (!resumes.length) {
      listBox.replaceChildren(emptyState({
        iconName: 'file',
        title: '还没有存档的简历',
        desc: '现在传上来，二期做简历评判时不用重传。',
      }));
      return;
    }
    listBox.replaceChildren(h('div', { class: 'stack' },
      resumes.map((r) => h('article', { class: 'card resume-result' },
        h('div', { class: 'row-between' },
          h('div', { class: 'row' },
            h('span', { class: 'avatar avatar--lg', html: iconSvg('file', 18) }),
            h('div', {},
              h('div', { class: 'text-md', style: { fontWeight: '600' }, text: r.name }),
              h('div', { class: 'text-xs text-muted', text: `${r.charCount} 字 · ${formatTime(r.createdAt)}` }),
            ),
          ),
          h('div', { class: 'row-wrap' },
            copyable(r.id, `${r.id.slice(0, 8)}…`),
            h('button', {
              class: 'icon-btn',
              type: 'button',
              title: '从本地列表移除（服务端记录仍在）',
              'aria-label': '从本地列表移除',
              onclick: () => removeResume(r.id),
            }, icon('trash', 15)),
          ),
        ),
        h('div', {},
          h('div', { class: 'text-xs text-muted', style: { marginBottom: '6px' }, text: '解析预览（前 200 字）' }),
          h('div', { class: 'resume-preview', text: r.preview || '（没有预览）' }),
        ),
      )),
    ));
  };
  renderList();
  ctx.onCleanup(subscribe(renderList));

  return h('div', { class: 'stack view-enter' },
    h('section', { class: 'card card--pad stack' },
      h('div', {},
        h('h2', { text: '上传简历' }),
        h('p', { class: 'text-sm text-muted', text: 'POST /api/resume · 只落解析后的纯文本，不存原始文件' }),
      ),
      dz.el,
      result,
      h('div', { class: 'grid grid-3' },
        h('div', { class: 'stack-sm' },
          h('div', { class: 'row' }, icon('database', 15), h('strong', { class: 'text-sm', text: '只存文本' })),
          h('p', { class: 'text-xs text-muted', text: 'PDF / Word 的二进制不入库：占空间，还要额外处理下载与鉴权，而二期评判要的只是文本。' }),
        ),
        h('div', { class: 'stack-sm' },
          h('div', { class: 'row' }, icon('alert', 15), h('strong', { class: 'text-sm', text: '两类失败会分开报' })),
          h('p', { class: 'text-xs text-muted', text: '格式不支持是 400；解析成功但内容为空（扫描件、加密 PDF）也会 400，但提示不同。' }),
        ),
        h('div', { class: 'stack-sm' },
          h('div', { class: 'row' }, icon('clock', 15), h('strong', { class: 'text-sm', text: '现在传，二期用' })),
          h('p', { class: 'text-xs text-muted', text: '一期不解析字段、不入向量库、不接画像层——画像只认项目，这是已确认的约束。' }),
        ),
      ),
    ),

    h('section', { class: 'stack' },
      sectionTitle('本机存档记录'),
      listBox,
    ),
  );
}
