/* ============================================================================
 * Tela Studio Status Bootstrap, Recipes/ComfyUI Importer, Task Registry,
 * Payload Builders, Live Preflight & Batch Queue / Persisted History Drawer
 * ========================================================================== */

import {
  state, DEFAULT_STEP, SchemaMigrator, saveWorkspacePrefs,
} from '../core/store-schema.js';
import {
  esc, numOr, toast, registerActions, invokeAction, _parseSizePairJs, getActiveCanvasSize, buildThumbUrl,
} from '../core/binding-actions.js';
import {
  callApiJson, fetchWithAbort, showRunningTask, callStartTaskWatch,
  renderAutoShutdownUi, applyAutoShutdownSnapshot,
} from '../core/api-stream.js';
import {
  openModal, closeModal, renderMcpSettings, syncUpdateMetaFromStatus,
} from '../modals/system-modals.js';
import {
  _refreshRefineStepsHint, _serializeDials, _serializeExtraLoras, clearControlMedia,
  expandStep, inferVideoTargetRoleJs, populateModelSelectors, refreshCompatibilitySelects,
  refreshOom, renderDialList, renderExtraLoras, renderTopHardware, setMode, setTask,
  syncChainedUpscale, syncControlField, syncLatentUpscale, syncSparkReblockReuse,
  updateAutoRecipeLabel, updateImgEngineBadge, updateStepSummaries,
} from '../components/shared-panels.js';
import {
  _formatRefWithModifiers, _normalizeRefmodItems, loadPromptBank,
} from '../components/media-prompt.js';
import {
  renderUpscaleDrops, syncImgField, syncInpaintField, syncUpscaleField,
} from './image-upscale.js';
import {
  _shotBaseName, aiVideoPrompt, applyFieldHighlights, clearVidDub, clearVidExtend, drawSig,
  enforceManualFoolproofing, onVidDurPreset, resolveSwapExtraRoles, setSwapEngine, setVidSubmode, syncBeginnerRecipeSelect,
  syncExtendField, syncSwapField, syncVidField, toggleExpertOverride, updateBeginnerSyncBanner,
} from './video-swap.js';
import {
  applyMetaParamsToWorkspace, extractLastFrameToVideo, syncGalleryForCompletedTask,
} from '../components/stage-gallery.js';

function _pqGetI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

function _pqSetVal(id, v) {
  const el = document.getElementById(id);
  if (el && v != null) el.value = v;
}

/* ================= BOOT & STATUS SYNC ================= */

export async function loadStatus() {
  try {
    appStatus = await callApiJson('/api/status');
    document.getElementById('verTag').textContent = 'v' + (appStatus.version || '0.5.7');
    const wasBooted = !!window._booted;
    const savedUiMode = appStatus.config?.user_ui_mode;
    if (savedUiMode && !wasBooted) mode = savedUiMode === 'pro' ? 'pro' : 'beginner';
    if (!wasBooted) {
      mgrPrec = appStatus.env?.doctor?.recommended_precision || 'int4';
      window._booted = true;
    }
    renderTopHardware();
    populateModelSelectors();
    setSwapEngine(state.swap.engine || 'ref2va', { preserveMp: true, preserveCkpt: true, silent: true });
    if (!wasBooted) {
      if (appStatus.config?.expert_override_default) toggleExpertOverride(true, { skipSave: true });
      setMode(mode, false);
      setTask(task);
    } else {
      refreshCompatibilitySelects();
      updateStepSummaries();
      refreshOom();
    }
    if (appStatus.queue) {
      applyQueueSnapshot(appStatus.queue);
      if (appStatus.queue.completion_seq != null) lastSeenCompletionSeq = Number(appStatus.queue.completion_seq) || 0;
    }
    if (appStatus.auto_shutdown) {
      applyAutoShutdownSnapshot(appStatus.auto_shutdown);
    } else {
      renderAutoShutdownUi();
    }
    if (appStatus.mcp) {
      mcpStatus = appStatus.mcp;
      if (document.getElementById('settingsModal')?.classList.contains('open')) renderMcpSettings();
    }
    const hasRunningQueue = !!(appStatus.task?.running || appStatus.queue?.active || (!appStatus.queue?.paused && (appStatus.queue?.pending_count || 0) > 0));
    if (hasRunningQueue) {
      showRunningTask(appStatus.task?.running ? appStatus.task : (appStatus.queue?.active || appStatus.task));
      if (!sseSource) callStartTaskWatch(true);
    }
    if (!appStatus.config?.models_dir && !window._askedModels) {
      window._askedModels = true;
      openModal('modelsModal');
    }
    syncUpdateMetaFromStatus();
    globalThis.syncOfficialAndIntegrityUi?.(appStatus);
    schedulePreview(true);
  } catch (e) {
    const dot = document.getElementById('topDot');
    if (dot) dot.className = 'dot err';
    const gpuTxt = document.getElementById('topGpuTxt');
    if (gpuTxt) gpuTxt.textContent = '后端连接异常，请重启中台';
    toast('加载后端状态失败：' + e.message);
  }
}

export async function loadRecipes() {
  try {
    const data = await callApiJson('/api/recipes');
    recipes = data.recipes || [];
    renderRecipePills();
    invokeAction('renderBeginnerPresetDocks');
  } catch {}
}

/* ================= RECIPES & COMFYUI EXTRACTOR ================= */

export function showRecipeHover(id) {
  const tip = document.getElementById('recipeHoverTip');
  if (!tip) return;
  const i18n = _pqGetI18n();
  if (!id) {
    const active = recipes.find(x => x.id === activeRecipeId);
    if (active) {
      tip.innerHTML = `<strong>当前流派 · ${esc(active.builtin ? active.name : i18n.protect(active.name))}：</strong>${esc(active.desc || '')}`;
    } else if (state.video.proCustomized) {
      tip.innerHTML = `<strong>手动调参模式：</strong>当前未使用预设流派，防呆引擎正在实时拦截采样器 / LoRA / CFG / 分窗等参数冲突。`;
    } else {
      tip.innerHTML = `<strong>自动省心模式：</strong>按当前硬件与子模式自动匹配最佳底座与 LoRA；鼠标悬停上方 6 张卡片可查看各流派详情。`;
    }
    return;
  }
  if (id === '__auto__') {
    tip.innerHTML = `<strong>自动 / 重置默认：</strong>清空所有手动残留（Sigmas / Warmup / DWD / Shift），回到省心自动匹配与显存防爆状态。`;
    return;
  }
  const r = recipes.find(x => x.id === id);
  if (r) {
    tip.innerHTML = `<strong>${esc(r.builtin ? r.name : i18n.protect(r.name))}：</strong>${esc(r.desc || '')}`;
  }
}

export function renderRecipePills() {
  const row = document.getElementById('recipePillRow');
  const builtins = recipes.filter(r => r.builtin);
  const customs = recipes.filter(r => !r.builtin && (r.target_task || 'video') === 'video');
  if (row) {
    row.innerHTML = builtins.map(r => {
      const title = r.short_name || r.name;
      const sub = r.short_sub || r.badge || '';
      const isAct = activeRecipeId === r.id;
      return `<button class="rcard ${isAct ? 'active' : ''}" title="${esc((r.name || '') + '：' + (r.desc || ''))}"
        onmouseenter="showRecipeHover('${esc(r.id)}')" onfocus="showRecipeHover('${esc(r.id)}')" onmouseleave="showRecipeHover('')"
        onclick="applyRecipe('${esc(r.id)}', { preserveCanvas: true })">
        <div class="rcard-top"><span class="rcard-t">${esc(title)}</span>${r.badge ? `<span class="rcard-tag">${esc(r.badge)}</span>` : ''}</div>
        <div class="rcard-s">${esc(sub)}</div>
      </button>`;
    }).join('');
  }
  const rstBtn = document.getElementById('btnResetRecipeAuto');
  if (rstBtn) {
    rstBtn.classList.toggle('btn-blue', !activeRecipeId);
    rstBtn.textContent = !activeRecipeId && state.video.proCustomized ? '手动调参 · 重置自动' : '恢复自动默认';
  }
  const custWrap = document.getElementById('customRecipeWrap');
  const custSel = document.getElementById('customRecipeSel');
  if (custWrap && custSel) {
    custWrap.classList.toggle('hidden', customs.length === 0);
    custSel.innerHTML = `<option value="">选择已保存的自定义 / ComfyUI 配方 (${customs.length})...</option>` +
      customs.map(r => `<option value="${esc(r.id)}" data-i18n-skip>${esc(r.name)}</option>`).join('');
    if (customs.some(r => r.id === activeRecipeId)) custSel.value = activeRecipeId;
  }
  showRecipeHover('');
  syncBeginnerRecipeSelect();
  invokeAction('pwSyncProPresetBars');
}

export function deleteSelectedCustomRecipe() {
  const id = document.getElementById('customRecipeSel')?.value;
  if (!id) return toast('请先在下拉菜单选择要删除的自定义配方');
  deleteRecipe(id);
}

