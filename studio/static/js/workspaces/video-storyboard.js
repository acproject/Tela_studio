/* ============================================================================
 * Tela Studio Video Storyboard (Multi-Shot Frames / RefMod Cards & Concat)
 * ========================================================================== */

import { state } from '../core/store-schema.js';
import { esc, numOr, toast, registerActions, invokeAction } from '../core/binding-actions.js';
import { callApiJson, callStartTaskWatch } from '../core/api-stream.js';
import { updateStepSummaries } from '../components/shared-panels.js';
import {
  _normalizeRefmodItems,
  bindRefAutocomplete,
  openRefmodModal,
  pickFile,
  thumbAttrs,
} from '../components/media-prompt.js';

function _sbGetI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

export function _shotBaseName(p) {
  const s = String(p || '').trim();
  const pos = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
  return pos >= 0 ? s.slice(pos + 1) : s;
}

export function _parseShotRefmodItem(raw) {
  const s = String(raw || '').trim();
  const idx = s.lastIndexOf(':');
  if (idx > 0 && idx > s.lastIndexOf('/') && idx > s.lastIndexOf('\\')) {
    const val = Number(s.slice(idx + 1));
    if (!Number.isNaN(val)) return { name: s.slice(0, idx), strength: Math.max(0, Math.min(1, val)) };
  }
  return { name: s, strength: 1.0 };
}

export function clearShotFrame(idx, slot) {
  const sh = (state.video.shots || [])[idx];
  if (!sh) return;
  if (slot === 'first') { sh.first_frame = ''; sh.first_url = ''; sh.first_name = ''; }
  else { sh.last_frame = ''; sh.last_url = ''; sh.last_name = ''; }
  renderShotCards();
  updateStepSummaries();
  invokeAction('updateCli');
}

export function addShotRefmod(idx, val) {
  if (!val) return;
  if (val === '__NEW__') { openRefmodModal('video'); return; }
  const sh = (state.video.shots || [])[idx];
  if (!sh) return;
  const list = Array.isArray(sh.refmod) ? [...sh.refmod] : (sh.refmod ? [String(sh.refmod)] : []);
  if (list.some(x => _parseShotRefmodItem(x).name === val)) return toast('该 RefMod 已挂载');
  list.push(val);
  sh.refmod = list;
  renderShotCards();
  invokeAction('updateCli');
}

export function setShotRefmodStrength(idx, rmIdx, rawVal) {
  const sh = (state.video.shots || [])[idx];
  if (!sh) return;
  if (!Array.isArray(sh.refmod)) {
    sh.refmod = sh.refmod ? String(sh.refmod).split(',').map(s => s.trim()).filter(Boolean) : [];
  }
  if (sh.refmod[rmIdx] == null) return;
  const parsed = _parseShotRefmodItem(sh.refmod[rmIdx]);
  const st = Math.max(0, Math.min(1, numOr(rawVal, 1.0)));
  sh.refmod[rmIdx] = Math.abs(st - 1.0) < 1e-6 ? parsed.name : `${parsed.name}:${st}`;
  ['bVidShotsList', 'pVidShotsList'].forEach(cid => {
    const card = document.getElementById(cid)?.querySelectorAll?.('.shot-card')?.[idx];
    const inp = card?.querySelectorAll?.('.rm-str-inp')?.[rmIdx];
    if (inp && document.activeElement !== inp) inp.value = String(st);
  });
  invokeAction('updateCli');
}

export function syncShotField(idx, field, val) {
  const sh = (state.video.shots || [])[idx];
  if (!sh) return;
  if (field === 'prompt') sh.prompt = String(val || '');
  else if (field === 'seconds') sh.seconds = Math.max(1, Number(val) || 5);
  else if (field === 'chain') sh.chain = !!val;
  ['bVidShotsList', 'pVidShotsList'].forEach(cid => {
    const card = document.getElementById(cid)?.querySelectorAll?.('.shot-card')?.[idx];
    if (!card) return;
    if (field === 'prompt') {
      const ta = card.querySelector('textarea');
      if (ta && ta.value !== sh.prompt) ta.value = sh.prompt;
    } else if (field === 'seconds') {
      const secInp = card.querySelector('.shot-sec-inp');
      if (secInp && document.activeElement !== secInp) secInp.value = String(sh.seconds);
    } else if (field === 'chain') {
      const chk = card.querySelector('input[type="checkbox"]');
      if (chk && !chk.disabled) chk.checked = !!sh.chain;
    }
  });
  invokeAction('schedulePreview');
}

