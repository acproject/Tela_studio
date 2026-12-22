/* ============================================================================
 * Tela Studio Character Swap & Video Generation (Storyboard/Sampling) Workspaces
 * ========================================================================== */

import { state, PIKA_6STEP_KNOTS } from '../core/store-schema.js';
import { esc, numOr, toast, setFieldHint, registerActions, invokeAction, secToFrames, getActiveCanvasSize, refreshResolutionLabels, _refreshCustomSizeUi, buildThumbUrl } from '../core/binding-actions.js';
import { callApiJson, callStartTaskWatch } from '../core/api-stream.js';
import { _refreshChainedUpscaleUi, autoRecipeLabel, expandStep, getSwapCtaLabel, inferLoraFamilyJs, inferVideoTargetRoleJs, refreshCompatibilitySelects, refreshOom, renderExtraLoras, setMode, syncSearchSelect, syncSparkReblockReuse, updateStepSummaries } from '../components/shared-panels.js';
import { _dropDimPill, _normalizeRefmodItems, _refChipOrdHtml, attachRefReorderHandlers, bindRefAutocomplete, buildSwapTemplateText, captureDraftPrompt, openRefmodModal, pickFile, renderSwapAiInputsSummary, renderSwapExtraList, renderSwapExtras, resolveSwapExtraRoles, syncSwapExtraRole, thumbAttrs } from '../components/media-prompt.js';
export { resolveSwapExtraRoles, renderSwapAiInputsSummary, syncSwapExtraRole, renderSwapExtras, renderSwapExtraList, buildSwapTemplateText };

function _vsGetI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

function _vsSetElVal(id, val) {
  const el = document.getElementById(id);
  if (el) el.value = val;
}

function _vsSetValPair(bId, pId, val, isChk = false) {
  const b = document.getElementById(bId);
  const p = document.getElementById(pId);
  if (isChk) {
    if (b) b.checked = !!val;
    if (p) p.checked = !!val;
  } else {
    const act = typeof document !== 'undefined' ? document.activeElement : null;
    if (b && (b.tagName === 'SELECT' || act !== b)) b.value = val;
    if (p && (p.tagName === 'SELECT' || act !== p)) p.value = val;
  }
}

function _vsToggleIds(ids, hide) {
  ids.forEach(id => document.getElementById(id)?.classList?.toggle('hidden', !!hide));
}

function _vsApplySamplingPreset({ sampler, steps = 0, knots = '', shift = '', cfg = 1.0, stepCache = 'off', spark = 'auto', recipeId = '' }) {
  _vsSetElVal('pvSampler', sampler);
  _vsSetElVal('pvSteps', steps);
  _vsSetElVal('pvKnots', knots);
  _vsSetElVal('pvShift', shift);
  _vsSetElVal('pvCfg', cfg);
  _vsSetElVal('pvStepCache', stepCache);
  _vsSetElVal('pvSpark', spark);
  ['pvTau', 'pvWarm', 'pvMinRows'].forEach(id => _vsSetElVal(id, ''));
  activeRecipeId = recipeId;
  state.video.proCustomized = false;
}

/* ================= CHARACTER SWAP WORKSPACE ================= */

export function setSwapEngine(eng, opts = {}) {
  const prevEng = state.swap.engine || 'ref2va';
  const nextEng = ['ref2va', 'viggle_swap', 'viggle_edit'].includes(eng) ? eng : 'ref2va';
  state.swap.engine = nextEng;
  const isRemake = nextEng === 'viggle_swap' || nextEng === 'viggle_edit';
  const isEdit = nextEng === 'viggle_edit';

  document.querySelectorAll('#bSwapEngineSeg .seg-item, #pSwapEngineSeg .seg-item').forEach(b => {
    b.classList.toggle('active', b.dataset.val === nextEng);
  });
  _vsToggleIds(['bSwapPinsRow', 'psPinsRow'], !isRemake);
  _vsToggleIds(['bSwapExtraWrap', 'pSwapExtraWrap'], isEdit);
  _vsToggleIds(['bSwapRef2vaFields', 'bSwapBlurWrap', 'psRef2vaDescWrap', 'psSwapFlagsRow', 'psResetPromptBtn', 'bSwapWatchPromptBtn', 'psWatchPromptBtn', 'bSwapDetectCutsBtn', 'pSwapDetectCutsBtn'], isEdit);
  _vsToggleIds(['bSwapEditFields'], !isEdit);
  _vsToggleIds(['bSwapLoraWrap', 'bSwapOptsRow'], isEdit);
  _vsToggleIds(['psLoraWrap', 'psRefTokensWrap'], isRemake);
  const bOptsRow = document.getElementById('bSwapOptsRow');
  if (bOptsRow) bOptsRow.className = isEdit ? 'hidden' : (isRemake ? '' : 'g2');
  const ckRow = document.getElementById('psCkptLoraRow');
  if (ckRow) ckRow.className = isRemake ? '' : 'g2';
  const encRow = document.getElementById('psEncCacheRow');
  if (encRow) encRow.className = isRemake ? 'g2' : 'g3';

  const bT2 = document.getElementById('bSwapStep2Title');
  if (bT2) bT2.textContent = isEdit ? '描述视频修改内容' : '填写换人说明与提示词';
  const pT2 = document.getElementById('psStep2Title');
  if (pT2) pT2.textContent = isEdit ? '编辑参考帧、原视频与编辑指令' : '角色图、原视频与定向指令';
  const pPL = document.getElementById('psPromptLabel');
  if (pPL) pPL.textContent = isEdit ? '视频编辑指令（必填，直接送入 Viggle Edit）' : '最终换人提示词（可自定义微调）';

  if (task === 'swap') {
    const lbl = getSwapCtaLabel();
    ['bCta', 'pCta'].forEach(id => { const el = document.getElementById(id); if (el) el.textContent = lbl; });
  }
  if (!opts.preserveMp && prevEng !== nextEng) {
    if (isRemake && state.swap.mp === '0.98') {
      state.swap.mp = '0.57';
      _vsSetValPair('bSwapMp', 'pSwapMp', '0.57');
    } else if (!isRemake && (state.swap.mp === '0.38' || state.swap.mp === '0.57')) {
      state.swap.mp = '0.98';
      _vsSetValPair('bSwapMp', 'pSwapMp', '0.98');
    }
  }
  if (!expertOverride && !opts.preserveCkpt) {
    const ckEl = document.getElementById('psCkpt');
    const ckVal = (ckEl?.value || 'auto').toLowerCase();
    if (ckEl && ckVal !== 'auto') {
      const ckIsRemake = ckVal.includes('viggle') || ckVal.includes('remake');
      const ckIsEdit = ckIsRemake && ckVal.includes('edit');
      if ((isRemake && !ckIsRemake) || (!isRemake && ckIsRemake) || (nextEng === 'viggle_edit' && !ckIsEdit) || (nextEng === 'viggle_swap' && ckIsEdit)) {
        ckEl.value = 'auto';
      }
    }
  }
  const aspShow = state.swap.aspect === 'auto' ? (state.swap.vidMeta?.suggested_aspect || '9:16') : state.swap.aspect;
  const px = getActiveCanvasSize('swap');
  const bPx = document.getElementById('bSwapPxLbl');
  const pPx = document.getElementById('pSwapSizePill');
  if (bPx) bPx.textContent = px;
  if (pPx) pPx.textContent = `${state.swap.aspect === 'auto' ? '自动(' + aspShow + ')' : (state.swap.aspect === 'custom' ? '自定义' : aspShow)} · ${px}`;
  refreshResolutionLabels();
  _refreshCustomSizeUi('swap');

  renderSwapDrops();
  renderSwapExtraList();
  updateSwapPinsHint();
  updateSwapCustomPreview();
  refreshCompatibilitySelects();
  _refreshChainedUpscaleUi('swap');
  if (!opts.silent) invokeAction('schedulePreview', true);
}

export function updateSwapPinsHint() {
  const clipDur = state.swap.durMode === 'preview_5s' ? 5.0 : (state.swap.vidMeta?.duration || 15.0);
  const estF = Math.max(1, Math.round(clipDur * 24));
  const refCnt = Math.max(1, (state.swap.rolePath ? 1 : 0) + state.swap.extraRefs.length);
  const msg = `当前片段约 ${estF} 帧 (0..${estF - 1}) · 参考图 ${refCnt} 张（可填帧号或 none,0，留空=不锚定）`;
  ['bSwapPinsHint', 'psPinsHint'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.textContent = msg;
  });
}

const _VS_SWAP_FIELD_MAP = {
  target: ['target', 'bSwapTarget', 'pSwapTarget'],
  role: ['roleDesc', 'bSwapRoleDesc', 'pSwapRoleDesc'],
  aspect: ['aspect', 'bSwapAspect', 'pSwapAspect'],
  mp: ['mp', 'bSwapMp', 'pSwapMp'],
};

export function syncSwapField(field, val) {
  if (_VS_SWAP_FIELD_MAP[field]) {
    const [key, bId, pId] = _VS_SWAP_FIELD_MAP[field];
    state.swap[key] = val;
    _vsSetValPair(bId, pId, val);
  } else if (field === 'turn') {
    state.swap.isTurnaround = !!val;
    _vsSetValPair('bSwapTurn', 'pSwapTurn', !!val, true);
  } else if (field === 'dur') {
    state.swap.durMode = val;
    _vsSetValPair('bSwapDur', 'pSwapDur', val);
    document.getElementById('bSwapStartWrap').classList.toggle('hidden', val !== 'preview_5s');
  } else if (field === 'start') {
    const raw = String(val ?? '').trim();
    if (raw !== '' && !raw.endsWith('.') && raw !== '-') {
      state.swap.startSec = numOr(raw, 0);
    }
    _vsSetValPair('bSwapStart', 'pSwapStart', val);
  } else if (field === 'pins') {
    state.swap.pins = String(val || '');
    ['bSwapPins', 'psPins'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== state.swap.pins) el.value = state.swap.pins; });
  } else if (field === 'keyframeUntil') {
    const raw = String(val ?? '').trim();
    if (raw !== '' && !raw.endsWith('.') && raw !== '-') {
      state.swap.keyframeUntil = Math.max(0, Math.min(1, numOr(raw, 0.9)));
    }
    const pKu = document.getElementById('psKeyframeUntil');
    if (pKu && document.activeElement !== pKu) pKu.value = val;
  } else if (field === 'customPrompt') {
    state.swap.customPrompt = String(val || '');
    ['bSwapEditPrompt', 'bSwapCustomPrompt', 'pSwapCustomPrompt'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== state.swap.customPrompt) el.value = state.swap.customPrompt; });
  } else if (field === 'sceneNote') {
    state.swap.sceneNote = String(val ?? '');
    ['bSwapSceneNote', 'pSwapSceneNote'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== state.swap.sceneNote) el.value = state.swap.sceneNote; });
    renderSwapAiInputsSummary();
  } else if (field === 'lora') {
    state.swap.lora = val;
    _vsSetValPair('bSwapLora', 'psLora', val);
    syncSearchSelect('bSwapLora');
    syncSearchSelect('psLora');
    document.getElementById('bSwapLoraStr').classList.toggle('hidden', val === 'none');
  } else if (field === 'loraStr') {
    const raw = String(val ?? '').trim();
    if (raw !== '' && !raw.endsWith('.') && raw !== '-') {
      state.swap.loraStr = numOr(raw, 1.0);
    }
    _vsSetValPair('bSwapLoraStr', 'psLoraStr', val);
  } else if (field === 'blur') {
    const bm = ['none', 'head_only', 'full_body'].includes(val) ? val : 'none';
    state.swap.blurMode = bm;
    ['bSwapBlur', 'psBlur'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== bm) el.value = bm; });
  }

  const aspShow = state.swap.aspect === 'auto' ? (state.swap.vidMeta?.suggested_aspect || '9:16') : state.swap.aspect;
  const px = getActiveCanvasSize('swap');
  document.getElementById('bSwapPxLbl').textContent = px;
  document.getElementById('pSwapSizePill').textContent = `${state.swap.aspect === 'auto' ? '自动(' + aspShow + ')' : (state.swap.aspect === 'custom' ? '自定义' : aspShow)} · ${px}`;
  refreshResolutionLabels();
  _refreshCustomSizeUi('swap');
  updateSwapPinsHint();
  updateSwapCustomPreview();
  renderSwapAiInputsSummary();
  _refreshChainedUpscaleUi('swap');
  refreshOom();
  invokeAction('updateCli');
}

