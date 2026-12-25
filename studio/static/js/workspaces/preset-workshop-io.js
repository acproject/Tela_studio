/* ============================================================================
 * Tela Studio Preset Workshop Export / Universal Import & Workspace Apply
 * ========================================================================== */

import { state, store } from '../core/store-schema.js';
import { esc, toast, registerActions, invokeAction } from '../core/binding-actions.js';
import { callApiJson } from '../core/api-stream.js';
import {
  setMode,
  setTask,
  syncLatentUpscale,
  syncChainedUpscale,
  syncControlField,
  renderExtraLoras,
  refreshCompatibilitySelects,
  syncSparkReblockReuse,
} from '../components/shared-panels.js';
import { setImgSubmode, syncImgField } from './image-upscale.js';
import {
  setSwapEngine,
  setVidSubmode,
  syncSwapField,
  syncVidField,
  onVidDurPreset,
  drawSig,
  renderProDualPassBanner,
  syncBeginnerRecipeSelect,
  updateBeginnerSyncBanner,
  applyDualPassReplayParams,
} from './video-swap.js';
import { applyRecipe, renderRecipePills, schedulePreview } from './preflight-queue.js';
import { applyReframePresetParams } from './video-reframe.js';
import {
  _pwState,
  _pwGetStatus,
  _pwGetRecipes,
  _pwLoraMatch,
  _pwAllBuiltinTemplates,
  _pwResolveCardSlots,
  _pwCompileToV2Payload,
  _pwHydrateFromRecipe,
  _pwSlotsFromRecipe,
  _pwEnforceFoolproofing,
  _pwEnsureGlobalModals,
  _pwSlotSummary,
  _pwScheduleLiveHudPreview,
  pwPluginInfo,
  pwGetSceneCards,
  closePresetWorkshop,
  renderPresetWorkshop,
} from './preset-workshop.js';

function _pwiDownloadJsonFile(filename, dataObj) {
  if (typeof Blob !== 'function' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return toast('当前环境不支持文件下载');
  const url = URL.createObjectURL(new Blob([JSON.stringify(dataObj, null, 2)], { type: 'application/json;charset=utf-8' }));
  const a = document.createElement('a'); a.href = url; a.download = filename;
  document.body?.appendChild?.(a); a.click?.(); a.remove?.();
  setTimeout(() => URL.revokeObjectURL?.(url), 1000);
}

export function pwExportCurrentJson() {
  const compiled = _pwCompileToV2Payload();
  const scene = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
  const saved = _pwGetRecipes().find(r => r.id === _pwState.activeSavedId);
  const name = _pwState.editorTitle || saved?.name || scene?.title || 'Tela_Workshop_Preset';
  const author = (document.getElementById('pwSaveAuthor')?.value || saved?.author || '').trim();
  const safeName = String(name).replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 48) || 'tela_preset';
  _pwiDownloadJsonFile(`${safeName}.tela-preset.json`, { id: saved?.id || `preset_${Date.now()}`, name, author, origin: saved?.origin || 'workshop', builtin: false, badge: 'Tela 分享卡 v2', source: 'tela_preset_v2', desc: saved?.desc || scene?.desc || '由 Tela Studio 配置中心导出的全链路配置分享卡', saved_at: new Date().toISOString().slice(0, 16).replace('T', ' '), schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: compiled.recommended_vram_gb, required_models: compiled.required_models, scene_tags: saved?.scene_tags || ['Tela配置中心', compiled.target_task], slots: compiled.slots, params: compiled.params });
  toast(`已导出分享卡：${safeName}.tela-preset.json`);
}

export function pwExportRecipeById(id) {
  const rec = _pwGetRecipes().find(r => r.id === id);
  if (rec) {
    const safeName = String(rec.name || id).replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 48);
    _pwiDownloadJsonFile(`${safeName}.tela-preset.json`, { schema_version: 2, ...rec });
    toast(`已导出：${safeName}.tela-preset.json`);
    return;
  }
  const tpl = _pwAllBuiltinTemplates().find(c => c.id === id);
  if (!tpl) return;
  const compiled = _pwCompileToV2Payload(_pwResolveCardSlots(tpl));
  const safeName = String(tpl.title || id).replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 48);
  _pwiDownloadJsonFile(`${safeName}.tela-preset.json`, { id: tpl.id, name: tpl.title, author: 'Tela 官方', origin: 'builtin', builtin: false, badge: 'Tela 分享卡 v2', source: 'tela_preset_v2', desc: tpl.desc || '', schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: compiled.recommended_vram_gb, required_models: compiled.required_models, scene_tags: tpl.chips || [compiled.target_task], slots: compiled.slots, params: compiled.params });
  toast(`已导出：${safeName}.tela-preset.json`);
}