export function removeShotRefmod(idx, rmIdx) {
  const sh = (state.video.shots || [])[idx];
  if (!sh) return;
  if (!Array.isArray(sh.refmod)) {
    sh.refmod = sh.refmod ? String(sh.refmod).split(',').map(s => s.trim()).filter(Boolean) : [];
  }
  if (rmIdx < 0 || rmIdx >= sh.refmod.length) return;
  sh.refmod.splice(rmIdx, 1);
  renderShotCards();
  invokeAction('updateCli');
}

export function renderShotCards() {
  const shots = state.video.shots || [];
  const sm = state.video.shotsMode === 'refmod' ? 'refmod' : 'frames';
  const availRms = appStatus?.models?.available_refmods || [];
  const rmOptsHtml = `<option value="">挂已有 RefMod...</option>`
    + availRms.map(r => `<option value="${esc(r.name)}" data-i18n-skip>${esc(r.name)} (${r.concept || 'latent'})</option>`).join('');

  const html = shots.map((sh, i) => {
    const hasFirst = !!(sh.first_frame || '').trim();
    const hasLast = !!(sh.last_frame || '').trim();
    const firstName = sh.first_name || _shotBaseName(sh.first_frame);
    const lastName = sh.last_name || _shotBaseName(sh.last_frame);
    const shotRms = Array.isArray(sh.refmod) ? sh.refmod : (sh.refmod ? [String(sh.refmod)] : []);
    let hdCtrl = '', ftHtml = '', pillsHtml = '';

    if (sm === 'refmod') {
      hdCtrl = i === 0
        ? `<span class="badge b-blue">场景打包起步</span>`
        : `<label style="font-weight:400;display:flex;align-items:center;gap:4px;cursor:pointer;"><input type="checkbox" ${sh.chain !== false ? 'checked' : ''} onchange="syncShotField(${i},'chain',this.checked)" /> 承接上一镜</label>`;
      ftHtml = `<div class="drop shot-refmod-build" onclick="pickFile('shotRefmod:${i}')">+ 选多张图做成 RefMod</div><select class="shot-rm-sel" onchange="addShotRefmod(${i},this.value);this.value=''">${rmOptsHtml}</select>`;
      if (shotRms.length) {
        pillsHtml = `<div class="pill-row">${shotRms.map((raw, rIdx) => {
          const rm = _parseShotRefmodItem(raw);
          return `<span class="pill active"><span class="mono" data-i18n-skip>${esc(rm.name)}</span><input type="number" class="mono rm-str-inp" value="${rm.strength}" min="0" max="1" step="0.1" title="权重强度 (0~1)" onchange="setShotRefmodStrength(${i},${rIdx},this.value)" /><span class="pill-del" onclick="removeShotRefmod(${i},${rIdx})">×</span></span>`;
        }).join('')}</div>`;
      }
    } else {
      hdCtrl = i === 0
        ? `<span class="badge ${hasFirst || state.video.firstPath ? 'b-blue' : ''}">${hasFirst ? '本镜已传首帧' : (state.video.firstPath ? '用顶部首帧起步' : '文字/首帧起手')}</span>`
        : `<label style="font-weight:400;display:flex;align-items:center;gap:4px;cursor:pointer;"><input type="checkbox" ${!hasFirst && sh.chain !== false ? 'checked' : ''} ${hasFirst ? 'disabled' : ''} onchange="syncShotField(${i},'chain',this.checked)" /> ${hasFirst ? '已定本镜首帧' : '承接上一镜'}</label>`;
      const mkDrop = (slot, has, thumb, nm, lbl, emptyLbl) => has
        ? `<div class="drop shot-mini-drop filled" onclick="pickFile('shot${slot === 'first' ? 'First' : 'Last'}:${i}')">${thumb ? `<img ${thumbAttrs(thumb, nm)} />` : ''}<span class="shot-mini-txt"><span>${lbl}</span><span class="shot-mini-sep" data-i18n-skip>:</span><span class="shot-mini-name" data-i18n-skip title="${esc(nm)}">${esc(nm)}</span></span><button type="button" class="shot-mini-clr" onclick="event.stopPropagation();clearShotFrame(${i},'${slot}')" title="清除">×</button></div>`
        : `<div class="drop shot-mini-drop" onclick="pickFile('shot${slot === 'first' ? 'First' : 'Last'}:${i}')">${emptyLbl}</div>`;
      ftHtml = mkDrop('first', hasFirst, sh.first_url || '', firstName, '首帧', '+ 首帧')
        + mkDrop('last', hasLast, sh.last_url || '', lastName, '尾帧', '+ 尾帧');
    }
    const prevClip = i > 0 ? shots[i - 1] : null;
    const canChainPrev = !!(sm !== 'refmod' && i > 0 && prevClip && prevClip.clip_rel);
    const clipBadge = sh.clip_rel ? `<span class="badge b-green" title="${esc(sh.clip_name || sh.clip_rel)}">已出片</span>` : '';
    const shotOpsHtml = `<div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap;margin-top:5px;">
      <button type="button" class="btn btn-sm btn-blue" onclick="renderSingleShot(${i})">${sh.clip_rel ? '重抽本镜' : '单抽本镜'}</button>
      ${canChainPrev ? `<button type="button" class="btn btn-sm" onclick="chainPrevShotLastFrame(${i})">接上镜尾帧</button>` : ''}
      ${clipBadge}
    </div>`;
    const shotRefs = Array.isArray(sh.ref) ? sh.ref.filter(Boolean) : (typeof sh.ref === 'string' && sh.ref.trim() ? [sh.ref.trim()] : []);
    const shotRefMetas = Array.isArray(sh.refMeta) ? sh.refMeta : [];
    const shotRefCountBadge = shotRefs.length ? `<span class="badge b-blue mono" data-i18n-skip>ref ×${shotRefs.length}</span>` : '';
    const shotRefStripHtml = `<div class="shot-ref-strip">
      <button type="button" class="btn btn-sm" onclick="pickFile('shotRef:${i}')">+ 本镜参考图</button>
      ${shotRefs.map((rp, rIdx) => {
        const rm = shotRefMetas[rIdx] || {};
        const nm = rm.name || _shotBaseName(rp);
        const u = rm.url || '';
        return `<span class="shot-ref-pill">${u ? `<img ${thumbAttrs(u, nm)} />` : ''}<span class="sr-nm" data-i18n-skip title="${esc(nm)}">${esc(nm)}</span><button type="button" class="shot-mini-clr" onclick="event.stopPropagation();removeShotRef(${i},${rIdx})" title="移除参考图">×</button></span>`;
      }).join('')}
    </div>`;

    return `<div class="shot-card">
      <div class="shot-card-hd">
        <span class="shot-idx"><span>镜头</span><span class="mono" data-i18n-skip>${i + 1}</span>${shotRefCountBadge}</span>
        <div style="display:flex;gap:8px;align-items:center;">
          <label style="font-weight:400;display:flex;align-items:center;gap:4px;"><input type="number" class="mono shot-sec-inp" value="${sh.seconds ?? 5}" min="1" max="30" step="0.5" style="width:54px;padding:3px 5px;" oninput="syncShotField(${i},'seconds',this.value)" />s</label>
          ${hdCtrl}
          <button type="button" class="btn btn-sm prompt-exp-btn" onclick="openShotPromptExpand(${i},this)" title="放大编辑本镜提示词">⤢ 放大</button>
          ${shots.length > 1 ? `<button type="button" class="btn btn-sm" onclick="state.video.shots.splice(${i},1);renderShotCards();updateStepSummaries();schedulePreview()">×</button>` : ''}
        </div>
      </div>
      <textarea rows="2" data-shot-idx="${i}" placeholder="描述第 ${i + 1} 镜画面、运镜、动作与声景... 如 (S1) says: <d>[Chinese] 在这里写一句短台词</d>" oninput="syncShotField(${i},'prompt',this.value)">${esc(sh.prompt || '')}</textarea>
      <div class="shot-card-ft">${ftHtml}</div>
      ${shotRefStripHtml}${pillsHtml}${shotOpsHtml}
    </div>`;
  }).join('');
  ['bVidShotsList', 'pVidShotsList'].forEach(id => { const el = document.getElementById(id); if (el) el.innerHTML = html; });
  ['bVidShotsList', 'pVidShotsList'].forEach(id => document.getElementById(id)?.querySelectorAll?.('.shot-card textarea[data-shot-idx]')?.forEach?.(bindRefAutocomplete));
  const readyClips = shots.filter(sh => sh && sh.clip_path).length;
  ['bBtnConcatShots', 'pBtnConcatShots'].forEach(id => {
    const btn = document.getElementById(id);
    if (!btn) return;
    btn.classList.toggle('hidden', readyClips < 2);
    if (readyClips >= 2) btn.textContent = `拼接已出分镜 (${readyClips})`;
  });
}