export function setSwapCharType(ct) {
  state.swap.charType = ct;
  document.querySelectorAll('#bSwapCharSeg .seg-item').forEach(b => b.classList.toggle('active', b.dataset.val === ct));
  document.getElementById('pSwapCharType').value = ct;
  updateSwapCustomPreview();
  invokeAction('updateCli');
}

export function updateSwapCustomPreview() {
  // Only show hint placeholder when user has not hand-edited customPrompt
  if (state.swap.customPrompt) return;
  const el = document.getElementById('pSwapCustomPrompt');
  if (!el) return;
  if (state.swap.engine === 'viggle_edit') {
    el.placeholder = '输入视频编辑指令（如：移除山坡上的风力发电机，保持光照与镜头运动不变）...';
  } else {
    el.placeholder = `自动拼装（${document.getElementById('pSwapStyle')?.value === 'h3_6section' ? 'H3六段式' : 'Tela简洁单句'}）：${state.swap.roleDesc || '等待角色描述'}`;
  }
}

export function resetSwapCustomPrompt() {
  state.swap.customPrompt = '';
  _vsSetValPair('bSwapEditPrompt', 'pSwapCustomPrompt', '');
  updateSwapCustomPreview();
  toast('已恢复自动指令拼接');
}

export function clearSwapMask() {
  state.swap.maskPath = ''; state.swap.maskName = '';
  document.getElementById('psMaskBtn').textContent = '选择掩码图';
  document.getElementById('psMaskClr').classList.add('hidden');
  invokeAction('updateCli');
}

export function clearSwapRole() {
  state.swap.rolePath = ''; state.swap.roleUrl = ''; state.swap.roleThumbUrl = ''; state.swap.roleName = '';
  renderSwapDrops();
  renderSwapAiInputsSummary();
  updateSwapPinsHint();
  invokeAction('schedulePreview');
}

export function renderSwapDrops() {
  const isEdit = state.swap.engine === 'viggle_edit';
  const isBlend = state.swap.engine === 'viggle_swap' && state.swap.roleInputMode === 'blended_frame';
  const hasRefmod = (state.swap.refmods || []).length > 0;
  const rHtml = state.swap.roleUrl
    ? `<img class="drop-thumb" ${thumbAttrs(state.swap.roleUrl, state.swap.roleName, state.swap.roleThumbUrl)} /><span class="drop-replace" onclick="event.stopPropagation();pickFile('swapRole')">更换</span><div style="display:flex;align-items:center;gap:6px;width:100%;justify-content:space-between;"><span style="font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(state.swap.roleName)}</span><button type="button" class="btn btn-sm" onclick="event.stopPropagation();clearSwapRole()">清除</button></div>`
    : (isEdit
        ? `<div class="swatch" style="background:#2563EB;">关键帧</div><div style="font-size:13px;font-weight:600;">编辑参考图 #1${hasRefmod ? '（可选）' : ''}</div><div class="sub">${hasRefmod ? '已挂载 RefMod · 可留空直跑' : '修图后的关键帧'}</div>`
        : (isBlend
            ? `<div class="swatch" style="background:#0EA5E9;">融图</div><div style="font-size:13px;font-weight:600;">首帧融图（推荐）${hasRefmod ? '（可选）' : ''}</div><div class="sub">把新角色融进原视频首帧后上传 · 自动锁第 0 帧</div>`
            : `<div class="swatch" style="background:#2563EB;" data-i18n-key="badge.character">角色</div><div style="font-size:13px;font-weight:600;">新角色照片${hasRefmod ? '（可选）' : ''}</div><div class="sub">${hasRefmod ? '已挂载 RefMod · 可留空直跑' : '正面全身 / 半身'}</div>`));
  const durStr = state.swap.vidMeta?.duration ? `${state.swap.vidMeta.width}×${state.swap.vidMeta.height} · ${state.swap.vidMeta.duration}s` : 'MP4 / MOV';
  const vThumb = state.swap.vidThumbUrl || buildThumbUrl(state.swap.vidUrl, '', 360);
  const vHtml = state.swap.vidUrl
    ? `<img class="drop-thumb" loading="lazy" src="${esc(vThumb)}" data-fallback-src="${esc(state.swap.vidUrl)}" onerror="onThumbImgError(this)" style="cursor:pointer;" /><span class="drop-replace" onclick="event.stopPropagation();pickFile('swapVid')">更换</span><div style="font-size:12px;font-weight:600;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(state.swap.vidName)}</div><div class="sub mono">${durStr}</div>`
    : `<div class="swatch" style="background:#0EA5E9;">视频</div><div style="font-size:13px;font-weight:600;">${isEdit ? '待编辑原视频' : '原动作视频'}</div><div class="sub">MP4 / MOV</div>`;
  ['bSwapRoleDrop', 'pSwapRoleDrop'].forEach(id => { const el = document.getElementById(id); if (el) { el.innerHTML = rHtml; el.classList.toggle('filled', !!state.swap.roleUrl); } });
  ['bSwapVidDrop', 'pSwapVidDrop'].forEach(id => { const el = document.getElementById(id); if (el) { el.innerHTML = vHtml; el.classList.toggle('filled', !!state.swap.vidUrl); } });
  renderSwapAiInputsSummary();
  updateStepSummaries();
  invokeAction('bwRenderSwapGuideBanners');
}

export async function aiAnalyzeSwap(kind, btn) {
  const i18n = _vsGetI18n();
  const origTxt = btn ? i18n.sourceText(btn) : '';
  if (btn) { btn.disabled = true; btn.textContent = '识别中...'; }
  try {
    const body = kind === 'role' ? { role_image: state.swap.rolePath } : { guide_video: state.swap.vidPath };
    if (kind === 'role' && !state.swap.rolePath) throw new Error('请先上传角色参考图');
    if (kind === 'video' && !state.swap.vidPath) throw new Error('请先上传原动作视频');
    const res = await callApiJson('/api/analyze-media', { method: 'POST', body: JSON.stringify(body) });
    if (kind === 'role') {
      syncSwapField('role', res.role_desc || '');
      if (res.char_type) setSwapCharType(res.char_type);
      syncSwapField('turn', !!res.is_turnaround);
      toast(res.crop_warning || 'AI 已识别角色外观');
    } else {
      syncSwapField('target', res.target_desc || '');
      document.getElementById('bSwapShotNote').textContent = res.shot_note || '';
      const pSn = document.getElementById('pSwapShotNote');
      if (pSn) pSn.textContent = res.shot_note || '';
      toast(res.shot_note || 'AI 已分析原视频主体');
    }
  } catch (err) {
    toast(err.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = origTxt; }
  }
}

export async function aiPolishSwap(btn) {
  const i18n = _vsGetI18n();
  const isEdit = state.swap.engine === 'viggle_edit';
  const raw = isEdit ? (state.swap.customPrompt || '') : (state.swap.customPrompt || state.swap.roleDesc || '');
  if (!raw.trim()) return toast(isEdit ? '请输入视频编辑指令' : '请先输入或识别新角色特征');
  const orig = i18n.sourceText(btn);
  btn.disabled = true; btn.textContent = '扩写中...';
  try {
    const res = await callApiJson('/api/polish-prompt', {
      method: 'POST',
      body: JSON.stringify({
        mode: isEdit ? 'viggle_edit' : 'swap',
        raw_text: raw,
        target_desc: state.swap.target,
        char_type: state.swap.charType,
        prompt_style: document.getElementById('pSwapStyle').value,
        is_turnaround: state.swap.isTurnaround,
        keep_bg: document.getElementById('psKeepBg').checked,
        blur_mode: (isEdit && mode !== 'pro') ? 'none' : (state.swap.blurMode || 'none'),
        extra_ref_count: state.swap.extraRefs.length,
        extra_ref_roles: resolveSwapExtraRoles(),
        swap_scene_note: String(state.swap.sceneNote || '')
      })
    });
    syncSwapField('customPrompt', res.prompt);
    captureDraftPrompt('swap', res.prompt);
    if (res.h3_validation && res.h3_validation.ok === false) {
      toast('AI 已生成换人提示词，但 H3 格式校验未完全通过，请检查六段结构');
    } else {
      toast(isEdit ? 'AI 已生成完整视频编辑指令' : 'AI 已生成完整换人提示词');
    }
  } catch (err) { toast(err.message); }
  finally { btn.disabled = false; btn.textContent = orig; }
}

export async function aiWatchSwapPrompt(btn) {
  if ((state.swap.engine || 'ref2va') === 'viggle_edit') {
    toast('Viggle 编辑模式无需使用换人看片写词，请改用『AI 写词 / 扩写』');
    return;
  }
  if (!state.swap.rolePath) { toast('请先上传目标角色参考图'); return; }
  if (!state.swap.vidPath) { toast('请先上传原动作视频'); return; }
  const btnEl = btn || document.getElementById(mode === 'pro' ? 'psWatchPromptBtn' : 'bSwapWatchPromptBtn');
  const i18n = _vsGetI18n();
  const orig = btnEl ? (typeof i18n?.sourceText === 'function' ? i18n.sourceText(btnEl) : btnEl.textContent) : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = '看片写词中...'; }
  try {
    const promptStyle = mode === 'pro' ? (document.getElementById('pSwapStyle')?.value || 'h3_6section') : 'h3_6section';
    const keepBgEl = document.getElementById('psKeepBg');
    const keepBg = mode === 'pro' && keepBgEl ? !!keepBgEl.checked : true;
    const audioMode = document.getElementById('psAudio')?.value || 'auto';
    const seconds = state.swap.durMode === 'preview_5s' ? 5.0 : Number(state.swap.vidMeta?.duration || 0);
    const res = await callApiJson('/api/swap/watch-prompt', {
      method: 'POST',
      body: JSON.stringify({
        role_image: state.swap.rolePath,
        guide_video: state.swap.vidPath,
        extra_images: (state.swap.extraRefs || []).map(x => x.path),
        extra_ref_roles: resolveSwapExtraRoles(),
        swap_scene_note: String(state.swap.sceneNote || ''),
        prompt_style: promptStyle,
        swap_engine: state.swap.engine || 'ref2va',
        keep_bg: keepBg,
        keep_audio: audioMode !== 'mute',
        blur_mode: state.swap.blurMode || 'none',
        seconds,
        notes: state.swap.target || ''
      })
    });
    const meta = res.meta || {};
    if (meta.char_type) setSwapCharType(meta.char_type);
    if (typeof meta.is_turnaround === 'boolean') syncSwapField('turn', meta.is_turnaround);
    if (meta.target_desc) syncSwapField('target', meta.target_desc);
    syncSwapField('customPrompt', res.prompt || '');
    captureDraftPrompt('swap', res.prompt || '');
    const warnCnt = Array.isArray(res.lint_warnings) ? res.lint_warnings.length : 0;
    const warnSuffix = warnCnt ? `（${warnCnt} 条提示词密度建议）` : '';
    if (mode !== 'pro') {
      setMode('pro');
      expandStep('ps-2');
      toast(`AI 看片写词已生成提示词，已切至专家模式展示完整指令${warnSuffix}`);
    } else {
      toast(`AI 看片写词已生成换人提示词${warnSuffix}`);
    }
  } catch (err) {
    toast(err.message);
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}