export function pwExportMyBundle() {
  const saved = _pwGetRecipes().filter(r => !r.builtin);
  if (!saved.length) return toast('当前暂无自建配置，请点击任意卡片上的「📤 导出」导出单份配置');
  if (saved.length === 1) return pwExportRecipeById(saved[0].id);
  const stamp = new Date().toISOString().slice(0, 10);
  _pwiDownloadJsonFile(`tela_my_presets_${stamp}.tela-presets-bundle.json`, { schema_version: 2, bundle: true, exported_at: new Date().toISOString().slice(0, 16).replace('T', ' '), count: saved.length, recipes: saved.map(r => ({ schema_version: 2, ...r })) });
  toast(`已打包导出全部 ${saved.length} 套我的配置`);
}

/* --- Universal Importer (Tela Preset v2 + ComfyUI JSON) --- */

export function pwOpenUniversalImporter(preferredTask = '') {
  _pwEnsureGlobalModals();
  _pwState.importTargetTask = ['video', 'swap', 'image'].includes(preferredTask) ? preferredTask : (store.task || 'video');
  _pwState.importDraft = null;
  const ta = document.getElementById('pwImportJsonText'); if (ta) ta.value = '';
  const pv = document.getElementById('pwImportPreviewBox'); if (pv) pv.innerHTML = '';
  const btn = document.getElementById('pwBtnCommitImport'); if (btn) btn.disabled = true;
  document.getElementById('pwImportModal')?.classList?.remove('hidden');
}

export function pwCloseImportModal() { document.getElementById('pwImportModal')?.classList?.add('hidden'); }
export function pwTriggerImportPick() { _pwEnsureGlobalModals(); document.getElementById('pwImportFileInput')?.click?.(); }
export function pwOnModalImportDragOver(ev) { ev.preventDefault(); document.getElementById('pwModalImportDrop')?.classList?.add('is-dragover'); }
export function pwOnModalImportDragLeave() { document.getElementById('pwModalImportDrop')?.classList?.remove('is-dragover'); }
export function pwOnModalImportDrop(ev) { ev.preventDefault(); document.getElementById('pwModalImportDrop')?.classList?.remove('is-dragover'); const f = ev.dataTransfer?.files?.[0]; if (f) _pwReadAndImportFile(f, { previewInModal: true }); }
export function pwHandleImportFile(ev) { const f = ev.target?.files?.[0]; if (f) _pwReadAndImportFile(f, { previewInModal: !document.getElementById('pwImportModal')?.classList?.contains('hidden') }); if (ev.target) ev.target.value = ''; }