export async function chainPrevShotLastFrame(idx) {
  const prev = (state.video.shots || [])[idx - 1];
  const target = (state.video.shots || [])[idx];
  if (!target || !prev || !prev.clip_rel) return toast('上一镜尚未单独成片，无法提取尾帧');
  try {
    toast(`正在提取第 ${idx} 镜尾帧...`);
    const res = await callApiJson('/api/extract-last-frame', {
      method: 'POST',
      body: JSON.stringify({ kind: 'video', rel: prev.clip_rel, name: prev.clip_name || prev.clip_rel }),
    });
    target.first_frame = res.path;
    target.first_url = res.url;
    target.first_name = res.name;
    renderShotCards();
    invokeAction('schedulePreview', true);
    toast(`已提取第 ${idx} 镜尾帧并设为第 ${idx + 1} 镜首帧`);
  } catch (err) {
    toast(err.message);
  }
}

export async function renderSingleShot(idx) {
  const sh = (state.video.shots || [])[idx];
  if (!sh) return;
  const sm = state.video.shotsMode === 'refmod' ? 'refmod' : 'frames';
  const fPath = String(sh.first_frame || (idx === 0 ? state.video.firstPath : '') || '').trim();
  const lPath = String(sh.last_frame || '').trim();
  const shotRms = Array.isArray(sh.refmod) ? sh.refmod : (sh.refmod ? [String(sh.refmod)] : []);
  const shotRefs = Array.isArray(sh.ref) ? sh.ref.filter(Boolean) : (typeof sh.ref === 'string' && sh.ref.trim() ? [sh.ref.trim()] : []);
  if (!(sh.prompt || '').trim() && !fPath && !lPath && !shotRms.length && !shotRefs.length) {
    return toast(`请先填写第 ${idx + 1} 镜的提示词或上传首尾帧`);
  }
  const prevSub = state.video.submode;
  const basePayload = invokeAction('buildTaskPayload', true);
  const globalRefs = Array.isArray(basePayload.ref_items) ? basePayload.ref_items.filter(Boolean) : [];
  const useSingleShotsMode = shotRefs.length > 0 || globalRefs.length > 0;
  const targetSub = useSingleShotsMode ? 'shots' : ((sm !== 'refmod' && (fPath || lPath)) ? 'fl2va' : 'standard');
  const mergedRefmods = sm === 'refmod' ? _normalizeRefmodItems([...(basePayload.refmods || []), ...shotRms]) : [];
  const singleShotCopy = {
    prompt: String(sh.prompt || '').trim(),
    seconds: Number(sh.seconds) || 5,
    chain: false,
  };
  if (sh.frames != null && String(sh.frames).trim() !== '') singleShotCopy.frames = Math.round(Number(sh.frames));
  if (sh.seed != null && String(sh.seed).trim() !== '') singleShotCopy.seed = Math.round(Number(sh.seed));
  if (sh.cfg != null && String(sh.cfg).trim() !== '') singleShotCopy.cfg = Number(sh.cfg);
  if (String(sh.prompt_neg || '').trim()) singleShotCopy.prompt_neg = String(sh.prompt_neg);
  if (sh.lora) singleShotCopy.lora = String(sh.lora);
  if (sh.sampler) singleShotCopy.sampler = String(sh.sampler);
  if (sh.steps != null && String(sh.steps).trim() !== '') singleShotCopy.steps = Math.round(Number(sh.steps));
  if (sh.knots) singleShotCopy.knots = String(sh.knots);
  if (sh.shift) singleShotCopy.shift = String(sh.shift);
  if (shotRefs.length) singleShotCopy.ref = [...shotRefs];
  if (sm === 'refmod') {
    if (shotRms.length) singleShotCopy.refmod = [...shotRms];
  } else {
    if (fPath) singleShotCopy.first_frame = fPath;
    if (lPath) singleShotCopy.last_frame = lPath;
  }
  const shotPayload = {
    ...basePayload,
    video_submode: targetSub,
    prompt: targetSub === 'shots' ? '' : String(sh.prompt || '').trim(),
    seconds: Number(sh.seconds) || 5,
    frames: (sh.frames != null && String(sh.frames).trim() !== '') ? Math.round(Number(sh.frames)) : basePayload.frames,
    first_frame: targetSub === 'fl2va' ? fPath : '',
    last_frame: targetSub === 'fl2va' ? lPath : '',
    ref_image: (targetSub === 'standard' && fPath) ? fPath : '',
    ref_items: targetSub === 'shots' ? globalRefs : [],
    refmods: mergedRefmods,
    shots: targetSub === 'shots' ? [singleShotCopy] : [],
    shots_follow_first: false,
    shots_split_export: false,
    batch_count: 1,
    checkpoint: (basePayload.checkpoint && basePayload.checkpoint !== 'auto') ? basePayload.checkpoint : 'auto',
    lora: sh.lora || basePayload.lora,
    sampler: sh.sampler || basePayload.sampler,
    steps: (sh.steps != null && String(sh.steps).trim() !== '') ? Math.round(Number(sh.steps)) : basePayload.steps,
    cfg: (sh.cfg != null && String(sh.cfg).trim() !== '') ? Number(sh.cfg) : basePayload.cfg,
    knots: sh.knots || basePayload.knots,
    shift: sh.shift || basePayload.shift,
    seed: (sh.seed != null && String(sh.seed).trim() !== '') ? Math.round(Number(sh.seed)) : basePayload.seed,
    prompt_neg: sh.prompt_neg || basePayload.prompt_neg,
    out_name: basePayload.out_name ? `${basePayload.out_name}_shot${idx + 1}` : '',
  };
  if (targetSub === 'fl2va' && shotPayload.checkpoint.toLowerCase().includes('ref2v')) {
    shotPayload.checkpoint = 'auto';
  }
  try {
    const pre = await callApiJson('/api/preview-cmd', {
      method: 'POST',
      body: JSON.stringify({ task: 'video', mode, fresh: true, params: shotPayload }),
    });
    if (pre.has_errors) {
      invokeAction('renderConflictsAndVram', pre);
      return toast(pre.conflicts?.find(c => c.severity === 'error')?.message || '单镜参数存在冲突');
    }
    const wasBusy = !!(queueSnap?.active || appStatus?.task?.running || (!queueSnap?.paused && (queueSnap?.pending_count || 0) > 0));
    pendingSingleShotIdx = idx;
    const res = await callApiJson('/api/generate/video', { method: 'POST', body: JSON.stringify(shotPayload) });
    if (res?.queue) invokeAction('applyQueueSnapshot', res.queue);
    if (!sseSource) callStartTaskWatch(wasBusy);
    toast(`已加入单镜渲染：镜头 ${idx + 1}`);
  } catch (err) {
    pendingSingleShotIdx = -1;
    toast(err.message);
  }
  state.video.submode = prevSub;
}

