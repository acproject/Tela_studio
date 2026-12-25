/* ============================================================================
 * Tela Studio Core API Client, AbortController, SSE Stream & ANSI Terminal HUD
 * ========================================================================== */

import {
  store,
  state,
  MAX_TERM_LINES,
  ANSI_16,
  downloadStateLabels,
} from './store-schema.js';
import { esc, toast, registerActions } from './binding-actions.js';

const _abortControllers = new Map();

export async function apiJson(url, opts = {}) {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = data?.detail;
    if (resp.status === 403 && detail && typeof detail === 'object' && (detail.code === 'integrity_failed' || detail.integrity)) {
      try { globalThis.showIntegrityAlarmModal?.(detail.integrity || detail); } catch {}
      throw new Error(detail.message || detail.integrity?.alarm_message || '正版完整性校验未通过，已拒绝运行');
    }
    const msg = (detail && typeof detail === 'object')
      ? (detail.message || detail.error || JSON.stringify(detail))
      : (detail || `请求失败 (${resp.status})`);
    throw new Error(msg);
  }
  return data;
}

const _origApiJson = apiJson;

export function callApiJson(url, opts = {}) {
  const fn = (typeof apiJson === 'function' && apiJson !== _origApiJson)
    ? apiJson
    : (typeof globalThis.apiJson === 'function' && globalThis.apiJson !== _origApiJson ? globalThis.apiJson : apiJson);
  return fn(url, opts);
}

export function abortRequest(abortKey) {
  const prev = _abortControllers.get(abortKey);
  if (prev) {
    try { prev.abort(); } catch {}
    _abortControllers.delete(abortKey);
  }
}

export async function fetchWithAbort(abortKey, url, opts = {}) {
  abortRequest(abortKey);
  let ctrl = null;
  const reqOpts = { ...opts };
  if (typeof AbortController === 'function') {
    ctrl = new AbortController();
    _abortControllers.set(abortKey, ctrl);
    if (!reqOpts.signal) reqOpts.signal = ctrl.signal;
  }
  try {
    return await callApiJson(url, reqOpts);
  } finally {
    if (ctrl && _abortControllers.get(abortKey) === ctrl) {
      _abortControllers.delete(abortKey);
    }
  }
}

export const ApiClient = {
  apiJson,
  callApiJson,
  fetchWithAbort,
  abortRequest,
};

function _getI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

export function showRunningTask(t) {
  document.getElementById('taskBanner').classList.remove('hidden');
  document.getElementById('taskSpin').classList.remove('hidden');
  document.getElementById('btnCancelTask').classList.remove('hidden');
  document.getElementById('btnDismissTask').classList.add('hidden');
  document.getElementById('taskTitle').textContent = t.title || '任务执行中';
  document.getElementById('taskProg').textContent = _getI18n().taskText(t.progress_text) || '正在启动...';
}

export function ansi256ToCss(n) {
  if (n < 16) return ANSI_16[n] || '#e2e8f0';
  if (n >= 232) {
    const v = 8 + (n - 232) * 10;
    return `rgb(${v},${v},${v})`;
  }
  const idx = n - 16;
  const r = Math.floor(idx / 36), g = Math.floor((idx % 36) / 6), b = idx % 6;
  const cv = x => (x === 0 ? 0 : 55 + x * 40);
  return `rgb(${cv(r)},${cv(g)},${cv(b)})`;
}