async function _pwiParseRawImportText(raw, fallbackName = '导入配置') {
  const parsed = JSON.parse(raw);
  if (parsed && typeof parsed === 'object' && parsed.bundle && Array.isArray(parsed.recipes) && parsed.recipes.length) {
    const items = parsed.recipes.filter(x => x && typeof x === 'object' && (x.params || x.slots));
    if (!items.length) throw new Error('配置合集内无有效配置项');
    const bodies = items.map((it, idx) => { _pwHydrateFromRecipe(it); const c = _pwCompileToV2Payload(); return { name: String(it.name || `${fallbackName} #${idx + 1}`).trim(), desc: String(it.desc || '导入的配置合集'), author: String(it.author || '').trim(), origin: it.origin || 'imported', badge: '导入合集', source: 'tela_preset_v2', schema_version: 2, target_task: c.target_task, recommended_vram_gb: it.recommended_vram_gb || c.recommended_vram_gb, required_models: Array.isArray(it.required_models) ? it.required_models : c.required_models, scene_tags: Array.isArray(it.scene_tags) ? it.scene_tags : ['导入配置'], slots: c.slots, params: c.params }; });
    return { kindLabel: `Tela 配置合集 (${bodies.length} 套)`, highlights: bodies.slice(0, 6).map(b => `${b.name} (${b.target_task.toUpperCase()})`), saveBody: bodies[0], bundleBodies: bodies };
  }
  if (parsed && typeof parsed === 'object' && (parsed.schema_version || (parsed.params && parsed.name))) {
    _pwHydrateFromRecipe(parsed);
    const compiled = _pwCompileToV2Payload(), pi = pwPluginInfo(compiled.slots);
    return {
      kindLabel: 'Tela 通用配置卡 v2',
      highlights: [`任务：${compiled.target_task.toUpperCase()}`, `底模与模式：${_pwSlotSummary('base').main}`, `采样流派：${_pwSlotSummary('sampling').main}`, ...(compiled.slots.dual_pass?.enabled ? [`同分辨率双采：${compiled.slots.dual_pass.split_step} 步切分 → ${compiled.slots.dual_pass.pass2_sampler}`] : []), ...(pi.latentActive || pi.pixelActive ? [`画质放大：${_pwSlotSummary('upscale').main}`] : [])],
      saveBody: { name: String(parsed.name || fallbackName).trim(), desc: String(parsed.desc || '导入的配置分享卡'), author: String(parsed.author || '').trim(), origin: parsed.origin || 'imported', badge: '导入分享卡', source: 'tela_preset_v2', schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: parsed.recommended_vram_gb || compiled.recommended_vram_gb, required_models: Array.isArray(parsed.required_models) ? parsed.required_models : compiled.required_models, scene_tags: Array.isArray(parsed.scene_tags) ? parsed.scene_tags : ['导入配置'], slots: compiled.slots, params: compiled.params },
    };
  }
  const comfy = await callApiJson('/api/recipes/parse-comfy', { method: 'POST', body: JSON.stringify({ raw_json: raw }) });
  _pwHydrateFromRecipe({ name: comfy.suggested_name || fallbackName, target_task: 'video', params: comfy.params || {} });
  const compiled = _pwCompileToV2Payload();
  const reqModels = [...new Set([...(compiled.required_models || []), ...(comfy.params?.referenced_models || [])])];
  return {
    kindLabel: 'ComfyUI 工作流自动提取',
    highlights: (comfy.highlights || []).map(h => `${h.key}：${h.value}`),
    saveBody: { name: comfy.suggested_name || fallbackName, desc: '从 ComfyUI 工作流自动提取 Sigmas / Spark / LoRA 与画质参数', author: '', origin: 'comfyui', badge: 'ComfyUI 提取', source: 'comfyui', schema_version: 2, target_task: compiled.target_task, recommended_vram_gb: compiled.recommended_vram_gb, required_models: reqModels, scene_tags: ['ComfyUI提取', 'Sigmas曲线'], slots: compiled.slots, params: compiled.params },
  };
}

export async function pwParseImportTextarea() {
  const raw = (document.getElementById('pwImportJsonText')?.value || '').trim();
  if (!raw) return toast('请先粘贴 JSON 文本或拖入文件');
  try {
    const draft = await _pwiParseRawImportText(raw, '粘贴导入配置');
    _pwState.importDraft = draft;
    const pv = document.getElementById('pwImportPreviewBox');
    if (pv) pv.innerHTML = `<div class="pw-imp-preview"><strong>✓ 已识别为：${esc(draft.kindLabel)} —「${esc(draft.saveBody.name)}」</strong>${draft.highlights.slice(0, 6).map(h => `<div>• ${esc(h)}</div>`).join('')}</div>`;
    const btn = document.getElementById('pwBtnCommitImport'); if (btn) btn.disabled = false;
  } catch (err) { toast('解析失败：' + (err?.message || '请检查是否为有效的 JSON')); }
}