export function applyRecipe(id, opts = {}) {
  const r = recipes.find(x => x.id === id);
  if (!r) return;
  const i18n = _pqGetI18n();
  activeRecipeId = id;
  state.video.proCustomized = false;
  const p = SchemaMigrator.migrateWorkspaceObject(r.params || {}) || {};
  const isCustom = !r.builtin;
  const dits = (appStatus?.models?.available_dit || []).filter(d => d.role !== 'image');
  const loras = appStatus?.models?.available_loras || [];
  const dwds = appStatus?.models?.available_dwd_adapters || [];

  const expOverride = p.expert_override ?? p.expertOverride;
  if (isCustom && typeof expOverride === 'boolean' && expOverride !== expertOverride) {
    toggleExpertOverride(expOverride, { skipSave: true });
  }

  // L1 + L2: Resolve checkpoint cleanly (exact match first for user-saved recipes)
  const ckptSel = document.getElementById('pvCkpt');
  if (isCustom && p.checkpoint && ckptSel && [...ckptSel.options].some(o => o.value === p.checkpoint)) {
    ckptSel.value = p.checkpoint;
  } else {
    let wantRole = p.prefer_role || '';
    if (wantRole === 'auto_submode') {
      wantRole = (state.video.submode === 'multiref' || (state.video.submode === 'standard' && state.video.singlePath)) ? 'ref2va' : 'fl2va';
    }
    if (wantRole) {
      let matchDit = p.prefer_precision ? dits.find(d => d.role === wantRole && d.precision === p.prefer_precision) : null;
      if (!matchDit) matchDit = dits.find(d => d.role === wantRole);
      if (ckptSel) ckptSel.value = matchDit ? matchDit.filename : 'auto';
    } else if (ckptSel) {
      ckptSel.value = 'auto';
    }
  }
  const setAutoOpt = (selId, key) => {
    const el = document.getElementById(selId);
    if (el) el.value = (isCustom && p[key] && [...el.options].some(o => o.value === p[key])) ? p[key] : 'auto';
  };
  setAutoOpt('pvDitQuant', 'dit_quant');
  setAutoOpt('pvAttnQuant', 'attn_quant');
  setAutoOpt('pvLoraMode', 'lora_mode');

  const lora2El = document.getElementById('pvLora2');
  const lora2StrEl = document.getElementById('pvLora2Str');
  if (isCustom && p.lora2 && lora2El && [...lora2El.options].some(o => o.value === p.lora2)) {
    lora2El.value = p.lora2;
    if (lora2StrEl && p.lora2_strength != null) lora2StrEl.value = p.lora2_strength;
  } else {
    if (lora2El) lora2El.value = '';
    if (lora2StrEl) lora2StrEl.value = 0.8;
  }
  state.video.extraLoras = (isCustom && Array.isArray(p.extra_loras)) ? p.extra_loras.map(x => ({ ...x })) : [];
  renderExtraLoras('video');

  // DWD adapter (explicitly cleared unless recipe requests one)
  const dwdEl = document.getElementById('pvDwd');
  if (dwdEl) {
    if (p.dwd_adapter === 'auto_pih3') dwdEl.value = dwds[0]?.filename || '';
    else if (p.dwd_adapter && [...dwdEl.options].some(o => o.value === p.dwd_adapter)) dwdEl.value = p.dwd_adapter;
    else dwdEl.value = '';
  }

  refreshCompatibilitySelects();

  // L3: LoRA & Sampling (reset every sampling field so zero stale parameters survive)
  const targetRole = inferVideoTargetRoleJs();
  let chosenLora = 'none';
  if (p.lora === 'none') chosenLora = 'none';
  else if (p.lora === 'auto_lightx2v') {
    chosenLora = loras.find(l => l.filename.toLowerCase().includes('fl2v_turbo_8step'))?.filename || 'auto';
  } else if (p.lora === 'auto_anyflow2') {
    const af = loras.find(l => l.filename.toLowerCase().includes('anyflow') && l.role === targetRole)
      || loras.find(l => l.filename.toLowerCase().includes('anyflow'));
    chosenLora = af ? af.filename : 'auto';
  } else if (p.lora === 'auto_pika') {
    const pk = loras.find(l => l.filename.toLowerCase().includes('pika') && l.role === targetRole)
      || loras.find(l => l.filename.toLowerCase().includes('pika'));
    chosenLora = pk ? pk.filename : 'auto';
  } else if (p.lora) {
    const sel = document.getElementById('pvLora');
    const canUse = [...(sel?.options || [])].some(o => o.value === p.lora && (expertOverride || !o.disabled));
    chosenLora = canUse ? p.lora : 'auto';
  }
  syncVidField('lora', chosenLora, { skipAlign: true });
  syncVidField('loraStr', p.lora_strength != null ? p.lora_strength : 1.0);

  _pqSetVal('pvSampler', p.sampler || 'auto');
  _pqSetVal('pvSteps', isCustom ? (p.steps ?? 0) : (p.knots ? 0 : (p.steps ?? 0)));
  _pqSetVal('pvShift', p.shift || '');
  _pqSetVal('pvCfg', p.cfg ?? 1.0);
  document.getElementById('pvNegWrap').classList.toggle('hidden', Number(p.cfg || 1) <= 1);
  _pqSetVal('pvKnots', p.knots || '');
  const schedEl = document.getElementById('pvScheduler');
  if (schedEl) schedEl.value = (isCustom && p.scheduler_preset != null) ? p.scheduler_preset : (p.knots ? 'custom' : '');
  _pqSetVal('pvSpark', p.spark_mode || 'auto');
  syncSparkReblockReuse('video', p.spark_reblock_reuse || 'on');
  _pqSetVal('pvTau', p.spark_tau ?? '');
  _pqSetVal('pvWarm', p.spark_warmup ?? '');
  _pqSetVal('pvMinRows', p.spark_min_rows ?? '');
  _pqSetVal('pvStepCache', p.step_cache || 'off');
  _pqSetVal('pvSpectral', p.spectral || 'off');
  state.video.spectral = p.spectral || 'off';
  const wm = p.window_mode || 'auto';
  _pqSetVal('pvWinMode', wm);
  document.getElementById('pvWinManualRow').classList.toggle('hidden', wm !== 'manual');
  const gNorm = String(p.guidance ?? '').trim();
  _pqSetVal('pvGuidance', (gNorm && !['off', 'none'].includes(gNorm.toLowerCase())) ? gNorm : '');
  const sNorm = String(p.slg ?? '').trim();
  _pqSetVal('pvSlg', (sNorm && !['off', 'none'].includes(sNorm.toLowerCase())) ? sNorm : '');
  if (isCustom || p.refiner_residency != null) _pqSetVal('pvRefinerRes', p.refiner_residency || 'auto');
  if (isCustom || p.metadata_mode != null) _pqSetVal('pvMetaMode', p.metadata_mode || 'embed');

  if (p.text_encoder) {
    const teSel = document.getElementById('pvTextEnc');
    if ([...teSel.options].some(o => o.value === p.text_encoder)) teSel.value = p.text_encoder;
  }
  const preserveCanvas = opts.preserveCanvas !== undefined ? !!opts.preserveCanvas : !!r.builtin;
  if (!preserveCanvas) {
    if (p.video_submode && ['standard', 'multiref', 'fl2va', 'inpaint', 'shots', 'extend', 'dub'].includes(p.video_submode)) {
      setVidSubmode(p.video_submode);
    }
    if (p.extend_frames != null || p.extendFrames != null) syncExtendField('frames', p.extend_frames ?? p.extendFrames);
    if (p.extend_at !== undefined || p.extendAt !== undefined) syncExtendField('at', p.extend_at ?? p.extendAt ?? '');
    if (p.extend_no_audio != null || p.extendNoAudio != null) syncExtendField('noAudio', !!(p.extend_no_audio ?? p.extendNoAudio));
    if (p.extend_soft != null || p.extendSoft != null) syncExtendField('soft', !!(p.extend_soft ?? p.extendSoft));
    if (p.size) {
      const pair = _parseSizePairJs(p.size, 2560);
      if (pair) { state.video.customW = pair[0]; state.video.customH = pair[1]; }
    }
    if (p.aspect) syncVidField('aspect', p.aspect);
    if (p.mp) syncVidField('mp', p.mp);
    if (p.seconds) {
      const durOpts = ['2.5', '3', '5', '10', '15', '20', '30', '45', '60', '90', '120'];
      const sStr = String(p.seconds);
      if (durOpts.includes(sStr)) onVidDurPreset('p', sStr);
      else { onVidDurPreset('p', 'custom'); syncVidField('seconds', p.seconds); }
    }
  }
  renderRecipePills();
  updateBeginnerSyncBanner();
  drawSig();
  schedulePreview(true);
  toast('已应用流派：' + (r.builtin ? r.name : i18n.protect(r.name)));
}

export async function saveCurrentAsRecipe() {
  const name = prompt(I18n.text('给当前专业采样配方起个名字：'), I18n.text('我的自定义配方') + ' ' + (recipes.filter(x => !x.builtin).length + 1));
  if (!name || !name.trim()) return;
  const params = {
    prefer_role: inferVideoTargetRoleJs(),
    checkpoint: document.getElementById('pvCkpt')?.value || 'auto',
    dit_quant: document.getElementById('pvDitQuant')?.value || 'auto',
    attn_quant: document.getElementById('pvAttnQuant')?.value || 'auto',
    lora: state.video.lora, lora_strength: state.video.loraStr,
    lora_mode: document.getElementById('pvLoraMode')?.value || 'auto',
    lora2: document.getElementById('pvLora2')?.value || '',
    lora2_strength: numOr(document.getElementById('pvLora2Str')?.value, 0.8),
    extra_loras: _serializeExtraLoras('video'),
    dwd_adapter: document.getElementById('pvDwd').value,
    sampler: document.getElementById('pvSampler').value,
    scheduler_preset: document.getElementById('pvScheduler')?.value || '',
    steps: Number(document.getElementById('pvSteps').value) || 0,
    cfg: Number(document.getElementById('pvCfg').value) || 1.0,
    shift: document.getElementById('pvShift').value.trim(),
    knots: document.getElementById('pvKnots').value.trim(),
    spark_mode: document.getElementById('pvSpark').value,
    spark_reblock_reuse: state.video.sparkReblockReuse || 'on',
    spark_tau: document.getElementById('pvTau').value ? Number(document.getElementById('pvTau').value) : null,
    spark_warmup: document.getElementById('pvWarm').value ? Number(document.getElementById('pvWarm').value) : null,
    spark_min_rows: document.getElementById('pvMinRows').value ? Number(document.getElementById('pvMinRows').value) : null,
    step_cache: document.getElementById('pvStepCache').value,
    spectral: document.getElementById('pvSpectral')?.value || state.video.spectral || 'off',
    window_mode: document.getElementById('pvWinMode').value,
    guidance: document.getElementById('pvGuidance')?.value?.trim() || '',
    slg: document.getElementById('pvSlg')?.value?.trim() || '',
    refiner_residency: document.getElementById('pvRefinerRes')?.value || 'auto',
    metadata_mode: document.getElementById('pvMetaMode')?.value || 'embed',
    text_encoder: document.getElementById('pvTextEnc').value,
    expert_override: !!expertOverride,
    aspect: state.video.aspect, mp: state.video.mp, seconds: state.video.seconds,
    size: state.video.aspect === 'custom' ? getActiveCanvasSize('video') : ''
  };
  try {
    const res = await callApiJson('/api/recipes', { method: 'POST', body: JSON.stringify({ name: name.trim(), params }) });
    recipes = res.recipes;
    activeRecipeId = res.recipe.id;
    state.video.proCustomized = false;
    renderRecipePills();
    updateBeginnerSyncBanner();
    toast('已永久保存到 studio_recipes.json：' + _pqGetI18n().protect(res.recipe.name));
  } catch (err) { toast(err.message); }
}

export async function deleteRecipe(id) {
  try {
    const res = await callApiJson('/api/recipes/' + encodeURIComponent(id), { method: 'DELETE' });
    recipes = res.recipes;
    if (activeRecipeId === id) activeRecipeId = '';
    renderRecipePills();
    updateBeginnerSyncBanner();
    toast('已删除自定义配方');
  } catch (err) { toast(err.message); }
}

export function invalidateParsedComfy() {
  parsedComfyCache = null;
  const out = document.getElementById('comfyParseResult');
  if (out) out.innerHTML = '';
  document.getElementById('comfySaveNameWrap')?.classList.add('hidden');
  const btn = document.getElementById('btnSaveComfyRecipe');
  if (btn) btn.disabled = true;
}

export async function parseComfyJson() {
  const raw = document.getElementById('comfyJsonInput').value.trim();
  if (!raw) {
    invalidateParsedComfy();
    return toast('请先粘贴或打开 ComfyUI JSON 文件');
  }
  try {
    const res = await callApiJson('/api/recipes/parse-comfy', { method: 'POST', body: JSON.stringify({ raw_json: raw }) });
    parsedComfyCache = res;
    const out = document.getElementById('comfyParseResult');
    out.innerHTML = `
      <div style="background:var(--green-s);border:1px solid var(--green-l);border-radius:10px;padding:11px 13px;">
        <strong style="color:var(--green);">已提取的高价值画质参数 (${res.highlights.length} 项)</strong>
        <div style="margin-top:6px;display:flex;flex-direction:column;gap:4px;color:var(--ink-2);">
          ${res.highlights.map(h => `<div>• <b>${esc(h.key)}</b>：${esc(h.value)}</div>`).join('')}
        </div>
      </div>
      ${res.mapped.length ? `<div style="background:var(--blue-s);border:1px solid var(--blue-l);border-radius:10px;padding:10px 13px;color:var(--blue);"><strong>自动映射说明</strong>${res.mapped.map(m => `<div style="margin-top:3px;">• ${esc(m)}</div>`).join('')}</div>` : ''}
      ${res.ignored.length ? `<div style="background:var(--soft);border:1px solid var(--line);border-radius:10px;padding:10px 13px;color:var(--ink-3);"><strong>已自动跳过 (无需在 Tela 使用)</strong>${res.ignored.map(m => `<div style="margin-top:3px;">• ${esc(m)}</div>`).join('')}</div>` : ''}
    `;
    document.getElementById('comfyRecipeName').value = res.suggested_name || '导入的 ComfyUI 配方';
    document.getElementById('comfySaveNameWrap').classList.remove('hidden');
    document.getElementById('btnSaveComfyRecipe').disabled = false;
  } catch (err) {
    invalidateParsedComfy();
    toast(err.message);
  }
}