export function ansiToHtml(raw) {
  const s = String(raw ?? '').replace(/\x1b\[[0-9;?]*[A-Za-ln-z]/g, '');
  const re = /\x1b\[([0-9;]*)m/g;
  let out = '';
  let last = 0;
  let fg = '', bg = '', bold = false, dim = false;
  function emitSpan(text) {
    if (!text) return;
    const escaped = esc(text);
    const styles = [];
    if (fg) styles.push(`color:${fg}`);
    if (bg) styles.push(`background:${bg}`);
    if (bold) styles.push('font-weight:700');
    if (dim) styles.push('opacity:0.72');
    out += styles.length ? `<span style="${styles.join(';')}">${escaped}</span>` : escaped;
  }
  let m;
  while ((m = re.exec(s)) !== null) {
    if (m.index > last) emitSpan(s.slice(last, m.index));
    last = re.lastIndex;
    const parts = (m[1] === '' ? ['0'] : m[1].split(';')).map(x => parseInt(x || '0', 10));
    for (let i = 0; i < parts.length; i++) {
      const c = parts[i];
      if (c === 0) { fg = ''; bg = ''; bold = false; dim = false; }
      else if (c === 1) bold = true;
      else if (c === 2) dim = true;
      else if (c === 22) { bold = false; dim = false; }
      else if (c === 39) fg = '';
      else if (c === 49) bg = '';
      else if (c >= 30 && c <= 37) fg = ANSI_16[c - 30];
      else if (c >= 90 && c <= 97) fg = ANSI_16[c - 90 + 8];
      else if (c >= 40 && c <= 47) bg = ANSI_16[c - 40];
      else if (c >= 100 && c <= 107) bg = ANSI_16[c - 100 + 8];
      else if (c === 38 && parts[i + 1] === 2 && i + 4 < parts.length) {
        fg = `rgb(${parts[i + 2]},${parts[i + 3]},${parts[i + 4]})`; i += 4;
      } else if (c === 48 && parts[i + 1] === 2 && i + 4 < parts.length) {
        bg = `rgb(${parts[i + 2]},${parts[i + 3]},${parts[i + 4]})`; i += 4;
      } else if (c === 38 && parts[i + 1] === 5 && i + 2 < parts.length) {
        fg = ansi256ToCss(parts[i + 2]); i += 2;
      } else if (c === 48 && parts[i + 1] === 5 && i + 2 < parts.length) {
        bg = ansi256ToCss(parts[i + 2]); i += 2;
      }
    }
  }
  if (last < s.length) emitSpan(s.slice(last));
  return out;
}

export function renderTelaHud(lines) {
  const hp = document.getElementById('hudPre');
  if (!hp) return;
  if (!lines || !lines.length) {
    hp.innerHTML = '';
    hp.classList.add('hidden');
    return;
  }
  hp.innerHTML = lines.map(ln => ansiToHtml(ln)).join('\n');
  hp.classList.remove('hidden');
  const lp = document.getElementById('logPanel');
  if (lp && lp.classList.contains('hidden') && !store.userCollapsedLog) {
    lp.classList.remove('hidden');
    syncToggleLogBtn();
    if (store.logAutoScroll) scrollTermToBottom(true);
  }
}

export function renderTelaHudStatus(rawLine) {
  const stEl = document.getElementById('hudStatusBar');
  if (!stEl) return;
  if (!rawLine || !String(rawLine).trim()) {
    stEl.innerHTML = '';
    stEl.classList.add('hidden');
    return;
  }
  stEl.innerHTML = ansiToHtml(rawLine);
  stEl.classList.remove('hidden');
  const lp = document.getElementById('logPanel');
  if (lp && lp.classList.contains('hidden') && !store.userCollapsedLog) {
    lp.classList.remove('hidden');
    syncToggleLogBtn();
    if (store.logAutoScroll) scrollTermToBottom(true);
  }
}

export function syncScrollBottomBtn() {
  const btn = document.getElementById('btnScrollLogBottom');
  const lp = document.getElementById('logPanel');
  const tb = document.getElementById('termBox');
  if (!btn) return;
  const visible = !!(lp && !lp.classList?.contains('hidden') && tb && tb.clientHeight > 0);
  const hasOverflow = !!(tb && tb.scrollHeight > tb.clientHeight + 24);
  btn.classList?.toggle('hidden', store.logAutoScroll || !visible || !hasOverflow);
}

export function _applyTermBottomScrollNow() {
  const tb = document.getElementById('termBox');
  const lp = document.getElementById('logPanel');
  if (!tb || !lp || lp.classList?.contains('hidden') || !(tb.clientHeight > 0)) {
    syncScrollBottomBtn();
    return;
  }
  if (!store.logAutoScroll) {
    syncScrollBottomBtn();
    return;
  }
  store._logProgrammaticScroll = true;
  if (store._logProgTimer) clearTimeout(store._logProgTimer);
  tb.scrollTop = tb.scrollHeight;
  store._logProgTimer = setTimeout(() => { store._logProgrammaticScroll = false; }, 60);
  syncScrollBottomBtn();
}

export function scrollTermToBottom(force = false) {
  if (force) store.logAutoScroll = true;
  if (!store.logAutoScroll) {
    syncScrollBottomBtn();
    return;
  }
  if (typeof requestAnimationFrame === 'function') {
    if (store._logScrollRaf) return;
    store._logScrollRaf = requestAnimationFrame(() => {
      store._logScrollRaf = 0;
      _applyTermBottomScrollNow();
    });
  } else {
    _applyTermBottomScrollNow();
  }
}

export function jumpLogToBottom() {
  scrollTermToBottom(true);
}

export function bindTermScrollListener() {
  const tb = document.getElementById('termBox');
  if (!tb || typeof tb.addEventListener !== 'function' || tb._scrollBound) return;
  tb._scrollBound = true;
  tb.addEventListener('scroll', () => {
    const lp = document.getElementById('logPanel');
    if (!lp || lp.classList?.contains('hidden') || !(tb.clientHeight > 0)) return;
    const dist = tb.scrollHeight - tb.scrollTop - tb.clientHeight;
    if (store._logProgrammaticScroll) {
      if (dist <= 36) return;
      store._logProgrammaticScroll = false;
    }
    store.logAutoScroll = dist <= 24;
    syncScrollBottomBtn();
  }, { passive: true });
}

export function resetTermLines() {
  store.taskLogText = '';
  store.taskLogRawLines = [];
  store.logAutoScroll = true;
  store._logProgrammaticScroll = false;
  if (store._logScrollRaf && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(store._logScrollRaf);
    store._logScrollRaf = 0;
  }
  const tb = document.getElementById('termBox');
  if (tb) tb.textContent = '';
  syncScrollBottomBtn();
}

export function _formatTermLine(rawLine) {
  const s = String(rawLine ?? '');
  return /\[(?:PROMPT UTF-8|CMD|ENV)\]/.test(s) ? _getI18n().protect(s) : s;
}

export function appendTermLine(rawLine) {
  const tb = document.getElementById('termBox');
  if (!tb) return;
  const raw = String(rawLine ?? '');
  store.taskLogRawLines.push(raw);
  if (store.taskLogRawLines.length > MAX_TERM_LINES) {
    store.taskLogRawLines.splice(0, store.taskLogRawLines.length - MAX_TERM_LINES);
  }
  const fmt = _formatTermLine(raw);
  if (typeof document.createElement === 'function' && typeof tb.appendChild === 'function') {
    const span = document.createElement('span');
    span.className = 'term-ln';
    span.textContent = fmt + '\n';
    tb.appendChild(span);
    const cap = store.logAutoScroll ? MAX_TERM_LINES : (MAX_TERM_LINES + 500);
    while (tb.childNodes && tb.childNodes.length > cap) {
      tb.removeChild(tb.firstChild);
    }
  } else {
    store.taskLogText = store.taskLogRawLines.map(_formatTermLine).join('\n') + '\n';
    tb.textContent = store.taskLogText;
  }
  if (store.logAutoScroll) scrollTermToBottom(false);
  else syncScrollBottomBtn();
}

export function appendTermChunk(chunk) {
  const lines = String(chunk ?? '').split(/\r?\n/);
  for (const ln of lines) {
    if (ln) appendTermLine(ln);
  }
}

export function renderAllTermLines(lines) {
  resetTermLines();
  const tb = document.getElementById('termBox');
  if (!tb) return;
  const sliced = (lines || []).slice(-MAX_TERM_LINES);
  store.taskLogRawLines = sliced.map(ln => String(ln ?? ''));
  if (typeof document.createElement === 'function' && typeof tb.appendChild === 'function') {
    const frag = typeof document.createDocumentFragment === 'function' ? document.createDocumentFragment() : null;
    for (const ln of store.taskLogRawLines) {
      const span = document.createElement('span');
      span.className = 'term-ln';
      span.textContent = _formatTermLine(ln) + '\n';
      (frag || tb).appendChild(span);
    }
    if (frag) tb.appendChild(frag);
  } else {
    store.taskLogText = store.taskLogRawLines.map(_formatTermLine).join('\n') + (store.taskLogRawLines.length ? '\n' : '');
    tb.textContent = store.taskLogText;
  }
  scrollTermToBottom(true);
}

const _origRenderAllTermLines = renderAllTermLines;

function _invokeRenderAllTermLines(lines) {
  const fn = (typeof renderAllTermLines === 'function' && renderAllTermLines !== _origRenderAllTermLines)
    ? renderAllTermLines
    : (typeof globalThis.renderAllTermLines === 'function' && globalThis.renderAllTermLines !== _origRenderAllTermLines
      ? globalThis.renderAllTermLines
      : renderAllTermLines);
  return fn(lines);
}

export function syncToggleLogBtn() {
  const lp = document.getElementById('logPanel');
  const btn = document.getElementById('btnToggleLog');
  if (lp && btn) btn.textContent = lp.classList.contains('hidden') ? '展开日志' : '收起日志';
  syncScrollBottomBtn();
}

export function downloadTaskSummary(st) {
  const items = st?.download_items || [];
  if (!items.length) return '';
  const done = items.filter(item => item.state === 'installed').length;
  const active = items.find(item => ['downloading', 'verifying'].includes(item.state));
  const failed = items.find(item => ['failed', 'cancelled'].includes(item.state));
  const pending = items.filter(item => item.state === 'pending').length;
  const pct = active?.state === 'downloading' ? /(?:^|:\s*)(\d{1,3})%/.exec(st.progress_text || '')?.[1] : '';
  const current = active || failed;
  const detail = current ? ` · ${downloadStateLabels[current.state]}${pct ? ' ' + pct + '%' : ''}：${current.name}${active?.source ? '（' + active.source + '）' : ''}` : '';
  return `已入库 ${done}/${items.length}${detail}${!st.running && pending ? ' · ' + pending + ' 项未开始' : ''}`;
}

export function renderDownloadSummary(st) {
  const summary = document.getElementById('mgrDownloadSummary');
  if (!summary) return;
  const text = downloadTaskSummary(st);
  summary.textContent = text;
  summary.classList.toggle('hidden', !text);
}

export function startTaskWatch(resume = false) {
  bindTermScrollListener();
  store.userCollapsedLog = false;
  resetTermLines();
  renderTelaHud([]);
  renderTelaHudStatus('');
  syncToggleLogBtn();
  if (!resume) showRunningTask({ title: '正在启动任务...', progress_text: '' });

  if (store.sseSource) store.sseSource.close();
  store.sseSource = new EventSource('/api/logs/stream');
  store.sseSource.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.queue_updated && msg.queue) {
        globalThis.applyQueueSnapshot?.(msg.queue);
      }
      if (msg.auto_shutdown_updated && msg.auto_shutdown) {
        applyAutoShutdownSnapshot(msg.auto_shutdown);
      }
      if (msg.queue_event === 'start') {
        resetTermLines();
        renderTelaHud([]);
        renderTelaHudStatus('');
        showRunningTask({ title: msg.title || '任务执行中', progress_text: '正在启动...' });
      }
      if (msg.clear_hud) { renderTelaHud([]); renderTelaHudStatus(''); }
      if (msg.hud_lines) { renderTelaHud(msg.hud_lines); }
      if (Object.prototype.hasOwnProperty.call(msg, 'hud_status')) { renderTelaHudStatus(msg.hud_status); }
      if (msg.line) {
        appendTermLine(msg.line);
      }
    } catch {}
  };

  clearInterval(store.taskPollTimer);
  let polling = false;
  let lastInstalledCount = -1;
  let missedPolls = 0;
  store.taskPollTimer = setInterval(async () => {
    if (polling) return;
    polling = true;
    try {
      const st = await callApiJson('/api/task');
      missedPolls = 0;
      if (st.queue) globalThis.applyQueueSnapshot?.(st.queue);
      if (st.auto_shutdown) applyAutoShutdownSnapshot(st.auto_shutdown);
      document.getElementById('taskTitle').textContent = st.title || '任务执行中';
      const isDownload = st.task_type === 'download';
      const downloadText = isDownload ? downloadTaskSummary(st) : '';
      document.getElementById('taskProg').textContent = downloadText || _getI18n().taskText(st.progress_text) || '';
      if (isDownload) {
        store.modelDownloadTask = st;
        renderDownloadSummary(st);
        const completed = (st.download_items || []).filter(item => item.state === 'installed').length;
        if (completed !== lastInstalledCount || !st.running) {
          lastInstalledCount = completed;
          await globalThis.loadStatus?.();
        }
        if (document.getElementById('modelsModal')?.classList.contains('open')) globalThis.renderModelManager?.();
      }
      if (!st.running) {
        const hasActive = !!(st.queue && st.queue.active);
        const moreQueued = !!(st.queue && !st.queue.paused && (hasActive || st.queue.pending_count > 0));
        if (moreQueued) return;
        clearInterval(store.taskPollTimer);
        store.taskPollTimer = null;
        if (store.sseSource) { store.sseSource.close(); store.sseSource = null; }
        if (store.appStatus?.task) store.appStatus.task.running = false;
        const isPausedWaiting = !!(st.queue && st.queue.paused && (st.queue.pending_count || 0) > 0);
        if (isPausedWaiting) {
          document.getElementById('taskSpin').classList.add('hidden');
          document.getElementById('btnCancelTask').classList.add('hidden');
          document.getElementById('btnDismissTask').classList.remove('hidden');
          document.getElementById('taskTitle').textContent = `⏸ 批量队列已暂停（${st.queue.pending_count} 项待执行）`;
          document.getElementById('taskProg').textContent = '请在右上角「任务队列」恢复队列继续执行';
          if (document.getElementById('taskDrawerModal')?.classList.contains('open')) globalThis.loadHistoryList?.();
          return;
        }
        const didFinishMedia = !!(st.last_result && ['swap', 'video', 'image', 'upscale'].includes(st.last_result.kind));
        if (didFinishMedia) {
          if (st.last_result.kind === 'video') {
            if (store.pendingSingleShotIdx >= 0 && Array.isArray(state.video.shots) && state.video.shots[store.pendingSingleShotIdx]) {
              const targetSh = state.video.shots[store.pendingSingleShotIdx];
              targetSh.clip_path = st.last_result.path || '';
              targetSh.clip_rel = st.last_result.rel || '';
              targetSh.clip_url = st.last_result.url || '';
              targetSh.clip_name = st.last_result.name || '';
              store.pendingSingleShotIdx = -1;
              globalThis.renderShotCards?.();
            } else if (Array.isArray(st.last_result.split_clips) && st.last_result.split_clips.length && Array.isArray(state.video.shots)) {
              st.last_result.split_clips.forEach(sc => {
                const targetSh = state.video.shots[Number(sc.shot_index || 0) - 1];
                if (targetSh) {
                  targetSh.clip_path = sc.path || '';
                  targetSh.clip_rel = sc.rel || '';
                  targetSh.clip_url = sc.url || '';
                  targetSh.clip_name = sc.name || '';
                }
              });
              globalThis.renderShotCards?.();
            }
          }
          await globalThis.refreshGallerySafe?.();
          const found = store.galleryItems.find(x => (x.rel || x.name) === (st.last_result.rel || st.last_result.name)) || st.last_result;
          if (found && (!found.kind || found.kind === store.task)) {
            store.activeStageItem = found;
            globalThis.renderActiveStage?.();
            globalThis.renderGallery?.();
          }
        } else if (Number(st.queue?.completion_seq || 0) > 0) {
          await globalThis.refreshGallerySafe?.();
        }
        if (document.getElementById('taskDrawerModal')?.classList.contains('open')) {
          globalThis.loadHistoryList?.();
        }
        document.getElementById('taskSpin').classList.add('hidden');
        document.getElementById('btnCancelTask').classList.add('hidden');
        document.getElementById('btnDismissTask').classList.remove('hidden');

        if (st.last_error) {
          store.pendingShotRefmodAttach = null;
          store.pendingSingleShotIdx = -1;
          document.getElementById('taskTitle').textContent = '❌ ' + st.last_error;
          document.getElementById('taskProg').textContent = downloadText || (st.elapsed_text ? `总耗时 ${st.elapsed_text} · 已中止` : '');
          document.getElementById('logPanel').classList.remove('hidden');
          store.userCollapsedLog = false;
          syncToggleLogBtn();
          scrollTermToBottom(true);
          toast(st.last_error);
        } else {
          document.getElementById('taskTitle').textContent = '✅ 任务完成：' + st.title;
          document.getElementById('taskProg').textContent = downloadText || (st.elapsed_text ? `总耗时 ${st.elapsed_text}` : '');
          toast(st.elapsed_text ? `任务已完成 · 总耗时 ${st.elapsed_text}` : '任务已完成');
          document.getElementById('logPanel')?.classList.add('hidden');
          store.userCollapsedLog = true;
          syncToggleLogBtn();
          if (st.last_result && st.last_result.kind === 'update') {
            if (st.last_result.ready_to_restart) {
              await globalThis.triggerUpdateRestart?.(st.last_result);
            } else {
              await globalThis.loadStatus?.();
              if (document.getElementById('updateModal')?.classList.contains('open')) globalThis.renderUpdateModal?.();
            }
          } else if (!isDownload && !(st.last_result && ['swap', 'video', 'image', 'upscale'].includes(st.last_result.kind))) {
            await globalThis.loadStatus?.();
            if (st.last_result?.refmod_name && store.pendingShotRefmodAttach) {
              const targetIdx = store.pendingShotRefmodAttach.shotIdx;
              const targetShot = (state.video.shots || [])[targetIdx];
              store.pendingShotRefmodAttach = null;
              if (targetShot) {
                const curList = Array.isArray(targetShot.refmod) ? [...targetShot.refmod] : (targetShot.refmod ? [String(targetShot.refmod)] : []);
                if (!curList.some(x => (globalThis._parseShotRefmodItem ? globalThis._parseShotRefmodItem(x).name : String(x).split(':')[0]) === st.last_result.refmod_name)) {
                  curList.push(st.last_result.refmod_name);
                }
                targetShot.refmod = curList;
                globalThis.setShotsMode?.('refmod', { silent: true });
                globalThis.schedulePreview?.(true);
                toast(`RefMod (${st.last_result.refmod_name}) 已编译并自动挂入镜头 ${targetIdx + 1}`);
              }
            } else {
              store.pendingShotRefmodAttach = null;
            }
            if (document.getElementById('modelsModal').classList.contains('open')) globalThis.renderModelManager?.();
          }
        }
      }
    } catch {
      missedPolls += 1;
      if (missedPolls >= 3) {
        const lastProgress = downloadTaskSummary(store.modelDownloadTask);
        document.getElementById('taskProg').textContent = '暂时无法刷新任务状态' + (lastProgress ? ' · ' + lastProgress : '');
      }
    } finally { polling = false; }
  }, 800);
}