export async function detectSwapGuideCuts() {
  if (!state.swap.vidPath) { toast('请先上传原动作视频'); return; }
  const btns = ['bSwapDetectCutsBtn', 'pSwapDetectCutsBtn'].map(id => document.getElementById(id)).filter(Boolean);
  const i18n = _vsGetI18n();
  const orig = btns.map(b => (typeof i18n?.sourceText === 'function' ? i18n.sourceText(b) : b.textContent));
  btns.forEach(b => { b.disabled = true; b.textContent = '检测中...'; });
  try {
    const res = await callApiJson('/api/video/detect-cuts', {
      method: 'POST',
      body: JSON.stringify({ video_path: state.swap.vidPath })
    });
    const cuts = Array.isArray(res.cuts) ? res.cuts : [];
    const segs = Array.isArray(res.segments) ? res.segments : [];
    state.swap.lastCutInfo = { path: state.swap.vidPath, cuts, segments: segs, duration: res.duration || 0 };
    const note = cuts.length
      ? `检测到 ${cuts.length} 处硬切 (${cuts.map(c => `${c}s`).join(', ')})，共 ${segs.length} 段`
      : `未检测到硬切 · 单镜连续 (${res.duration || 0}s)`;
    const bSn = document.getElementById('bSwapShotNote');
    const pSn = document.getElementById('pSwapShotNote');
    if (bSn) bSn.textContent = note;
    if (pSn) pSn.textContent = note;
    invokeAction('bwRenderSwapGuideBanners');
    toast(note);
  } catch (err) {
    toast(err.message);
  } finally {
    btns.forEach((b, idx) => { b.disabled = false; b.textContent = orig[idx]; });
  }
}

export function fillSwapTemplate() {
  if ((state.swap.engine || 'ref2va') === 'viggle_edit') {
    syncSwapField('customPrompt', 'Remove the background pedestrians in <Video 1> while preserving the camera motion, street lighting, and main subject unchanged.');
    return;
  }
  const style = document.getElementById('pSwapStyle')?.value || 'concise';
  const targetRaw = (state.swap.target || '').trim();
  const roleRaw = (state.swap.roleDesc || '').trim();
  const extraN = Array.isArray(state.swap.extraRefs) ? Math.min(6, state.swap.extraRefs.length) : 0;
  const txt = buildSwapTemplateText({
    style,
    target: targetRaw ? `the ${targetRaw}` : 'the main person',
    role: roleRaw || 'the character',
    subjectLead: roleRaw ? `the character (${roleRaw})` : 'the character',
    resolvedRoles: resolveSwapExtraRoles().slice(0, extraN),
    sceneNote: String(state.swap.sceneNote || '').trim(),
    keepBg: document.getElementById('psKeepBg') ? !!document.getElementById('psKeepBg').checked : true,
    keepAudio: (document.getElementById('psAudio')?.value || 'auto') !== 'mute',
  });
  syncSwapField('customPrompt', txt);
}

/* ================= VIDEO GEN SUBMODES, SAMPLING ALIGNMENT & FOOLPROOFING ================= */

export function updateVidRefmodVisibility() {
  const sub = state.video.submode;
  const hideRm = sub === 'dub' || (sub === 'shots' && state.video.shotsMode !== 'refmod');
  _vsToggleIds(['bVidRefmodWrap', 'pVidRefmodWrap'], hideRm);
}

export function syncExtendField(field, val) {
  if (field === 'frames') {
    const n = Math.max(0, Math.round(numOr(val, 0)));
    state.video.extendFrames = n;
    ['bvExtFrames', 'pvExtFrames'].forEach(id => { const el = document.getElementById(id); if (el && document.activeElement !== el) el.value = String(n); });
  } else if (field === 'at') {
    const raw = String(val ?? '').trim();
    const parsed = raw !== '' && raw !== '-' ? Number(raw) : NaN;
    state.video.extendAt = Number.isFinite(parsed) ? String(Math.round(parsed)) : '';
    const el = document.getElementById('pvExtAt');
    if (el && document.activeElement !== el) el.value = state.video.extendAt;
  } else if (field === 'noAudio') {
    state.video.extendNoAudio = !!val;
    _vsSetValPair('bvExtNoAudio', 'pvExtNoAudio', !!val, true);
  } else if (field === 'soft') {
    state.video.extendSoft = !!val;
    _vsSetValPair('bvExtSoft', 'pvExtSoft', !!val, true);
  }
  invokeAction('schedulePreview');
}
export function syncShotsFollowFirst(checked) { state.video.shotsFollowFirst = !!checked; _vsSetValPair('bShotsFollowFirst', 'pShotsFollowFirst', !!checked, true); invokeAction('schedulePreview'); }
export function syncShotsSplitExport(checked) { state.video.shotsSplitExport = !!checked; _vsSetValPair('bShotsSplitExport', 'pShotsSplitExport', !!checked, true); }

export function _findSameFamilyLoraForRole(curLora, targetRole) {
  if (!curLora || curLora === 'auto' || curLora === 'none') return null;
  const fam = inferLoraFamilyJs(curLora);
  if (!['pika', 'pika_8step', 'anyflow2', 'lightx2v'].includes(fam)) return null;
  const loras = appStatus?.models?.available_loras || [];
  const exact = loras.find(l => (l.role === targetRole || l.role === 'any') && inferLoraFamilyJs(l.filename) === fam);
  if (exact) return exact.filename;
  if (fam === 'pika') {
    const anyPika = loras.find(l => (l.role === targetRole || l.role === 'any') && String(l.filename || '').toLowerCase().includes('pika'));
    return anyPika ? anyPika.filename : 'auto';
  }
  return 'auto';
}

export function setShotsMode(m, opts = {}) {
  const sm = m === 'refmod' ? 'refmod' : 'frames';
  state.video.shotsMode = sm;
  document.querySelectorAll('#bShotsModeSeg .seg-item, #pShotsModeSeg .seg-item').forEach(b => b.classList.toggle('active', b.dataset.val === sm));
  _vsToggleIds(['bShotsTopFrames', 'pShotsTopFrames'], sm !== 'frames');
  const tipText = sm === 'refmod'
    ? '每镜可一次选多张图打包为 RefMod 并自动挂入该镜（不受首尾帧数量限制）。'
    : '每镜用文字描述切镜，可单独指定该镜首/尾帧或勾选承接上一镜。';
  ['bShotsModeTip', 'pShotsModeTip'].forEach(id => { const el = document.getElementById(id); if (el) el.textContent = tipText; });
  updateVidRefmodVisibility();
  if (!expertOverride) {
    const prevLora = state.video.lora;
    const role = inferVideoTargetRoleJs();
    const mapped = (prevLora && prevLora !== 'auto' && prevLora !== 'none' && ((role === 'fl2va' && prevLora.toLowerCase().includes('ref2v')) || (role === 'ref2va' && prevLora.toLowerCase().includes('fl2v'))))
      ? (_findSameFamilyLoraForRole(prevLora, role) || 'auto')
      : null;
    refreshCompatibilitySelects();
    if (mapped) syncVidField('lora', mapped, { silent: true });
  } else {
    refreshCompatibilitySelects();
  }
  renderShotCards();
  updateStepSummaries();
  if (!opts.silent) invokeAction('schedulePreview');
}

export function setVidSubmode(sub) {
  state.video.submode = sub;
  document.querySelectorAll('#bVidSubSeg .seg-item, #pVidSubSeg .seg-item').forEach(b => b.classList.toggle('active', b.dataset.val === sub));
  const subHints = {
    standard: '适用：纯文生视频，或单张参考图延展生成（I2VA）。',
    multiref: '适用：同一角色/场景做连续长片，支持 9 图 + 16 视 + 16 音配合 || 分段一次成片。',
    fl2va: '适用：已有起始首帧图或结束尾帧图，精准控制起止画面过渡（I2VA / FL2VA / L2VA）。',
    inpaint: '适用：基于原视频底板（--canvas）与遮罩做局部替换或面部精修（保留原音轨）。',
    shots: '适用：按镜头卡片拆分脚本；支持逐镜单独抽卡（单抽本镜）、接上镜尾帧或整条自动拆镜导出。',
    extend: '适用：上传前续视频片段无缝续写（--extend）；支持锚定尾帧数、接缝位置或开启 :soft 软引导。',
    dub: '适用：上传已有视频进行无损画质 AI 配音（--dub，直通 -c:v copy 仅合成 32kHz 同步立体声）。',
  };
  ['bVidSubmodeHint', 'pVidSubmodeHint'].forEach(hid => { const hEl = document.getElementById(hid); if (hEl) hEl.textContent = subHints[sub] || ''; });
  const map = { std: 'standard', multi: 'multiref', fl: 'fl2va', inp: 'inpaint', shots: 'shots', ext: 'extend', dub: 'dub' };
  Object.keys(map).forEach(k => _vsToggleIds(['bv-' + k + '-box', 'pv-' + k + '-box'], map[k] !== sub));
  _vsToggleIds(['bVidPromptCard', 'pVidPromptWrap'], sub === 'shots');
  updateVidRefmodVisibility();
  if (sub === 'shots') setShotsMode(state.video.shotsMode || 'frames', { silent: true });
  if (!expertOverride) {
    const wantRefCkpt = sub === 'inpaint' || (sub === 'shots' && state.video.shotsMode === 'refmod');
    const wantFlCkpt = sub === 'fl2va' || (sub === 'shots' && state.video.shotsMode !== 'refmod');
    const ckptEl = document.getElementById('pvCkpt');
    const ckptVal = ckptEl?.value || 'auto';
    if (ckptVal !== 'auto') {
      const ckptLow = ckptVal.toLowerCase();
      const isRef = ckptLow.includes('ref2v') || ckptLow.includes('singularity');
      if ((wantFlCkpt && isRef) || (wantRefCkpt && !isRef)) {
        ckptEl.value = 'auto';
        toast(wantFlCkpt ? '已自动切回 FL2VA 底座' : '已自动切回 Ref2VA 底座');
      }
    }
    const prevLora = state.video.lora;
    const role = inferVideoTargetRoleJs();
    const lLow = String(prevLora || '').toLowerCase();
    let mappedLora = null;
    if (prevLora && prevLora !== 'auto' && prevLora !== 'none' && ((role === 'fl2va' && lLow.includes('ref2v')) || (role === 'ref2va' && lLow.includes('fl2v')))) {
      mappedLora = _findSameFamilyLoraForRole(prevLora, role) || 'auto';
    }
    refreshCompatibilitySelects();
    if (mappedLora) {
      syncVidField('lora', mappedLora, { silent: true });
      invokeAction('schedulePreview', true);
      return;
    }
  } else {
    refreshCompatibilitySelects();
  }
  invokeAction('schedulePreview', true);
}

export function alignSamplingForLora(val, silent = false) {
  if (expertOverride) return;
  const fam = inferLoraFamilyJs(val);
  const dwdEl = document.getElementById('pvDwd');
  if (dwdEl && fam !== 'none') dwdEl.value = '';
  const presets = {
    pika: { sampler: 'lcm', knots: PIKA_6STEP_KNOTS, spark: 'on', recipeId: 'builtin_pika6', msg: '已联动对齐 Pika 6步 (LCM + 6步曲线 + 清空旧 warmup)' },
    pika_8step: { sampler: 'euler', steps: 8, spark: 'on', recipeId: '' },
    lightx2v: { sampler: 'euler', steps: 8, shift: '6/3', spark: 'on', recipeId: 'builtin_lightx2v8', msg: '已联动对齐 LightX2V 8步 (Euler + Shift 6/3 + 清空旧 Sigmas)' },
    anyflow2: { sampler: 'euler', steps: 4, shift: '12/3', spark: 'on', recipeId: 'builtin_anyflow2', msg: '已联动对齐 AnyFlow 2.0 4步 (Euler + Shift 12/3 + CFG 1.0)' },
    auto: { sampler: 'auto', spark: 'auto', recipeId: '' },
  };
  if (presets[fam]) {
    _vsApplySamplingPreset(presets[fam]);
    if (!silent && presets[fam].msg) toast(presets[fam].msg);
  } else if (fam === 'none') {
    const curSamp = document.getElementById('pvSampler').value;
    const curKnots = document.getElementById('pvKnots').value.trim();
    const knotCnt = curKnots ? curKnots.split(/[\s,，]+/).filter(Boolean).length - 1 : 0;
    const hasDwd = !!(dwdEl && dwdEl.value);
    if (!hasDwd && (curSamp === 'lcm' || curSamp === 'piflow' || (knotCnt > 0 && knotCnt <= 8))) {
      _vsApplySamplingPreset({ sampler: 'euler', steps: 25, stepCache: 'tea', spark: document.getElementById('pvSpark').value, recipeId: 'builtin_native25_tea' });
      if (!silent) toast('已关闭 LoRA，自动切回原生 25步 Euler + TeaCache');
    }
  }
  document.getElementById('pvNegWrap').classList.toggle('hidden', Number(document.getElementById('pvCfg').value || 1) <= 1);
  drawSig();
  invokeAction('renderRecipePills');
  syncBeginnerRecipeSelect();
  updateBeginnerSyncBanner();
}