export async function saveParsedComfyRecipe() {
  if (!parsedComfyCache) return;
  const name = document.getElementById('comfyRecipeName').value.trim() || '导入的 ComfyUI 配方';
  try {
    const res = await callApiJson('/api/recipes', {
      method: 'POST',
      body: JSON.stringify({ name, source: 'comfyui', badge: 'ComfyUI导入', desc: '从 ComfyUI JSON 提取保存', params: parsedComfyCache.params })
    });
    recipes = res.recipes;
    if (document.getElementById('comfyImportPrompt').checked) {
      if (parsedComfyCache.extracted_prompt) syncVidField('prompt', parsedComfyCache.extracted_prompt);
      if (parsedComfyCache.params?.seed >= 0) document.getElementById('pvSeed').value = parsedComfyCache.params.seed;
    }
    applyRecipe(res.recipe.id);
    closeModal('comfyModal');
  } catch (err) { toast(err.message); }
}

/* ================= TASK REGISTRY, PAYLOAD BUILDERS & PREFLIGHT ================= */

function _pqSharedUpscaleFields(st) {
  return {
    upscaler: st.upscaler || 'off',
    upscaler_scale: Number(st.upscalerScale) || 2,
    upscaler_quant: st.upscalerQuant || 'int8',
    upscaler_detail: Number.isFinite(Number(st.upscalerDetail)) ? Number(st.upscalerDetail) : 1.0,
    upscaler_interval: Math.round(numOr(st.upscalerInterval, 15)),
    upscaler_color_fix: st.upscalerColorFix || 'lab',
    upscaler_tile: Math.round(numOr(st.upscalerTile, 0)),
  };
}

function _pqSharedLatentUpscaleFields(st) {
  return {
    latent_upscaler: st.latentUpscaler || 'off',
    latent_upscaler_mode: st.latentUpscalerMode || 'split',
    latent_upscaler_s1: st.latentUpscalerS1 > 0 ? Math.round(numOr(st.latentUpscalerS1, 0)) : 0,
    latent_upscaler_s2: st.latentUpscalerS2 > 0 ? Math.round(numOr(st.latentUpscalerS2, 0)) : 0,
    latent_upscaler_split_sigma: st.latentUpscalerSplitSigma !== '' && st.latentUpscalerSplitSigma != null ? Number(st.latentUpscalerSplitSigma) : null,
    latent_upscaler_denoise: numOr(st.latentUpscalerDenoise, 0.45),
    latent_upscaler_scale: Number(st.latentUpscalerScale) || 2,
    latent_upscaler_size: st.latentUpscalerSize || '',
    latent_upscaler_steps: [1, 2].includes(Number(st.latentUpscalerSteps)) ? Number(st.latentUpscalerSteps) : 0,
  };
}

function _pqInferVideoOverlayRole(out) {
  const sub = String(out?.video_submode || 'standard');
  if (sub === 'inpaint' || sub === 'multiref') return 'ref2va';
  if (sub === 'fl2va') return 'fl2va';
  const hasRefmod = Array.isArray(out?.refmods) && out.refmods.length > 0;
  if (sub === 'extend' || sub === 'dub') return hasRefmod ? 'ref2va' : 'fl2va';
  return (String(out?.ref_image || '').trim() || hasRefmod) ? 'ref2va' : 'fl2va';
}

function _pqResolvePresetLora(rawLora, preferRole = '') {
  if (!rawLora || rawLora === 'none' || rawLora === 'auto') return rawLora || 'none';
  const loras = appStatus?.models?.available_loras || [];
  const fn = l => String(l.filename || '').toLowerCase();
  const roleOk = l => !preferRole || !l.role || l.role === 'general' || l.role === preferRole;
  const pick = pred => (preferRole ? loras.find(l => l.role === preferRole && pred(fn(l))) : null) || loras.find(l => roleOk(l) && pred(fn(l)));
  const fb = () => (preferRole ? loras.find(l => l.role === preferRole && /lightx2v|turbo|pika|anyflow/i.test(fn(l)))?.filename : '') || 'none';
  if (rawLora === 'auto_lightx2v') return (preferRole === 'ref2va' ? pick(f => f.includes('ref2v_turbo_8step')) : null)?.filename || pick(f => f.includes('fl2v_turbo_8step') || (f.includes('turbo_8step') && f.includes('lightx2v')))?.filename || fb();
  if (rawLora === 'auto_lightx2v_4step') return pick(f => f.includes('4step') && (f.includes('lightx2v') || f.includes('turbo')))?.filename || pick(f => f.includes('fl2v_turbo_8step'))?.filename || fb();
  if (rawLora === 'auto_anyflow2') return pick(f => f.includes('anyflow'))?.filename || fb();
  if (rawLora === 'auto_pika_8step') return pick(f => f.includes('pika') && f.includes('8step'))?.filename || pick(f => f.includes('pika'))?.filename || fb();
  if (rawLora === 'auto_pika') return pick(f => f.includes('pika') && !f.includes('8step'))?.filename || pick(f => f.includes('pika'))?.filename || fb();
  if (preferRole) {
    const cur = loras.find(l => l.filename === rawLora);
    if (cur && cur.role && cur.role !== 'general' && cur.role !== preferRole) return fb();
  }
  return rawLora;
}

function _pqOverlayBeginnerPreset(kind, body) {
  if (mode !== 'beginner') return body;
  const ap = state[kind]?.activePreset;
  const p = ap && typeof ap === 'object' ? ap.params : null;
  if (!p || typeof p !== 'object') return body;
  const out = { ...body };
  const sl = ap?.slots || null;
  const bp = state[kind]?.begPlugins || null;
  if (p.checkpoint && p.checkpoint !== 'auto') out.checkpoint = p.checkpoint;
  if (p.dit_quant) out.dit_quant = p.dit_quant;
  if (p.attn_quant) out.attn_quant = p.attn_quant;
  if (p.vae_dec_quant) out.vae_dec_quant = p.vae_dec_quant;
  if (p.lora_strength != null) out.lora_strength = Number(p.lora_strength);
  if (p.upscaler != null) out.upscaler = p.upscaler;
  if (p.upscaler_scale != null) out.upscaler_scale = Number(p.upscaler_scale);
  if (p.upscaler_detail != null) out.upscaler_detail = Number(p.upscaler_detail);
  if (p.upscaler_color_fix) out.upscaler_color_fix = p.upscaler_color_fix;
  if (p.upscaler_tile != null) out.upscaler_tile = Math.round(Number(p.upscaler_tile) || 0);
  if (p.refiner_residency) out.refiner_residency = p.refiner_residency;
  if (p.metadata_mode) out.metadata_mode = p.metadata_mode;
  if (Array.isArray(p.extra_loras)) out.extra_loras = p.extra_loras.filter(x => x && x.file).map(x => ({ ...x }));
  if (kind === 'video' || kind === 'swap') {
    if (p.lora2 != null) out.lora2 = p.lora2;
    if (p.lora2_strength != null) out.lora2_strength = Number(p.lora2_strength);
    if (p.sampler) out.sampler = p.sampler;
    if (p.steps != null) out.steps = Math.round(Number(p.steps) || 0);
    if (p.cfg != null) out.cfg = Number(p.cfg) || 1.0;
    if (p.shift != null) out.shift = String(p.shift);
    if (p.knots != null) out.knots = String(p.knots);
    if (p.spark_mode) out.spark_mode = p.spark_mode;
    if ('spark_tau' in p) out.spark_tau = p.spark_tau;
    if ('spark_warmup' in p) out.spark_warmup = p.spark_warmup;
    if ('spark_min_rows' in p) out.spark_min_rows = p.spark_min_rows;
    if (p.spark_reblock_reuse) out.spark_reblock_reuse = p.spark_reblock_reuse;
    if (p.ref_cache) out.ref_cache = p.ref_cache;
    if (p.step_cache) out.step_cache = p.step_cache;
    if (p.spectral) out.spectral = p.spectral;
    if (p.window_mode) out.window_mode = p.window_mode;
    if (p.latent_upscaler != null) out.latent_upscaler = p.latent_upscaler;
    if (p.latent_upscaler_mode) out.latent_upscaler_mode = p.latent_upscaler_mode;
    if (p.latent_upscaler_scale != null) out.latent_upscaler_scale = Number(p.latent_upscaler_scale) || 2;
    if (p.latent_upscaler_denoise != null) out.latent_upscaler_denoise = Number(p.latent_upscaler_denoise);
    if (p.mp && !out.mp) out.mp = String(p.mp);
    if (kind === 'video' && p.dwd_adapter != null) out.dwd_adapter = p.dwd_adapter;
    if (kind === 'swap' && p.swap_engine) out.swap_engine = p.swap_engine;
    if (kind === 'swap' && p.pins != null && !state.swap.pins) out.pins = String(p.pins);
    if (kind === 'swap' && p.keyframe_until != null) out.keyframe_until = Number(p.keyframe_until);
  } else if (kind === 'image') {
    if (p.megapixels && !out.megapixels) out.megapixels = String(p.megapixels);
    if (p.steps != null) out.steps = Math.round(Number(p.steps) || 0);
    if (p.cfg != null) out.cfg = Number(p.cfg) || 1.0;
    if (p.sampler) out.sampler = p.sampler;
  }
  const latMounted = kind !== 'image' && sl?.upscale?.latent && sl.upscale.latent !== 'off';
  const pixMounted = !!(sl?.upscale?.pixel && sl.upscale.pixel !== 'off');
  if (bp) {
    if (latMounted) out.latent_upscaler = bp.latent ? sl.upscale.latent : 'off';
    if (pixMounted) out.upscaler = bp.pixel ? sl.upscale.pixel : 'off';
  }
  const wantRole = kind === 'video' ? _pqInferVideoOverlayRole(out) : (p.prefer_role || '');
  if (kind === 'video') {
    const ckLow = String(out.checkpoint || '').toLowerCase();
    if ((wantRole === 'ref2va' && ckLow.includes('fl2va') && !ckLow.includes('ref2va'))
      || (wantRole === 'fl2va' && ckLow.includes('ref2va') && !ckLow.includes('fl2va'))) out.checkpoint = 'auto';
  }
  if (p.lora != null) out.lora = _pqResolvePresetLora(p.lora, wantRole);
  return out;
}

function _pqSharedV0521Fields(pfx, isPro) {
  return {
    guidance: isPro ? (document.getElementById(pfx + 'Guidance')?.value?.trim() || '') : '',
    slg: isPro ? (document.getElementById(pfx + 'Slg')?.value?.trim() || '') : '',
    refiner_residency: isPro ? (document.getElementById(pfx + 'RefinerRes')?.value || 'auto') : 'auto',
    metadata_mode: isPro ? (document.getElementById(pfx + 'MetaMode')?.value || 'embed') : 'embed',
  };
}