const _origStartTaskWatch = startTaskWatch;

export function callStartTaskWatch(resume = false) {
  const fn = (typeof startTaskWatch === 'function' && startTaskWatch !== _origStartTaskWatch)
    ? startTaskWatch
    : (typeof globalThis.startTaskWatch === 'function' && globalThis.startTaskWatch !== _origStartTaskWatch
      ? globalThis.startTaskWatch
      : startTaskWatch);
  return fn(resume);
}

export function toggleLogBox() {
  const p = document.getElementById('logPanel');
  const h = p.classList.toggle('hidden');
  store.userCollapsedLog = h;
  syncToggleLogBtn();
  if (!h) {
    bindTermScrollListener();
    if (store.logAutoScroll) scrollTermToBottom(true);
    else syncScrollBottomBtn();
  }
}

export function dismissTaskBanner() {
  document.getElementById('taskBanner').classList.add('hidden');
}

export async function openLastTaskLog() {
  try {
    bindTermScrollListener();
    const res = await callApiJson('/api/logs/full');
    const lines = res.lines || [];
    if (!lines.length && !store.taskLogRawLines.length && !store.taskLogText.trim()) {
      return toast('本次运行暂无任务日志');
    }
    const banner = document.getElementById('taskBanner');
    if (banner) {
      if (banner.closest('#modelsModal')) document.querySelector('.topbar').after(banner);
      banner.classList.remove('hidden');
    }
    const st = await callApiJson('/api/task').catch(() => null);
    if (st && !st.running) {
      document.getElementById('taskSpin')?.classList.add('hidden');
      document.getElementById('btnCancelTask')?.classList.add('hidden');
      document.getElementById('btnDismissTask')?.classList.remove('hidden');
      if (st.title) {
        document.getElementById('taskTitle').textContent = st.last_error ? ('❌ ' + st.last_error) : ('✅ 任务完成：' + st.title);
      }
      if (st.elapsed_text) document.getElementById('taskProg').textContent = `总耗时 ${st.elapsed_text}`;
    }
    // Reveal logPanel BEFORE rendering & scrolling so scrollHeight is non-zero
    document.getElementById('logPanel').classList.remove('hidden');
    store.userCollapsedLog = false;
    store.logAutoScroll = true;
    syncToggleLogBtn();
    if (lines.length) {
      _invokeRenderAllTermLines(lines);
    } else {
      scrollTermToBottom(true);
    }
    banner?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (err) {
    toast('读取日志失败：' + err.message);
  }
}

export async function copyTaskLogs() {
  try {
    const res = await callApiJson('/api/logs/full').catch(() => ({ lines: [] }));
    const raw = (res.lines && res.lines.length)
      ? res.lines.join('\n')
      : (store.taskLogRawLines.length ? store.taskLogRawLines.join('\n') : (document.getElementById('termBox')?.textContent || '').trim());
    if (!raw.trim()) return toast('暂无可复制的日志');
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(raw);
    } else {
      const ta = document.createElement('textarea');
      ta.value = raw;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    toast('已复制完整日志');
  } catch {
    toast('复制失败，可查看 outputs/latest_debug.log');
  }
}

export async function cancelTask() {
  store.pendingSingleShotIdx = -1;
  await callApiJson('/api/task/cancel', { method: 'POST' }).catch(() => {});
  toast('正在停止任务...');
}

export function renderAutoShutdownUi() {
  const snap = autoShutdownSnap || { enabled: false, delay_sec: 180, countdown_active: false, remaining_sec: 0, shutdown_at_epoch: null, cancel_failed: false, command_error: '' };
  const cfg = appStatus?.config || {};
  const chkSound = document.getElementById('chkQueueNotifySound');
  if (chkSound) chkSound.checked = cfg.queue_notify_sound !== false;
  const chkDesk = document.getElementById('chkQueueNotifyDesktop');
  if (chkDesk) chkDesk.checked = !!cfg.queue_notify_desktop;
  const chkSd = document.getElementById('chkAutoShutdown');
  if (chkSd) chkSd.checked = !!snap.enabled;
  const selDelay = document.getElementById('selAutoShutdownDelay');
  if (selDelay && snap.delay_sec) {
    const valStr = String(snap.delay_sec);
    if ([...(selDelay.options || [])].some(o => o.value === valStr)) selDelay.value = valStr;
  }

  let rem = Math.max(0, Math.round(Number(snap.remaining_sec) || 0));
  if (snap.countdown_active && snap.shutdown_at_epoch) {
    rem = Math.max(0, Math.ceil(Number(snap.shutdown_at_epoch) - Date.now() / 1000));
  }
  const hint = document.getElementById('tdAutoShutdownHint');
  if (hint) {
    if (snap.cancel_failed) {
      hint.textContent = '撤销失败 · 待重试';
    } else if (snap.countdown_active) {
      hint.textContent = `${rem}s`;
    } else if (snap.enabled) {
      const mins = Math.max(1, Math.round((Number(snap.delay_sec) || 180) / 60));
      hint.textContent = `${mins} 分钟`;
    } else {
      hint.textContent = '';
    }
  }
  const showBanner = !!(snap.countdown_active || snap.cancel_failed);
  const banner = document.getElementById('autoShutdownBanner');
  const bannerTxt = document.getElementById('autoShutdownBannerTxt');
  if (banner) banner.classList?.toggle('hidden', !showBanner);
  if (banner && typeof banner.querySelector === 'function') {
    const btn = banner.querySelector('button');
    if (btn) btn.textContent = snap.cancel_failed ? '重试取消关机' : '立即取消关机';
  }
  if (bannerTxt && showBanner) {
    if (snap.cancel_failed) {
      bannerTxt.textContent = `⚠️ 撤销系统关机失败（${snap.command_error || '系统拒绝撤销'}），系统仍可能在 ${rem} 秒后关机！请点击重试或手动执行 shutdown /a`;
    } else {
      bannerTxt.textContent = `⚠️ 队列任务已完成，系统将在 ${rem} 秒后自动关机`;
    }
  }
}

export function applyAutoShutdownSnapshot(snap) {
  if (!snap || typeof snap !== 'object') return;
  autoShutdownSnap = {
    enabled: !!snap.enabled,
    delay_sec: Number(snap.delay_sec) || 180,
    countdown_active: !!snap.countdown_active,
    remaining_sec: Math.max(0, Number(snap.remaining_sec) || 0),
    shutdown_at_epoch: snap.shutdown_at_epoch ?? null,
    reason: String(snap.reason || ''),
    cancel_failed: !!snap.cancel_failed,
    command_error: String(snap.command_error || ''),
    schedule_error: String(snap.schedule_error || ''),
    cancel_error: String(snap.cancel_error || ''),
  };
  const needTick = !!(autoShutdownSnap.countdown_active || autoShutdownSnap.cancel_failed);
  if (needTick && typeof setInterval === 'function') {
    if (!_autoShutdownTimer) {
      _autoShutdownTimer = setInterval(() => {
        if (!autoShutdownSnap?.countdown_active && !autoShutdownSnap?.cancel_failed) {
          clearInterval(_autoShutdownTimer);
          _autoShutdownTimer = null;
        }
        renderAutoShutdownUi();
      }, 1000);
    }
  } else if (_autoShutdownTimer && typeof clearInterval === 'function') {
    clearInterval(_autoShutdownTimer);
    _autoShutdownTimer = null;
  }
  renderAutoShutdownUi();
}

export async function toggleQueueNotifyPref(which, enabled) {
  const field = which === 'desktop' ? 'queue_notify_desktop' : 'queue_notify_sound';
  const patch = { [field]: !!enabled };
  if (which === 'desktop' && enabled && typeof Notification !== 'undefined' && Notification.permission === 'default') {
    try { Notification.requestPermission?.(); } catch {}
  }
  try {
    const res = await callApiJson('/api/settings', { method: 'POST', body: JSON.stringify(patch) });
    if (appStatus?.config) Object.assign(appStatus.config, res?.config || patch);
    else if (appStatus) appStatus.config = { ...(res?.config || patch) };
    renderAutoShutdownUi();
    toast('已更新队列提醒设置');
  } catch (err) {
    toast(err.message || '保存失败');
    renderAutoShutdownUi();
  }
}

export async function testCompletionNotify() {
  try {
    await callApiJson('/api/notify/test', { method: 'POST', body: JSON.stringify({ kind: 'both' }) });
    toast('已发送测试提醒');
  } catch (err) {
    toast(err.message || '发送失败');
  }
}

export async function toggleAutoShutdown(enabled) {
  if (enabled && !_shutdownPromptedOnce && typeof confirm === 'function') {
    if (!confirm('开启后，当批量队列全部完成且空闲时系统将自动倒计时关机。确认开启？')) {
      const chk = document.getElementById('chkAutoShutdown');
      if (chk) chk.checked = false;
      return;
    }
    _shutdownPromptedOnce = true;
  }
  const sel = document.getElementById('selAutoShutdownDelay');
  const delaySec = Math.max(60, Math.round(Number(sel?.value || autoShutdownSnap?.delay_sec || 180) || 180));
  try {
    const res = await callApiJson('/api/queue/auto-shutdown', {
      method: 'POST',
      body: JSON.stringify({ enabled: !!enabled, delay_sec: delaySec }),
    });
    const nextSnap = res?.auto_shutdown || res || { enabled: !!enabled, delay_sec: delaySec, countdown_active: false, remaining_sec: 0 };
    applyAutoShutdownSnapshot(nextSnap);
    if (res?.ok === false) {
      if (!enabled && nextSnap?.cancel_failed) {
        toast(`已关闭未来自动关机，但撤销当前系统关机失败：${res?.error || nextSnap?.cancel_error || nextSnap?.command_error || '请点击重试取消'}`);
      } else {
        toast(`${enabled ? '开启' : '关闭'}自动关机设置失败：${res?.error || nextSnap?.command_error || '请重试'}`);
      }
    } else {
      toast(enabled ? '已开启完成后自动关机' : '已关闭完成后自动关机');
    }
  } catch (err) {
    toast(err.message || '设置失败');
    renderAutoShutdownUi();
  }
}

export async function changeAutoShutdownDelay(val) {
  const delaySec = Math.max(60, Math.round(Number(val) || 180));
  autoShutdownSnap = { ...(autoShutdownSnap || {}), delay_sec: delaySec };
  if (autoShutdownSnap?.enabled) {
    try {
      const res = await callApiJson('/api/queue/auto-shutdown', {
        method: 'POST',
        body: JSON.stringify({ enabled: true, delay_sec: delaySec }),
      });
      const nextSnap = res?.auto_shutdown || res;
      applyAutoShutdownSnapshot(nextSnap);
      if (res?.ok === false) {
        toast(`更新关机倒计时失败：${res?.error || nextSnap?.command_error || '请重试'}`);
      }
    } catch (err) {
      toast(err.message || '设置失败');
    }
  } else {
    renderAutoShutdownUi();
  }
}

export async function cancelAutoShutdown() {
  try {
    const res = await callApiJson('/api/queue/auto-shutdown/cancel', {
      method: 'POST',
      body: JSON.stringify({ disable: true }),
    });
    const hasSnap = !!(res?.auto_shutdown && typeof res.auto_shutdown === 'object');
    const failed = !!(res?.ok === false || res?.auto_shutdown?.cancel_failed || res?.auto_shutdown?.countdown_active);
    if (hasSnap) {
      applyAutoShutdownSnapshot(res.auto_shutdown);
    } else if (!failed) {
      applyAutoShutdownSnapshot({ ...(autoShutdownSnap || {}), enabled: false, countdown_active: false, remaining_sec: 0, cancel_failed: false, command_error: '' });
    }
    if (failed) {
      toast(`取消关机失败，系统关机计划可能仍有效：${res?.error || res?.auto_shutdown?.command_error || '请重试'}`);
    } else {
      toast('已取消关机');
    }
  } catch (err) {
    toast(err.message || '取消失败');
  }
}

registerActions({
  ApiClient,
  apiJson,
  callApiJson,
  fetchWithAbort,
  abortRequest,
  showRunningTask,
  ansi256ToCss,
  ansiToHtml,
  renderTelaHud,
  renderTelaHudStatus,
  syncScrollBottomBtn,
  _applyTermBottomScrollNow,
  scrollTermToBottom,
  jumpLogToBottom,
  bindTermScrollListener,
  resetTermLines,
  _formatTermLine,
  appendTermLine,
  appendTermChunk,
  renderAllTermLines,
  syncToggleLogBtn,
  downloadTaskSummary,
  renderDownloadSummary,
  startTaskWatch,
  toggleLogBox,
  dismissTaskBanner,
  openLastTaskLog,
  copyTaskLogs,
  cancelTask,
  renderAutoShutdownUi,
  applyAutoShutdownSnapshot,
  toggleQueueNotifyPref,
  testCompletionNotify,
  toggleAutoShutdown,
  changeAutoShutdownDelay,
  cancelAutoShutdown,
});