export function onVideoCkptChange() {
  refreshCompatibilitySelects();
  const ckpt = document.getElementById('pvCkpt')?.value || 'auto';
  const low = ckpt.toLowerCase();
  if (!expertOverride) {
    const dwdEl = document.getElementById('pvDwd');
    if (dwdEl && dwdEl.value && ckpt !== 'auto' && (low.includes('nvfp4') || low.includes('int4') || low.includes('ref2v') || low.includes('singularity'))) {
      dwdEl.value = '';
      toast('所选底座不支持 pi-H3 DWD，已自动关闭 DWD');
    }
    const role = inferVideoTargetRoleJs();
    const lLow = String(state.video.lora || '').toLowerCase();
    if ((role === 'fl2va' && lLow.includes('ref2v')) || (role === 'ref2va' && lLow.includes('fl2v'))) {
      syncVidField('lora', 'auto');
      return;
    }
  }
  state.video.proCustomized = true;
  updateBeginnerSyncBanner();
  invokeAction('schedulePreview');
}

export function onSwapCkptChange() {
  const ckpt = (document.getElementById('psCkpt')?.value || 'auto').toLowerCase();
  if (!expertOverride && ckpt !== 'auto') {
    if (ckpt.includes('viggle') || ckpt.includes('remake')) {
      const wantEng = ckpt.includes('edit') ? 'viggle_edit' : 'viggle_swap';
      if (state.swap.engine !== wantEng) {
        setSwapEngine(wantEng, { preserveCkpt: true });
        return;
      }
    } else if (state.swap.engine !== 'ref2va') {
      setSwapEngine('ref2va', { preserveCkpt: true });
      return;
    }
  }
  refreshCompatibilitySelects();
  invokeAction('schedulePreview');
}

export function onVideoDwdChange() {
  const dwdVal = document.getElementById('pvDwd')?.value || '';
  if (dwdVal && !expertOverride) {
    const dits = appStatus?.models?.available_dit || [];
    const fl2vaInt8 = dits.find(d => d.role === 'fl2va' && d.precision === 'int8');
    if (fl2vaInt8) _vsSetElVal('pvCkpt', fl2vaInt8.filename);
    syncVidField('lora', 'none', { skipAlign: true });
    _vsSetElVal('pvLora2', '');
    _vsSetElVal('pvDitQuant', 'auto');
    _vsApplySamplingPreset({ sampler: 'piflow', steps: 4, spark: 'on', recipeId: 'builtin_pih3_dwd' });
    document.getElementById('pvNegWrap').classList.add('hidden');
    _vsSetElVal('pvWinMode', 'off');
    document.getElementById('pvWinManualRow').classList.add('hidden');
    refreshCompatibilitySelects();
    invokeAction('renderRecipePills');
    syncBeginnerRecipeSelect();
    updateBeginnerSyncBanner();
    drawSig();
    toast('已联动切换至 pi-H3 4步 DWD (FL2VA INT8 + piflow 4步 + 单次直出)');
  } else if (!dwdVal && activeRecipeId === 'builtin_pih3_dwd') {
    activeRecipeId = '';
    if (!expertOverride) {
      _vsSetElVal('pvSampler', 'auto');
      _vsSetElVal('pvSteps', 0);
      _vsSetElVal('pvWinMode', 'auto');
    }
    invokeAction('renderRecipePills');
    syncBeginnerRecipeSelect();
    updateBeginnerSyncBanner();
  }
  invokeAction('schedulePreview');
}

export function markProCustom() {
  if (task === 'video') {
    activeRecipeId = '';
    state.video.proCustomized = true;
    invokeAction('renderRecipePills');
    syncBeginnerRecipeSelect();
    updateBeginnerSyncBanner();
  }
}

export function computeSchedulerKnots(preset, steps, shiftStr = '') {
  const name = String(preset || '').trim().toLowerCase();
  if (!['linear', 'simple', 'sgm_uniform', 'karras', 'beta'].includes(name)) return '';
  const n = Math.max(2, Math.min(60, Math.round(Number(steps) > 0 ? Number(steps) : 20)));
  const mShift = String(shiftStr || '').match(/([0-9]+(?:\.[0-9]+)?)/);
  let s = mShift ? parseFloat(mShift[1]) : 3.0;
  if (!Number.isFinite(s) || s <= 0) s = 3.0;
  s = Math.max(0.5, Math.min(20.0, s));

  const vals = [];
  const rho = 7.0, smin = 0.02, smax = 1.0;
  const minInv = Math.pow(smin, 1.0 / rho), maxInv = Math.pow(smax, 1.0 / rho);
  for (let i = 0; i <= n; i++) {
    if (i === 0) { vals.push(1); continue; }
    if (i === n) { vals.push(0); continue; }
    const t = 1.0 - (i / n);
    const r = i / n;
    let raw;
    if (name === 'linear') raw = t;
    else if (name === 'simple') raw = (s * t) / (1.0 + (s - 1.0) * t);
    else if (name === 'sgm_uniform') { const u = Math.pow(t, 0.75); raw = (s * u) / (1.0 + (s - 1.0) * u); }
    else if (name === 'karras') { const ks = Math.pow(maxInv + r * (minInv - maxInv), rho); raw = (ks - smin) / (smax - smin); }
    else raw = 0.25 * t + 0.75 * (0.5 * (1.0 - Math.cos(Math.PI * t)));
    let v = Math.round(Math.max(0.0001, Math.min(0.9999, raw)) * 10000) / 10000;
    if (vals.length && v >= vals[vals.length - 1]) v = Math.round(Math.max(0.0001, vals[vals.length - 1] - 0.0001) * 10000) / 10000;
    vals.push(v);
  }
  return vals.map(v => String(Number(v.toFixed(4)))).join(',');
}

function _vsRecomputeSchedulerKnots(stepsOverride) {
  const preset = document.getElementById('pvScheduler')?.value || '';
  if (!['linear', 'simple', 'sgm_uniform', 'karras', 'beta'].includes(preset)) return false;
  const rawSteps = stepsOverride !== undefined ? stepsOverride : Number(document.getElementById('pvSteps')?.value || 0);
  const effSteps = rawSteps > 0 ? rawSteps : 20;
  const kEl = document.getElementById('pvKnots');
  if (kEl) {
    kEl.value = computeSchedulerKnots(preset, effSteps, document.getElementById('pvShift')?.value || '');
    drawSig();
  }
  return true;
}

export function onSchedulerPresetChange() {
  const sel = document.getElementById('pvScheduler');
  const kEl = document.getElementById('pvKnots');
  const stEl = document.getElementById('pvSteps');
  if (!sel || !kEl) return;
  const preset = sel.value;
  if (preset === 'custom') {
    try { kEl.focus(); } catch {}
    return;
  }
  if (!preset) {
    kEl.value = '';
    drawSig();
    markProCustom();
    enforceManualFoolproofing();
    invokeAction('schedulePreview');
    return;
  }
  const stepsVal = Number(stEl?.value || 0);
  if (stepsVal <= 0 && stEl) stEl.value = 20;
  _vsRecomputeSchedulerKnots(stepsVal > 0 ? stepsVal : 20);
  markProCustom();
  enforceManualFoolproofing();
  invokeAction('schedulePreview');
}

export function onShiftInput() {
  _vsRecomputeSchedulerKnots();
  markProCustom();
  invokeAction('schedulePreview');
}

export function onStepsInput() {
  const s = Number(document.getElementById('pvSteps')?.value || 0);
  const schedSel = document.getElementById('pvScheduler');
  if (!_vsRecomputeSchedulerKnots(s) && s > 0 && !expertOverride && document.getElementById('pvKnots')?.value.trim()) {
    document.getElementById('pvKnots').value = '';
    if (schedSel) schedSel.value = '';
    drawSig();
  }
  markProCustom();
  invokeAction('schedulePreview');
}

export function onKnotsInput() {
  const raw = document.getElementById('pvKnots')?.value.trim() || '';
  const schedSel = document.getElementById('pvScheduler');
  if (schedSel) schedSel.value = raw ? 'custom' : '';
  if (raw) {
    document.getElementById('pvSteps').value = 0;
    if (!expertOverride) {
      const fam = inferLoraFamilyJs(state.video.lora);
      const hasDwd = !!(document.getElementById('pvDwd')?.value);
      if (hasDwd) toast('⚠ pi-H3 4步 DWD 模式不能填手动 Sigmas，请留空走 4 步 piflow');
      else if (fam === 'lightx2v') toast('⚠ LightX2V 8步 LoRA 填手动 Sigmas 会覆盖 Shift 6/3，建议留空');
    }
  }
  drawSig();
  markProCustom();
  enforceManualFoolproofing();
  invokeAction('schedulePreview');
}

export function onCfgInput() {
  const el = document.getElementById('pvCfg');
  if (!el) return;
  let val = Number(el.value || 1.0);
  if (val > 1.0 && !expertOverride) {
    const fam = inferLoraFamilyJs(state.video.lora);
    const hasDwd = !!(document.getElementById('pvDwd')?.value);
    const wm = document.getElementById('pvWinMode')?.value || 'auto';
    if (hasDwd || fam === 'pika' || fam === 'pika_8step' || fam === 'lightx2v' || fam === 'anyflow2') {
      el.value = '1.0'; val = 1.0;
      toast('⛔ 防呆拦截：蒸馏 LoRA / pi-H3 DWD / AnyFlow2 仅支持 CFG=1.0');
    } else if (wm === 'manual') {
      el.value = '1.0'; val = 1.0;
      toast('⛔ 防呆拦截：手动分窗与 CFG > 1.0 引擎级互斥，请先关闭分窗再调高 CFG');
    }
  }
  document.getElementById('pvNegWrap').classList.toggle('hidden', val <= 1);
  markProCustom();
  enforceManualFoolproofing();
  invokeAction('schedulePreview');
}

export function onSamplerChange() {
  markProCustom();
  enforceManualFoolproofing();
  invokeAction('schedulePreview');
}

export function onStepCacheChange() {
  const sc = document.getElementById('pvStepCache')?.value || 'off';
  if (sc !== 'off' && !expertOverride) {
    const fam = inferLoraFamilyJs(state.video.lora);
    const hasDwd = !!(document.getElementById('pvDwd')?.value);
    if (hasDwd || fam === 'pika' || fam === 'pika_8step' || fam === 'lightx2v' || fam === 'anyflow2') {
      document.getElementById('pvStepCache').value = 'off';
      toast('⛔ 防呆拦截：4~8 步蒸馏加速流禁用 TeaCache 跳步，避免残影掉细节');
    }
  }
  markProCustom();
  invokeAction('syncStepCacheKnobVisibility');
  enforceManualFoolproofing();
  invokeAction('schedulePreview');
}

function _vsGateSelect(sel, fallback, disableFn) {
  if (!sel) return;
  for (const opt of sel.options) opt.disabled = !!disableFn(opt.value);
  if (!expertOverride && sel.selectedOptions[0]?.disabled && fallback !== undefined) sel.value = fallback;
}