function _pqBuildSwapPayload(forSubmit = false) {
  const isPro = mode === 'pro';
  const clipDur = state.swap.durMode === 'preview_5s' ? 5.0 : (state.swap.vidMeta?.duration || 15.0);
  const isRemake = state.swap.engine === 'viggle_swap' || state.swap.engine === 'viggle_edit';
  const body = {
    swap_engine: state.swap.engine || 'ref2va',
    checkpoint: isPro ? document.getElementById('psCkpt').value : 'auto',
    lora: isRemake ? 'none' : state.swap.lora,
    lora_strength: state.swap.loraStr,
    extra_loras: (isPro && !isRemake) ? _serializeExtraLoras('swap') : [],
    dit_quant: isPro ? (document.getElementById('psDitQuant')?.value || 'auto') : 'auto',
    attn_quant: isPro ? (document.getElementById('psAttnQuant')?.value || 'auto') : 'auto',
    vae_dec_quant: isPro ? (document.getElementById('psVaeDec')?.value || 'int8') : 'int8',
    text_encoder: isPro ? document.getElementById('psTextEnc').value : '',
    ref_tokens: (!isRemake && isPro) ? document.getElementById('psRefTokens').value : 'full',
    use_codecopsd: !isRemake && isPro && document.getElementById('psRefTokens').value === 'codec',
    ref_cache: isPro ? (document.getElementById('psRefCache')?.value || 'off') : 'off',
    spectral: isPro ? (document.getElementById('psSpectral')?.value || state.swap.spectral || 'off') : 'off',
    pins: isRemake ? (state.swap.pins || '') : '',
    keyframe_until: isRemake ? (state.swap.keyframeUntil ?? 0.9) : 0.9,
    ref_mask: isPro ? state.swap.maskPath : '',
    role_image: state.swap.rolePath || (forSubmit ? '' : (state.swap.refmods.length ? '' : '<role_image>')),
    extra_ref_images: state.swap.extraRefs.map(x => isRemake ? x.path : _formatRefWithModifiers(x)),
    extra_ref_roles: resolveSwapExtraRoles(state.swap.extraRefs),
    swap_scene_note: String(state.swap.sceneNote || ''),
    refmods: _normalizeRefmodItems(state.swap.refmods),
    guide_video: state.swap.vidPath || (forSubmit ? '' : '<guide_video>'),
    role_desc: state.swap.roleDesc,
    target_desc: state.swap.target,
    custom_prompt: state.swap.customPrompt || '',
    char_type: state.swap.charType,
    prompt_style: isPro ? document.getElementById('pSwapStyle').value : 'concise',
    is_turnaround: state.swap.isTurnaround,
    keep_bg: isPro ? document.getElementById('psKeepBg').checked : true,
    // viggle_edit uses pins/keyframes rather than blur preprocessing
    blur_mode: state.swap.engine === 'viggle_edit' ? 'none' : (state.swap.blurMode || 'none'),
    guide_mp: isPro ? document.getElementById('psGuideMp').value : 'auto',
    duration_mode: state.swap.durMode,
    start_sec: state.swap.startSec,
    aspect: state.swap.aspect,
    mp: state.swap.mp,
    size: state.swap.aspect === 'custom' ? getActiveCanvasSize('swap') : 'auto',
    steps: isPro ? Math.round(numOr(document.getElementById('psSteps').value, 0)) : 0,
    spark_mode: isPro ? (document.getElementById('psSpark')?.value || 'auto') : 'auto',
    spark_reblock_reuse: isPro ? (state.swap.sparkReblockReuse || document.getElementById('psSparkReblockReuse')?.value || 'on') : 'on',
    window_mode: isPro ? (document.getElementById('psWinMode')?.value || 'auto') : 'auto',
    window_frames: isPro ? Math.round(numOr(document.getElementById('psWinF')?.value, 141)) : 141,
    window_overlap: isPro ? Math.round(numOr(document.getElementById('psWinO')?.value, 39)) : 39,
    window_blend: isPro ? (document.getElementById('psWinBlend')?.value || 'auto') : 'auto',
    audio_mode: isPro ? document.getElementById('psAudio').value : 'auto',
    crf: isPro ? Math.round(numOr(document.getElementById('psCrf').value, 16)) : 16,
    pix_fmt: isPro ? document.getElementById('psPixFmt').value : 'yuv420p',
    cuda_graph: isPro ? document.getElementById('psCudaGraph').value : 'auto',
    seed: isPro ? Math.round(numOr(document.getElementById('psSeed').value, -1)) : -1,
    out_name: state.swap.outName || '',
    batch_count: Number(state.swap.batchCount) || 1,
    batch_seed_mode: state.swap.batchSeedMode || 'random',
    ..._pqSharedUpscaleFields(state.swap),
    ..._pqSharedLatentUpscaleFields(state.swap),
    controlnet: isPro ? (state.swap.controlnet || 'off') : 'off',
    control_media: isPro ? (state.swap.controlMedia || '') : '',
    controlnet_strength: numOr(state.swap.controlStrength, 1.0),
    controlnet_start: numOr(state.swap.controlStart, 0.0),
    controlnet_end: numOr(state.swap.controlEnd, 1.0),
    dials: isPro ? _serializeDials('swap') : [],
    ..._pqSharedV0521Fields('ps', isPro),
    extra_args: isPro ? document.getElementById('psExtra').value : '',
    expert_override: isPro && expertOverride
  };
  if (!forSubmit) body.clip_duration = clipDur;
  return _pqOverlayBeginnerPreset('swap', body);
}

export function buildSwapPayload(forSubmit = false) {
  return _pqBuildSwapPayload(forSubmit);
}

function _pqBuildUpscalePayload() {
  const isPro = mode === 'pro';
  return {
    input_path: state.upscale.inputPath || '',
    upscaler: state.upscale.upscaler || 'relayvsr',
    scale: Number(state.upscale.scale) || 2,
    quant: state.upscale.quant || 'int8',
    detail: Number.isFinite(Number(state.upscale.detail)) ? Number(state.upscale.detail) : 1.0,
    interval: Math.round(numOr(state.upscale.interval, 15)),
    color_fix: state.upscale.colorFix || 'lab',
    batch_size: Math.round(numOr(state.upscale.batchSize, 0)),
    overlap: Math.round(numOr(state.upscale.overlap, 2)),
    tile: Math.round(numOr(state.upscale.tile, 0)),
    tile_overlap: Math.round(numOr(state.upscale.tileOverlap, 64)),
    noise: Math.max(0, Math.min(2, numOr(state.upscale.noise, 1.0))),
    crf: isPro ? Math.round(numOr(document.getElementById('puCrf')?.value, 16)) : 16,
    pix_fmt: isPro ? (document.getElementById('puPixFmt')?.value || 'yuv420p') : 'yuv420p',
    seed: isPro ? Math.round(numOr(document.getElementById('puSeed')?.value, -1)) : -1,
    out_name: state.upscale.outName || '',
    batch_count: Number(state.upscale.batchCount) || 1,
    batch_seed_mode: state.upscale.batchSeedMode || 'random',
    extra_args: isPro ? (document.getElementById('puExtra')?.value || '') : ''
  };
}

function _pqBuildVideoPayload(forSubmit = false) {
  const isPro = mode === 'pro';
  const vsub = state.video.submode || 'standard';
  const isShotsRefmod = vsub === 'shots' && state.video.shotsMode === 'refmod';
  const isShotsFrames = vsub === 'shots' && !isShotsRefmod;
  const carrySampling = isPro || !!activeRecipeId || state.video.proCustomized;
  const dwdVal = carrySampling ? (document.getElementById('pvDwd')?.value || '') : '';
  const ckptVal = isPro ? (document.getElementById('pvCkpt')?.value || 'auto') : (dwdVal ? (document.getElementById('pvCkpt')?.value || 'auto') : 'auto');
  const rawExtAt = isPro ? String(state.video.extendAt ?? '').trim() : '';
  const parsedExtAt = rawExtAt !== '' ? Number(rawExtAt) : NaN;
  const cleanShots = vsub === 'shots'
    ? (state.video.shots || []).map(sh => {
        const copy = { prompt: String(sh.prompt || ''), seconds: Number(sh.seconds) || 5, chain: sh.chain !== false };
        if (sh.frames != null && String(sh.frames).trim() !== '') copy.frames = Math.round(Number(sh.frames));
        if (sh.seed != null && String(sh.seed).trim() !== '') copy.seed = Math.round(Number(sh.seed));
        if (sh.cfg != null && String(sh.cfg).trim() !== '') copy.cfg = Number(sh.cfg);
        if (String(sh.prompt_neg || '').trim()) copy.prompt_neg = String(sh.prompt_neg);
        if (sh.lora) copy.lora = String(sh.lora);
        if (sh.sampler) copy.sampler = String(sh.sampler);
        if (sh.steps != null && String(sh.steps).trim() !== '') copy.steps = Math.round(Number(sh.steps));
        if (sh.knots) copy.knots = String(sh.knots);
        if (sh.shift) copy.shift = String(sh.shift);
        if (Array.isArray(sh.ref) && sh.ref.length) copy.ref = [...sh.ref];
        else if (typeof sh.ref === 'string' && sh.ref.trim()) copy.ref = sh.ref.trim();
        if (isShotsRefmod) {
          if (Array.isArray(sh.refmod) && sh.refmod.length) copy.refmod = [...sh.refmod];
          else if (typeof sh.refmod === 'string' && sh.refmod.trim()) copy.refmod = sh.refmod.trim();
        } else {
          if (sh.first_frame) copy.first_frame = sh.first_frame;
          if (sh.last_frame) copy.last_frame = sh.last_frame;
        }
        return copy;
      })
    : [];
  return _pqOverlayBeginnerPreset('video', {
    checkpoint: ckptVal,
    lora: state.video.lora, lora_strength: state.video.loraStr,
    lora_mode: isPro ? document.getElementById('pvLoraMode').value : 'auto',
    lora2: isPro ? document.getElementById('pvLora2').value : '',
    lora2_strength: isPro ? Math.max(0, Math.min(2, numOr(document.getElementById('pvLora2Str').value, 0.8))) : 0.8,
    extra_loras: isPro ? _serializeExtraLoras('video') : [],
    dwd_adapter: dwdVal,
    text_encoder: isPro ? document.getElementById('pvTextEnc').value : '',
    dit_quant: isPro ? document.getElementById('pvDitQuant').value : 'auto',
    attn_quant: isPro ? document.getElementById('pvAttnQuant').value : 'auto',
    vae_enc_quant: isPro ? document.getElementById('pvVaeEnc').value : 'auto',
    vae_dec_quant: isPro ? document.getElementById('pvVaeDec').value : 'auto',
    cuda_graph: isPro ? document.getElementById('pvCudaGraph').value : 'auto',
    ref_vlm_drop: isPro ? document.getElementById('pvRefVlmDrop').value : 'auto',
    ref_cache: isPro ? (document.getElementById('pvRefCache')?.value || 'off') : 'off',
    crf: isPro ? Math.round(numOr(document.getElementById('pvCrf').value, 16)) : 16,
    pix_fmt: isPro ? document.getElementById('pvPixFmt').value : 'yuv420p',
    prompt: vsub === 'shots' ? '' : state.video.prompt,
    prompt_neg: carrySampling ? (document.getElementById('pvNeg')?.value || '') : '',
    keep_raw_prompt: isPro ? document.getElementById('pvKeepRaw').checked : false,
    video_submode: vsub,
    ref_image: vsub === 'standard' ? state.video.singlePath : '',
    ref_items: vsub === 'multiref'
      ? state.video.multiItems.map(x => _formatRefWithModifiers(x))
      : (vsub === 'shots' ? (state.video.shotsRefs || []).map(x => _formatRefWithModifiers(x)) : []),
    first_frame: (vsub === 'fl2va' || vsub === 'multiref' || isShotsFrames) ? (state.video.firstPath || '') : '',
    last_frame: (vsub === 'fl2va' || vsub === 'multiref' || isShotsFrames) ? (state.video.lastPath || '') : '',
    audio_file: state.video.audioMode === 'custom_file' ? state.video.audioPath : '',
    canvas_path: vsub === 'inpaint' ? state.video.canvasPath : '',
    mask_path: vsub === 'inpaint' ? state.video.maskPath : '',
    dub_video: vsub === 'dub' ? (state.video.dubPath || (forSubmit ? '' : '<dub_video>')) : '',
    extend_clip: vsub === 'extend' ? (state.video.extendPath || (forSubmit ? '' : '<extend_clip>')) : '',
    extend_frames: vsub === 'extend' ? Math.max(0, Math.round(numOr(state.video.extendFrames, 0))) : 0,
    extend_at: (vsub === 'extend' && Number.isFinite(parsedExtAt)) ? Math.round(parsedExtAt) : null,
    extend_no_audio: vsub === 'extend' ? !!state.video.extendNoAudio : false,
    extend_soft: vsub === 'extend' ? !!state.video.extendSoft : false,
    mask_invert: vsub === 'inpaint' ? !!state.video.maskInvert : false,
    mask_grow: vsub === 'inpaint' ? Math.round(numOr(state.video.maskGrow, 0)) : 0,
    mask_feather: vsub === 'inpaint' ? Math.round(numOr(state.video.maskFeather, 0)) : 0,
    denoise: vsub === 'inpaint' ? (Number(state.video.denoise) || 0.85) : 0.85,
    diff_diffusion: vsub === 'inpaint' ? (state.video.diffDiffusion || 'auto') : 'auto',
    facefix: vsub === 'inpaint' ? !!state.video.facefix : false,
    refmods: (vsub !== 'dub' && (vsub !== 'shots' || isShotsRefmod)) ? _normalizeRefmodItems(state.video.refmods) : [],
    shots: cleanShots,
    shots_follow_first: state.video.shotsFollowFirst !== false,
    shots_split_export: !!state.video.shotsSplitExport,
    aspect: state.video.aspect,
    mp: state.video.mp,
    size: state.video.aspect === 'custom' ? getActiveCanvasSize('video') : '',
    seconds: state.video.seconds,
    sampler: carrySampling ? document.getElementById('pvSampler').value : 'auto',
    steps: carrySampling ? Math.round(numOr(document.getElementById('pvSteps').value, 0)) : 0,
    cfg: carrySampling ? (Number(document.getElementById('pvCfg').value) || 1.0) : 1.0,
    shift: carrySampling ? document.getElementById('pvShift').value.trim() : '',
    knots: carrySampling ? document.getElementById('pvKnots').value.trim() : '',
    spark_mode: carrySampling ? document.getElementById('pvSpark').value : 'auto',
    spark_reblock_reuse: isPro ? (state.video.sparkReblockReuse || document.getElementById('pvSparkReblockReuse')?.value || 'on') : 'on',
    spark_tau: carrySampling && document.getElementById('pvTau').value ? Number(document.getElementById('pvTau').value) : null,
    spark_warmup: carrySampling && document.getElementById('pvWarm').value ? Number(document.getElementById('pvWarm').value) : null,
    spark_min_rows: carrySampling && document.getElementById('pvMinRows').value ? Number(document.getElementById('pvMinRows').value) : null,
    step_cache: carrySampling ? document.getElementById('pvStepCache').value : 'off',
    spectral: carrySampling ? (document.getElementById('pvSpectral')?.value || state.video.spectral || 'off') : 'off',
    window_mode: isPro ? document.getElementById('pvWinMode').value : (dwdVal ? 'off' : 'auto'),
    window_frames: isPro ? Math.round(numOr(document.getElementById('pvWinF').value, 141)) : 141,
    window_overlap: isPro ? Math.round(numOr(document.getElementById('pvWinO').value, 39)) : 39,
    window_blend: isPro ? document.getElementById('pvWinBlend').value : 'auto',
    window_rope: isPro ? document.getElementById('pvWinRope').value : 'local',
    audio_mode: state.video.audioMode,
    seed: isPro ? Math.round(numOr(document.getElementById('pvSeed').value, -1)) : -1,
    out_name: state.video.outName || '',
    batch_count: Number(state.video.batchCount) || 1,
    batch_seed_mode: state.video.batchSeedMode || 'random',
    ..._pqSharedUpscaleFields(state.video),
    ..._pqSharedLatentUpscaleFields(state.video),
    controlnet: isPro ? (state.video.controlnet || 'off') : 'off',
    control_media: isPro ? (state.video.controlMedia || '') : '',
    controlnet_strength: numOr(state.video.controlStrength, 1.0),
    controlnet_start: numOr(state.video.controlStart, 0.0),
    controlnet_end: numOr(state.video.controlEnd, 1.0),
    dials: isPro ? _serializeDials('video') : [],
    ..._pqSharedV0521Fields('pv', isPro),
    extra_args: isPro ? document.getElementById('pvExtra').value : '',
    expert_override: isPro && expertOverride
  });
}

