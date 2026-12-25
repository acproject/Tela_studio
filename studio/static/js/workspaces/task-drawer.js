/* ============================================================================
 * Tela Studio Two-List Task Drawer (Batch Queue + Persisted History)
 * ========================================================================== */

import { state } from '../core/store-schema.js';
import { esc, toast, registerActions, buildThumbUrl } from '../core/binding-actions.js';
import {
  callApiJson,
  callStartTaskWatch,
  fetchWithAbort,
  renderAutoShutdownUi,
  applyAutoShutdownSnapshot,
} from '../core/api-stream.js';
import { setTask } from '../components/shared-panels.js';
import { renderUpscaleDrops, setUpscaleInput } from './image-upscale.js';
import { _shotBaseName } from './video-storyboard.js';
import {
  applyMetaParamsToWorkspace,
  syncGalleryForCompletedTask,
} from '../components/stage-gallery.js';

let _tdHistoryReqSeq = 0;
let _tdHistoryLoading = false;
let _tdHistoryError = '';
let _tdLastHistSaveErr = '';

function _tdSafeMediaUrl(rawUrl) {
  const s = String(rawUrl || '').trim();
  if (!s.startsWith('/outputs/')) return s;
  if (!/[#\s]/.test(s)) return s;
  const rel = s.slice('/outputs/'.length);
  return '/outputs/' + rel.split('/').map(seg => {
    try { return encodeURIComponent(decodeURIComponent(seg)); }
    catch { return encodeURIComponent(seg); }
  }).join('/');
}

function _tdSetHistoryBatchDisabled(disabled) {
  const selAll = document.getElementById('thSelAll');
  if (selAll) selAll.disabled = !!disabled;
  const delBtn = document.getElementById('btnHistDelSel');
  if (delBtn) delBtn.disabled = !!disabled;
}

function _tdGetI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

export function openTaskDrawer(tab = 'queue') {
  const mask = document.getElementById('taskDrawerModal');
  if (mask) mask.classList.add('open');
  renderAutoShutdownUi();
  switchTaskDrawerTab(tab);
  refreshQueueAndHistory();
}

export function closeTaskDrawer() {
  document.getElementById('taskDrawerModal')?.classList.remove('open');
}

export function switchTaskDrawerTab(tab) {
  taskDrawerTab = tab === 'history' ? 'history' : 'queue';
  document.getElementById('tdTabQueue')?.classList.toggle('active', taskDrawerTab === 'queue');
  document.getElementById('tdTabHistory')?.classList.toggle('active', taskDrawerTab === 'history');
  document.getElementById('tdPaneQueue')?.classList.toggle('hidden', taskDrawerTab !== 'queue');
  document.getElementById('tdPaneHistory')?.classList.toggle('hidden', taskDrawerTab !== 'history');
  if (taskDrawerTab === 'history') loadHistoryList();
  else renderBatchQueuePane();
}

export function applyQueueSnapshot(snap) {
  if (!snap || typeof snap !== 'object') return;
  queueSnap = snap;
  if (snap.auto_shutdown) applyAutoShutdownSnapshot(snap.auto_shutdown);
  if (snap.history_save_error) {
    if (snap.history_save_error !== _tdLastHistSaveErr) {
      _tdLastHistSaveErr = String(snap.history_save_error);
      toast(`⚠️ ${_tdLastHistSaveErr}`);
    }
  } else {
    _tdLastHistSaveErr = '';
  }
  syncGalleryForCompletedTask(snap);
  const totalQ = Number(snap.total_queued || 0);
  const histCnt = Number(snap.history_count || 0);
  const setBadge = (id, count) => {
    const el = document.getElementById(id);
    if (el) { el.textContent = String(count); el.classList.toggle('idle', count === 0); }
  };
  setBadge('taskDrawerBadge', totalQ);
  setBadge('tdCntQueue', totalQ);
  setBadge('tdCntHistory', histCnt);
  if (document.getElementById('taskDrawerModal')?.classList.contains('open')) {
    renderBatchQueuePane();
  }
}

export async function refreshQueueAndHistory() {
  try {
    const q = await callApiJson('/api/queue');
    applyQueueSnapshot(q);
  } catch {}
  await loadHistoryList();
}

export function _kindBadgeLabel(kind) {
  if (kind === 'swap') return '视频换人';
  if (kind === 'video') return '视频生成';
  if (kind === 'image') return '超清生图';
  if (kind === 'upscale') return '高清超分';
  return kind || '任务';
}

export function _statusBadgeLabel(st) {
  if (st === 'running') return '执行中';
  if (st === 'queued' || st === 'pending') return '排队中';
  if (st === 'done') return '成功';
  if (st === 'failed') return '失败';
  if (st === 'canceled') return '已取消';
  return st || '';
}

export function _seedModeLabel(sm) {
  if (sm === 'same') return '固定同种子';
  if (sm === 'increment') return '递增种子';
  return '随机抽卡';
}

export function renderBatchQueuePane() {
  const sumEl = document.getElementById('tdQueueSummary');
  const pauseBtn = document.getElementById('btnQueuePause');
  const listEl = document.getElementById('tdQueueList');
  if (!listEl) return;

  const active = queueSnap?.active || null;
  const pending = queueSnap?.pending || [];
  const paused = !!queueSnap?.paused;

  if (pauseBtn) pauseBtn.textContent = paused ? '恢复排队' : '暂停后续排队';
  if (sumEl) {
    if (queueSnap?.system_busy) sumEl.textContent = `系统维护中：${queueSnap.system_title || ''}`;
    else if (active && pending.length) sumEl.textContent = paused ? `执行中 1 项 · 已暂停后续 ${pending.length} 项` : `执行中 1 项 · 排队等待 ${pending.length} 项`;
    else if (active) sumEl.textContent = '执行中 1 项';
    else if (pending.length) sumEl.textContent = paused ? `队列已暂停 · 待跑 ${pending.length} 项` : `排队等待 ${pending.length} 项`;
    else sumEl.textContent = '队列空闲';
  }

  const parts = [];
  if (active) {
    const srcTag = active.source === 'mcp' ? '<span class="td-pill mcp" data-i18n-skip>LAN MCP</span>' : '';
    const seedTxt = active.seed >= 0 ? `seed=${active.seed}` : '随机种子';
    parts.push(`<div class="td-card active-run">
      <div class="td-card-top">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span class="td-pill running">执行中</span>
          <span class="td-pill canceled">${_kindBadgeLabel(active.kind)}</span>
          ${srcTag}
          <span class="td-card-title" data-i18n-skip>${esc(active.title)}</span>
        </div>
        <div class="td-ops">
          <button type="button" class="btn btn-sm" onclick="closeTaskDrawer();openLastTaskLog()">查看日志</button>
          <button type="button" class="btn btn-sm btn-red" onclick="removeQueueTask('${esc(active.id)}')">停止当前</button>
        </div>
      </div>
      <div class="td-meta-row">
        <span class="mono" data-i18n-skip>${esc(seedTxt)}</span>
        ${active.out_name ? `<span class="mono" data-i18n-skip>${esc(active.out_name)}</span>` : ''}
        <span data-i18n-skip>${esc(active.progress_text || '')}</span>
      </div>
      ${active.prompt ? `<div class="td-prompt" data-i18n-skip>${esc(active.prompt.slice(0, 180))}</div>` : ''}
    </div>`);
  }

  pending.forEach((it, idx) => {
    const srcTag = it.source === 'mcp' ? '<span class="td-pill mcp" data-i18n-skip>LAN MCP</span>' : '';
    const seedTxt = it.seed >= 0 ? `seed=${it.seed}` : '随机种子';
    parts.push(`<div class="td-card">
      <div class="td-card-top">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span class="td-pill queued mono" data-i18n-skip>#${idx + 1}</span>
          <span class="td-pill canceled">${_kindBadgeLabel(it.kind)}</span>
          ${srcTag}
          <span class="td-card-title" data-i18n-skip>${esc(it.title)}</span>
        </div>
        <div class="td-ops">
          <button type="button" class="btn btn-sm" ${idx === 0 ? 'disabled' : ''} title="上移" onclick="reorderPendingTask('${esc(it.id)}','up')">↑</button>
          <button type="button" class="btn btn-sm" ${idx === pending.length - 1 ? 'disabled' : ''} title="下移" onclick="reorderPendingTask('${esc(it.id)}','down')">↓</button>
          <button type="button" class="btn btn-sm" title="移出队列" onclick="removeQueueTask('${esc(it.id)}')">×</button>
        </div>
      </div>
      <div class="td-meta-row">
        <span class="mono" data-i18n-skip>${esc(seedTxt)}</span>
        ${it.batch_total > 1 ? `<span>${_seedModeLabel(it.seed_mode)}</span>` : ''}
        ${it.out_name ? `<span class="mono" data-i18n-skip>${esc(it.out_name)}</span>` : ''}
      </div>
      ${it.prompt ? `<div class="td-prompt" data-i18n-skip>${esc(it.prompt.slice(0, 160))}</div>` : ''}
    </div>`);
  });

  listEl.innerHTML = parts.length
    ? parts.join('')
    : '<div class="empty-stage" style="padding:28px 16px;"><div style="font-weight:700;color:var(--ink-2);">当前没有运行或排队中的批量任务</div><div class="sub">可在左侧设置「连跑次数」与「种子策略」批量抽卡，或点击「+ 加入队列」连续排单。</div></div>';
}

export async function toggleQueuePause() {
  try {
    const res = await callApiJson('/api/queue/pause', { method: 'POST', body: JSON.stringify({ paused: !queueSnap?.paused }) });
    if (res.queue) applyQueueSnapshot(res.queue);
    if (!res.paused && (res.queue?.active || (res.queue?.pending_count || 0) > 0) && !sseSource) callStartTaskWatch(true);
    toast(res.paused ? '已暂停后续排队（当前任务完成后停止）' : '已恢复批量队列执行');
  } catch (err) { toast(err.message); }
}

export async function reorderPendingTask(id, direction) {
  try {
    const res = await callApiJson(`/api/queue/${encodeURIComponent(id)}/reorder`, {
      method: 'POST',
      body: JSON.stringify({ direction })
    });
    if (res.queue) applyQueueSnapshot(res.queue);
  } catch (err) { toast(err.message); }
}

export async function removeQueueTask(id) {
  try {
    const res = await callApiJson(`/api/queue/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (res.queue) applyQueueSnapshot(res.queue);
    toast(res.action === 'canceling_active' ? '正在停止当前运行任务...' : '已移出批量队列');
  } catch (err) { toast(err.message); }
}

export async function clearPendingQueue() {
  if (!(queueSnap?.pending_count > 0)) return toast('当前没有待跑任务');
  if (!confirm(_tdGetI18n().text('确定清空全部排队中的待跑任务？'))) return;
  try {
    const res = await callApiJson('/api/queue/clear', { method: 'POST' });
    if (res.queue) applyQueueSnapshot(res.queue);
    toast(`已清空 ${res.cleared || 0} 条待跑任务`);
  } catch (err) { toast(err.message); }
}

export function debouncedLoadHistory() {
  clearTimeout(historySearchTimer);
  historySearchTimer = setTimeout(loadHistoryList, 200);
}

export async function loadHistoryList() {
  clearTimeout(historySearchTimer);
  const seq = ++_tdHistoryReqSeq;
  _tdHistoryLoading = true;
  _tdHistoryError = '';
  historySelected.clear();
  _tdSetHistoryBatchDisabled(true);
  try {
    const kind = document.getElementById('thKindFilter')?.value || '';
    const status = document.getElementById('thStatusFilter')?.value || '';
    const search = (document.getElementById('thSearchInput')?.value || '').trim();
    const qs = new URLSearchParams({ kind, status, search, limit: '200' }).toString();
    const data = await fetchWithAbort('history-list', '/api/history?' + qs);
    if (seq !== _tdHistoryReqSeq) return;
    _tdHistoryLoading = false;
    _tdHistoryError = '';
    historyItems = data.items || [];
    const hCntEl = document.getElementById('tdCntHistory');
    if (hCntEl) {
      const tot = Number(data.total ?? historyItems.length);
      hCntEl.textContent = String(tot);
      hCntEl.classList.toggle('idle', tot === 0);
    }
    const validIds = new Set(historyItems.map(x => x.id));
    historySelected = new Set([...historySelected].filter(id => validIds.has(id)));
    _tdSetHistoryBatchDisabled(historyItems.length === 0);
    renderHistoryPane();
  } catch (err) {
    if (err?.name === 'AbortError' || seq !== _tdHistoryReqSeq) return;
    _tdHistoryLoading = false;
    _tdHistoryError = err?.message || '加载历史记录失败';
    historyItems = [];
    historySelected.clear();
    _tdSetHistoryBatchDisabled(true);
    renderHistoryPane();
  }
}

export function toggleHistorySelectAll(checked) {
  historySelected.clear();
  if (checked) historyItems.forEach(it => historySelected.add(it.id));
  renderHistoryPane();
}

export function toggleHistorySelectOne(id, checked) {
  if (checked) historySelected.add(id);
  else historySelected.delete(id);
  const selAll = document.getElementById('thSelAll');
  if (selAll) selAll.checked = historyItems.length > 0 && historyItems.every(it => historySelected.has(it.id));
}

export function _historyParamsTableHtml(params) {
  if (!params || typeof params !== 'object') return '';
  const keys = [
    'checkpoint', 'lora', 'lora_strength', 'swap_engine', 'video_submode', 'aspect', 'mp', 'megapixels',
    'seconds', 'duration_mode', 'sampler', 'steps', 'cfg', 'seed', 'out_name',
    'guidance', 'slg', 'refiner_residency', 'metadata_mode', 'extend_frames', 'extend_soft',
    'upscaler', 'scale', 'quant', 'detail', 'interval', 'color_fix', 'batch_size', 'overlap', 'tile', 'tile_overlap', 'noise',
  ];
  const rows = [];
  keys.forEach(k => {
    const v = params[k];
    if (v !== undefined && v !== null && v !== '') {
      rows.push(`<tr><td class="mono" data-i18n-skip>${esc(k)}</td><td class="mono" data-i18n-skip>${esc(typeof v === 'object' ? JSON.stringify(v) : String(v))}</td></tr>`);
    }
  });
  if (!rows.length) return '';
  return `<details class="fold" style="padding:4px 8px;"><summary style="font-size:11.5px;">查看完整参数</summary><table class="td-kv">${rows.join('')}</table></details>`;
}

export function renderHistoryPane() {
  const listEl = document.getElementById('tdHistoryList');
  if (!listEl) return;
  const selAll = document.getElementById('thSelAll');
  if (selAll) selAll.checked = historyItems.length > 0 && historyItems.every(it => historySelected.has(it.id));
  if (_tdHistoryError) {
    listEl.innerHTML = `<div class="empty-stage" style="padding:28px 16px;"><div style="font-weight:700;color:var(--red,#dc2626);">历史记录加载失败</div><div class="sub">${esc(_tdHistoryError)}</div><button type="button" class="btn btn-sm" style="margin-top:10px;" onclick="loadHistoryList()">重试加载</button></div>`;
    return;
  }
  if (!historyItems.length) {
    listEl.innerHTML = '<div class="empty-stage" style="padding:28px 16px;"><div style="font-weight:700;color:var(--ink-2);">暂无历史任务记录</div><div class="sub">完成的生图、生视频与换人任务会自动持久化到这里，支持回看与重跑。</div></div>';
    return;
  }
  listEl.innerHTML = historyItems.map(it => {
    const st = it.status || 'done';
    const checked = historySelected.has(it.id) ? 'checked' : '';
    const srcTag = it.source === 'mcp' ? '<span class="td-pill mcp" data-i18n-skip>LAN MCP</span>' : '';
    const outPath = it.output_path || it.result?.path || '';
    const safeResultUrl = _tdSafeMediaUrl(it.result_url || '');
    const verifyWarn = String(it.stage2_verify_warning || it.result?.stage2_verify_warning || '').trim();
    const verifyStatus = String(it.stage2_verify_status || it.result?.stage2_verify_status || '').trim();
    const isUnverified = st === 'done' && (verifyStatus === 'unverified' || !!verifyWarn);
    const ps1Path = String(it.preserved_stage1_path || it.result?.preserved_stage1?.path || '').trim();
    const ps1Url = _tdSafeMediaUrl(it.preserved_stage1_url || it.result?.preserved_stage1?.url || '');
    const ps1Name = String(it.preserved_stage1_name || it.result?.preserved_stage1?.name || (ps1Path ? _shotBaseName(ps1Path) : '')).trim();
    const ps1RowHtml = (ps1Url || ps1Path || ps1Name)
      ? `<div class="td-s1-row"><span class="mono" data-i18n-skip>${esc(ps1Name || ps1Url)}</span>${ps1Url ? `<a class="btn btn-sm" href="${esc(ps1Url)}" target="_blank" rel="noopener">查看阶段 1 原片</a>` : ''}${ps1Path ? `<button type="button" class="btn btn-sm" onclick="handoffPreservedStage1ToUpscale('${esc(it.id)}')">阶段 1 原片送超分</button>` : ''}</div>`
      : '';
    const badgeHtml = isUnverified
      ? '<span class="td-pill warn">已完成（未校验）</span>'
      : `<span class="td-pill ${esc(st)}">${_statusBadgeLabel(st)}</span>`;
    const warnHtml = isUnverified
      ? `<div class="td-warn"><div>⚠ 阶段 2 成片已完成但未通过自动完整性校验${verifyWarn ? `（<span data-i18n-skip>${esc(verifyWarn)}</span>）` : ''}，已保留阶段 1 原片供核查。</div>${ps1RowHtml}</div>`
      : (st === 'failed' && ps1RowHtml
        ? `<div class="td-warn"><div>已保留阶段 1 原片，可直接查看或送入高清超分重试：</div>${ps1RowHtml}</div>`
        : (st === 'canceled' && ps1RowHtml
          ? `<div class="td-warn"><div>任务已取消，已保留阶段 1 原片，可直接查看或送入高清超分重试：</div>${ps1RowHtml}</div>`
          : ''));
    const isImgOut = /\.(png|jpe?g|webp)$/i.test(it.output_rel || it.output_name || safeResultUrl || '');
    const canLastFrame = st === 'done' && ['video', 'swap', 'upscale'].includes(it.kind) && !isImgOut && (it.output_rel || it.output_name);
    const thumbHtml = (st === 'done' && safeResultUrl)
      ? `<a href="${esc(safeResultUrl)}" target="_blank" rel="noopener"><img class="td-thumb" loading="lazy" src="${esc(it.thumb_url || buildThumbUrl(safeResultUrl, '', 360))}" data-fallback-src="${esc(safeResultUrl)}" onerror="onThumbImgError(this)" /></a>`
      : '';
    const timeTxt = (it.finished_at || it.created_at || '').replace('T', ' ').slice(5, 16);
    const seedTxt = it.seed >= 0 ? `seed=${it.seed}` : '随机种子';
    return `<div class="td-card">
      <div class="td-card-top">
        <div style="display:flex;align-items:flex-start;gap:7px;min-width:0;flex:1;">
          <input type="checkbox" ${checked} style="margin-top:3px;width:auto;" onchange="toggleHistorySelectOne('${esc(it.id)}', this.checked)" />
          <div style="display:flex;flex-direction:column;gap:4px;min-width:0;flex:1;">
            <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
              ${badgeHtml}
              <span class="td-pill canceled">${_kindBadgeLabel(it.kind)}</span>
              ${srcTag}
              <span class="td-card-title" data-i18n-skip>${esc(it.title)}</span>
            </div>
            <div class="td-meta-row">
              <span class="mono" data-i18n-skip>${esc(timeTxt)}</span>
              ${it.elapsed_text ? `<span data-i18n-skip>${esc(it.elapsed_text)}</span>` : ''}
              <span class="mono" data-i18n-skip>${esc(seedTxt)}</span>
              ${it.output_rel ? `<span class="mono" data-i18n-skip>${esc(it.output_rel)}</span>` : ''}
            </div>
          </div>
        </div>
        ${thumbHtml}
      </div>
      ${it.prompt ? `<div class="td-prompt" data-i18n-skip>${esc(it.prompt.slice(0, 180))}</div>` : ''}
      ${warnHtml}
      ${it.error ? `<div class="td-err" data-i18n-skip>${esc(it.error)}</div>` : ''}
      <div class="td-ops">
        <button type="button" class="btn btn-sm btn-blue" onclick="rerunHistoryTask('${esc(it.id)}')">直接重跑</button>
        <button type="button" class="btn btn-sm" onclick="prefillFromHistory('${esc(it.id)}')">回填修改</button>
        ${canLastFrame ? `<button type="button" class="btn btn-sm" data-kind="${esc(it.kind)}" data-rel="${esc(it.output_rel || it.output_name)}" onclick="extractLastFrameToVideo(this.dataset.kind, this.dataset.rel)">尾帧续拍</button>` : ''}
        ${(st === 'done' && outPath) ? `<button type="button" class="btn btn-sm" onclick="handoffHistoryToUpscale('${esc(it.id)}')">2× 超分</button>` : ''}
        ${(st === 'done' && (safeResultUrl || it.output_rel)) ? `<button type="button" class="btn btn-sm" data-kind="${esc(it.kind || '')}" data-rel="${esc(it.output_rel || it.output_name || '')}" data-url="${esc(safeResultUrl)}" data-name="${esc(it.output_name || '')}" onclick="saveAsMediaItem({kind:this.dataset.kind,rel:this.dataset.rel,url:this.dataset.url,name:this.dataset.name})">另存为</button>` : ''}
        <button type="button" class="btn btn-sm" onclick="deleteHistoryTask('${esc(it.id)}')">删除</button>
      </div>
      ${_historyParamsTableHtml(it.params)}
    </div>`;
  }).join('');
}

export async function rerunHistoryTask(id) {
  try {
    const res = await callApiJson(`/api/history/${encodeURIComponent(id)}/rerun`, { method: 'POST' });
    if (res.queue) applyQueueSnapshot(res.queue);
    if (!sseSource) callStartTaskWatch(true);
    switchTaskDrawerTab('queue');
    toast('已按原参数重新加入批量队列');
  } catch (err) { toast(err.message); }
}

export function handoffHistoryToUpscale(id) {
  const it = historyItems.find(x => x.id === id);
  const outPath = it?.output_path || it?.result?.path || '';
  if (!it || !outPath) return toast('未找到该历史成片路径');
  const outName = it.output_name || _shotBaseName(outPath);
  const safeUrl = _tdSafeMediaUrl(it.result_url || '');
  setUpscaleInput({
    path: outPath,
    url: safeUrl,
    thumbUrl: it.thumb_url || '',
    name: outName,
    mediaType: /\.(png|jpe?g|webp)$/i.test(outName) ? 'image' : 'video',
    meta: null,
  });
  setTask('upscale');
  closeTaskDrawer();
  toast('已载入至「高清超分」');
}

export function handoffPreservedStage1ToUpscale(id) {
  const it = historyItems.find(x => x.id === id);
  const ps1Path = String(it?.preserved_stage1_path || it?.result?.preserved_stage1?.path || '').trim();
  if (!it || !ps1Path) return toast('未找到该历史任务的阶段 1 原片路径');
  const ps1Name = String(it.preserved_stage1_name || it?.result?.preserved_stage1?.name || _shotBaseName(ps1Path)).trim();
  const safeUrl = _tdSafeMediaUrl(it.preserved_stage1_url || it?.result?.preserved_stage1?.url || '');
  setUpscaleInput({
    path: ps1Path,
    url: safeUrl,
    thumbUrl: '',
    name: ps1Name,
    mediaType: /\.(png|jpe?g|webp)$/i.test(ps1Name) ? 'image' : 'video',
    meta: null,
  });
  setTask('upscale');
  closeTaskDrawer();
  toast('已将保留的阶段 1 原片载入至「高清超分」');
}

export function prefillFromHistory(id) {
  const it = historyItems.find(x => x.id === id);
  if (!it || !it.params) return toast('该历史记录缺少可回填参数');
  applyMetaParamsToWorkspace(it.kind, it.params);
  closeTaskDrawer();
  toast('已将历史参数回填到工作台');
}

export async function deleteHistoryTask(id) {
  try {
    await callApiJson(`/api/history/${encodeURIComponent(id)}`, { method: 'DELETE' });
    historySelected.delete(id);
    await loadHistoryList();
    toast('已删除历史记录');
  } catch (err) { toast(err.message); }
}

export async function deleteSelectedHistory() {
  if (_tdHistoryLoading || _tdHistoryError) return toast('历史记录正在加载或加载失败，暂不可批量操作');
  const ids = [...historySelected];
  if (!ids.length) return toast('请先勾选要删除的历史记录');
  if (!confirm(_tdGetI18n().text(`确定删除所选 ${ids.length} 条历史记录？`))) return;
  try {
    await callApiJson('/api/history/delete-many', { method: 'POST', body: JSON.stringify({ ids }) });
    historySelected.clear();
    await loadHistoryList();
    toast('已完成批量删除');
  } catch (err) { toast(err.message); }
}

export async function clearAllHistory() {
  if (_tdHistoryLoading || _tdHistoryError) return toast('历史记录正在加载或加载失败，暂不可清空');
  if (!historyItems.length) return toast('当前没有历史记录');
  if (!confirm(_tdGetI18n().text('确定清空全部历史任务记录？该操作不可恢复。'))) return;
  try {
    await callApiJson('/api/history/clear', { method: 'POST', body: JSON.stringify({ confirm: true }) });
    historySelected.clear();
    await loadHistoryList();
    toast('已清空全部历史任务');
  } catch (err) { toast(err.message); }
}

registerActions({
  openTaskDrawer,
  closeTaskDrawer,
  switchTaskDrawerTab,
  applyQueueSnapshot,
  refreshQueueAndHistory,
  _kindBadgeLabel,
  _statusBadgeLabel,
  _seedModeLabel,
  renderBatchQueuePane,
  toggleQueuePause,
  reorderPendingTask,
  removeQueueTask,
  clearPendingQueue,
  debouncedLoadHistory,
  loadHistoryList,
  toggleHistorySelectAll,
  toggleHistorySelectOne,
  _historyParamsTableHtml,
  renderHistoryPane,
  rerunHistoryTask,
  handoffHistoryToUpscale,
  handoffPreservedStage1ToUpscale,
  prefillFromHistory,
  deleteHistoryTask,
  deleteSelectedHistory,
  clearAllHistory,
});