export function enforceManualFoolproofing() {
  const fam = inferLoraFamilyJs(state.video.lora);
  const hasDwd = !!(document.getElementById('pvDwd')?.value);
  const cfgVal = Number(document.getElementById('pvCfg')?.value || 1.0);
  const winMode = document.getElementById('pvWinMode')?.value || 'auto';
  const knotsRaw = (document.getElementById('pvKnots')?.value || '').trim();
  const isShortDistill = hasDwd || ['pika', 'pika_8step', 'lightx2v', 'anyflow2'].includes(fam);

  // 1. pvSampler: disable illegal samplers when !expertOverride
  const sampSel = document.getElementById('pvSampler');
  const caps = appStatus?.env?.doctor?.tela_caps || {};
  const nativeAllowed = ['euler', 'euler_ancestral', 'res_2s', 'res_multistep', 'dpmpp_2m', 'dpmpp_2m_sde', 'er_sde', 'dpmpp_3m_sde'];
  const multistepList = ['res_multistep', 'dpmpp_2m', 'dpmpp_2m_sde', 'er_sde', 'dpmpp_3m_sde'];
  if (sampSel) {
    _vsGateSelect(sampSel, undefined, (v) => {
      const verBlocked = (v === 'res_multistep' && caps.res_multistep === false)
        || (v === 'res_2s' && caps.res_2s === false)
        || (['euler_ancestral', 'dpmpp_2m', 'dpmpp_2m_sde', 'er_sde', 'dpmpp_3m_sde'].includes(v) && caps.multistep_samplers === false);
      if (verBlocked) return true;
      if (expertOverride || v === 'auto') return false;
      if (hasDwd) return v !== 'piflow';
      if (fam === 'pika') return v !== 'lcm';
      if (fam === 'lightx2v' || fam === 'pika_8step' || fam === 'anyflow2') return v !== 'euler';
      return fam === 'none' && !nativeAllowed.includes(v);
    });
    const curSamp = sampSel.value;
    const sampHint = hasDwd ? 'DWD 锁定 piflow'
      : (fam === 'pika' ? 'Pika 6步仅配 lcm'
      : (fam === 'lightx2v' ? 'LightX2V 仅配 euler'
      : (fam === 'anyflow2' ? 'AnyFlow2 推荐 euler'
      : (winMode === 'manual' && multistepList.includes(curSamp) ? '多步求解器分窗需配 --window-blend pin'
      : (fam === 'none' ? '原生支持 euler / dpmpp / er_sde 等' : '')))));
    setFieldHint('pvSamplerHint', !expertOverride ? sampHint : '');
  }

  // 2. pvStepCache & 3. pvWinMode
  _vsGateSelect(document.getElementById('pvStepCache'), 'off', v => (v === 'liteca' && caps.step_cache_liteca === false) || (!expertOverride && isShortDistill && v !== 'off'));
  _vsGateSelect(document.getElementById('pvWinMode'), undefined, v => !expertOverride && v === 'manual' && (hasDwd || cfgVal > 1.0));

  // 4. pvCfg & 5. pvKnots hints
  if (hasDwd) setFieldHint('pvCfgHint', 'DWD 仅支持 CFG=1.0', 'warn');
  else if (isShortDistill) setFieldHint('pvCfgHint', '蒸馏 LoRA 锁定 1.0', '');
  else if (winMode === 'manual') setFieldHint('pvCfgHint', '分窗与 CFG>1 互斥', 'warn');
  else setFieldHint('pvCfgHint', '');

  if (hasDwd && knotsRaw) setFieldHint('pvKnotsHint', '⚠ pi-H3 DWD 应留空 Sigmas 走 4 步 piflow', 'err');
  else if (fam === 'lightx2v' && knotsRaw) setFieldHint('pvKnotsHint', '⚠ LightX2V 8步填手动 Sigmas 会吞掉 Shift 6/3', 'err');
  else if (knotsRaw) setFieldHint('pvKnotsHint', '优先级：已填 Sigmas 优先于「步数」框', '');
  else setFieldHint('pvKnotsHint', '');

  // 6. Spark / Warmup high-load hint
  const mpSec = (parseFloat(state.video.mp) || 0.98) * (state.video.seconds || 5);
  const spVal = document.getElementById('pvSpark')?.value || 'auto';
  const warmVal = Number(document.getElementById('pvWarm')?.value || 0);
  setFieldHint(
    'pvSparkHint',
    (mpSec >= 6.0 && (spVal === 'off' || warmVal >= 0.1))
      ? `⚠ 当前 ${state.video.mp}MP × ${state.video.seconds}s 属于高负载，关闭 Spark 或 warmup=${warmVal} 会让前几步走 Dense 注意力大幅抬高显存与耗时。`
      : '',
    (mpSec >= 6.0 && (spVal === 'off' || warmVal >= 0.1)) ? 'warn' : ''
  );

  // 7. Swap psRefTokens vs psWinMode & codec_gazer foolproofing
  const psWm = document.getElementById('psWinMode')?.value || 'auto';
  const psRt = document.getElementById('psRefTokens');
  const noCodecGazer = appStatus?.env?.doctor?.codec_gazer === false;
  if (psRt) {
    _vsGateSelect(psRt, 'full', v => !expertOverride && ((psWm === 'manual' && v !== 'full') || (noCodecGazer && v === 'codec')));
    if (psWm === 'manual') setFieldHint('psRefTokHint', '手动分窗下仅支持 full（引擎互斥）', 'warn');
    else if (noCodecGazer) setFieldHint('psRefTokHint', '当前引擎未内置 CodecOPSD 分析器（升级 tela v0.5.24+ 即可解锁），建议先用右侧 DnA 参考缓存', '');
    else if (lastPreviewPlan?.effective?.use_window && task === 'swap' && psRt.value !== 'full') setFieldHint('psRefTokHint', '当前长片已自动滑窗，执行时自动回退 full', 'warn');
    else setFieldHint('psRefTokHint', '');
  }
}

const _VS_HIGHLIGHT_IDS = [
  'pvCkpt', 'pvDitQuant', 'pvAttnQuant', 'pvLora', 'pvLoraMode', 'pvDwd', 'pvVaeDec', 'pvRefCache',
  'pvSampler', 'pvSteps', 'pvKnots', 'pvShift', 'pvCfg', 'pvStepCache', 'pvSpectral', 'pvSpark', 'pvSparkReblockReuse', 'pvWarm', 'pvWinMode', 'pvExtra', 'pVidPrompt', 'pVidMp',
  'pvControlnet', 'pvCtrlMediaBtn', 'pvLuSeg', 'pvLatentUpscaler', 'pvLuSteps', 'pvLuMode', 'pvLuS1', 'pvLuS2', 'pvLuSize', 'pvLuDenoise', 'pvDialFold', 'bVidLatentUpscaler',
  'pvGuidance', 'pvSlg', 'pvRefinerRes', 'pvMetaMode', 'bvExtSoft', 'pvExtSoft', 'bVidAudio', 'pVidAudio',
  'psCkpt', 'psDitQuant', 'psAttnQuant', 'psLora', 'psRefTokens', 'psRefCache', 'psSpectral', 'psVaeDec', 'psPins', 'bSwapPins', 'psKeyframeUntil', 'psWinMode', 'psSparkReblockReuse', 'psExtra', 'pSwapMp',
  'psControlnet', 'psCtrlMediaBtn', 'psLuSeg', 'psLatentUpscaler', 'psLuSteps', 'psLuMode', 'psLuS1', 'psLuS2', 'psLuSize', 'psLuDenoise', 'psDialFold', 'bSwapLatentUpscaler',
  'psGuidance', 'psSlg', 'psRefinerRes', 'psMetaMode',
  'piCkpt', 'piLora', 'piExtra', 'piDialFold', 'piGuidance', 'piSlg', 'piRefinerRes', 'piMetaMode'
];

const _VS_EXACT_CONFLICT_FIELDS = {
  latent_upscaler_invalid_steps: ['pvLuS1', 'pvLuS2', 'psLuS1', 'psLuS2'],
  latent_upscaler_split_steps_mismatch: ['pvLuS1', 'pvLuS2', 'psLuS1', 'psLuS2'],
  latent_upscaler_invalid_size: ['pvLuSize', 'psLuSize'],
  latent_upscaler_split_denoise_mutex: ['pvLuMode', 'psLuMode'],
  latent_upscaler_upscale_only_dwd_mutex: ['pvLuMode', 'psLuMode'],
};
const _VS_CONFLICT_PATTERNS = [
  [['nvfp4', 'w4a4', 'quant_mismatch'], ['pvCkpt', 'pvDitQuant', 'psCkpt', 'psDitQuant']],
  [['attn_fp4', 'attn_fp8'], ['pvAttnQuant', 'psAttnQuant']],
  [['vae_dec'], ['pvVaeDec', 'psVaeDec']],
  [['ref_cache'], ['pvRefCache', 'psRefCache']],
  [['pins'], ['psPins', 'bSwapPins', 'psKeyframeUntil']],
  [['remake', 'image_ckpt', 'submode', 'swap_fl2va'], ['pvCkpt', 'psCkpt']],
  [['lowbit_lora_fold'], ['pvLoraMode']],
  [['dwd_requires'], ['pvDwd', 'pvCkpt']],
  [['dwd_with_lora'], ['pvDwd', 'pvLora']],
  [['dwd_sampling'], ['pvDwd', 'pvSampler', 'pvSteps', 'pvKnots']],
  [['lora_ckpt_role', 'special_adapter'], ['pvLora', 'psLora']],
  [['video_lora_on_image'], ['piLora']],
  [['pika_sampling', 'lightx2v_sampling', 'anyflow2_sampling', 'native_too_few'], ['pvSampler', 'pvKnots', 'pvSteps']],
  [['native_wrong_sampler', 'sampler_requires', 'invalid_sampler'], ['pvSampler']],
  [['multistep_window_blend'], ['pvSampler', 'pvWinBlend', 'psWinBlend']],
  [['invalid_knots'], ['pvKnots']],
  [['cfg'], ['pvCfg', 'pvWinMode']],
  [['teacache', 'liteca', 'step_cache'], ['pvStepCache']],
  [['spectral'], ['pvSpectral', 'psSpectral']],
  [['taomate_requires'], ['pvLatentUpscaler', 'psLatentUpscaler', 'bVidLatentUpscaler', 'bSwapLatentUpscaler']],
  [['taomate_adapter'], ['pvLora', 'psLora', 'pvLatentUpscaler', 'psLatentUpscaler']],
  [['window_dwd', 'dwd_ignores_prompt'], ['pvWinMode', 'pvDwd']],
  [['window_without_prompt', 'window_beat_count', 'single_pass_with_prompt'], ['pvWinMode', 'pVidPrompt']],
  [['window_reftokens', 'codecopsd'], ['psRefTokens', 'psWinMode']],
  [['small_vram'], ['pVidMp', 'pSwapMp']],
  [['dense_attn'], ['pvSpark', 'pvWarm']],
  [['spark_reblock'], ['pvSparkReblockReuse', 'psSparkReblockReuse']],
  [['controlnet'], ['pvControlnet', 'pvCtrlMediaBtn', 'psControlnet', 'psCtrlMediaBtn']],
  [['dial_'], ['pvDialFold', 'psDialFold', 'piDialFold']],
  [['forced_single_pass'], ['pvWinMode', 'psWinMode']],
  [['guidance_'], ['pvGuidance', 'psGuidance', 'piGuidance', 'pvCfg']],
  [['slg_'], ['pvSlg', 'psSlg', 'piSlg']],
  [['refiner_'], ['pvRefinerRes', 'psRefinerRes', 'piRefinerRes']],
  [['metadata_mode'], ['pvMetaMode', 'psMetaMode', 'piMetaMode']],
  [['extend_hard_mask'], ['bvExtSoft', 'pvExtSoft', 'pvLatentUpscaler', 'bVidLatentUpscaler']],
  [['dub_invalid_audio_mode'], ['bVidAudio', 'pVidAudio']],
  [['extra_'], ['pvExtra', 'psExtra', 'piExtra']],
];