export function buildVideoPayload(forSubmit = false) {
  return _pqBuildVideoPayload(forSubmit);
}

function _pqBuildImagePayload() {
  const isPro = mode === 'pro';
  const imgSub = state.image.submode || 'standard';
  const isImgInpaint = imgSub === 'inpaint';
  return _pqOverlayBeginnerPreset('image', {
    image_submode: imgSub,
    checkpoint: isPro ? document.getElementById('piCkpt').value : 'auto',
    lora: state.image.lora, lora_strength: state.image.loraStr,
    extra_loras: isPro ? _serializeExtraLoras('image') : [],
    image_vae: isPro ? document.getElementById('piImgVae').value : 'auto',
    text_encoder: isPro ? document.getElementById('piTextEnc').value : '',
    prompt: state.image.prompt,
    keep_raw_prompt: isPro ? document.getElementById('piKeepRaw').checked : false,
    aspect: state.image.aspect,
    megapixels: state.image.mp,
    size: state.image.aspect === 'custom' ? getActiveCanvasSize('image') : '',
    ref_images: state.image.refs.map(x => _formatRefWithModifiers(x)),
    canvas_path: isImgInpaint ? state.image.canvasPath : '',
    mask_path: isImgInpaint ? state.image.maskPath : '',
    mask_invert: isImgInpaint ? !!state.image.maskInvert : false,
    mask_grow: isImgInpaint ? (Number(state.image.maskGrow) || 0) : 0,
    mask_feather: isImgInpaint ? (Number(state.image.maskFeather) || 0) : 0,
    denoise: isImgInpaint ? (Number(state.image.denoise) || 0.75) : 0.75,
    diff_diffusion: isImgInpaint ? (state.image.diffDiffusion || 'auto') : 'auto',
    facefix: isImgInpaint ? !!state.image.facefix : false,
    refmods: _normalizeRefmodItems(state.image.refmods),
    steps: isPro ? Math.round(numOr(document.getElementById('piSteps').value, 0)) : 0,
    cfg: isPro ? (Number(document.getElementById('piCfg').value) || 1.0) : 1.0,
    seed: isPro ? Math.round(numOr(document.getElementById('piSeed').value, -1)) : -1,
    out_name: state.image.outName || '',
    batch_count: Number(state.image.batchCount) || 1,
    batch_seed_mode: state.image.batchSeedMode || 'random',
    ..._pqSharedUpscaleFields(state.image),
    color_match: state.image.colorMatch || 'off',
    dials: isPro ? _serializeDials('image') : [],
    ..._pqSharedV0521Fields('pi', isPro),
    extra_args: isPro ? document.getElementById('piExtra').value : '',
    expert_override: isPro && expertOverride
  });
}

function _pqValidateSwap() {
  if ((!state.swap.rolePath && !(state.swap.refmods || []).length) || !state.swap.vidPath) {
    return state.swap.engine === 'viggle_edit' ? '请先上传编辑参考图和待编辑原视频' : '请先上传角色参考图和原动作视频';
  }
  if (state.swap.engine === 'viggle_edit' && !state.swap.customPrompt.trim()) return '请输入视频编辑指令';
  return '';
}

function _pqValidateUpscale() {
  return !state.upscale.inputPath ? '请先选择或拖入要超分的视频或图片文件' : '';
}

function _pqValidateVideo() {
  const vsub = state.video.submode || 'standard';
  if (vsub === 'fl2va' && !state.video.firstPath && !state.video.lastPath) return '首尾帧模式请至少上传起始首帧或结束尾帧图';
  if (vsub === 'multiref') {
    if (mode === 'beginner' && !(state.video.multiItems || []).some(x => x.media_type === 'image' || !x.media_type)) return '已开启多图锁脸插件，请先上传至少 1 张人物参考图';
    if (!(state.video.multiItems || []).length && !(state.video.refmods || []).length && !state.video.firstPath && !state.video.lastPath) return '多参合拍模式请先添加至少 1 个参考素材、RefMod 或首尾帧';
  }
  if (vsub === 'inpaint') {
    if (!state.video.canvasPath) return '局部重绘模式请先上传原视频底板 (--canvas)';
    if (state.video.facefix && !state.video.maskPath) return '开启局部精修 (--facefix) 请同时上传黑白遮罩 (--mask)';
  }
  if (vsub === 'extend' && !state.video.extendPath) return '视频续写模式请先上传前续视频片段 (--extend)';
  if (vsub === 'dub' && !state.video.dubPath) return '无损配音模式请先上传待配音原视频 (--dub)';
  if (vsub === 'shots') {
    if (!(state.video.shots || []).some(s => (s.prompt || '').trim())) return '请至少填写第 1 镜的分镜提示词';
  } else if (!state.video.prompt.trim()) {
    return '请先输入画面与声音描述';
  }
  return '';
}

function _pqValidateImage() {
  if (state.image.submode === 'inpaint') {
    if (!state.image.canvasPath) return '局部重绘模式请先上传待修改底图 (--canvas)';
    if (state.image.facefix && !state.image.maskPath) return '开启 --facefix 局部精修请先上传黑白遮罩 (--mask)';
  }
  if (!(state.image.submode === 'inpaint' && state.image.facefix) && !state.image.prompt.trim()) return '请先输入生图提示词';
  return '';
}

export const FRONTEND_TASK_REGISTRY = Object.freeze({
  swap: {
    kind: 'swap',
    mediaKind: 'video',
    endpoint: '/api/generate/swap',
    defaultStep: DEFAULT_STEP.swap || 'ps-2',
    buildPayload: _pqBuildSwapPayload,
    validateSubmit: _pqValidateSwap,
  },
  video: {
    kind: 'video',
    mediaKind: 'video',
    endpoint: '/api/generate/video',
    defaultStep: DEFAULT_STEP.video || 'pv-2',
    buildPayload: _pqBuildVideoPayload,
    validateSubmit: _pqValidateVideo,
  },
  image: {
    kind: 'image',
    mediaKind: 'image',
    endpoint: '/api/generate/image',
    defaultStep: DEFAULT_STEP.image || 'pi-2',
    buildPayload: _pqBuildImagePayload,
    validateSubmit: _pqValidateImage,
  },
  upscale: {
    kind: 'upscale',
    mediaKind: 'media',
    endpoint: '/api/generate/upscale',
    defaultStep: DEFAULT_STEP.upscale || 'pu-1',
    buildPayload: _pqBuildUpscalePayload,
    validateSubmit: _pqValidateUpscale,
  },
});

export function buildTaskPayload(forSubmit = false) {
  const entry = FRONTEND_TASK_REGISTRY[task] || FRONTEND_TASK_REGISTRY.image;
  return entry.buildPayload(forSubmit);
}

export function renderModelReadiness(result) {
  modelReadiness = result;
  const ready = Boolean(result?.ready);
  const reasons = result?.reasons || [];
  for (const prefix of ['b', 'p']) {
    const panel = document.getElementById(prefix + 'ModelReadiness');
    if (!panel) continue;
    panel.classList.toggle('is-blocked', reasons.length > 0);
    const message = panel.querySelector('span');
    if (message) message.textContent = ready ? '当前模式模型已就绪' : (reasons.join('；') || '正在检查当前模式的模型…');
    panel.querySelector('button')?.classList.toggle('hidden', ready || !reasons.length);
    for (const id of [prefix + 'Cta', prefix + 'QueueAdd']) {
      const button = document.getElementById(id);
      if (button) button.disabled = !ready;
    }
  }
}

export function openModelReadinessDetails() {
  openModal('modelsModal');
  const fold = document.getElementById('mgrDetailsFold');
  if (fold) fold.open = true;
}

export function schedulePreview(immediate = false) {
  updateStepSummaries();
  if (_workspacePrefsReady) saveWorkspacePrefs();
  if (appStatus) {
    const p = buildTaskPayload(false);
    const key = JSON.stringify([task, appStatus.config?.models_dir, p.swap_engine, p.video_submode,
      p.image_submode, p.checkpoint, p.lora, p.lora2, p.extra_loras, p.text_encoder, p.image_vae, p.upscaler]);
    if (key !== readinessKey) {
      readinessKey = key;
      renderModelReadiness(null);
    }
  }
  ++previewSeq;
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runLivePreview, immediate ? 15 : 130);
}

export function updateCli() {
  schedulePreview();
}

