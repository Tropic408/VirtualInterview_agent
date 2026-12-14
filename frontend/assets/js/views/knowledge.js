/**
 * 知识库：上传文档切块入 rag_kb，然后带引用地提问。
 *
 * 这是 v1 刻意保留的「朴素 chunk 检索」对照基线，尚未接入面试流程——
 * 页面上如实说明，不把它包装成面试能力。
 */
import {
  h, icon, iconSvg, alertBox, emptyState, toast, formatBytes, formatTime, copyable,
} from '../dom.js';
import { api, errorMessage } from '../api.js';
import { addDoc, getState, removeDoc, subscribe } from '../store.js';
import { dropzone } from './shared.js';

const ACCEPT = '.pdf,.docx,.md,.txt';
const MAX_MB = 50;

export function renderKnowledge(ctx) {
  ctx.setTitle('知识库', '文档切块入向量库，提问时返回带引用的回答');

  /* ---------- 上传 ---------- */
  const uploadResult = h('div', {});
  const dz = dropzone({
    title: '把文档拖到这里，或点击选择',
    hint: `pdf / docx / md / txt · 单个上限 ${MAX_MB} MB`,
    accept: ACCEPT,
    onFile: async (file) => {
      const ext = (file.name.split('.').pop() || '').toLowerCase();
      if (!['pdf', 'docx', 'md', 'txt'].includes(ext)) {
        toast('不支持的格式', { type: 'warn', desc: '后端 parser 只认 pdf / docx / md / txt。' });
        return;
      }
      if (file.size > MAX_MB * 1024 * 1024) {
        toast('文件过大', { type: 'warn', desc: `${formatBytes(file.size)}，超过 ${MAX_MB} MB。` });
        return;
      }

      dz.setBusy(true, `${file.name} · ${formatBytes(file.size)}`);
      dz.setProgress(0, '上传中 0%');
      try {
        const res = await api.ingest(file, { onProgress: (p) => dz.setProgress(p, `上传中 ${p}%`) });
        dz.setProgress(null, '切块 + 向量化中…');
        addDoc({ id: res.doc_id, name: file.name, chunks: res.chunks_count });
        uploadResult.replaceChildren(alertBox('ok', '已入库',
          `${file.name} 切成 ${res.chunks_count} 块，写入集合 rag_kb。doc_id ${res.doc_id}`));
        toast('文档已入库', { type: 'ok', timeout: 2400 });
      } catch (e) {
        uploadResult.replaceChildren(alertBox('danger', '入库失败', errorMessage(e)));
        toast('入库失败', { type: 'danger', desc: errorMessage(e) });
      } finally {
        dz.setBusy(false);
        dz.setProgress(0, '');
      }
    },
  });

  const docList = h('div', {});
  const renderDocs = () => {
    const { docs } = getState();
    if (!docs.length) {
      docList.replaceChildren(emptyState({
        iconName: 'book',
        title: '本机还没有入库记录',
        desc: '上传文档后，这里会记住 doc_id 与切块数。已入库的文档不会被列出来查（后端没有列表端点）。',
      }));
      return;
    }
    docList.replaceChildren(h('div', { class: 'list' },
      docs.map((d) => h('div', { class: 'list__item' },
        h('div', { class: 'avatar', html: iconSvg('file', 16) }),
        h('div', { class: 'list__main' },
          h('span', { class: 'list__title', text: d.name }),
          h('span', { class: 'list__sub', text: `${d.chunks} 块 · ${formatTime(d.createdAt)}` }),
        ),
        h('div', { class: 'list__aside' },
          copyable(d.id, `${d.id.slice(0, 8)}…`),
          h('button', {
            class: 'icon-btn',
            type: 'button',
            title: '从本地列表移除（向量库里的数据仍在）',
            'aria-label': '从本地列表移除',
            onclick: () => removeDoc(d.id),
          }, icon('trash', 15)),
        ),
      )),
    ));
  };
  renderDocs();
  ctx.onCleanup(subscribe(renderDocs));

  /* ---------- 问答 ---------- */
  const log = h('div', { class: 'chat-log' },
    emptyState({
      iconName: 'search',
      title: '问点什么',
      desc: '回答会附带命中的片段：来源文件、chunk_id、相似度与原文前 128 字。',
    }),
  );

  const input = h('textarea', {
    class: 'textarea',
    rows: '3',
    placeholder: '例如：项目摘要为什么走分层解析，而不是整包丢给模型？',
    'aria-label': '你的问题',
  });
  const askBtn = h('button', { class: 'btn btn--primary', type: 'submit' }, icon('send', 15), '提问');

  const form = h('form', {
    class: 'row',
    style: { alignItems: 'flex-end' },
    onsubmit: async (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q || askBtn.disabled) return;

      askBtn.disabled = true;
      input.disabled = true;
      if (log.querySelector('.empty')) log.replaceChildren();

      const pending = h('div', { class: 'qa' },
        h('div', { class: 'qa__q', text: q }),
        h('div', { class: 'qa__a row', style: { gap: '10px' } }, h('span', { class: 'spinner' }), h('span', { class: 'text-muted', text: '检索 + 生成中…' })),
      );
      log.appendChild(pending);
      pending.scrollIntoView({ block: 'nearest', behavior: 'smooth' });

      try {
        const res = await api.chat(q);
        const citations = res.citations || [];
        pending.replaceChildren(
          h('div', { class: 'qa__q', text: q }),
          h('div', { class: 'qa__a', text: res.answer || '（模型没有返回内容）' }),
          citations.length ? h('div', { class: 'stack-sm' },
            h('div', { class: 'text-xs text-muted', text: `引用 ${citations.length} 个片段 · 按相似度排序` }),
            h('div', { class: 'citations' },
              citations.map((c, i) => h('div', { class: 'citation' },
                h('div', { class: 'citation__head' },
                  h('span', { class: 'badge', text: String(i + 1) }),
                  h('span', { class: 'citation__source', text: c.source, title: c.source }),
                  h('span', { class: 'citation__score', text: `相似度 ${Number(c.score).toFixed(3)}` }),
                ),
                h('div', { class: 'citation__text', text: c.text }),
                h('div', { class: 'text-xs text-faint mono', text: `chunk_id: ${c.chunk_id}` }),
              )),
            ),
          ) : h('div', { class: 'text-xs text-muted', text: '没有命中任何片段，回答可能不可靠。' }),
        );
        input.value = '';
      } catch (e) {
        pending.remove();
        toast('提问失败', { type: 'danger', desc: errorMessage(e) });
      } finally {
        askBtn.disabled = false;
        input.disabled = false;
        input.focus();
      }
    },
  }, h('div', { style: { flex: '1' } }, input), askBtn);

  return h('div', { class: 'kb view-enter' },
    h('div', { class: 'stack' },
      h('section', { class: 'card card--pad stack' },
        h('div', {},
          h('h2', { text: '上传文档' }),
          h('p', { class: 'text-sm text-muted', text: 'POST /api/ingest · 500 字一块、重叠 50 字，写入 rag_kb' }),
        ),
        dz.el,
        uploadResult,
      ),
      h('section', { class: 'card' },
        h('div', { class: 'card__head' },
          h('div', {},
            h('h2', { text: '本机入库记录' }),
            h('p', { text: '只记 doc_id，服务端没有列表端点' }),
          ),
        ),
        h('div', { class: 'card__body--tight' }, docList),
      ),
    ),

    h('section', { class: 'card kb__chat' },
      h('div', {},
        h('h2', { text: '带引用提问' }),
        h('p', { class: 'text-sm text-muted', text: 'POST /api/chat · 先检索 rag_kb，再让模型基于命中片段作答' }),
      ),
      log,
      form,
      alertBox('info', '这条链路目前不参与面试',
        'rag_kb 检索只服务于这个示例端点，面试流程尚未接入——一期保留它是为了和「面经结构化 + 项目摘要」的路线做对照。'),
    ),
  );
}