export function applyFieldHighlights(conflicts) {
  _VS_HIGHLIGHT_IDS.forEach(id => document.getElementById(id)?.classList.remove('field-err', 'field-warn'));
  for (const c of (conflicts || [])) {
    const cls = c.severity === 'error' ? 'field-err' : (c.severity === 'warn' ? 'field-warn' : '');
    if (!cls) continue;
    const cid = c.id || '';
    const fids = [];
    if (_VS_EXACT_CONFLICT_FIELDS[cid]) {
      fids.push(..._VS_EXACT_CONFLICT_FIELDS[cid]);
    } else if (cid.includes('latent_upscaler')) {
      fids.push('pvLatentUpscaler', 'psLatentUpscaler', 'bVidLatentUpscaler', 'bSwapLatentUpscaler');
    }
    for (const [keys, targets] of _VS_CONFLICT_PATTERNS) {
      if (keys.some(k => cid.includes(k))) fids.push(...targets);
    }
    for (const fid of fids) {
      const el = document.getElementById(fid);
      if (!el) continue;
      if (cls === 'field-err') { el.classList.remove('field-warn'); el.classList.add('field-err'); }
      else if (!el.classList.contains('field-err')) el.classList.add('field-warn');
    }
  }
}

export function snapWindowInputs(prefix) {
  const fEl = document.getElementById(prefix + 'WinF');
  const oEl = document.getElementById(prefix + 'WinO');
  if (!fEl || !oEl) return;
  const wf = Math.max(4, Math.round(((Number(fEl.value) || 141) - 5) / 17)) * 17 + 5;
  const maxJ = Math.max(1, Math.floor((wf - 5) / 17) - 1);
  const wo = Math.max(1, Math.min(maxJ, Math.round(((Number(oEl.value) || 39) - 5) / 17))) * 17 + 5;
  if (Number(fEl.value) !== wf || Number(oEl.value) !== wo) {
    fEl.value = wf;
    oEl.value = wo;
    toast(`滑窗已对齐 MiniMax-H3 17k+5 相位网格：${wf} 帧 / 重叠 ${wo} 帧`);
  }
  invokeAction('schedulePreview');
}

export function toggleExpertOverride(on, opts = {}) {
  expertOverride = !!on;
  const pill = document.getElementById('pvExpertPill');
  const lbl = document.getElementById('pvExpertLbl');
  const chk = document.getElementById('pvExpertOverride');
  if (chk) chk.checked = expertOverride;
  if (pill) pill.classList?.toggle('on', expertOverride);
  if (lbl) lbl.textContent = expertOverride ? '🔓 自由实验模式' : '防呆联动中';
  if (!opts.skipSave && typeof fetch === 'function') {
    callApiJson('/api/settings', {
      method: 'POST',
      body: JSON.stringify({ expert_override_default: expertOverride }),
    }).catch(() => {});
  }
  refreshCompatibilitySelects();
  enforceManualFoolproofing();
  invokeAction('schedulePreview', true);
}

export function onVidDurPreset(prefix, val) {
  const isCust = val === 'custom';
  _vsSetValPair('bVidDurPreset', 'pVidDurPreset', val);
  document.getElementById('bVidCustomSecWrap').classList.toggle('hidden', !isCust);
  document.getElementById('pVidCustomSecRow').classList.toggle('hidden', !isCust);
  if (!isCust) {
    state.video.durCustomMode = false;
    syncVidField('seconds', parseFloat(val));
  } else {
    state.video.durCustomMode = true;
    const input = document.getElementById(prefix === 'b' ? 'bVidCustomSec' : 'pVidCustomSec');
    if (input && document.activeElement !== input) input.value = state.video.seconds;
    syncVidField('seconds', state.video.seconds, { keepCustom: true });
    if (input) { try { input.focus(); input.select(); } catch {} }
  }
}

export function syncVidField(field, val, opts = {}) {
  if (field === 'prompt') {
    const txt = String(val ?? '');
    state.video.prompt = txt;
    ['bVidPrompt', 'pVidPrompt'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== txt) el.value = txt; });
    invokeAction('updateDialogueHint');
    invokeAction('refreshDialogueHighlights');
  }
  if (field === 'aspect') { state.video.aspect = val; _vsSetValPair('bVidAspect', 'pVidAspect', val); }
  if (field === 'mp') { state.video.mp = val; _vsSetValPair('bVidMp', 'pVidMp', val); }
  if (field === 'seconds') {
    const parsed = parseFloat(val);
    if (!Number.isNaN(parsed) && parsed > 0) {
      state.video.seconds = Math.round(Math.max(0.5, Math.min(600, parsed)) * 100) / 100;
    }
    const keepCustom = opts.keepCustom === true || (opts.keepCustom !== false && state.video.durCustomMode);
    ['bVidCustomSec', 'pVidCustomSec'].forEach(id => {
      const el = document.getElementById(id);
      if (el && document.activeElement !== el) el.value = state.video.seconds;
    });
    const presetKey = String(state.video.seconds);
    const isPreset = ['2.5', '3', '5', '10', '15', '20', '30', '45', '60', '90', '120'].includes(presetKey);
    const bPre = document.getElementById('bVidDurPreset');
    const pPre = document.getElementById('pVidDurPreset');
    if (keepCustom) {
      // Custom mode stays sticky: equal-to-preset values must not snap selects back mid-typing
      state.video.durCustomMode = true;
      if (bPre && bPre.value !== 'custom') bPre.value = 'custom';
      if (pPre && pPre.value !== 'custom') pPre.value = 'custom';
      document.getElementById('bVidCustomSecWrap')?.classList.remove('hidden');
      document.getElementById('pVidCustomSecRow')?.classList.remove('hidden');
    } else {
      const targetPre = isPreset ? presetKey : 'custom';
      if (bPre && bPre.value !== targetPre) bPre.value = targetPre;
      if (pPre && pPre.value !== targetPre) pPre.value = targetPre;
      document.getElementById('bVidCustomSecWrap')?.classList.toggle('hidden', isPreset);
      document.getElementById('pVidCustomSecRow')?.classList.toggle('hidden', isPreset);
      if (!isPreset) state.video.durCustomMode = true;
    }
  }
  if (field === 'audio') {
    state.video.audioMode = val;
    const bAud = document.getElementById('bVidAudio');
    if (bAud) {
      let cOpt = bAud.querySelector('option[value="custom_file"]');
      if (val === 'custom_file') {
        if (!cOpt) {
          cOpt = document.createElement('option');
          cOpt.value = 'custom_file';
          cOpt.textContent = '外部音轨驱动 (专业版)';
          bAud.appendChild(cOpt);
        }
        bAud.value = 'custom_file';
      } else {
        if (cOpt) cOpt.remove();
        bAud.value = val;
      }
    }
    _vsSetElVal('pVidAudio', val);
    document.getElementById('pvAudioFileWrap')?.classList.toggle('hidden', val !== 'custom_file');
  }
  if (field === 'lora') {
    state.video.lora = val;
    _vsSetValPair('bVidLora', 'pvLora', val);
    syncSearchSelect('bVidLora');
    syncSearchSelect('pvLora');
    document.getElementById('bVidLoraStr').classList.toggle('hidden', val === 'none');
    if (!opts.skipAlign) alignSamplingForLora(val, !!opts.silent);
  }
  if (field === 'loraStr') {
    const raw = String(val ?? '').trim();
    if (raw !== '' && !raw.endsWith('.') && raw !== '-') {
      state.video.loraStr = numOr(raw, 1.0);
    }
    _vsSetValPair('bVidLoraStr', 'pvLoraStr', val);
  }

  const sz = getActiveCanvasSize('video');
  const f = secToFrames(state.video.seconds);
  const realSec = (f / 24).toFixed(2);
  document.getElementById('bVidSizePill').textContent = `${sz} · ${f}f (${realSec}s)`;
  const bSnap = document.getElementById('bVidCustomSnapLbl');
  if (bSnap) bSnap.textContent = `→ ${f}f (${realSec}s)`;
  document.getElementById('pvGeoInfo').textContent = `${sz} · ${state.video.aspect === 'custom' ? '自定义' : state.video.mp + 'MP'} · ${f} 帧 (${realSec}s)`;
  document.getElementById('pVidCustomFramesLbl').textContent = `目标 ${state.video.seconds}s → 贴合最近 17k+5 网格：${f} 帧 (实际 ${realSec}s)`;
  if (field === 'seconds') invokeAction('updateDialogueHint');
  refreshResolutionLabels();
  _refreshCustomSizeUi('video');
  _refreshChainedUpscaleUi('video');
  invokeAction('schedulePreview');
}

export function syncBeginnerRecipeSelect() {
  const sel = document.getElementById('bVidRecipe');
  if (!sel) return;
  const i18n = _vsGetI18n();
  sel.innerHTML = `<option value="">${esc(autoRecipeLabel())}</option>` +
    recipes.map(r => `<option value="${esc(r.id)}">${esc(r.builtin ? r.name : i18n.protect(r.name))}${r.builtin ? '' : ' [自定义]'}</option>`).join('');
  sel.value = activeRecipeId && recipes.some(r => r.id === activeRecipeId) ? activeRecipeId : '';
}

export function updateBeginnerSyncBanner() {
  const box = document.getElementById('bProSyncNote');
  const txt = document.getElementById('bProSyncTxt');
  if (!box || !txt) return;
  if (task !== 'video' || mode !== 'beginner') {
    box.classList.add('hidden');
    return;
  }
  const activeR = recipes.find(r => r.id === activeRecipeId);
  const i18n = _vsGetI18n();
  if (state.video.proCustomized) {
    txt.textContent = '已继承专业模式的自定义采样参数（新手模式自动保护显存与滑窗安全）';
    box.classList.remove('hidden');
  } else if (activeR) {
    txt.textContent = `当前流派：${activeR.builtin ? activeR.name : i18n.protect(activeR.name)}（与专业模式同步，已开启防爆保护）`;
    box.classList.remove('hidden');
  } else {
    box.classList.add('hidden');
  }
}

export function onBeginnerRecipeChange(rid) {
  if (!rid) { resetVideoToAuto(); return; }
  invokeAction('applyRecipe', rid, { preserveCanvas: true });
}

export function resetVideoToAuto() {
  activeRecipeId = '';
  state.video.proCustomized = false; state.video.spectral = 'off';
  [
    ['pvCkpt', 'auto'], ['pvDitQuant', 'auto'], ['pvAttnQuant', 'auto'], ['pvVaeDec', 'int8'],
    ['pvRefCache', 'off'], ['pvLoraMode', 'auto'], ['pvLora2', ''], ['pvDwd', ''],
    ['pvSampler', 'auto'], ['pvSteps', 0], ['pvShift', ''], ['pvCfg', 1.0], ['pvKnots', ''],
    ['pvScheduler', ''], ['pvSpark', 'auto'], ['pvTau', ''], ['pvWarm', ''], ['pvMinRows', ''],
    ['pvStepCache', 'off'], ['pvSpectral', 'off'], ['pvWinMode', 'auto'], ['pvExtra', ''],
    ['pvGuidance', ''], ['pvSlg', ''], ['pvRefinerRes', 'auto'], ['pvMetaMode', 'embed'],
  ].forEach(([id, v]) => _vsSetElVal(id, v));
  state.video.extraLoras = [];
  renderExtraLoras('video');
  document.getElementById('pvNegWrap').classList.add('hidden');
  syncSparkReblockReuse('video', 'on');
  document.getElementById('pvWinManualRow').classList.add('hidden');
  refreshCompatibilitySelects();
  syncVidField('lora', 'auto', { skipAlign: true });
  invokeAction('renderRecipePills');
  syncBeginnerRecipeSelect();
  updateBeginnerSyncBanner();
  drawSig();
  invokeAction('schedulePreview', true);
  toast('已恢复自动推荐配置');
}

export function resetBeginnerAuto() {
  resetVideoToAuto();
}