export async function concatRenderedShots() {
  const ready = (state.video.shots || []).filter(sh => sh && sh.clip_path);
  if (ready.length < 2) return toast('至少需要 2 个已单独出片的镜头才能拼接');
  try {
    toast(`正在拼接 ${ready.length} 个分镜视频...`);
    const res = await callApiJson('/api/storyboard/concat', {
      method: 'POST',
      body: JSON.stringify({ clips: ready.map(sh => sh.clip_path), out_name: state.video.outName ? `${state.video.outName}_concat` : '' }),
    });
    await invokeAction('refreshGallerySafe');
    const found = galleryItems.find(x => (x.rel || x.name) === (res.rel || res.name)) || res;
    if (found) {
      activeStageItem = found;
      invokeAction('renderActiveStage');
      invokeAction('renderGallery');
    }
    toast(`已拼接 ${res.clip_count || ready.length} 个分镜：${res.name || ''}`);
  } catch (err) {
    toast(err.message);
  }
}

export function addShotCard() {
  state.video.shots.push({ prompt: '', seconds: 5, chain: true });
  renderShotCards();
  updateStepSummaries();
  invokeAction('schedulePreview');
}

export function importShotsJsonDialog() {
  const cur = JSON.stringify(state.video.shots || [], null, 2);
  const raw = prompt(_sbGetI18n().text('粘贴 --shots JSON 数组（或 {"shots":[...]}）：'), cur);
  if (!raw) return;
  try {
    const parsed = JSON.parse(raw);
    const arr = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.shots) ? parsed.shots : null);
    if (!arr || !arr.length) throw new Error('JSON 须为非空 shots 数组');
    state.video.shots = arr.map(s => ({ ...s, prompt: String(s?.prompt || ''), seconds: Number(s?.seconds) || 5, chain: s?.chain !== false }));
    const hasRm = state.video.shots.some(s => (Array.isArray(s.refmod) && s.refmod.length) || (typeof s.refmod === 'string' && s.refmod.trim()));
    invokeAction('setShotsMode', hasRm ? 'refmod' : 'frames', { silent: true });
    updateStepSummaries();
    invokeAction('schedulePreview');
    toast(`已导入 ${arr.length} 个分镜`);
  } catch (err) { toast('JSON 解析失败：' + err.message); }
}