function _pqPatchExtraLoras(kind, patch) {
  if (Array.isArray(patch.extra_loras)) {
    state[kind].extraLoras = patch.extra_loras.map(x => ({ ...x }));
    renderExtraLoras(kind);
  }
  if (patch.extra_lora_mode != null && Array.isArray(state[kind].extraLoras)) {
    state[kind].extraLoras.forEach(x => { if (x.mode === 'fold' || x.mode === 'auto') x.mode = patch.extra_lora_mode; });
    renderExtraLoras(kind);
  }
}

function _pqPatchChainedUpscaler(kind, patch, withInterval = true) {
  if (patch.upscaler != null) syncChainedUpscale(kind, 'upscaler', patch.upscaler);
  if (patch.upscaler_scale != null) syncChainedUpscale(kind, 'scale', patch.upscaler_scale);
  if (patch.upscaler_quant != null) syncChainedUpscale(kind, 'quant', patch.upscaler_quant);
  if (patch.upscaler_detail != null) syncChainedUpscale(kind, 'detail', patch.upscaler_detail);
  if (withInterval && patch.upscaler_interval != null) syncChainedUpscale(kind, 'interval', patch.upscaler_interval);
  if (patch.upscaler_color_fix != null) syncChainedUpscale(kind, 'colorFix', patch.upscaler_color_fix);
  if (patch.upscaler_tile != null) syncChainedUpscale(kind, 'tile', patch.upscaler_tile);
}

function _pqPatchLatentUpscaler(kind, px, patch) {
  if (patch.latent_upscaler != null) syncLatentUpscale(kind, 'latentUpscaler', patch.latent_upscaler);
  if (patch.latent_upscaler_mode != null) { _pqSetVal(px + 'LuMode', patch.latent_upscaler_mode); syncLatentUpscale(kind, 'mode', patch.latent_upscaler_mode); }
  if (patch.latent_upscaler_s1 != null) { _pqSetVal(px + 'LuS1', patch.latent_upscaler_s1 || ''); syncLatentUpscale(kind, 's1', patch.latent_upscaler_s1); }
  if (patch.latent_upscaler_s2 != null) { _pqSetVal(px + 'LuS2', patch.latent_upscaler_s2 || ''); syncLatentUpscale(kind, 's2', patch.latent_upscaler_s2); }
  if ('latent_upscaler_split_sigma' in patch) { _pqSetVal(px + 'LuSplitSigma', patch.latent_upscaler_split_sigma ?? ''); syncLatentUpscale(kind, 'splitSigma', patch.latent_upscaler_split_sigma ?? ''); }
  if (patch.latent_upscaler_denoise != null) { _pqSetVal(px + 'LuDenoise', patch.latent_upscaler_denoise); syncLatentUpscale(kind, 'denoise', patch.latent_upscaler_denoise); }
  if (patch.latent_upscaler_size != null) { _pqSetVal(px + 'LuSize', patch.latent_upscaler_size); syncLatentUpscale(kind, 'size', patch.latent_upscaler_size); }
  if (patch.latent_upscaler_scale != null) { _pqSetVal(px + 'LuScaleSel', String(patch.latent_upscaler_scale)); syncLatentUpscale(kind, 'scaleSel', patch.latent_upscaler_scale); }
  if (patch.latent_upscaler_steps != null) { _pqSetVal(px + 'LuSteps', String(patch.latent_upscaler_steps)); syncLatentUpscale(kind, 'steps', patch.latent_upscaler_steps); }
}

function _pqPatchV0521Fields(px, patch) {
  if (patch.guidance != null) {
    const g = String(patch.guidance).trim();
    _pqSetVal(px + 'Guidance', (g.toLowerCase() === 'off' || g.toLowerCase() === 'none') ? '' : g);
    if (px === 'pv') state.video.proCustomized = true;
  }
  if (patch.slg != null) {
    const s = String(patch.slg).trim();
    _pqSetVal(px + 'Slg', (s.toLowerCase() === 'off' || s.toLowerCase() === 'none') ? '' : s);
    if (px === 'pv') state.video.proCustomized = true;
  }
  if (patch.refiner_residency != null) _pqSetVal(px + 'RefinerRes', String(patch.refiner_residency || 'auto'));
  if (patch.metadata_mode != null) _pqSetVal(px + 'MetaMode', String(patch.metadata_mode || 'embed'));
}

export async function applyFixPatch(patch) {
  if (!patch || typeof patch !== 'object') return;
  if (patch.recipe_id) {
    applyRecipe(patch.recipe_id, { preserveCanvas: true });
    return;
  }
  if (task === 'upscale') {
    if (patch.upscaler != null) syncUpscaleField('upscaler', patch.upscaler);
    if (patch.scale != null || patch.upscaler_scale != null) syncUpscaleField('scale', patch.scale ?? patch.upscaler_scale);
    if (patch.quant != null || patch.upscaler_quant != null) syncUpscaleField('quant', patch.quant ?? patch.upscaler_quant);
    if (patch.tile != null || patch.upscaler_tile != null) syncUpscaleField('tile', patch.tile ?? patch.upscaler_tile);
    if (patch.tile_overlap != null) syncUpscaleField('tileOverlap', patch.tile_overlap);
    if (patch.overlap != null) syncUpscaleField('overlap', patch.overlap);
    if (patch.batch_size != null) syncUpscaleField('batchSize', patch.batch_size);
    if (patch.noise != null) syncUpscaleField('noise', patch.noise);
    if (patch.detail != null) syncUpscaleField('detail', patch.detail);
    if (patch.interval != null) syncUpscaleField('interval', patch.interval);
    if (patch.color_fix != null) syncUpscaleField('colorFix', patch.color_fix);
    if (patch.extra_args != null) _pqSetVal('puExtra', patch.extra_args);
  } else if (task === 'video') {
    [
      ['checkpoint', 'pvCkpt'], ['dit_quant', 'pvDitQuant'], ['attn_quant', 'pvAttnQuant'],
      ['vae_enc_quant', 'pvVaeEnc'], ['vae_dec_quant', 'pvVaeDec'], ['ref_cache', 'pvRefCache'],
      ['lora_mode', 'pvLoraMode'], ['lora2', 'pvLora2'], ['dwd_adapter', 'pvDwd'],
    ].forEach(([k, id]) => { if (patch[k] != null) _pqSetVal(id, patch[k]); });
    _pqPatchExtraLoras('video', patch);
    refreshCompatibilitySelects();
    if (patch.lora != null) syncVidField('lora', patch.lora, { skipAlign: true });
    [
      ['sampler', 'pvSampler'], ['steps', 'pvSteps'], ['knots', 'pvKnots'],
      ['shift', 'pvShift'], ['step_cache', 'pvStepCache'], ['spectral', 'pvSpectral'], ['spark_mode', 'pvSpark'],
    ].forEach(([k, id]) => { if (patch[k] != null) { _pqSetVal(id, patch[k]); state.video.proCustomized = true; } });
    if (patch.spectral != null) state.video.spectral = String(patch.spectral);
    if (patch.cfg != null) {
      _pqSetVal('pvCfg', patch.cfg);
      document.getElementById('pvNegWrap').classList.toggle('hidden', Number(patch.cfg) <= 1);
      state.video.proCustomized = true;
    }
    if ('spark_tau' in patch) _pqSetVal('pvTau', patch.spark_tau ?? '');
    if ('spark_warmup' in patch) _pqSetVal('pvWarm', patch.spark_warmup ?? '');
    if ('spark_min_rows' in patch) _pqSetVal('pvMinRows', patch.spark_min_rows ?? '');
    if (patch.window_mode != null) {
      _pqSetVal('pvWinMode', patch.window_mode);
      document.getElementById('pvWinManualRow').classList.toggle('hidden', patch.window_mode !== 'manual');
    }
    if (patch.window_frames != null) _pqSetVal('pvWinF', patch.window_frames);
    if (patch.window_overlap != null) _pqSetVal('pvWinO', patch.window_overlap);
    if (patch.window_blend != null) _pqSetVal('pvWinBlend', patch.window_blend);
    if (patch.denoise != null) syncInpaintField('video', 'denoise', patch.denoise);
    if (patch.aspect != null) syncVidField('aspect', patch.aspect);
    if (patch.size != null) {
      const pair = _parseSizePairJs(patch.size, 2560);
      if (pair) { state.video.customW = pair[0]; state.video.customH = pair[1]; syncVidField('aspect', 'custom'); }
    }
    if (patch.mp != null) syncVidField('mp', patch.mp);
    if (patch.seconds != null) {
      const s = String(patch.seconds);
      if (['2.5', '3', '5', '10', '15', '20', '30', '45', '60', '90', '120'].includes(s)) onVidDurPreset('p', s);
      else { onVidDurPreset('p', 'custom'); syncVidField('seconds', patch.seconds, { keepCustom: true }); }
    }
    if (patch.audio_mode != null) syncVidField('audio', patch.audio_mode);
    if (patch.video_submode != null) setVidSubmode(patch.video_submode);
    if (patch.extend_soft != null) syncExtendField('soft', !!patch.extend_soft);
    if (patch.extend_frames != null) syncExtendField('frames', patch.extend_frames);
    if ('extend_at' in patch) syncExtendField('at', patch.extend_at ?? '');
    if (patch.extend_no_audio != null) syncExtendField('noAudio', !!patch.extend_no_audio);
    if (patch.dub_video === '') clearVidDub();
    if (patch.extend_clip === '') clearVidExtend();
    _pqPatchV0521Fields('pv', patch);
    _pqPatchChainedUpscaler('video', patch, true);
    _pqPatchLatentUpscaler('video', 'pv', patch);
    if (patch.controlnet != null) syncControlField('video', 'controlnet', patch.controlnet);
    if (patch.control_media != null && !patch.control_media) clearControlMedia('video');
    if (patch.controlnet_strength != null) { _pqSetVal('pvCnStr', patch.controlnet_strength); syncControlField('video', 'strength', patch.controlnet_strength); }
    if (patch.controlnet_start != null) { _pqSetVal('pvCnStart', patch.controlnet_start); syncControlField('video', 'start', patch.controlnet_start); }
    if (patch.controlnet_end != null) { _pqSetVal('pvCnEnd', patch.controlnet_end); syncControlField('video', 'end', patch.controlnet_end); }
    if (Array.isArray(patch.dials)) { state.video.dials = []; renderDialList('video'); }
    if (patch.spark_reblock_reuse != null) syncSparkReblockReuse('video', patch.spark_reblock_reuse);
    if (patch.ai_split_beats != null) await aiVideoPrompt(null, { forceBeats: Number(patch.ai_split_beats) });
    if (patch.extra_args != null) _pqSetVal('pvExtra', patch.extra_args);
    if (state.video.proCustomized && activeRecipeId) {
      activeRecipeId = '';
      renderRecipePills();
      syncBeginnerRecipeSelect();
      updateBeginnerSyncBanner();
    }
    drawSig();
  } else if (task === 'swap') {
    if (patch.swap_engine != null) setSwapEngine(patch.swap_engine, { preserveCkpt: patch.checkpoint == null, preserveMp: true, silent: true });
    [
      ['checkpoint', 'psCkpt'], ['dit_quant', 'psDitQuant'], ['attn_quant', 'psAttnQuant'],
      ['vae_dec_quant', 'psVaeDec'], ['ref_cache', 'psRefCache'],
    ].forEach(([k, id]) => { if (patch[k] != null) _pqSetVal(id, patch[k]); });
    if (patch.pins != null) syncSwapField('pins', patch.pins);
    if (patch.duration_mode != null) syncSwapField('dur', patch.duration_mode);
    if (patch.keyframe_until != null) syncSwapField('keyframeUntil', patch.keyframe_until);
    if (patch.ref_mask != null) {
      state.swap.maskPath = String(patch.ref_mask || '');
      document.getElementById('psMaskClr')?.classList.toggle('hidden', !state.swap.maskPath);
      const mBtn = document.getElementById('psMaskBtn');
      if (mBtn) mBtn.textContent = _shotBaseName(state.swap.maskPath) || '上传黑白遮罩 (可选)';
    }
    refreshCompatibilitySelects();
    if (patch.lora != null) syncSwapField('lora', patch.lora);
    _pqPatchExtraLoras('swap', patch);
    [
      ['lora_mode', 'psLoraMode'], ['lora2', 'psLora2'], ['ref_tokens', 'psRefTokens'],
      ['steps', 'psSteps'], ['cfg', 'psCfg'], ['sampler', 'psSampler'], ['knots', 'psKnots'],
      ['shift', 'psShift'], ['step_cache', 'psStepCache'], ['spectral', 'psSpectral'], ['spark_mode', 'psSpark'],
    ].forEach(([k, id]) => { if (patch[k] != null) _pqSetVal(id, patch[k]); });
    if (patch.spectral != null) state.swap.spectral = String(patch.spectral);
    if ('spark_tau' in patch) _pqSetVal('psTau', patch.spark_tau ?? '');
    if ('spark_warmup' in patch) _pqSetVal('psWarm', patch.spark_warmup ?? '');
    if ('spark_min_rows' in patch) _pqSetVal('psMinRows', patch.spark_min_rows ?? '');
    if (patch.window_mode != null) {
      _pqSetVal('psWinMode', patch.window_mode);
      document.getElementById('psWinManualRow').classList.toggle('hidden', patch.window_mode !== 'manual');
    }
    if (patch.window_frames != null) _pqSetVal('psWinF', patch.window_frames);
    if (patch.window_overlap != null) _pqSetVal('psWinO', patch.window_overlap);
    if (patch.window_blend != null) _pqSetVal('psWinBlend', patch.window_blend);
    if (patch.aspect != null) syncSwapField('aspect', patch.aspect);
    if (patch.size != null) {
      const pair = _parseSizePairJs(patch.size, 2560);
      if (pair) { state.swap.customW = pair[0]; state.swap.customH = pair[1]; syncSwapField('aspect', 'custom'); }
    }
    if (patch.mp != null) syncSwapField('mp', patch.mp);
    _pqPatchChainedUpscaler('swap', patch, true);
    _pqPatchLatentUpscaler('swap', 'ps', patch);
    if (patch.controlnet != null) syncControlField('swap', 'controlnet', patch.controlnet);
    if (patch.control_media != null && !patch.control_media) clearControlMedia('swap');
    if (Array.isArray(patch.dials)) { state.swap.dials = []; renderDialList('swap'); }
    if (patch.spark_reblock_reuse != null) syncSparkReblockReuse('swap', patch.spark_reblock_reuse);
    _pqPatchV0521Fields('ps', patch);
    if (patch.extra_args != null) _pqSetVal('psExtra', patch.extra_args);
  } else {
    if (patch.aspect != null) syncImgField('aspect', patch.aspect);
    if (patch.megapixels != null) syncImgField('mp', patch.megapixels);
    if (patch.size != null) {
      const pair = _parseSizePairJs(patch.size, 6144);
      if (pair) { state.image.customW = pair[0]; state.image.customH = pair[1]; syncImgField('aspect', 'custom'); }
    }
    if (patch.checkpoint != null) _pqSetVal('piCkpt', patch.checkpoint);
    if (patch.denoise != null) syncInpaintField('image', 'denoise', patch.denoise);
    if (patch.facefix != null) syncInpaintField('image', 'facefix', !!patch.facefix);
    if (patch.diff_diffusion != null) syncInpaintField('image', 'diffDiffusion', patch.diff_diffusion);
    refreshCompatibilitySelects();
    if (patch.lora != null) syncImgField('lora', patch.lora);
    _pqPatchExtraLoras('image', patch);
    [
      ['steps', 'piSteps'], ['cfg', 'piCfg'], ['sampler', 'piSampler'], ['knots', 'piKnots'],
      ['dit_quant', 'piDitQuant'], ['attn_quant', 'piAttnQuant'], ['vae_dec_quant', 'piVaeDec'],
    ].forEach(([k, id]) => { if (patch[k] != null) _pqSetVal(id, patch[k]); });
    updateImgEngineBadge();
    _pqPatchChainedUpscaler('image', patch, true);
    _pqPatchV0521Fields('pi', patch);
    if (patch.extra_args != null) _pqSetVal('piExtra', patch.extra_args);
  }
  if (mode === 'beginner' && state[task]?.activePreset?.params) {
    const ap = state[task].activePreset;
    ['checkpoint', 'dit_quant', 'attn_quant', 'vae_dec_quant', 'lora', 'lora2', 'mp', 'megapixels', 'latent_upscaler', 'upscaler', 'steps', 'sampler', 'knots', 'shift', 'cfg', 'spark_mode', 'spark_reblock_reuse', 'ref_cache', 'step_cache'].forEach(k => {
      if (patch[k] != null) ap.params[k] = patch[k];
    });
    if (state[task].begPlugins) {
      if (patch.latent_upscaler != null) state[task].begPlugins.latent = patch.latent_upscaler !== 'off';
      if (patch.upscaler != null) state[task].begPlugins.pixel = patch.upscaler !== 'off';
    }
    invokeAction('renderBeginnerPresetDocks');
  }
  if (!(task === 'video' && aiVidPromptFailed)) toast('已一键修复参数冲突');
  aiVidPromptFailed = false;
  schedulePreview(true);
}