export function drawSig() {
  const el = document.getElementById('pvKnots');
  if (!el) return;
  const raw = el.value.trim();
  const vals = raw ? raw.split(/[\s,，]+/).filter(Boolean).map(Number) : [];
  const svg = document.getElementById('pvSigSvg');
  const st = document.getElementById('pvSigSt');
  let valid = vals.length >= 2 && vals.every(n => !Number.isNaN(n) && n >= 0 && n <= 1);
  for (let i = 1; i < vals.length; i++) if (!(vals[i] < vals[i - 1])) valid = false;
  let h = `<line x1="24" y1="8" x2="390" y2="8" stroke="#E5E7EB" stroke-dasharray="3 3"/><line x1="24" y1="50" x2="390" y2="50" stroke="#E5E7EB"/>
           <text x="2" y="12" fill="#9CA3AF" font-size="9.5" class="mono">1.0</text><text x="2" y="53" fill="#9CA3AF" font-size="9.5" class="mono">0.0</text>`;
  if (!raw || !valid) {
    st.style.color = raw ? 'var(--red)' : 'var(--ink-3)';
    st.textContent = raw ? '需 0~1 严格递减' : '自动步数';
    svg.innerHTML = h; return;
  }
  st.style.color = 'var(--green)'; st.textContent = `${vals.length - 1} 步`;
  const pts = vals.map((v, i) => [24 + (366 * i) / (vals.length - 1), 50 - v * 42]);
  const d = pts.map((p, i) => (i ? 'L' : 'M') + p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ');
  h += `<path d="${d} L390,50 L24,50 Z" fill="rgba(37,99,235,0.10)"/><path d="${d}" fill="none" stroke="#2563EB" stroke-width="2"/>`;
  pts.forEach(p => { h += `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2.4" fill="#2563EB"/>`; });
  svg.innerHTML = h;
}

/* ================= VIDEO DROPS, STORYBOARD SHOTS, REFS & AI PROMPT ================= */

export function renderVidDrops() {
  const sMeta = _dropDimPill(state.video.singleMeta);
  const sHtml = state.video.singleUrl
    ? `<img class="drop-thumb" ${thumbAttrs(state.video.singleUrl, state.video.singleName, state.video.singleThumbUrl)} /><span class="drop-replace" onclick="event.stopPropagation();pickFile('vidSingle')">更换</span>${sMeta}<div style="display:flex;align-items:center;gap:8px;width:100%;justify-content:space-between;"><span style="font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(state.video.singleName)}</span><button class="btn btn-sm" onclick="event.stopPropagation();state.video.singlePath='';state.video.singleUrl='';state.video.singleThumbUrl='';state.video.singleName='';state.video.singleMeta=null;renderVidDrops();updateCli()">清除</button></div>`
    : `<div style="font-size:13px;font-weight:600;">拖入一张首帧图（可选）</div><div class="sub">不传图就是纯文字生成有声视频</div>`;
  ['bVidRefDrop', 'pVidRefDrop'].forEach(id => { const el = document.getElementById(id); el.innerHTML = sHtml; el.classList.toggle('filled', !!state.video.singleUrl); });

  const renderFrameSlot = (ids, url, thumbUrl, name, meta, kindKey, labelPrefix, emptyTitle, emptySub) => {
    const dimHtml = _dropDimPill(meta);
    const html = url
      ? `<img class="drop-thumb" ${thumbAttrs(url, name, thumbUrl)} /><span class="drop-replace" onclick="event.stopPropagation();pickFile('${kindKey === 'first' ? 'vidFirst' : 'vidLast'}')">更换</span>${dimHtml}<div style="display:flex;align-items:center;gap:6px;width:100%;justify-content:space-between;"><span style="font-size:11.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"><span>${labelPrefix}</span><span data-i18n-skip>: </span><span data-i18n-skip>${esc(name)}</span></span><button type="button" class="btn btn-sm" onclick="event.stopPropagation();clearVidFrame('${kindKey}')">清除</button></div>`
      : `<div style="font-weight:600;">${emptyTitle}</div><div class="sub">${emptySub}</div>`;
    ids.forEach(id => { const el = document.getElementById(id); if (el) { el.innerHTML = html; el.classList.toggle('filled', !!url); } });
  };
  renderFrameSlot(['bVidFirstDrop', 'pVidFirstDrop', 'bMultiFirstDrop', 'pMultiFirstDrop'], state.video.firstUrl, state.video.firstThumbUrl, state.video.firstName, state.video.firstMeta, 'first', '首帧', '起始首帧图', '画面起点');
  renderFrameSlot(['bVidLastDrop', 'pVidLastDrop', 'bMultiLastDrop', 'pMultiLastDrop'], state.video.lastUrl, state.video.lastThumbUrl, state.video.lastName, state.video.lastMeta, 'last', '尾帧', '结束尾帧图', '画面终点');
  renderFrameSlot(['bShotFirstDrop', 'pShotFirstDrop'], state.video.firstUrl, state.video.firstThumbUrl, state.video.firstName, state.video.firstMeta, 'first', '首帧', '开场起步首帧', '可选 · 默认接力起点');
  renderFrameSlot(['bShotLastDrop', 'pShotLastDrop'], state.video.lastUrl, state.video.lastThumbUrl, state.video.lastName, state.video.lastMeta, 'last', '尾帧', '最终收尾尾帧', '可选 · 末镜收尾图');
  const renderClipSlot = (ids, url, thumbUrl, path, name, meta, target, clearFn, emptyTitle, emptySub) => {
    const has = !!(url || path), disp = name || _shotBaseName(path);
    const metaPill = meta?.duration ? `<span class="drop-meta-pill">${esc(`${meta.width || '?'}×${meta.height || '?'} · ${meta.duration}s`)}</span>` : _dropDimPill(meta);
    const tUrl = thumbUrl || buildThumbUrl(url, '', 360);
    const html = has
      ? `${url ? `<img class="drop-thumb" loading="lazy" src="${esc(tUrl)}" data-fallback-src="${esc(url)}" onerror="onThumbImgError(this)" />` : `<div class="swatch" style="background:#0EA5E9;">视频</div>`}<span class="drop-replace" onclick="event.stopPropagation();pickFile('${target}')">更换</span>${metaPill}<div style="display:flex;align-items:center;gap:6px;width:100%;justify-content:space-between;"><span style="font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(disp)}</span><button type="button" class="btn btn-sm" onclick="event.stopPropagation();${clearFn}()">清除</button></div>`
      : `<div style="font-weight:600;">${emptyTitle}</div><div class="sub">${emptySub}</div>`;
    ids.forEach(id => { const el = document.getElementById(id); if (el) { el.innerHTML = html; el.classList.toggle('filled', has); } });
  };
  renderClipSlot(['bVidExtendDrop', 'pVidExtendDrop'], state.video.extendUrl, state.video.extendThumbUrl, state.video.extendPath, state.video.extendName, state.video.extendMeta, 'vidExtend', 'clearVidExtend', '前续视频片段 (--extend)', '上传已有 MP4 / MOV 视频，无缝续写后续剧情与声音');
  renderClipSlot(['bVidDubDrop', 'pVidDubDrop'], state.video.dubUrl, state.video.dubThumbUrl, state.video.dubPath, state.video.dubName, state.video.dubMeta, 'vidDub', 'clearVidDub', '待配音原视频 (--dub)', '无损 -c:v copy 复用原视频画面，跳过 Video VAE 解码并合成 32kHz 立体声');
  renderShotsGlobalRefs();
  refreshCompatibilitySelects();
  updateStepSummaries();
}

export function renderShotsGlobalRefs() {
  const list = Array.isArray(state.video.shotsRefs) ? state.video.shotsRefs : [];
  let pIdx = 0, aIdx = 0;
  const html = list.map((it, idx) => {
    const isAud = it.media_type === 'audio' || /\.(wav|mp3|m4a|flac|ogg|aac)$/i.test(it.path || it.name || '');
    const tag = isAud ? `&lt;Audio ${++aIdx}&gt;` : `&lt;Picture ${++pIdx}&gt;`;
    const thumb = isAud ? `<div class="swatch" style="background:#7C3AED;">音频</div>` : (it.url ? `<img ${thumbAttrs(it.url, it.name)} />` : `<div class="swatch" style="background:#0EA5E9;">图</div>`);
    return `<div class="ref-chip">
      <div style="display:flex;align-items:center;gap:7px;min-width:0;">${thumb}<span class="badge b-blue mono">${tag}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(it.name || _shotBaseName(it.path))}</span></div>
      <button type="button" class="btn btn-sm" onclick="event.stopPropagation();removeShotsGlobalRef(${idx})">×</button>
    </div>`;
  }).join('');
  ['bShotsGlobalRefsList', 'pShotsGlobalRefsList'].forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    el.innerHTML = html;
    el.classList?.toggle('hidden', list.length === 0);
  });
}

export function removeShotsGlobalRef(idx) {
  if (!Array.isArray(state.video.shotsRefs)) return;
  state.video.shotsRefs.splice(idx, 1);
  renderShotsGlobalRefs();
  refreshCompatibilitySelects();
  invokeAction('schedulePreview');
}

export function removeShotRef(shotIdx, refIdx) {
  const sh = (state.video.shots || [])[shotIdx];
  if (!sh || !Array.isArray(sh.ref)) return;
  sh.ref.splice(refIdx, 1);
  if (Array.isArray(sh.refMeta)) sh.refMeta.splice(refIdx, 1);
  renderShotCards();
  refreshCompatibilitySelects();
  invokeAction('schedulePreview');
}

function _clearVidClip(key) {
  Object.assign(state.video, { [key + 'Path']: '', [key + 'Url']: '', [key + 'Name']: '', [key + 'Meta']: null });
  renderVidDrops();
  invokeAction('updateCli');
}
export function clearVidExtend() { _clearVidClip('extend'); }
export function clearVidDub() { _clearVidClip('dub'); }

export function clearVidFrame(kindKey) {
  if (kindKey === 'first') {
    state.video.firstPath = ''; state.video.firstUrl = ''; state.video.firstName = ''; state.video.firstMeta = null;
  } else {
    state.video.lastPath = ''; state.video.lastUrl = ''; state.video.lastName = ''; state.video.lastMeta = null;
  }
  renderVidDrops();
  if (state.video.submode === 'shots') renderShotCards();
  invokeAction('updateCli');
}

export function renderVidMultiList() {
  let pIdx = 0, vIdx = 0, aIdx = 0;
  const len = state.video.multiItems.length;
  const html = state.video.multiItems.map((it, idx) => {
    const tag = it.media_type === 'video' ? `<Video ${++vIdx}>` : (it.media_type === 'audio' ? `<Audio ${++aIdx}>` : `<Picture ${++pIdx}>`);
    const isAud = it.media_type === 'audio';
    const isImg = !isAud && it.media_type !== 'video';
    const thumb = it.media_type === 'image' ? `<img ${thumbAttrs(it.url, it.name, it.thumbUrl)} />` : `<div class="swatch" style="background:${it.media_type === 'video' ? '#0EA5E9' : '#7C3AED'};">${it.media_type === 'video' ? '视频' : '音频'}</div>`;
    return `<div class="ref-chip" draggable="true" data-ref-group="vidMulti" data-ref-idx="${idx}" title="可拖动调整参考顺序">
      <div style="display:flex;align-items:center;gap:8px;min-width:0;"><span class="ref-drag-handle" data-i18n-skip>⋮⋮</span>${thumb}<span class="badge b-blue mono">${esc(tag)}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(it.name)}</span></div>
      <div style="display:flex;align-items:center;gap:4px;flex-shrink:0;">
        ${isImg ? `<select style="width:auto;min-width:66px;padding:2px 4px;font-size:11px;" onchange="setRefItemMod('vidMulti',${idx},'sizeMode',this.value)"><option value="">Auto</option><option value="match"${it.sizeMode === 'match' ? ' selected' : ''} data-i18n-skip>:match</option><option value="max"${it.sizeMode === 'max' ? ' selected' : ''} data-i18n-skip>:max</option></select>` : ''}
        ${!isAud ? `<button type="button" class="btn btn-sm${it.promptOnly ? ' btn-blue' : ''}" style="padding:1px 6px;font-size:11px;" title="纯语义读入提示词（不编码潜空间）" onclick="event.stopPropagation();toggleRefPromptOnly('vidMulti',${idx})" data-i18n-skip>:prompt</button>` : ''}
        ${_refChipOrdHtml('vidMulti', idx, len)}
        <button class="btn btn-sm" onclick="event.stopPropagation();state.video.multiItems.splice(${idx},1);renderVidMultiList();updateCli()">×</button>
      </div>
    </div>`;
  }).join('');
  document.getElementById('bVidMultiList').innerHTML = html;
  document.getElementById('pVidMultiList').innerHTML = html;
  attachRefReorderHandlers(['bVidMultiList', 'pVidMultiList'], 'vidMulti');
  updateStepSummaries();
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
    const shotRefs = Array.isArray(sh.ref) ? sh.ref : (typeof sh.ref === 'string' && sh.ref.trim() ? [sh.ref.trim()] : []);
    const shotRefMetas = Array.isArray(sh.refMeta) ? sh.refMeta : [];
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
        <span class="shot-idx"><span>镜头</span><span class="mono" data-i18n-skip>${i + 1}</span></span>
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
  if (!(sh.prompt || '').trim() && !fPath && !lPath && !shotRms.length) {
    return toast(`请先填写第 ${idx + 1} 镜的提示词或上传首尾帧`);
  }
  const prevSub = state.video.submode;
  const basePayload = invokeAction('buildTaskPayload', true);
  const targetSub = (sm !== 'refmod' && (fPath || lPath)) ? 'fl2va' : 'standard';
  const mergedRefmods = sm === 'refmod' ? _normalizeRefmodItems([...(basePayload.refmods || []), ...shotRms]) : [];
  const shotPayload = {
    ...basePayload,
    video_submode: targetSub,
    prompt: String(sh.prompt || '').trim(),
    seconds: Number(sh.seconds) || 5,
    first_frame: targetSub === 'fl2va' ? fPath : '',
    last_frame: targetSub === 'fl2va' ? lPath : '',
    ref_image: (targetSub === 'standard' && fPath) ? fPath : '',
    refmods: mergedRefmods,
    shots: [],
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
  const raw = prompt(I18n.text('粘贴 --shots JSON 数组（或 {"shots":[...]}）：'), cur);
  if (!raw) return;
  try {
    const parsed = JSON.parse(raw);
    const arr = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.shots) ? parsed.shots : null);
    if (!arr || !arr.length) throw new Error('JSON 须为非空 shots 数组');
    state.video.shots = arr.map(s => ({ ...s, prompt: String(s?.prompt || ''), seconds: Number(s?.seconds) || 5, chain: s?.chain !== false }));
    const hasRm = state.video.shots.some(s => (Array.isArray(s.refmod) && s.refmod.length) || (typeof s.refmod === 'string' && s.refmod.trim()));
    setShotsMode(hasRm ? 'refmod' : 'frames', { silent: true });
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
    setVidSubmode('shots');
    renderShotCards();
    updateStepSummaries();
    invokeAction('schedulePreview');
    const cutsCnt = Array.isArray(res.cuts) ? res.cuts.length : 0;
    toast(`已识别 ${cutsCnt} 个切点，拆分为 ${segs.length} 个分镜`);
  } catch (err) {
    toast(err.message);
  }
}