export async function pwCommitUniversalImport() {
  if (!_pwState.importDraft?.saveBody) return;
  try {
    if (Array.isArray(_pwState.importDraft.bundleBodies) && _pwState.importDraft.bundleBodies.length > 1) {
      let lastRes = null;
      for (const body of _pwState.importDraft.bundleBodies) lastRes = await callApiJson('/api/recipes', { method: 'POST', body: JSON.stringify(body) });
      store.recipes = lastRes?.recipes || store.recipes; globalThis.recipes = store.recipes;
      pwCloseImportModal(); renderRecipePills(); invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
      if (_pwState.open) renderPresetWorkshop();
      return toast(`已批量导入 ${_pwState.importDraft.bundleBodies.length} 套配置到「我的配置」`);
    }
    const res = await callApiJson('/api/recipes', { method: 'POST', body: JSON.stringify(_pwState.importDraft.saveBody) });
    store.recipes = res.recipes || []; globalThis.recipes = store.recipes;
    const rec = res.recipe; _pwState.activeSavedId = rec?.id || '';
    pwCloseImportModal(); renderRecipePills();
    if (_pwState.open) {
      if (_pwState.view === 'list') renderPresetWorkshop();
      else { _pwState.editorMode = 'edit_saved'; _pwState.editorTitle = rec?.name || ''; renderPresetWorkshop(); _pwScheduleLiveHudPreview(true); }
      toast(`已一键导入配置卡：${rec?.name || ''}`);
    } else if (store.mode === 'beginner') { invokeAction('pwApplyPresetToBeginner', rec?.target_task || 'video', rec.id); toast(`已一键导入并套用配置卡：${rec?.name || ''}`); }
    else { _pwHydrateFromRecipe(rec); pwApplyAndGo(); toast(`已一键导入并套用配置卡：${rec?.name || ''}`); }
  } catch (err) { toast('保存导入配置失败：' + (err?.message || err)); }
}

export function _pwReadAndImportFile(file, opts = {}) {
  if (typeof FileReader !== 'function') return;
  const reader = new FileReader();
  reader.onload = async () => {
    const raw = String(reader.result || '').trim();
    if (!raw) return toast('文件内容为空');
    const cleanName = file.name.replace(/\.tela-preset\.json$|\.json$/i, '');
    if (opts.previewInModal) {
      const ta = document.getElementById('pwImportJsonText'); if (ta) ta.value = raw;
      await pwParseImportTextarea();
      return;
    }
    try {
      const draft = await _pwiParseRawImportText(raw, cleanName);
      _pwState.importDraft = draft;
      await pwCommitUniversalImport();
    } catch (err) { toast('导入失败：' + (err?.message || '请检查是否为有效的 JSON 文件')); }
  };
  reader.readAsText(file, 'utf-8');
}

/* ================= APPLY TO WORKSPACE & EIGA HANDOFF ================= */

function _pwiSetDomVal(id, val) { const el = document.getElementById(id); if (el && val != null) el.value = String(val); }

export async function _pwSyncSettingsIfChanged(s) {
  const curCfg = _pwGetStatus()?.config || {};
  const settingsPatch = {};
  if (s.hardware.vram_policy && s.hardware.vram_policy !== curCfg.vram_policy) settingsPatch.vram_policy = s.hardware.vram_policy;
  if (s.hardware.video_codec && s.hardware.video_codec !== curCfg.video_codec) settingsPatch.video_codec = s.hardware.video_codec;
  if (Object.keys(settingsPatch).length) {
    try {
      const updated = await callApiJson('/api/settings', { method: 'POST', body: JSON.stringify(settingsPatch) });
      if (store.appStatus && updated?.config) store.appStatus.config = updated.config;
    } catch {}
  }
}