export function renderConflictsAndVram(plan) {
  lastPreviewPlan = plan;
  updateAutoRecipeLabel();
  updateStepSummaries();
  const out = document.getElementById('pCliOut');
  if (out && plan.cmd_display) out.textContent = plan.cmd_display;

  // Render VRAM bar identically in Beginner & Pro
  const vp = plan.vram_plan || {};
  const bar = document.getElementById(mode === 'beginner' ? 'bOomBar' : 'pOomBar');
  const txt = document.getElementById(mode === 'beginner' ? 'bOomTxt' : 'pOomTxt');
  const pol = document.getElementById(mode === 'beginner' ? 'bOomPolicy' : 'pOomPolicy');
  const fix = document.getElementById(mode === 'beginner' ? 'bOomFix' : 'pOomFix');
  if (bar && txt) {
    bar.className = 'oom-bar' + (vp.level === 'err' ? ' err' : (vp.level === 'warn' ? ' warn' : ''));
    txt.textContent = vp.summary || '硬件就绪';
    if (pol) {
      const polText = String(vp.active_policy_summary || '').trim();
      pol.textContent = polText;
      pol.classList?.toggle('hidden', !polText);
    }
    if (fix) fix.classList.toggle('hidden', !(vp.commit_tight || vp.stream_floor_tight || (vp.level === 'warn' && vp.anti_wddm_triggered && task !== 'image')));
  }
  if (task === 'video' || task === 'swap') {
    _refreshRefineStepsHint(task, plan.latent_upscaler_meta || null);
  }

  // Render L0-L6 conflicts in BOTH Beginner & Pro boxes
  const conflicts = plan.conflicts || [];
  applyFieldHighlights(conflicts);
  enforceManualFoolproofing();
  const box = document.getElementById(mode === 'beginner' ? 'bConflictBox' : 'pConflictBox');
  const otherBox = document.getElementById(mode === 'beginner' ? 'pConflictBox' : 'bConflictBox');
  if (otherBox) otherBox.classList.add('hidden');
  if (box) {
    if (!conflicts.length) {
      box.classList.add('hidden');
      box.innerHTML = '';
    } else {
      box.classList.remove('hidden');
      box.innerHTML = conflicts.map((c, idx) => {
        const cls = c.severity === 'error' ? 'err' : (c.severity === 'warn' ? 'warn' : 'info');
        const icon = c.severity === 'error' ? '⛔' : (c.severity === 'warn' ? '⚠' : 'ℹ');
        const hasFix = c.fix_label && c.fix_patch && Object.keys(c.fix_patch).length > 0;
        return `<div class="conflict-item ${cls}">
          <div class="conflict-msg"><span class="layer-tag mono">${esc(c.layer || 'L3')}</span><span>${icon} ${esc(c.message)}</span></div>
          ${hasFix ? `<button class="btn btn-sm" onclick="applyFixPatch(lastPreviewPlan.conflicts[${idx}].fix_patch)">${esc(c.fix_label)}</button>` : ''}
        </div>`;
      }).join('');
    }
  }
}

export async function runLivePreview() {
  if (!appStatus) return;
  clearTimeout(previewTimer);
  const seq = ++previewSeq;
  try {
    const plan = await fetchWithAbort('preview-cmd', '/api/preview-cmd', {
      method: 'POST',
      body: JSON.stringify({ task, mode, params: buildTaskPayload(false) })
    });
    if (seq !== previewSeq) return;
    renderConflictsAndVram(plan);
    renderModelReadiness(plan.readiness);
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (seq === previewSeq) renderModelReadiness({ ready: false, reasons: ['模型检查暂不可用，请刷新后重试'] });
  }
}

export function openPreflightModal(plan) {
  preflightPlan = plan;
  const eff = plan.effective || {};
  const vp = plan.vram_plan || {};
  const conflicts = plan.conflicts || [];
  const hasErr = !!plan.has_errors;
  const hasFixable = conflicts.some(c => c.fix_patch && Object.keys(c.fix_patch).length > 0);

  document.getElementById('pfTitle').textContent = hasErr
    ? '⛔ 运行前最终参数检查：发现阻断冲突'
    : (plan.has_warnings ? '⚠ 运行前最终参数检查：发现风险 / 自动保护提醒' : '✅ 参数体检通过，可立即运行');
  document.getElementById('pfSub').textContent = hasErr
    ? '以下参数冲突会导致引擎报错、画质崩坏或严重降速，请先一键修复后再启动。'
    : (plan.has_warnings ? '未发现阻断性错误，但检测到性能/显存风险提示，建议一键优化或确认后继续。' : '所有 L0–L6 优先级规则与显存安全线已全部通过！');

  // Standalone upscale renders only clean upscaler chips
  const chips = task === 'upscale'
    ? [
        ...(eff.gpu_count > 1 || eff.gpu_device > 0 ? [`GPU #${eff.gpu_device}`] : []),
        `独立超分: ${eff.upscaler || 'relayvsr'}`,
        ...(eff.scale ? [`${Number(eff.scale)}×`] : []),
        ...(eff.gpu_limit > 0 ? [`GPU上限: ${eff.gpu_limit}%`] : []),
        eff.vram_budget ? `按块流式: ${eff.vram_budget}` : '全块常驻',
      ]
    : [
        ...(eff.gpu_count > 1 || eff.gpu_device > 0 ? [`GPU #${eff.gpu_device}`] : []),
        ...(eff.swap_engine === 'viggle_swap' ? ['Viggle Remake 换人 (6步)'] : (eff.swap_engine === 'viggle_edit' ? ['Viggle Remake 编辑 (6步)'] : [])),
        ...(eff.pins ? [`Pins: ${eff.pins}`] : []),
        ...(eff.attn_quant === 'fp4' ? ['Attn: FP4 (50系)'] : []),
        ...(eff.ref_cache && eff.ref_cache !== 'off' ? [`RefCache: ${eff.ref_cache}`] : []),
        `底座: ${eff.checkpoint || 'auto'}`,
        `LoRA: ${eff.lora || 'none'}`,
        ...(eff.step_desc ? [`步数: ${eff.step_desc}`] : []),
        `画布: ${eff.size || '-'} · ${eff.frames || 1}f`,
        ...(eff.video_submode === 'shots' && eff.shots_count ? [`故事板连拍: ${eff.shots_count} 镜`] : []),
        ...((eff.refmods || []).length ? [`RefMod: ${eff.refmods.length}`] : []),
        ...(eff.gpu_limit > 0 ? [`GPU上限: ${eff.gpu_limit}%`] : []),
        eff.use_window ? `分窗: ${eff.actual_windows || 2}窗 (${eff.window_frames}/${eff.window_overlap}f)` : '单次整段直出',
        eff.vram_budget ? `按块流式: ${eff.vram_budget}` : '全块常驻',
        ...(eff.upscaler && eff.upscaler !== 'off' ? [`超分: ${eff.upscaler_family === 'relayvsr' ? 'RelayVSR' : 'SeedVR2'} (串联)`] : []),
      ];
  document.getElementById('pfSnap').innerHTML = chips.map(t => `<span class="pf-chip">${esc(t)}</span>`).join('');

  const listEl = document.getElementById('pfList');
  if (!conflicts.length) {
    listEl.innerHTML = `<div class="conflict-item info"><div class="conflict-msg"><span class="layer-tag mono">OK</span><span>✅ 全部参数无冲突，已通过实时显存体检。</span></div></div>`;
  } else {
    listEl.innerHTML = conflicts.map((c, idx) => {
      const cls = c.severity === 'error' ? 'err' : (c.severity === 'warn' ? 'warn' : 'info');
      const icon = c.severity === 'error' ? '⛔' : (c.severity === 'warn' ? '⚠' : 'ℹ');
      const hasFix = c.fix_label && c.fix_patch && Object.keys(c.fix_patch).length > 0;
      return `<div class="conflict-item ${cls}">
        <div class="conflict-msg"><span class="layer-tag mono">${esc(c.layer || 'L3')}</span><span>${icon} ${esc(c.message)}</span></div>
        ${hasFix ? `<button class="btn btn-sm" onclick="preflightFixOne(${idx})">${esc(c.fix_label)}</button>` : ''}
      </div>`;
    }).join('');
  }

  const pfBar = document.getElementById('pfVramBar');
  pfBar.className = 'oom-bar' + (vp.level === 'err' ? ' err' : (vp.level === 'warn' ? ' warn' : ''));
  document.getElementById('pfVramTxt').textContent = vp.summary || '硬件就绪';
  document.getElementById('pfBtnFixAll').classList.toggle('hidden', !hasFixable);
  const btnProceed = document.getElementById('pfBtnProceed');
  btnProceed.classList.toggle('hidden', hasErr);
  btnProceed.textContent = plan.has_warnings ? '知晓风险，继续运行' : '立即开始运行';

  openModal('preflightModal');
}