export function triggerStoryboardDetectCuts() {
  pickFile('vidDetectCuts');
}

export async function applyDetectedCutsFromVideo(videoPath) {
  if (!videoPath) return;
  try {
    const res = await callApiJson('/api/video/detect-cuts', { method: 'POST', body: JSON.stringify({ video_path: videoPath }) });
    const segs = Array.isArray(res.segments) ? res.segments : [];
    if (!segs.length) { toast('未检测到有效分段'); return; }
    state.video.shots = segs.map((seg, idx) => ({
      prompt: '',
      seconds: Math.max(1, Number(seg.duration) || 5),
      frames: Number(seg.target_frames) || undefined,
      chain: idx > 0
    }));
    invokeAction('setVidSubmode', 'shots');
    renderShotCards();
    updateStepSummaries();
    invokeAction('schedulePreview');
    const cutsCnt = Array.isArray(res.cuts) ? res.cuts.length : 0;
    toast(`已识别 ${cutsCnt} 个切点，拆分为 ${segs.length} 个分镜`);
  } catch (err) {
    toast(err.message);
  }
}

registerActions({
  _shotBaseName,
  _parseShotRefmodItem,
  clearShotFrame,
  addShotRefmod,
  setShotRefmodStrength,
  syncShotField,
  removeShotRefmod,
  renderShotCards,
  chainPrevShotLastFrame,
  renderSingleShot,
  concatRenderedShots,
  addShotCard,
  importShotsJsonDialog,
  triggerStoryboardDetectCuts,
  applyDetectedCutsFromVideo,
});