export async function pwApplyAndGo() {
  _pwEnforceFoolproofing();
  const compiled = _pwCompileToV2Payload();
  const s = _pwState.slots;
  const targetTask = compiled.target_task;
  const keepBeginner = _pwState.returnMode === 'beginner';

  await _pwSyncSettingsIfChanged(s);

  const activeScene = _pwAllBuiltinTemplates().find(c => c.id === _pwState.activeSceneId);
  const activeSaved = _pwGetRecipes().find(r => r.id === _pwState.activeSavedId);
  const pi = pwPluginInfo(s);
  if (state[targetTask]) {
    state[targetTask].activePreset = {
      id: activeSaved?.id || activeScene?.id || `workshop_${Date.now()}`,
      name: _pwState.editorTitle || activeSaved?.name || activeScene?.title || '定制配置',
      icon: activeScene?.icon || '⚡',
      desc: activeSaved?.desc || activeScene?.desc || `${_pwSlotSummary('base').main} · ${_pwSlotSummary('sampling').main}`,
      origin: activeSaved?.origin || (activeScene ? 'builtin' : 'workshop'),
      author: activeSaved?.author || '',
      ...compiled,
    };
    state[targetTask].begPlugins = { latent: pi.latentActive, pixel: pi.pixelActive };
    if (keepBeginner) invokeAction('bwOnWorkshopApplied', targetTask);
  }

  closePresetWorkshop({ skipRestoreView: true });
  setMode(keepBeginner ? 'beginner' : 'pro', false);
  setTask(targetTask);

  const loras = _pwGetStatus()?.models?.available_loras || [];
  const matchLoraFile = val => (!val || val === 'none' || val === 'auto' || String(val).startsWith('auto_')) ? val : (loras.find(l => _pwLoraMatch(val, l.filename))?.filename || val);

  if (targetTask === 'video') {
    if (['standard', 'multiref', 'fl2va', 'inpaint', 'extend'].includes(s.base.submode)) setVidSubmode(s.base.submode);
    applyReframePresetParams(compiled.params, s);
    if (!keepBeginner) {
      const matchedBuiltin = activeScene?.recipeId;
      if (matchedBuiltin && _pwGetRecipes().some(r => r.id === matchedBuiltin)) applyRecipe(matchedBuiltin, { preserveCanvas: false });
    }
    _pwiSetDomVal('pvCkpt', s.base.checkpoint || 'auto'); _pwiSetDomVal('pvDitQuant', s.base.dit_quant || 'auto');
    _pwiSetDomVal('pvAttnQuant', s.base.attn_quant || 'auto'); _pwiSetDomVal('pvVaeDec', s.base.vae_dec_quant || 'int8');
    syncVidField('aspect', s.base.aspect || '16:9'); syncVidField('mp', s.base.mp || '0.98');
    const secStr = String(s.base.seconds || 5);
    if (['2.5', '3', '5', '10', '15', '20', '30', '45', '60', '90', '120'].includes(secStr)) onVidDurPreset(keepBeginner ? 'b' : 'p', secStr);
    else syncVidField('seconds', Number(s.base.seconds || 5));
    _pwiSetDomVal('pvDwd', s.sampling.dwd_adapter || ''); refreshCompatibilitySelects();
    const wantRef = pi.isRefLocked || s.base.prefer_role === 'ref2va' || s.base.submode === 'inpaint' || (s.base.submode === 'standard' && !!(state.video.singlePath || (state.video.refmods || []).length));
    const wantRole = wantRef ? 'ref2va' : 'fl2va';
    const roleOk = l => !l.role || l.role === 'any' || l.role === 'general' || l.role === wantRole;
    const pickL = pred => loras.find(l => l.role === wantRole && pred(String(l.filename || '').toLowerCase()))?.filename || loras.find(l => roleOk(l) && pred(String(l.filename || '').toLowerCase()))?.filename || '';
    const rMap = { auto_lightx2v: () => (wantRef ? pickL(f => f.includes('ref2v_turbo_8step')) : '') || pickL(f => f.includes('fl2v_turbo_8step') || (f.includes('turbo_8step') && f.includes('lightx2v'))), auto_lightx2v_4step: () => pickL(f => f.includes('4step') && (f.includes('lightx2v') || f.includes('turbo'))) || pickL(f => f.includes('fl2v_turbo_8step')), auto_anyflow2: () => pickL(f => f.includes('anyflow')), auto_dmad_8step: () => pickL(f => f.includes('dmad') && f.includes('8step')) || pickL(f => f.includes('dmad')), auto_dmad_4step: () => pickL(f => f.includes('dmad') && f.includes('4step')) || pickL(f => f.includes('dmad')), auto_pika_8step: () => pickL(f => f.includes('pika') && f.includes('8step')) || pickL(f => f.includes('pika')), auto_pika: () => pickL(f => f.includes('pika') && !f.includes('8step')) || pickL(f => f.includes('pika')) };
    const chosenLora = rMap[s.loras.primary] ? (rMap[s.loras.primary]() || 'none') : matchLoraFile(s.loras.primary || 'none');
    const dpObj = s.dual_pass?.enabled ? {
      enabled: true,
      splitStep: Math.round(Number(s.dual_pass.split_step) || 0),
      sampler: s.dual_pass.pass2_sampler || 'euler',
      sparkMode: s.dual_pass.pass2_spark_mode || 'off',
      lora: rMap[s.dual_pass.pass2_lora] ? (rMap[s.dual_pass.pass2_lora]() || 'none') : matchLoraFile(s.dual_pass.pass2_lora || 'none'),
      loraStrength: Number(s.dual_pass.pass2_lora_strength ?? 1.0),
      extraLoras: (s.dual_pass.pass2_extra_loras || []).filter(x => x && x.file).map(x => ({ ...x, file: matchLoraFile(x.file) })),
    } : { enabled: false, splitStep: 0, sampler: 'euler', sparkMode: 'off', lora: 'none', loraStrength: 1.0, extraLoras: [] };
    state.video.dualPass = dpObj;
    syncVidField('lora', chosenLora, { skipAlign: true }); syncVidField('loraStr', Number(s.loras.primary_strength ?? 1.0));
    _pwiSetDomVal('pvLora2', matchLoraFile(s.loras.secondary || '')); _pwiSetDomVal('pvLora2Str', Number(s.loras.secondary_strength ?? 0.8));
    state.video.extraLoras = (s.loras.extra || []).filter(x => x && x.file).map(x => ({ ...x, file: matchLoraFile(x.file) })); renderExtraLoras('video');
    [['pvSampler', s.sampling.sampler || 'auto'], ['pvSteps', Number(s.sampling.steps ?? 0)], ['pvCfg', Number(s.sampling.cfg ?? 1.0)], ['pvShift', s.sampling.shift || ''], ['pvKnots', s.sampling.knots || ''], ['pvSpark', s.sampling.spark_mode || 'on'], ['pvTau', s.sampling.spark_tau ?? ''], ['pvWarm', s.sampling.spark_warmup ?? ''], ['pvMinRows', s.sampling.spark_min_rows ?? ''], ['pvRefCache', s.sampling.ref_cache || 'off'], ['pvStepCache', s.sampling.step_cache || 'off'], ['pvSpectral', s.sampling.spectral || 'off'], ['pvWinMode', s.sampling.window_mode || 'auto'], ['pvRefinerRes', s.hardware.refiner_residency || 'auto'], ['pvMetaMode', s.hardware.metadata_mode || 'embed']].forEach(([id, v]) => _pwiSetDomVal(id, v));
    state.video.spectral = s.sampling.spectral || 'off'; syncSparkReblockReuse('video', s.sampling.spark_reblock_reuse || 'on');
    syncLatentUpscale('video', 'latentUpscaler', pi.latentActive ? pi.latentModel : 'off'); syncLatentUpscale('video', 'mode', s.upscale.latent_mode || 'split'); syncLatentUpscale('video', 'scale', Number(s.upscale.latent_scale || 2.0)); syncLatentUpscale('video', 'denoise', Number(s.upscale.latent_denoise ?? 0.45));
    syncChainedUpscale('video', 'upscaler', pi.pixelActive ? pi.pixelModel : 'off'); syncChainedUpscale('video', 'scale', Number(s.upscale.pixel_scale || 2.0)); syncChainedUpscale('video', 'detail', Number(s.upscale.pixel_detail ?? 1.0)); syncChainedUpscale('video', 'colorFix', s.upscale.pixel_color_fix || 'lab'); syncChainedUpscale('video', 'tile', Number(s.upscale.pixel_tile || 0));
    syncVidField('audio', s.hardware.audio_mode || 'generate'); syncControlField('video', 'controlnet', s.bonus.controlnet || 'off');
    drawSig(); renderProDualPassBanner(); syncBeginnerRecipeSelect(); updateBeginnerSyncBanner();
  } else if (targetTask === 'image') {
    setImgSubmode(s.base.submode === 'inpaint' ? 'inpaint' : 'standard');
    [['piCkpt', s.base.checkpoint || 'auto'], ['piDitQuant', s.base.dit_quant || 'auto'], ['piAttnQuant', s.base.attn_quant || 'auto'], ['piSteps', Number(s.sampling.steps || 6)], ['piCfg', Number(s.sampling.cfg ?? 1.0)], ['piSampler', s.sampling.sampler || 'auto'], ['piRefinerRes', s.hardware.refiner_residency || 'auto'], ['piMetaMode', s.hardware.metadata_mode || 'embed']].forEach(([id, v]) => _pwiSetDomVal(id, v));
    syncImgField('aspect', s.base.aspect || '9:16'); syncImgField('mp', s.base.mp || '4mp'); syncImgField('lora', matchLoraFile(s.loras.primary || 'none')); syncImgField('loraStr', Number(s.loras.primary_strength ?? 0.8));
    syncChainedUpscale('image', 'upscaler', pi.pixelActive ? pi.pixelModel : 'off'); syncChainedUpscale('image', 'scale', Number(s.upscale.pixel_scale || 2.0)); syncChainedUpscale('image', 'detail', Number(s.upscale.pixel_detail ?? 1.0)); syncChainedUpscale('image', 'colorFix', s.upscale.pixel_color_fix || 'lab'); syncChainedUpscale('image', 'tile', Number(s.upscale.pixel_tile || 0));
  } else {
    state.swap.roleInputMode = s.base.role_input_mode || 'character';
    state.swap.dualPass = s.dual_pass?.enabled ? {
      enabled: true,
      splitStep: Math.round(Number(s.dual_pass.split_step) || 0),
      sampler: s.dual_pass.pass2_sampler || 'euler',
      sparkMode: s.dual_pass.pass2_spark_mode || 'off',
      lora: matchLoraFile(s.dual_pass.pass2_lora || 'none'),
      loraStrength: Number(s.dual_pass.pass2_lora_strength ?? 1.0),
      extraLoras: (s.dual_pass.pass2_extra_loras || []).filter(x => x && x.file).map(x => ({ ...x, file: matchLoraFile(x.file) })),
    } : { enabled: false, splitStep: 0, sampler: 'euler', sparkMode: 'off', lora: 'none', loraStrength: 1.0, extraLoras: [] };
    setSwapEngine(s.base.submode || 'ref2va', { preserveCkpt: false, preserveMp: true, silent: true });
    [['psCkpt', s.base.checkpoint || 'auto'], ['psDitQuant', s.base.dit_quant || 'auto'], ['psAttnQuant', s.base.attn_quant || 'auto'], ['psVaeDec', s.base.vae_dec_quant || 'int8'], ['psSpark', s.sampling.spark_mode || 'on'], ['psRefCache', s.sampling.ref_cache || 'off'], ['psStepCache', s.sampling.step_cache || 'off'], ['psSpectral', s.sampling.spectral || 'off'], ['psRefinerRes', s.hardware.refiner_residency || 'auto'], ['psMetaMode', s.hardware.metadata_mode || 'embed']].forEach(([id, v]) => _pwiSetDomVal(id, v));
    syncSparkReblockReuse('swap', s.sampling.spark_reblock_reuse || 'on');
    syncSwapField('aspect', s.base.aspect || 'auto'); syncSwapField('mp', s.base.mp || '0.98'); syncSwapField('lora', matchLoraFile(s.loras.primary || 'none')); syncSwapField('loraStr', Number(s.loras.primary_strength ?? 1.0));
    syncSwapField('pins', s.base.pins || ''); syncSwapField('keyframeUntil', s.base.keyframe_until ?? 0.9);
    syncLatentUpscale('swap', 'latentUpscaler', pi.latentActive ? pi.latentModel : 'off'); syncChainedUpscale('swap', 'upscaler', pi.pixelActive ? pi.pixelModel : 'off'); syncChainedUpscale('swap', 'tile', Number(s.upscale.pixel_tile || 0)); syncControlField('swap', 'controlnet', s.bonus.controlnet || 'off');
    invokeAction('renderSwapDrops'); invokeAction('bwRenderSwapGuideBanners');
  }
  invokeAction('renderBeginnerPresetDocks'); pwSyncProPresetBars();
  schedulePreview(true);
  toast(`⚡ 已套用配置到「${targetTask === 'image' ? '超清生图' : (targetTask === 'swap' ? '视频换人' : '视频生成')}」`);
}