export async function preflightRecheck() {
  const pre = await callApiJson('/api/preview-cmd', {
    method: 'POST',
    body: JSON.stringify({ task, mode, fresh: true, params: buildTaskPayload(false) })
  });
  renderConflictsAndVram(pre);
  openPreflightModal(pre);
}

export async function preflightFixOne(idx) {
  const patch = preflightPlan?.conflicts?.[idx]?.fix_patch;
  if (!patch) return;
  await applyFixPatch(patch);
  await preflightRecheck();
}

export async function preflightFixAll() {
  const conflicts = preflightPlan?.conflicts || [];
  let applied = 0;
  for (const c of conflicts) {
    if (c.fix_patch && Object.keys(c.fix_patch).length > 0) {
      await applyFixPatch(c.fix_patch);
      applied++;
    }
  }
  if (applied) await preflightRecheck();
}

export function confirmPreflightRun() {
  closeModal('preflightModal');
  submitGeneration(true, pendingQueueMode);
}

export async function submitGeneration(skipWarningConfirm = false, queueMode = false) {
  if (_submittingGen) return;
  if (!modelReadiness?.ready) return toast(modelReadiness?.reasons?.[0] || '正在检查当前模式的模型');
  _submittingGen = true;
  pendingQueueMode = !!queueMode;
  try {
    const entry = FRONTEND_TASK_REGISTRY[task] || FRONTEND_TASK_REGISTRY.image;
    const validationErr = entry.validateSubmit ? entry.validateSubmit() : '';
    if (validationErr) {
      if (mode === 'pro') expandStep(entry.defaultStep);
      return toast(validationErr);
    }

    // Mandatory fresh pre-flight parameter & real-time VRAM check before every launch
    const pre = await callApiJson('/api/preview-cmd', {
      method: 'POST',
      body: JSON.stringify({ task, mode, fresh: true, params: buildTaskPayload(false) })
    });
    renderConflictsAndVram(pre);
    if (pre.has_errors || (pre.has_warnings && !skipWarningConfirm)) {
      openPreflightModal(pre);
      return;
    }

    const wasBusy = !!(queueSnap?.active || appStatus?.task?.running || (!queueSnap?.paused && (queueSnap?.pending_count || 0) > 0));
    const res = await callApiJson(entry.endpoint, { method: 'POST', body: JSON.stringify(buildTaskPayload(true)) });
    if (res?.queue) applyQueueSnapshot(res.queue);
    loadPromptBank();
    if (!sseSource) callStartTaskWatch(wasBusy);
    const added = Number(res?.queued || 1);
    if (added > 1 || queueMode || wasBusy) {
      toast(`已加入批量队列（新增 ${added} 项，队列共 ${res?.queue?.total_queued || added} 项）`);
    }
  } catch (err) {
    toast(err.message);
  } finally {
    _submittingGen = false;
  }
}

/* ================= TWO-LIST TASK DRAWER (BATCH QUEUE + HISTORY) ================= */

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
  if (!confirm(_pqGetI18n().text('确定清空全部排队中的待跑任务？'))) return;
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
  try {
    const kind = document.getElementById('thKindFilter')?.value || '';
    const status = document.getElementById('thStatusFilter')?.value || '';
    const search = (document.getElementById('thSearchInput')?.value || '').trim();
    const qs = new URLSearchParams({ kind, status, search, limit: '200' }).toString();
    const data = await callApiJson('/api/history?' + qs);
    historyItems = data.items || [];
    const hCntEl = document.getElementById('tdCntHistory');
    if (hCntEl) {
      const tot = Number(data.total ?? historyItems.length);
      hCntEl.textContent = String(tot);
      hCntEl.classList.toggle('idle', tot === 0);
    }
    const validIds = new Set(historyItems.map(x => x.id));
    historySelected = new Set([...historySelected].filter(id => validIds.has(id)));
    renderHistoryPane();
  } catch {}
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
  if (!historyItems.length) {
    listEl.innerHTML = '<div class="empty-stage" style="padding:28px 16px;"><div style="font-weight:700;color:var(--ink-2);">暂无历史任务记录</div><div class="sub">完成的生图、生视频与换人任务会自动持久化到这里，支持回看与重跑。</div></div>';
    return;
  }
  listEl.innerHTML = historyItems.map(it => {
    const st = it.status || 'done';
    const checked = historySelected.has(it.id) ? 'checked' : '';
    const srcTag = it.source === 'mcp' ? '<span class="td-pill mcp" data-i18n-skip>LAN MCP</span>' : '';
    const outPath = it.output_path || it.result?.path || '';
    const isImgOut = /\.(png|jpe?g|webp)$/i.test(it.output_rel || it.output_name || it.result_url || '');
    const canLastFrame = st === 'done' && ['video', 'swap', 'upscale'].includes(it.kind) && !isImgOut && (it.output_rel || it.output_name);
    const thumbHtml = (st === 'done' && it.result_url)
      ? `<a href="${esc(it.result_url)}" target="_blank" rel="noopener"><img class="td-thumb" loading="lazy" src="${esc(it.thumb_url || buildThumbUrl(it.result_url, '', 360))}" data-fallback-src="${esc(it.result_url)}" onerror="onThumbImgError(this)" /></a>`
      : '';
    const timeTxt = (it.finished_at || it.created_at || '').replace('T', ' ').slice(5, 16);
    const seedTxt = it.seed >= 0 ? `seed=${it.seed}` : '随机种子';
    return `<div class="td-card">
      <div class="td-card-top">
        <div style="display:flex;align-items:flex-start;gap:7px;min-width:0;flex:1;">
          <input type="checkbox" ${checked} style="margin-top:3px;width:auto;" onchange="toggleHistorySelectOne('${esc(it.id)}', this.checked)" />
          <div style="display:flex;flex-direction:column;gap:4px;min-width:0;flex:1;">
            <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
              <span class="td-pill ${esc(st)}">${_statusBadgeLabel(st)}</span>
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
      ${it.error ? `<div class="td-err" data-i18n-skip>${esc(it.error)}</div>` : ''}
      <div class="td-ops">
        <button type="button" class="btn btn-sm btn-blue" onclick="rerunHistoryTask('${esc(it.id)}')">直接重跑</button>
        <button type="button" class="btn btn-sm" onclick="prefillFromHistory('${esc(it.id)}')">回填修改</button>
        ${canLastFrame ? `<button type="button" class="btn btn-sm" data-kind="${esc(it.kind)}" data-rel="${esc(it.output_rel || it.output_name)}" onclick="extractLastFrameToVideo(this.dataset.kind, this.dataset.rel)">尾帧续拍</button>` : ''}
        ${(st === 'done' && outPath) ? `<button type="button" class="btn btn-sm" onclick="handoffHistoryToUpscale('${esc(it.id)}')">2× 超分</button>` : ''}
        ${(st === 'done' && it.result_url) ? `<a class="btn btn-sm" href="${esc(it.result_url)}" download>下载</a>` : ''}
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
  state.upscale.inputPath = outPath;
  state.upscale.inputUrl = it.result_url || '';
  state.upscale.inputName = it.output_name || _shotBaseName(outPath);
  state.upscale.inputMediaType = /\.(png|jpe?g|webp)$/i.test(state.upscale.inputName) ? 'image' : 'video';
  state.upscale.inputMeta = null;
  renderUpscaleDrops();
  setTask('upscale');
  closeTaskDrawer();
  toast('已载入至「高清超分」');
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
  const ids = [...historySelected];
  if (!ids.length) return toast('请先勾选要删除的历史记录');
  if (!confirm(_pqGetI18n().text(`确定删除所选 ${ids.length} 条历史记录？`))) return;
  try {
    await callApiJson('/api/history/delete-many', { method: 'POST', body: JSON.stringify({ ids }) });
    historySelected.clear();
    await loadHistoryList();
    toast('已完成批量删除');
  } catch (err) { toast(err.message); }
}

export async function clearAllHistory() {
  if (!historyItems.length) return toast('当前没有历史记录');
  if (!confirm(_pqGetI18n().text('确定清空全部历史任务记录？该操作不可恢复。'))) return;
  try {
    await callApiJson('/api/history/clear', { method: 'POST', body: JSON.stringify({ confirm: true }) });
    historySelected.clear();
    await loadHistoryList();
    toast('已清空全部历史任务');
  } catch (err) { toast(err.message); }
}

registerActions({
  FRONTEND_TASK_REGISTRY,
  loadStatus, loadRecipes, showRecipeHover, renderRecipePills, deleteSelectedCustomRecipe,
  applyRecipe, saveCurrentAsRecipe, deleteRecipe, invalidateParsedComfy, parseComfyJson,
  saveParsedComfyRecipe, buildTaskPayload, renderModelReadiness, openModelReadinessDetails,
  schedulePreview, updateCli, applyFixPatch, renderConflictsAndVram, runLivePreview,
  openPreflightModal, preflightRecheck, preflightFixOne, preflightFixAll, confirmPreflightRun,
  submitGeneration, openTaskDrawer, closeTaskDrawer, switchTaskDrawerTab, applyQueueSnapshot,
  refreshQueueAndHistory, _kindBadgeLabel, _statusBadgeLabel, _seedModeLabel,
  renderBatchQueuePane, toggleQueuePause, reorderPendingTask, removeQueueTask, clearPendingQueue,
  debouncedLoadHistory, loadHistoryList, toggleHistorySelectAll, toggleHistorySelectOne,
  _historyParamsTableHtml, renderHistoryPane, rerunHistoryTask, handoffHistoryToUpscale,
  prefillFromHistory, deleteHistoryTask, deleteSelectedHistory, clearAllHistory,
  buildSwapPayload, buildVideoPayload,
});
Object.assign(globalThis, { FRONTEND_TASK_REGISTRY });