export async function aiVideoPrompt(btn, opts = {}) {
  const i18n = _vsGetI18n();
  const btnEl = btn || [...document.querySelectorAll('button[onclick*="aiVideoPrompt"]')].find(b => b.offsetParent !== null) || null;
  const orig = btnEl ? i18n.sourceText(btnEl) : '';
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = '生成中...'; }
  try {
    let imgs = [], otherRefs = [], frameRole = '';
    if (state.video.submode === 'multiref') {
      imgs = state.video.multiItems.filter(x => x.media_type === 'image').map(x => x.path);
      let v = 0, a = 0;
      state.video.multiItems.forEach(x => { if (x.media_type === 'video') otherRefs.push(`<Video ${++v}>`); if (x.media_type === 'audio') otherRefs.push(`<Audio ${++a}>`); });
    } else if (state.video.submode === 'fl2va') {
      if (state.video.firstPath) imgs.push(state.video.firstPath);
      if (state.video.lastPath) imgs.push(state.video.lastPath);
      if (imgs.length === 1) frameRole = state.video.firstPath ? 'first' : 'last';
    } else if (state.video.submode === 'standard' && state.video.singlePath) {
      imgs = [state.video.singlePath];
    }
    const rawPrompt = state.video.prompt || '';
    const targetSec = Number(state.video.seconds || 5);
    const vidRefsCount = state.video.submode === 'multiref' ? state.video.multiItems.filter(x => x.media_type === 'video').length : 0;
    let windowBeats = Math.max(0, Number(opts.forceBeats || 0)) || 1;
    if (windowBeats <= 1) {
      if (rawPrompt.includes('||')) {
        windowBeats = Math.max(1, rawPrompt.split('||').map(s => s.trim()).filter(Boolean).length);
      } else if (mode === 'pro' && document.getElementById('pvWinMode')?.value === 'manual') {
        const totalF = secToFrames(targetSec);
        const wf = Number(document.getElementById('pvWinF')?.value || 141);
        const wo = Number(document.getElementById('pvWinO')?.value || 39);
        if (totalF > wf) windowBeats = 1 + Math.ceil((totalF - wf) / Math.max(17, wf - wo));
      } else if (targetSec > 22 && !['inpaint', 'shots', 'dub'].includes(state.video.submode) && vidRefsCount < 2) {
        const totalF = secToFrames(targetSec);
        windowBeats = Math.max(2, 1 + Math.ceil(Math.max(0, totalF - 209) / 170));
      }
    }
    const res = imgs.length > 0
      ? await callApiJson('/api/ai-write-prompt', {
          method: 'POST',
          body: JSON.stringify({
            mode: state.video.submode === 'multiref' ? 'video_multiref' : (state.video.submode === 'fl2va' ? 'video_fl2va' : 'video_standard'),
            images: imgs, frame_role: frameRole, other_refs: otherRefs, user_text: rawPrompt, seconds: targetSec, window_beats: windowBeats
          })
        })
      : await callApiJson('/api/polish-prompt', {
          method: 'POST',
          body: JSON.stringify({
            mode: state.video.submode === 'multiref' ? 'video_multiref' : 'video_base',
            raw_text: rawPrompt, seconds: targetSec, window_beats: windowBeats
          })
        });
    syncVidField('prompt', res.prompt);
    captureDraftPrompt('video', res.prompt);
    const outBeats = Number(res.window_beats || 1);
    if (outBeats >= 2 && document.getElementById('pvWinMode')?.value === 'off') {
      document.getElementById('pvWinMode').value = 'auto';
      invokeAction('schedulePreview', true);
    }
    aiVidPromptFailed = false;
    toast(res.h3_validation && res.h3_validation.ok === false
      ? 'AI 提示词已写入，但 H3 格式校验未完全通过，请检查分段或首行对齐'
      : (outBeats >= 2 ? `AI 已按 ${outBeats} 段 || 分窗写入提示词` : `AI 提示词已写入（${targetSec}s 单次直出节奏）`));
  } catch (err) {
    aiVidPromptFailed = true; toast(err.message);
  } finally {
    if (btnEl) { btnEl.disabled = false; btnEl.textContent = orig; }
  }
}
export function insertCutSymbol() { syncVidField('prompt', (state.video.prompt ? state.video.prompt.trimEnd() + '\n|| ' : '第一段画面描述...\n|| 第二段画面描述...')); }
export function fillVidTemplate() {
  const sub = state.video.submode || 'standard';
  if (sub === 'dub') return syncVidField('prompt', 'Ambient soundscape and crisp synchronized foley matching the on-screen motion.');
  if (sub === 'inpaint') return syncVidField('prompt', 'Restore clean, seamless details inside the masked region while matching the surrounding motion, lighting, camera grain, and background of the source video.');
  if (sub === 'multiref') {
    const items = Array.isArray(state.video.multiItems) ? state.video.multiItems : [];
    const picN = Math.max(1, items.filter(x => x.media_type === 'image').length);
    const vidN = items.filter(x => x.media_type === 'video').length;
    const audN = items.filter(x => x.media_type === 'audio').length;
    const subDefs = Array.from({ length: picN }, (_, i) => `<Subject ${i + 1}> is the character or visual element from <Picture ${i + 1}>, wearing consistent garments and keeping exact details.`);
    for (let j = 1; j <= vidN; j++) subDefs.push(`<Video ${j}> supplies camera motion and choreography reference.`);
    for (let k = 1; k <= audN; k++) subDefs.push(`<Audio ${k}> supplies synchronized audio guidance.`);
    const retLines = Array.from({ length: picN }, (_, i) => `<Subject ${i + 1}> (appears in [Shot 1]): fully_preserved - appearance, proportions, and clothing from <Picture ${i + 1}>.`);
    const leadSubs = Array.from({ length: picN }, (_, i) => `<Subject ${i + 1}>`).join(' and ');
    syncVidField('prompt', [
      'subject_definitions:', ...subDefs, '',
      'summary:', `[reference generation] A multi-reference scene featuring ${leadSubs} in cohesive lighting and cinematic framing.`, '',
      'retention_analysis:', ...retLines, '',
      'detailed_description:', `[Shot 1] Medium cinematic tracking shot framing ${leadSubs} performing continuous natural action with consistent spatial layout and authentic textures. (S1) says: <d>[Chinese] 在这里写一句短台词</d>`, '',
      'overall_soundscape:', 'Natural ambient environment sounds and crisp physical foley matching the action.', '',
      'non_diegetic_music:', 'N/A'
    ].join('\n'));
    return;
  }
  const baseBody = 'integrated_multimodal_description:\n[Shot 1] Medium cinematic tracking shot, (S1) says: <d>[Chinese] 在这里写一句短台词</d>\n\noverall_soundscape:\nNatural ambient environment sounds and crisp physical foley.\n\nnon_diegetic_music:\nN/A';
  if (sub === 'fl2va') {
    const sec = Number(state.video.seconds || 5);
    const eff = ((typeof secToFrames === 'function' ? secToFrames(sec) : Math.max(22, Math.round(sec * 24))) / 24).toFixed(2);
    const hasFirst = !!state.video.firstPath;
    const hasLast = !!state.video.lastPath;
    let align = `How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the ${eff}-second mark of the target video.`;
    if (hasFirst && !hasLast) align = 'For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.';
    else if (!hasFirst && hasLast) align = `How the reference pictures align with the target video — <Picture 1> (from [Shot 1]) aligns with the ${eff}-second mark of the target video.`;
    return syncVidField('prompt', `${align}\n\n${baseBody}`);
  }
  if (sub === 'standard' && state.video.singlePath) return syncVidField('prompt', `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n${baseBody}`);
  syncVidField('prompt', baseBody);
}

registerActions({
  setSwapEngine, updateSwapPinsHint, syncSwapField, setSwapCharType, updateSwapCustomPreview, resetSwapCustomPrompt, clearSwapMask, clearSwapRole, renderSwapDrops, renderSwapExtraList, renderSwapExtras, syncSwapExtraRole, resolveSwapExtraRoles, renderSwapAiInputsSummary,
  aiAnalyzeSwap, aiPolishSwap, aiWatchSwapPrompt, detectSwapGuideCuts, fillSwapTemplate, updateVidRefmodVisibility, syncExtendField, clearVidExtend, clearVidDub, syncShotsFollowFirst,
  syncShotsSplitExport, _findSameFamilyLoraForRole, setShotsMode, setVidSubmode, alignSamplingForLora, onVideoCkptChange, onSwapCkptChange, onVideoDwdChange, markProCustom,
  computeSchedulerKnots, onSchedulerPresetChange, onShiftInput, onStepsInput, onKnotsInput, onCfgInput, onSamplerChange, onStepCacheChange, enforceManualFoolproofing,
  applyFieldHighlights, snapWindowInputs, toggleExpertOverride, onVidDurPreset, syncVidField, syncBeginnerRecipeSelect, updateBeginnerSyncBanner, onBeginnerRecipeChange,
  resetVideoToAuto, resetBeginnerAuto, drawSig, renderVidDrops, renderShotsGlobalRefs, removeShotsGlobalRef, removeShotRef, clearVidFrame, renderVidMultiList, _shotBaseName,
  _parseShotRefmodItem, clearShotFrame, addShotRefmod, setShotRefmodStrength, syncShotField, removeShotRefmod, renderShotCards, chainPrevShotLastFrame, renderSingleShot,
  concatRenderedShots, addShotCard, importShotsJsonDialog, triggerStoryboardDetectCuts, applyDetectedCutsFromVideo, aiVideoPrompt, insertCutSymbol, fillVidTemplate,
});