function _pwiApplyLiveTaskSlots(targetTask, s) {
  if (targetTask === 'video') {
    if (['standard', 'multiref', 'fl2va', 'inpaint', 'extend'].includes(s.base.submode)) setVidSubmode(s.base.submode);
    applyReframePresetParams(null, s);
    applyDualPassReplayParams('video', null, s);
    syncVidField('aspect', s.base.aspect || '16:9'); syncVidField('mp', s.base.mp || '0.98'); syncVidField('audio', s.hardware.audio_mode || 'generate');
  } else if (targetTask === 'swap') {
    state.swap.roleInputMode = s.base.role_input_mode || 'character';
    setSwapEngine(s.base.submode || 'ref2va', { preserveCkpt: true, preserveMp: true, silent: true });
    applyDualPassReplayParams('swap', null, s);
    syncSwapField('pins', s.base.pins || ''); syncSwapField('keyframeUntil', s.base.keyframe_until ?? 0.9);
    invokeAction('renderSwapDrops'); invokeAction('bwRenderSwapGuideBanners');
  } else if (targetTask === 'image') {
    setImgSubmode(s.base.submode === 'inpaint' ? 'inpaint' : 'standard');
    syncImgField('aspect', s.base.aspect || '9:16'); syncImgField('mp', s.base.mp || '4mp');
  }
  _pwSyncSettingsIfChanged(s);
}

export function _pwSyncActivePresetsAfterSave(rec) {
  const t = rec?.target_task || 'video';
  if (state[t]?.activePreset?.id === rec.id) {
    state[t].activePreset = rec;
    _pwiApplyLiveTaskSlots(t, _pwSlotsFromRecipe(rec));
    schedulePreview(true);
  }
}

export function pwSyncProPresetBars() {
  ['swap', 'image'].forEach(tk => {
    const el = document.getElementById(`proPresetBar-${tk}`);
    if (!el) return;
    const builtins = pwGetSceneCards(tk);
    const customs = _pwGetRecipes().filter(r => !r.builtin && (r.target_task || 'video') === tk);
    const curId = state[tk]?.activePreset?.id || '';
    const optHtml = `<option value="">从配置中心快速切换...</option>` +
      (customs.length ? `<optgroup label="我保存的配置">${customs.map(r => `<option value="saved:${esc(r.id)}"${curId === r.id ? ' selected' : ''} data-i18n-skip>${esc(r.name)}</option>`).join('')}</optgroup>` : '') +
      `<optgroup label="官方预设">${builtins.map(c => `<option value="builtin:${esc(c.id)}"${curId === c.id ? ' selected' : ''}>${esc(c.title)}</option>`).join('')}</optgroup>`;
    el.innerHTML = `<span class="pw-pro-bar-lbl">配置中心</span><select class="pw-pro-bar-sel" onchange="if(this.value)pwApplyPresetToPro('${tk}',this.value)">${optHtml}</select><button type="button" class="btn btn-sm" onclick="openPresetWorkshop('${tk}')">管理全部</button>`;
  });
}

export function pwApplyPresetToPro(tk, val) {
  const [kind, id] = String(val || '').split(':');
  const src = kind === 'saved' ? _pwGetRecipes().find(r => r.id === id) : _pwAllBuiltinTemplates().find(c => c.id === id);
  if (!src) return;
  _pwState.returnMode = 'pro'; _pwHydrateFromRecipe(src);
  _pwState.activeSavedId = kind === 'saved' ? src.id : ''; _pwState.activeSceneId = kind === 'builtin' ? src.id : '';
  _pwState.editorTitle = src.name || src.title || '';
  return pwApplyAndGo();
}

registerActions({
  _pwReadAndImportFile,
  _pwSyncSettingsIfChanged,
  _pwSyncActivePresetsAfterSave,
  pwExportCurrentJson,
  pwExportRecipeById,
  pwExportMyBundle,
  pwOpenUniversalImporter,
  pwCloseImportModal,
  pwTriggerImportPick,
  pwOnModalImportDragOver,
  pwOnModalImportDragLeave,
  pwOnModalImportDrop,
  pwHandleImportFile,
  pwParseImportTextarea,
  pwCommitUniversalImport,
  pwApplyAndGo,
  pwSyncProPresetBars,
  pwApplyPresetToPro,
});
