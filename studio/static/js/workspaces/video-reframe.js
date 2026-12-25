/* ============================================================================
 * Tela Studio Native ReFrame Video Outpaint, Freehand Erase & Replace Workbench
 * 100% Clean-Room UI for FFmpeg + tela.exe v0.5.24+ Ref2VA 6-step Inpainting
 * ========================================================================== */

import { state, store, VIDEO_SIZES, PIKA_6STEP_KNOTS } from '../core/store-schema.js';
import { esc, numOr, toast, registerActions, invokeAction } from '../core/binding-actions.js';
import { callApiJson } from '../core/api-stream.js';
import { openModelsHighlight } from '../modals/system-modals.js';

const _RF_ASPECTS = [
  ['16:9', '16:9 横屏'],
  ['9:16', '9:16 竖屏'],
  ['1:1', '1:1 方形'],
  ['21:9', '21:9 超宽'],
  ['4:3', '4:3 经典'],
  ['3:4', '3:4 竖版'],
];

const _RF_REALISTIC_NOTICE = '提示：当前 ReFrameVideo LoRA 针对真人写实/稳机位慢推摇训练，写实视频效果最佳；动画或剧烈甩镜场景效果可能下降。';

const _rfMem = {
  frame0Img: null,
  loadedUrl: '',
  loadingFrame0For: '',
  busyPrep: false,
  busyFirstFrame: false,
  busyAiAnalyze: false,
  busyAiPolish: false,
  hoverPt: null, // { canvasId, x, y }
  drag: null, // { canvasId, tool, x0, y0, x1, y1, pts, imgW, imgH, brushSize }
};

function _rfBaseSlots(ov = {}) {
  return {
    base: { target_task: 'video', submode: 'inpaint', reframe_mode: 'outpaint', prefer_role: 'ref2va', checkpoint: 'auto', dit_quant: 'auto', attn_quant: 'auto', vae_dec_quant: 'int8', aspect: '16:9', mp: '0.98', seconds: 5, pins: '', keyframe_until: 0.9, role_input_mode: 'character', ...(ov.base || {}) },
    sampling: { preset: 'custom', sampler: 'res_multistep', steps: 0, cfg: 1.0, shift: '', knots: PIKA_6STEP_KNOTS, dwd_adapter: '', spark_mode: 'on', spark_tau: null, spark_warmup: null, spark_min_rows: null, spark_reblock_reuse: 'on', ref_cache: 'off', step_cache: 'off', spectral: 'off', window_mode: 'off', allow_variants: [], ...(ov.sampling || {}) },
    loras: { primary: 'ReFrameVideo-H3-LoRA-v1.safetensors', primary_strength: 1.0, secondary: 'pika_h3_flex_ref2va_v1_bf16.safetensors', secondary_strength: 1.0, extra: [], ...(ov.loras || {}) },
    upscale: { latent: 'off', latent_enabled: true, latent_mode: 'split', latent_scale: 2.0, latent_denoise: 0.45, pixel: 'relayvsr', pixel_enabled: false, pixel_scale: 2.0, pixel_detail: 1.0, pixel_color_fix: 'lab', pixel_tile: 0, ...(ov.upscale || {}) },
    hardware: { vram_policy: 'auto', refiner_residency: 'auto', video_codec: 'auto', audio_mode: 'forced', metadata_mode: 'embed', preload_codecs: 'auto', ...(ov.hardware || {}) },
    bonus: { controlnet: 'off', refmod: false, inpaint: true, ...(ov.bonus || {}) },
  };
}

export const REFRAME_SCENE_CARDS = [
  {
    id: 'scene_reframe_outpaint',
    recipeId: 'builtin_reframe_outpaint',
    targetTask: 'video',
    category: 'modes',
    icon: '↔️',
    title: '视频 AI 扩画幅（ReFrame 6步）',
    desc: '16:9⇄9:16/1:1/21:9/4:3/3:4 无缝补边，无损保留原音轨。支持 AI 看图自动识别与双词编译。',
    chips: ['AI扩画幅', '6步Ref2VA'],
    recommendedVram: 16,
    tiers: [],
    slots: _rfBaseSlots({ base: { reframe_mode: 'outpaint', aspect: '16:9' } }),
  },
  {
    id: 'scene_reframe_erase',
    recipeId: 'builtin_reframe_erase',
    targetTask: 'video',
    category: 'modes',
    icon: '🧽',
    title: '涂抹/框选救片 & 换物（ReFrame 6步）',
    desc: '自由涂抹（32×32 贴合形状）、矩形框选与橡皮擦，支持上传替换参考图与 AI 看图自动填词。真人写实效果最佳。',
    chips: ['自由涂抹', '换物/救片'],
    recommendedVram: 16,
    tiers: [],
    slots: _rfBaseSlots({ base: { reframe_mode: 'erase', aspect: 'auto' } }),
  },
];

export function checkReframeMissing(slotsObj, modelsObj) {
  const s = slotsObj || {};
  const rm = String(s?.base?.reframe_mode || '').toLowerCase();
  if (s?.base?.submode !== 'inpaint' || (rm !== 'outpaint' && rm !== 'erase')) return null;
  const loras = modelsObj?.available_loras || [];
  const hasRf = loras.some(l => String(l.filename || '').toLowerCase().includes('reframe'));
  if (!hasRf) return { pkgId: 'reframe', label: '未下载 ReFrameVideo LoRA (0.56G) · 点此去模型管家补齐' };
  const hasPika = loras.some(l => String(l.filename || '').toLowerCase().includes('pika'));
  if (!hasPika) return { pkgId: 'reframe', label: '未下载 Pika Ref2VA 6步 LoRA · 点此去模型管家补齐' };
  return null;
}

export function collectReframeRequiredModels(slotsObj, pushFn) {
  const rm = String(slotsObj?.base?.reframe_mode || '').toLowerCase();
  if (slotsObj?.base?.submode !== 'inpaint' || (rm !== 'outpaint' && rm !== 'erase')) return;
  pushFn('lora_reframe_h3_v1');
  pushFn('lora_pika_ref2va_6step');
}

function _rfIsLoraInstalled() {
  const loras = (store.appStatus || globalThis.appStatus)?.models?.available_loras || [];
  return loras.some(l => String(l.filename || '').toLowerCase().includes('reframe'));
}

function _rfIsPikaInstalled() {
  const loras = (store.appStatus || globalThis.appStatus)?.models?.available_loras || [];
  return loras.some(l => String(l.filename || '').toLowerCase().includes('pika'));
}

function _rfAlign32(val) {
  return Math.max(32, Math.round(Number(val || 32) / 32) * 32);
}

export function getReframeTargetInfo() {
  const v = state.video;
  const rm = v.reframeMode || 'classic';
  const active = v.submode === 'inpaint' && (rm === 'outpaint' || rm === 'erase');
  const m = v.reframeFrame0Meta;
  const hasSourceMeta = !!(m && m.width && m.height);
  const mp = VIDEO_SIZES[String(v.mp || '0.98')] ? String(v.mp || '0.98') : '0.98';
  const alignedF = Number(m?.aligned_frames || 0);
  const rawDur = Number(m?.duration || 0);
  const fpsVal = Number(m?.fps || 24) || 24;
  const durVal = alignedF > 0 ? (alignedF / fpsVal) : rawDur;
  const durationText = durVal > 0 ? `${Math.round(durVal * 10) / 10}s` : '时长待确认';

  if (rm === 'erase') {
    if (hasSourceMeta) {
      const w = _rfAlign32(m.width);
      const h = _rfAlign32(m.height);
      return { active, mode: rm, aspect: 'auto', mp, width: w, height: h, rawSize: `${w}x${h}`, sizeText: `${w}×${h}`, hasSourceMeta: true, durationText };
    }
    return { active, mode: rm, aspect: 'auto', mp, width: 736, height: 1312, rawSize: '', sizeText: '跟随原视频', hasSourceMeta: false, durationText };
  }
  const asp = String(v.reframeTargetAspect || '16:9');
  const sz = VIDEO_SIZES[mp][asp] || '1312x736';
  const [w, h] = sz.split('x').map(Number);
  const rw = w || 1312;
  const rh = h || 736;
  return { active, mode: rm, aspect: asp, mp, width: rw, height: rh, rawSize: `${rw}x${rh}`, sizeText: `${rw}×${rh}`, hasSourceMeta, durationText };
}

function _rfTargetDims() {
  const info = getReframeTargetInfo();
  return [info.width, info.height];
}

function _rfClearPreviews() {
  state.video.reframePrepPreview = null;
  state.video.reframeFirstFramePath = '';
  state.video.reframeFirstFrameUrl = '';
}

function _rfSerializeRegions(regions) {
  return (regions || []).map(r => {
    const out = {
      shape: r.shape || (Array.isArray(r.points) && r.points.length ? 'brush' : 'rect'),
      x0: Math.round(r.x0 || 0),
      y0: Math.round(r.y0 || 0),
      x1: Math.round(r.x1 || 0),
      y1: Math.round(r.y1 || 0),
      start_frame: Math.max(0, Math.round(numOr(r.start_frame, 0))),
      end_frame: r.end_frame == null ? null : Math.max(0, Math.round(numOr(r.end_frame, 0))),
    };
    if (Array.isArray(r.points) && r.points.length) {
      out.points = r.points.map(p => [Math.round(p[0]), Math.round(p[1])]);
      out.brush_size = Math.max(6, Math.round(numOr(r.brush_size, 40)));
      out.blockify = !!r.blockify;
    }
    return out;
  });
}

function _rfHasAdditiveRegion() {
  return (state.video.reframeRegions || []).some(r => r && r.shape !== 'eraser');
}

function _rfBuildReqPayload() {
  const v = state.video;
  return {
    canvas_path: v.canvasPath || '',
    mode: v.reframeMode === 'erase' ? 'erase' : 'outpaint',
    target_aspect: v.reframeTargetAspect || '16:9',
    mp: String(v.mp || '0.98'),
    size: v.aspect === 'custom' ? `${v.customW || 1280}x${v.customH || 736}` : '',
    anchor_x: Number(v.reframeAnchorX ?? 0.5),
    anchor_y: Number(v.reframeAnchorY ?? 0.5),
    zoom: Number(v.reframeZoom ?? 1.0),
    regions: _rfSerializeRegions(v.reframeRegions),
    mask_blend_band: Math.max(0, Math.min(64, Math.round(numOr(v.reframeMaskBlendBand, 24)))),
    scene_desc: String(v.reframeSceneDesc || '').trim(),
    target_desc: String(v.reframeTargetDesc || '').trim(),
    replace_ref_image: v.reframeMode === 'erase' ? (v.reframeRefImagePath || '') : '',
    first_frame_prompt: String(v.reframeFirstFramePrompt || '').trim(),
    seconds: Number(v.seconds || 0),
  };
}

export function augmentVideoReframePayload(body) {
  const v = state.video;
  if (!body || body.video_submode !== 'inpaint') return body;
  const rm = v.reframeMode || 'classic';
  if (rm !== 'outpaint' && rm !== 'erase') {
    return { ...body, reframe_mode: '' };
  }
  return {
    ...body,
    reframe_mode: rm,
    reframe_target_aspect: v.reframeTargetAspect || '16:9',
    reframe_anchor_x: Number(v.reframeAnchorX ?? 0.5),
    reframe_anchor_y: Number(v.reframeAnchorY ?? 0.5),
    reframe_zoom: Number(v.reframeZoom ?? 1.0),
    reframe_regions: _rfSerializeRegions(v.reframeRegions),
    reframe_mask_blend_band: Math.max(0, Math.min(64, Math.round(numOr(v.reframeMaskBlendBand, 24)))),
    reframe_auto_first_frame: v.reframeAutoFirstFrame !== false,
    reframe_first_frame_path: v.reframeFirstFramePath || '',
    reframe_scene_desc: String(v.reframeSceneDesc || '').trim(),
    reframe_target_desc: String(v.reframeTargetDesc || '').trim(),
    reframe_replace_image: rm === 'erase' ? (v.reframeRefImagePath || '') : '',
    reframe_first_frame_prompt: String(v.reframeFirstFramePrompt || '').trim(),
    denoise: 1.0,
    diff_diffusion: 'off',
    mask_grow: 0,
    mask_feather: 0,
    mask_invert: false,
  };
}

export function validateVideoReframe() {
  const v = state.video;
  if (v.submode !== 'inpaint') return '';
  if (v.reframeMode === 'outpaint' || v.reframeMode === 'erase') {
    if (!v.canvasPath) return '请先上传原视频底板 (--canvas)';
    if (v.reframeMode === 'erase' && !_rfHasAdditiveRegion()) {
      return '请先在画面上涂抹或框选要消除/替换的区域';
    }
  }
  return '';
}

export function applyReframePresetParams(params, slots) {
  const rm = String(params?.reframe_mode || slots?.base?.reframe_mode || '').toLowerCase();
  const sub = String(params?.video_submode || slots?.base?.submode || '');
  if (sub === 'inpaint' && (rm === 'outpaint' || rm === 'erase')) {
    state.video.reframeMode = rm;
    if (rm === 'outpaint' && params?.aspect && params.aspect !== 'auto' && params.aspect !== 'custom') {
      state.video.reframeTargetAspect = String(params.aspect);
      state.video.aspect = state.video.reframeTargetAspect;
    }
    state.video.denoise = 1.0;
    state.video.diffDiffusion = 'off';
    state.video.maskGrow = 0;
    state.video.maskFeather = 0;
    state.video.maskInvert = false;
    state.video.reframeAutoFirstFrame = true;
    _rfClearPreviews();
    renderReframePanel();
    invokeAction('renderBeginnerPresetDocks');
    if (state.video.canvasPath && !state.video.reframeFrame0Url) onReframeCanvasChanged();
  } else if (sub === 'inpaint') {
    state.video.reframeMode = 'classic';
    renderReframePanel();
    invokeAction('renderBeginnerPresetDocks');
  }
}

export function applyReframeReplayParams(p, restoreUrlFn = null, opts = {}) {
  const v = state.video;
  const rawRm = String(p?.reframe_mode || '').trim().toLowerCase();
  const nextRm = (rawRm === 'outpaint' || rawRm === 'erase') ? rawRm : 'classic';
  v.reframeMode = nextRm;
  const rawAsp = String(p?.reframe_target_aspect || '').trim();
  if (rawAsp) {
    v.reframeTargetAspect = rawAsp;
  } else if (nextRm === 'outpaint' && p?.aspect && p.aspect !== 'auto' && p.aspect !== 'custom') {
    v.reframeTargetAspect = String(p.aspect);
  } else {
    v.reframeTargetAspect = '16:9';
  }
  if (nextRm === 'outpaint' && v.reframeTargetAspect && v.reframeTargetAspect !== 'custom') {
    v.aspect = v.reframeTargetAspect;
  }
  v.reframeAnchorX = p?.reframe_anchor_x != null ? Math.max(0, Math.min(1, numOr(p.reframe_anchor_x, 0.5))) : 0.5;
  v.reframeAnchorY = p?.reframe_anchor_y != null ? Math.max(0, Math.min(1, numOr(p.reframe_anchor_y, 0.5))) : 0.5;
  v.reframeZoom = p?.reframe_zoom != null ? Math.max(0.4, Math.min(1.8, numOr(p.reframe_zoom, 1.0))) : 1.0;
  v.reframeMaskBlendBand = p?.reframe_mask_blend_band != null ? Math.max(0, Math.min(64, Math.round(numOr(p.reframe_mask_blend_band, 24)))) : 24;
  v.reframeRegions = Array.isArray(p?.reframe_regions)
    ? p.reframe_regions.filter(Boolean).map(r => ({
        ...r,
        ...(Array.isArray(r.points) ? { points: r.points.map(pt => [pt[0], pt[1]]) } : {}),
      }))
    : [];
  v.reframeAutoFirstFrame = p?.reframe_auto_first_frame !== undefined ? !!p.reframe_auto_first_frame : true;
  const ffPath = nextRm !== 'classic' ? String(p?.reframe_first_frame_path || '') : '';
  v.reframeFirstFramePath = ffPath;
  v.reframeFirstFrameUrl = (ffPath && typeof restoreUrlFn === 'function') ? restoreUrlFn(ffPath) : '';
  v.reframeSceneDesc = nextRm !== 'classic' ? String(p?.reframe_scene_desc || '') : '';
  v.reframeTargetDesc = nextRm !== 'classic' ? String(p?.reframe_target_desc || '') : '';
  v.reframeFirstFramePrompt = nextRm !== 'classic' ? String(p?.reframe_first_frame_prompt || '') : '';
  const repPath = nextRm === 'erase' ? String(p?.reframe_replace_image || '') : '';
  const repUrl = (repPath && typeof restoreUrlFn === 'function') ? restoreUrlFn(repPath) : '';
  v.reframeRefImagePath = repPath;
  v.reframeRefImageUrl = repUrl;
  v.reframeRefImageThumbUrl = '';
  v.reframeRefImageName = repPath ? repPath.split(/[\\/]/).pop() : '';
  v.reframePrepPreview = null;
  if (opts.canvasChanged) {
    v.reframeFrame0Url = '';
    v.reframeFrame0Meta = null;
    _rfMem.frame0Img = null;
    _rfMem.loadedUrl = '';
  }
  renderReframePanel();
  if ((nextRm === 'outpaint' || nextRm === 'erase') && v.canvasPath && !v.reframeFrame0Url) {
    onReframeCanvasChanged({ preserveState: true });
  }
  invokeAction('renderBeginnerPresetDocks');
}

export function setVideoReframeMode(nextMode, opts = {}) {
  const m = ['classic', 'outpaint', 'erase'].includes(nextMode) ? nextMode : 'classic';
  state.video.reframeMode = m;
  if (state.video.activePreset && state.video.submode === 'inpaint') {
    const ap = state.video.activePreset;
    const rmVal = (m === 'outpaint' || m === 'erase') ? m : '';
    state.video.activePreset = {
      ...ap,
      slots: {
        ...(ap.slots || {}),
        base: { ...(ap.slots?.base || {}), reframe_mode: rmVal },
      },
      params: { ...(ap.params || {}), reframe_mode: rmVal },
    };
  }
  _rfClearPreviews();
  state.video.reframeFirstFramePrompt = '';
  if (m === 'outpaint' || m === 'erase') {
    state.video.denoise = 1.0;
    state.video.diffDiffusion = 'off';
    state.video.maskGrow = 0;
    state.video.maskFeather = 0;
    state.video.maskInvert = false;
    if (state.video.canvasPath && !state.video.reframeFrame0Url) onReframeCanvasChanged();
  }
  renderReframePanel();
  invokeAction('renderBeginnerPresetDocks');
  if (!opts.silent) invokeAction('schedulePreview', true);
}

export function setReframeAspect(asp) {
  state.video.reframeTargetAspect = String(asp || '16:9');
  if (state.video.reframeTargetAspect !== 'custom') {
    state.video.aspect = state.video.reframeTargetAspect;
  }
  _rfClearPreviews();
  renderReframePanel();
  invokeAction('renderBeginnerPresetDocks');
  invokeAction('updateStepSummaries');
  invokeAction('schedulePreview', true);
}

function _rfSyncBrushLabels() {
  const v = state.video;
  ['b', 'p'].forEach(p => {
    const bl = document.getElementById(p + 'RfBrushLbl');
    if (bl) bl.textContent = `${Math.round(numOr(v.reframeBrushSize, 40))}px`;
  });
}

function _rfHideCompiledBadge() {
  ['b', 'p'].forEach(p => {
    const el = document.getElementById(p + 'RfCompiledBadge');
    if (el) el.classList.add('hidden');
  });
}

export function setReframeField(field, val) {
  const v = state.video;
  if (field === 'anchorX') v.reframeAnchorX = Math.max(0, Math.min(1, numOr(val, 0.5)));
  else if (field === 'anchorY') v.reframeAnchorY = Math.max(0, Math.min(1, numOr(val, 0.5)));
  else if (field === 'zoom') v.reframeZoom = Math.max(0.4, Math.min(1.8, numOr(val, 1.0)));
  else if (field === 'blendBand') v.reframeMaskBlendBand = Math.max(0, Math.min(64, Math.round(numOr(val, 24))));
  else if (field === 'autoFirstFrame') v.reframeAutoFirstFrame = !!val;
  else if (field === 'sceneDesc') {
    v.reframeSceneDesc = String(val ?? '');
    v.reframeFirstFramePrompt = '';
    v.reframeFirstFramePath = '';
    v.reframeFirstFrameUrl = '';
    _rfHideCompiledBadge();
  } else if (field === 'targetDesc') {
    v.reframeTargetDesc = String(val ?? '');
    v.reframeFirstFramePrompt = '';
    v.reframeFirstFramePath = '';
    v.reframeFirstFrameUrl = '';
    _rfHideCompiledBadge();
  } else if (field === 'firstFramePrompt') {
    v.reframeFirstFramePrompt = String(val ?? '');
  } else if (field === 'tool') {
    v.reframeTool = ['brush', 'rect', 'eraser'].includes(val) ? val : 'brush';
  } else if (field === 'brushSize') {
    v.reframeBrushSize = Math.max(10, Math.min(140, Math.round(numOr(val, 40))));
    _rfSyncBrushLabels();
  } else if (field === 'blockifyBrush') {
    v.reframeBlockifyBrush = !!val;
  } else if (field === 'showGrid') {
    v.reframeShowGrid = !!val;
    _rfRedrawAllCanvases();
  }

  if (['anchorX', 'anchorY', 'zoom', 'blendBand'].includes(field)) _rfClearPreviews();
  if (['anchorX', 'anchorY', 'zoom'].includes(field)) {
    _rfRedrawAllCanvases();
    _rfSyncSliderLabels();
  } else if (field === 'tool') {
    renderReframePanel();
  }
  invokeAction('schedulePreview');
}

export function setReframeQuickAnchor(ax, ay) {
  state.video.reframeAnchorX = Number(ax);
  state.video.reframeAnchorY = Number(ay);
  _rfClearPreviews();
  renderReframePanel();
  invokeAction('schedulePreview');
}

export function undoReframeRegion() {
  if ((state.video.reframeRegions || []).length) {
    state.video.reframeRegions.pop();
    _rfClearPreviews();
    renderReframePanel();
    invokeAction('schedulePreview');
  }
}

export function clearReframeRegions() {
  state.video.reframeRegions = [];
  _rfClearPreviews();
  renderReframePanel();
  invokeAction('schedulePreview');
}

export function removeReframeRegion(idx) {
  if (Array.isArray(state.video.reframeRegions)) {
    state.video.reframeRegions.splice(idx, 1);
    _rfClearPreviews();
    renderReframePanel();
    invokeAction('schedulePreview');
  }
}

export function updateReframeRegionSpan(idx, key, rawVal) {
  const r = (state.video.reframeRegions || [])[idx];
  if (!r) return;
  if (key === 'start_frame') r.start_frame = Math.max(0, Math.round(numOr(rawVal, 0)));
  else if (key === 'end_frame') r.end_frame = String(rawVal ?? '').trim() === '' ? null : Math.max(0, Math.round(numOr(rawVal, 0)));
  _rfClearPreviews();
  invokeAction('schedulePreview');
}

export function clearReframeFirstFrame() {
  state.video.reframeFirstFramePath = '';
  state.video.reframeFirstFrameUrl = '';
  renderReframePanel();
  invokeAction('schedulePreview');
}

export function clearReframeFirstFramePrompt() {
  state.video.reframeFirstFramePrompt = '';
  _rfClearPreviews();
  renderReframePanel();
  invokeAction('schedulePreview');
}

export function onReframeReplaceRefChanged() {
  _rfClearPreviews();
  state.video.reframeFirstFramePrompt = '';
  renderReframePanel();
  invokeAction('schedulePreview', true);
  const statusObj = store.appStatus || globalThis.appStatus;
  if (
    statusObj?.llm_enabled
    && statusObj?.config?.llm_auto_analyze
    && state.video.canvasPath
    && state.video.reframeRefImagePath
  ) {
    runReframeAiAnalyze(null, { silent: true });
  }
}

export function clearReframeReplaceRef() {
  state.video.reframeRefImagePath = '';
  state.video.reframeRefImageUrl = '';
  state.video.reframeRefImageThumbUrl = '';
  state.video.reframeRefImageName = '';
  _rfClearPreviews();
  state.video.reframeFirstFramePrompt = '';
  renderReframePanel();
  invokeAction('schedulePreview', true);
}

export function applyReframeSuggestedPrompt() {
  const p = state.video.reframePrepPreview?.suggested_prompt;
  if (!p) return;
  state.video.prompt = p;
  ['bVidPrompt', 'pVidPrompt'].forEach(id => { const el = document.getElementById(id); if (el) el.value = p; });
  toast('已填入 Ref2VA 六段式补洞提示词');
  invokeAction('schedulePreview');
}

function _rfApplyAiDualResult(res, opts = {}) {
  const v = state.video;
  if (res.scene_desc) v.reframeSceneDesc = String(res.scene_desc);
  v.reframeTargetDesc = String(res.target_desc || '');
  v.reframeFirstFramePrompt = String(res.first_frame_prompt || '');
  v.reframeFirstFramePath = '';
  v.reframeFirstFrameUrl = '';
  if (res.video_prompt) {
    v.prompt = String(res.video_prompt);
    ['bVidPrompt', 'pVidPrompt'].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.value = v.prompt;
    });
  }
  const rep = res.h3_validation?.repaired || res.h3_validation?.first_frame_repaired;
  const msg = res.summary_zh
    ? `✨ ${res.summary_zh}${rep ? '（底层已自动校准格式）' : ''}`
    : `✨ 已自动填好首帧词与六段式视频词${rep ? '（已自动校准格式）' : ''}`;
  if (!opts.silent || res.summary_zh) toast(msg);
  invokeAction('schedulePreview');
}

export async function runReframeAiAnalyze(btn = null, opts = {}) {
  if (!state.video.canvasPath) {
    if (!opts.silent) toast('请先上传原视频底板');
    return;
  }
  if (_rfMem.busyAiAnalyze) return;
  _rfMem.busyAiAnalyze = true;
  if (btn) btn.disabled = true;
  renderReframePanel();
  try {
    const v = state.video;
    const res = await callApiJson('/api/reframe/ai-analyze', {
      method: 'POST',
      body: JSON.stringify({
        ..._rfBuildReqPayload(),
        user_note: String(v.reframeTargetDesc || v.reframeSceneDesc || '').trim(),
        has_picture_ref: v.reframeAutoFirstFrame !== false,
      }),
    });
    _rfApplyAiDualResult(res, opts);
  } catch (err) {
    if (!opts.silent) toast('AI 看图识别失败：' + (err?.message || err));
  } finally {
    _rfMem.busyAiAnalyze = false;
    renderReframePanel();
  }
}

export async function runReframeAiPolish(btn = null, opts = {}) {
  const v = state.video;
  const note = String(v.reframeTargetDesc || '').trim() || String(v.reframeSceneDesc || '').trim() || String(v.prompt || '').trim();
  if (!note && !v.canvasPath && !v.reframeRefImagePath) {
    if (!opts.silent) toast('请先填写场景/替换描述，或上传原视频底板');
    return;
  }
  if (_rfMem.busyAiPolish) return;
  _rfMem.busyAiPolish = true;
  if (btn) btn.disabled = true;
  renderReframePanel();
  try {
    const res = await callApiJson('/api/reframe/ai-polish', {
      method: 'POST',
      body: JSON.stringify({
        ..._rfBuildReqPayload(),
        user_note: String(v.reframeTargetDesc || '').trim() || String(v.prompt || '').trim(),
        has_picture_ref: v.reframeAutoFirstFrame !== false,
      }),
    });
    _rfApplyAiDualResult(res, opts);
  } catch (err) {
    if (!opts.silent) toast('AI 扩写编译失败：' + (err?.message || err));
  } finally {
    _rfMem.busyAiPolish = false;
    renderReframePanel();
  }
}

function _rfEnsureImageLoaded(url) {
  if (!url || typeof Image === 'undefined') return;
  if (_rfMem.loadedUrl === url && _rfMem.frame0Img?.complete) return;
  const img = new Image();
  img.crossOrigin = 'anonymous';
  img.onload = () => {
    _rfMem.frame0Img = img;
    _rfMem.loadedUrl = url;
    _rfRedrawAllCanvases();
  };
  img.src = url;
}

export async function onReframeCanvasChanged(opts = {}) {
  const cp = state.video.canvasPath || '';
  if (!opts?.preserveState) {
    state.video.reframeRegions = [];
    _rfClearPreviews();
    state.video.reframeFirstFramePrompt = '';
  }
  if (!cp) {
    state.video.reframeFrame0Url = '';
    state.video.reframeFrame0Meta = null;
    _rfMem.frame0Img = null;
    _rfMem.loadedUrl = '';
    renderReframePanel();
    invokeAction('renderBeginnerPresetDocks');
    return;
  }
  if (_rfMem.loadingFrame0For === cp) return;
  _rfMem.loadingFrame0For = cp;
  try {
    const res = await callApiJson('/api/reframe/frame0', {
      method: 'POST',
      body: JSON.stringify({ canvas_path: cp }),
    });
    if (state.video.canvasPath !== cp) return;
    state.video.reframeFrame0Url = res.frame0_url || '';
    state.video.reframeFrame0Meta = res;
    _rfEnsureImageLoaded(state.video.reframeFrame0Url);
    renderReframePanel();
    invokeAction('renderBeginnerPresetDocks');
  } catch (err) {
    toast('提取首帧预览失败：' + (err?.message || err));
  } finally {
    if (_rfMem.loadingFrame0For === cp) _rfMem.loadingFrame0For = '';
  }
}

export async function runReframePreparePreview() {
  const err = validateVideoReframe();
  if (err) return toast(err);
  if (_rfMem.busyPrep) return;
  _rfMem.busyPrep = true;
  renderReframePanel();
  try {
    const res = await callApiJson('/api/reframe/prepare', {
      method: 'POST',
      body: JSON.stringify(_rfBuildReqPayload()),
    });
    state.video.reframePrepPreview = res;
    toast(`已生成灰底粗剪与 32px 无损遮罩 (${res.target_size} · ${res.aligned_frames}f)`);
  } catch (err2) {
    toast('前处理预览失败：' + (err2?.message || err2));
  } finally {
    _rfMem.busyPrep = false;
    renderReframePanel();
  }
}

export async function runReframeFirstFramePreview() {
  const err = validateVideoReframe();
  if (err) return toast(err);
  if (_rfMem.busyFirstFrame) return;
  _rfMem.busyFirstFrame = true;
  renderReframePanel();
  try {
    const res = await callApiJson('/api/reframe/first-frame', {
      method: 'POST',
      body: JSON.stringify({ ..._rfBuildReqPayload(), seed: 42, steps: 6 }),
    });
    state.video.reframePrepPreview = res;
    state.video.reframeFirstFramePath = res.first_frame_path || '';
    state.video.reframeFirstFrameUrl = res.first_frame_url || '';
    toast(`首帧补全完成 (${res.elapsed_sec || 0}s)，生成视频时将直接复用`);
    invokeAction('schedulePreview');
  } catch (err2) {
    toast('首帧补全失败：' + (err2?.message || err2));
  } finally {
    _rfMem.busyFirstFrame = false;
    renderReframePanel();
  }
}

function _rfSyncSliderLabels() {
  const v = state.video;
  ['b', 'p'].forEach(p => {
    const ax = document.getElementById(p + 'RfAxLbl'); if (ax) ax.textContent = `${Math.round((v.reframeAnchorX ?? 0.5) * 100)}%`;
    const ay = document.getElementById(p + 'RfAyLbl'); if (ay) ay.textContent = `${Math.round((v.reframeAnchorY ?? 0.5) * 100)}%`;
    const zm = document.getElementById(p + 'RfZmLbl'); if (zm) zm.textContent = `${Number(v.reframeZoom ?? 1).toFixed(2)}×`;
  });
}

function _rfStrokePolylineCtx(ctx, pts, diameterPx, sx, sy) {
  if (!pts || !pts.length) return;
  const r = Math.max(1, (diameterPx * sx) / 2);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.lineWidth = r * 2;
  if (pts.length >= 2) {
    ctx.beginPath();
    ctx.moveTo(pts[0][0] * sx, pts[0][1] * sy);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0] * sx, pts[i][1] * sy);
    ctx.stroke();
  }
  ctx.beginPath();
  ctx.arc(pts[0][0] * sx, pts[0][1] * sy, r, 0, Math.PI * 2);
  ctx.fill();
  if (pts.length > 1) {
    const last = pts[pts.length - 1];
    ctx.beginPath();
    ctx.arc(last[0] * sx, last[1] * sy, r, 0, Math.PI * 2);
    ctx.fill();
  }
}

function _rfRenderMaskCanvas(regions, cw, ch, sx, sy, activeDrag, canvasId) {
  if (typeof document === 'undefined' || typeof document.createElement !== 'function') return null;
  const off = document.createElement('canvas');
  off.width = cw;
  off.height = ch;
  const mctx = off.getContext?.('2d');
  if (!mctx) return null;

  const paintItem = (item) => {
    const shape = item.shape || (Array.isArray(item.points) && item.points.length ? 'brush' : 'rect');
    if (shape === 'eraser' && Array.isArray(item.points) && item.points.length) {
      mctx.globalCompositeOperation = 'destination-out';
      mctx.fillStyle = '#000';
      mctx.strokeStyle = '#000';
      _rfStrokePolylineCtx(mctx, item.points, Number(item.brush_size || 40), sx, sy);
    } else if (shape === 'brush' && !item.blockify && Array.isArray(item.points) && item.points.length) {
      mctx.globalCompositeOperation = 'source-over';
      mctx.fillStyle = '#fff';
      mctx.strokeStyle = '#fff';
      _rfStrokePolylineCtx(mctx, item.points, Number(item.brush_size || 40), sx, sy);
    } else {
      mctx.globalCompositeOperation = 'source-over';
      mctx.fillStyle = '#fff';
      const x0 = Math.min(item.x0, item.x1) * sx;
      const y0 = Math.min(item.y0, item.y1) * sy;
      const w = Math.max(1, Math.abs(item.x1 - item.x0) * sx);
      const h = Math.max(1, Math.abs(item.y1 - item.y0) * sy);
      mctx.fillRect(x0, y0, w, h);
    }
  };

  (regions || []).forEach(paintItem);
  if (activeDrag && activeDrag.canvasId === canvasId) {
    paintItem({
      shape: activeDrag.tool,
      points: activeDrag.pts,
      brush_size: activeDrag.brushSize,
      blockify: activeDrag.tool === 'brush' && !!state.video.reframeBlockifyBrush,
      x0: activeDrag.x0,
      y0: activeDrag.y0,
      x1: activeDrag.x1,
      y1: activeDrag.y1,
    });
  }
  mctx.globalCompositeOperation = 'source-over';
  return off;
}

function _rfComputeMaskAdvice(idata, cw, ch) {
  if (!idata || cw <= 0 || ch <= 0 || !_rfHasAdditiveRegion()) return [];
  let minX = cw, minY = ch, maxX = -1, maxY = -1;
  let painted = 0;
  for (let py = 0; py < ch; py += 2) {
    const rowOff = py * cw;
    for (let px = 0; px < cw; px += 2) {
      if (idata[(rowOff + px) * 4 + 3] >= 128) {
        painted += 1;
        if (px < minX) minX = px;
        if (px > maxX) maxX = px;
        if (py < minY) minY = py;
        if (py > maxY) maxY = py;
      }
    }
  }
  if (!painted || maxX < minX || maxY < minY) return [];
  const bboxSamples = Math.max(1, ((Math.floor(maxX / 2) - Math.ceil(minX / 2)) + 1) * ((Math.floor(maxY / 2) - Math.ceil(minY / 2)) + 1));
  const fillRatio = painted / bboxSamples;
  const v = state.video;
  const hasFreeBrush = (v.reframeRegions || []).some(r => r && r.shape === 'brush' && !r.blockify);
  const tips = [];
  if (hasFreeBrush && fillRatio < 0.50) {
    tips.push('提示：当前涂抹存在较多镂空缝隙，建议调大笔刷将目标物体实心涂满（闭合圈会自动填充，敞开缝隙需手动涂匀）。');
  }
  if (v.reframeRefImagePath && (maxY - minY) / ch > 0.22 && maxY / ch < 0.80) {
    tips.push('提示：替换站立物体/人物时，建议把遮罩向下涂到脚底/底座与地面接触处，避免底部被原图保护区裁切。');
  }
  return tips;
}

function _rfSyncMaskTip(canvasId, tips) {
  if (typeof document === 'undefined') return;
  const pfx = String(canvasId || '').startsWith('b') ? 'b' : 'p';
  const el = document.getElementById(pfx + 'RfMaskTip');
  if (!el) return;
  if (!tips || !tips.length) {
    el.classList.add('hidden');
    el.innerHTML = '';
    return;
  }
  el.classList.remove('hidden');
  el.innerHTML = `<span>⚠️</span><span>${tips.map(t => esc(t)).join('<br />')}</span>`;
}

function _rfDrawOneCanvas(canvas) {
  if (!canvas || typeof canvas.getContext !== 'function') return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const v = state.video;
  const img = _rfMem.frame0Img;
  const [tw, th] = _rfTargetDims();

  if (v.reframeMode === 'outpaint') {
    const maxW = 540;
    const scale = Math.min(1, maxW / tw, 330 / th);
    const cw = Math.max(64, Math.round(tw * scale));
    const ch = Math.max(64, Math.round(th * scale));
    if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
    ctx.fillStyle = 'rgb(128,128,128)';
    ctx.fillRect(0, 0, cw, ch);
    if (img?.complete && img.naturalWidth > 0) {
      const iw0 = img.naturalWidth, ih0 = img.naturalHeight;
      const fit = Math.min(tw / iw0, th / ih0) * Math.max(0.4, Math.min(1.8, Number(v.reframeZoom ?? 1)));
      const dw = Math.min(tw, Math.round(iw0 * fit)) * scale;
      const dh = Math.min(th, Math.round(ih0 * fit)) * scale;
      const ox = (cw - dw) * Number(v.reframeAnchorX ?? 0.5);
      const oy = (ch - dh) * Number(v.reframeAnchorY ?? 0.5);
      ctx.drawImage(img, ox, oy, dw, dh);
      ctx.strokeStyle = 'rgba(56,189,248,0.9)';
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 4]);
      ctx.strokeRect(ox, oy, dw, dh);
      ctx.setLineDash([]);
    }
    return;
  }

  // Erase / Replace mode: offscreen composited flat-grey mask + optional 32x32 latent grid preview
  const srcW = v.reframeFrame0Meta?.width || img?.naturalWidth || 736;
  const srcH = v.reframeFrame0Meta?.height || img?.naturalHeight || 1312;
  const scale = Math.min(1, 540 / srcW, 340 / srcH);
  const cw = Math.max(64, Math.round(srcW * scale));
  const ch = Math.max(64, Math.round(srcH * scale));
  if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
  ctx.fillStyle = '#0f172a';
  ctx.fillRect(0, 0, cw, ch);
  if (img?.complete && img.naturalWidth > 0) ctx.drawImage(img, 0, 0, cw, ch);

  const sx = cw / srcW, sy = ch / srcH;
  const regions = v.reframeRegions || [];
  const maskCanvas = _rfRenderMaskCanvas(regions, cw, ch, sx, sy, _rfMem.drag, canvas.id);
  if (maskCanvas) {
    // Draw tinted flat-grey mask overlay matching rough_cut fill
    const tint = document.createElement('canvas');
    tint.width = cw;
    tint.height = ch;
    const tctx = tint.getContext?.('2d');
    if (tctx) {
      tctx.drawImage(maskCanvas, 0, 0);
      tctx.globalCompositeOperation = 'source-in';
      tctx.fillStyle = 'rgba(128,128,128,0.85)';
      tctx.fillRect(0, 0, cw, ch);
      ctx.drawImage(tint, 0, 0);
    }

    const mctx = maskCanvas.getContext('2d');
    const idata = mctx?.getImageData?.(0, 0, cw, ch)?.data;
    _rfSyncMaskTip(canvas.id, idata ? _rfComputeMaskAdvice(idata, cw, ch) : []);

    // Real-time 32x32 H3 latent tile alignment preview
    if (v.reframeShowGrid !== false && (regions.length || (_rfMem.drag && _rfMem.drag.canvasId === canvas.id))) {
      if (idata) {
        const cellsX = Math.max(1, Math.round(tw / 32));
        const cellsY = Math.max(1, Math.round(th / 32));
        const occ = new Uint8Array(cellsX * cellsY);
        const band = Math.max(0, Math.round(numOr(v.reframeMaskBlendBand, 24)));
        const pxToTx = tw / cw;
        const pxToTy = th / ch;
        for (let py = 0; py < ch; py += 2) {
          for (let px = 0; px < cw; px += 2) {
            if (idata[(py * cw + px) * 4 + 3] >= 128) {
              const tx = px * pxToTx;
              const ty = py * pxToTy;
              const cx0 = Math.max(0, Math.floor((tx - band) / 32));
              const cx1 = Math.min(cellsX - 1, Math.floor((tx + band) / 32));
              const cy0 = Math.max(0, Math.floor((ty - band) / 32));
              const cy1 = Math.min(cellsY - 1, Math.floor((ty + band) / 32));
              for (let cy = cy0; cy <= cy1; cy++) {
                const rowOff = cy * cellsX;
                for (let cx = cx0; cx <= cx1; cx++) occ[rowOff + cx] = 1;
              }
            }
          }
        }
        const cellW = cw / cellsX;
        const cellH = ch / cellsY;
        ctx.fillStyle = 'rgba(245,158,11,0.12)';
        ctx.strokeStyle = 'rgba(250,204,21,0.68)';
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 2]);
        for (let cy = 0; cy < cellsY; cy++) {
          for (let cx = 0; cx < cellsX; cx++) {
            if (occ[cy * cellsX + cx]) {
              const gx = cx * cellW, gy = cy * cellH;
              ctx.fillRect(gx, gy, cellW, cellH);
              ctx.strokeRect(gx, gy, cellW, cellH);
            }
          }
        }
        ctx.setLineDash([]);
      }
    }
  }

  // Draw subtle index badges for rect/boxified items
  regions.forEach((r, idx) => {
    if (r.shape === 'eraser') return;
    const x = Math.min(r.x0, r.x1) * sx;
    const y = Math.min(r.y0, r.y1) * sy;
    if (r.shape === 'rect' || r.blockify || !r.shape) {
      ctx.strokeStyle = '#EF4444';
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 3]);
      ctx.strokeRect(x, y, Math.abs(r.x1 - r.x0) * sx, Math.abs(r.y1 - r.y0) * sy);
      ctx.setLineDash([]);
    }
    ctx.fillStyle = '#FFFFFF';
    ctx.font = 'bold 11px sans-serif';
    ctx.fillText(`#${idx + 1}`, x + 4, Math.max(12, y + 13));
  });

  // Active live rect/eraser cursor ring
  if (_rfMem.drag && _rfMem.drag.canvasId === canvas.id) {
    const d = _rfMem.drag;
    if (d.tool === 'rect') {
      const bx0 = Math.min(d.x0, d.x1) * sx, by0 = Math.min(d.y0, d.y1) * sy;
      ctx.fillStyle = 'rgba(239,68,68,0.20)';
      ctx.fillRect(bx0, by0, Math.abs(d.x1 - d.x0) * sx, Math.abs(d.y1 - d.y0) * sy);
      ctx.strokeStyle = '#FACC15';
      ctx.lineWidth = 1.5;
      ctx.strokeRect(bx0, by0, Math.abs(d.x1 - d.x0) * sx, Math.abs(d.y1 - d.y0) * sy);
    } else if (d.tool === 'eraser' && d.pts.length) {
      const last = d.pts[d.pts.length - 1];
      ctx.strokeStyle = '#38BDF8';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(last[0] * sx, last[1] * sy, Math.max(2, (d.brushSize * sx) / 2), 0, Math.PI * 2);
      ctx.stroke();
    }
  } else if (_rfMem.hoverPt && _rfMem.hoverPt.canvasId === canvas.id && (v.reframeTool === 'brush' || v.reframeTool === 'eraser')) {
    const hp = _rfMem.hoverPt;
    ctx.strokeStyle = v.reframeTool === 'eraser' ? '#38BDF8' : '#FACC15';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(hp.x * sx, hp.y * sy, Math.max(2, (Number(v.reframeBrushSize || 40) * sx) / 2), 0, Math.PI * 2);
    ctx.stroke();
  }
}

function _rfRedrawAllCanvases() {
  ['bRfCanvas', 'pRfCanvas'].forEach(id => {
    const c = document.getElementById(id);
    if (c) _rfDrawOneCanvas(c);
  });
}

function _rfPointerToSrc(canvas, ev) {
  const rect = canvas.getBoundingClientRect();
  const imgW = state.video.reframeFrame0Meta?.width || _rfMem.frame0Img?.naturalWidth || canvas.width;
  const imgH = state.video.reframeFrame0Meta?.height || _rfMem.frame0Img?.naturalHeight || canvas.height;
  const nx = Math.max(0, Math.min(1, (ev.clientX - rect.left) / Math.max(1, rect.width)));
  const ny = Math.max(0, Math.min(1, (ev.clientY - rect.top) / Math.max(1, rect.height)));
  return [nx * imgW, ny * imgH, imgW, imgH];
}

function _rfBindCanvasEvents(canvasId) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || canvas.dataset?.rfBound === '1') return;
  if (canvas.dataset) canvas.dataset.rfBound = '1';
  canvas.addEventListener('pointerdown', ev => {
    if (state.video.reframeMode !== 'erase' || !state.video.reframeFrame0Url) return;
    ev.preventDefault();
    try { canvas.setPointerCapture?.(ev.pointerId); } catch {}
    const [x, y, imgW, imgH] = _rfPointerToSrc(canvas, ev);
    const tool = ['brush', 'rect', 'eraser'].includes(state.video.reframeTool) ? state.video.reframeTool : 'brush';
    const bs = Math.max(10, Math.min(140, Math.round(numOr(state.video.reframeBrushSize, 40))));
    _rfMem.drag = {
      canvasId, tool, brushSize: bs,
      x0: x, y0: y, x1: x, y1: y,
      pts: [[Math.round(x), Math.round(y)]],
      imgW, imgH,
    };
    _rfDrawOneCanvas(canvas);
  });
  canvas.addEventListener('pointermove', ev => {
    const [x, y] = _rfPointerToSrc(canvas, ev);
    const d = _rfMem.drag;
    if (!d || d.canvasId !== canvasId) {
      if (state.video.reframeMode === 'erase' && state.video.reframeFrame0Url) {
        _rfMem.hoverPt = { canvasId, x, y };
        _rfDrawOneCanvas(canvas);
      }
      return;
    }
    if (d.tool === 'brush' || d.tool === 'eraser') {
      const rx = Math.round(x), ry = Math.round(y);
      const last = d.pts[d.pts.length - 1];
      if (!last || (rx - last[0]) * (rx - last[0]) + (ry - last[1]) * (ry - last[1]) >= 9) {
        d.pts.push([rx, ry]);
      }
      const half = d.brushSize / 2;
      d.x0 = Math.max(0, Math.min(d.x0, x - half));
      d.y0 = Math.max(0, Math.min(d.y0, y - half));
      d.x1 = Math.min(d.imgW, Math.max(d.x1, x + half));
      d.y1 = Math.min(d.imgH, Math.max(d.y1, y + half));
    } else {
      d.x1 = x; d.y1 = y;
    }
    _rfDrawOneCanvas(canvas);
  });
  canvas.addEventListener('pointerleave', () => {
    if (_rfMem.hoverPt?.canvasId === canvasId) {
      _rfMem.hoverPt = null;
      _rfDrawOneCanvas(canvas);
    }
  });
  const finish = ev => {
    const d = _rfMem.drag;
    if (!d || d.canvasId !== canvasId) return;
    _rfMem.drag = null;
    const maxF = Math.max(0, (state.video.reframeFrame0Meta?.aligned_frames || 124) - 1);
    if (d.tool === 'brush' || d.tool === 'eraser') {
      if (ev && typeof ev.clientX === 'number') {
        const [ex, ey] = _rfPointerToSrc(canvas, ev);
        const rx = Math.round(ex), ry = Math.round(ey);
        const last = d.pts[d.pts.length - 1];
        if (!last || rx !== last[0] || ry !== last[1]) d.pts.push([rx, ry]);
      }
      const half = d.brushSize / 2;
      const x0 = Math.round(Math.max(0, Math.min(d.x0, d.pts[0][0] - half)));
      const y0 = Math.round(Math.max(0, Math.min(d.y0, d.pts[0][1] - half)));
      const x1 = Math.round(Math.min(d.imgW, Math.max(d.x1, d.pts[0][0] + half)));
      const y1 = Math.round(Math.min(d.imgH, Math.max(d.y1, d.pts[0][1] + half)));
      state.video.reframeRegions = [...(state.video.reframeRegions || []), {
        shape: d.tool,
        points: d.pts,
        brush_size: d.brushSize,
        blockify: d.tool === 'brush' && !!state.video.reframeBlockifyBrush,
        x0, y0, x1, y1,
        start_frame: 0, end_frame: maxF,
      }];
      _rfClearPreviews();
      renderReframePanel();
      invokeAction('schedulePreview');
      return;
    }
    const x0 = Math.round(Math.max(0, Math.min(d.x0, d.x1)));
    const y0 = Math.round(Math.max(0, Math.min(d.y0, d.y1)));
    const x1 = Math.round(Math.min(d.imgW, Math.max(d.x0, d.x1)));
    const y1 = Math.round(Math.min(d.imgH, Math.max(d.y0, d.y1)));
    if (x1 - x0 >= 8 && y1 - y0 >= 8) {
      state.video.reframeRegions = [...(state.video.reframeRegions || []), {
        shape: 'rect', x0, y0, x1, y1, start_frame: 0, end_frame: maxF,
      }];
      _rfClearPreviews();
      renderReframePanel();
      invokeAction('schedulePreview');
    } else {
      _rfRedrawAllCanvases();
    }
  };
  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', finish);
}

function _rfBuildModeBarHtml() {
  const m = state.video.reframeMode || 'classic';
  return `<div class="seg rf-mode-bar">
    <button type="button" class="seg-item ${m === 'classic' ? 'active' : ''}" onclick="setVideoReframeMode('classic')">经典重绘 / FaceFix</button>
    <button type="button" class="seg-item ${m === 'outpaint' ? 'active' : ''}" onclick="setVideoReframeMode('outpaint')">AI 一键扩画幅</button>
    <button type="button" class="seg-item ${m === 'erase' ? 'active' : ''}" onclick="setVideoReframeMode('erase')">涂抹/框选救片</button>
  </div>`;
}

function _rfRegionBadge(r, i) {
  if (r.shape === 'eraser') return `<span class="badge b-amber mono">🧹 橡皮 #${i + 1}</span>`;
  if (r.shape === 'brush' && !r.blockify) return `<span class="badge b-blue mono">🖌️ 涂抹 #${i + 1}</span>`;
  if (r.shape === 'brush' && r.blockify) return `<span class="badge b-blue mono">⬜ 块化 #${i + 1}</span>`;
  return `<span class="badge b-blue mono">⬜ 框选 #${i + 1}</span>`;
}

function _rfBuildPanelHtml(pfx) {
  const v = state.video;
  const rm = v.reframeMode || 'classic';
  if (rm === 'classic') return '';
  const hasRf = _rfIsLoraInstalled();
  const hasPika = _rfIsPikaInstalled();
  const [tw, th] = _rfTargetDims();
  const meta = v.reframeFrame0Meta;
  const prep = v.reframePrepPreview;
  const regions = v.reframeRegions || [];
  const alignedF = meta?.aligned_frames || 0;
  const tool = ['brush', 'rect', 'eraser'].includes(v.reframeTool) ? v.reframeTool : 'brush';
  const hasRepImg = !!v.reframeRefImagePath;

  const missHtml = (!hasRf || !hasPika)
    ? `<div class="rf-miss-bar"><span>⚠ ${!hasRf ? '未检测到 ReFrameVideo-H3-LoRA-v1.safetensors (0.56 GB)' : '未检测到 Pika Ref2VA 6步加速 LoRA'}</span><button type="button" class="btn btn-sm btn-blue" onclick="openModelsHighlight('reframe')">去模型管家下载</button></div>`
    : '';

  const refDropHtml = rm === 'erase'
    ? `<div class="rf-ref-box">
        <div class="lbl" style="margin:0;"><span>替换为指定图片（可选 · 留空则纯擦除补背景）</span>${hasRepImg ? '<span class="badge b-blue mono">&lt;Picture 2&gt;</span>' : ''}</div>
        ${v.reframeRefImageUrl
          ? `<div class="drop rf-ref-drop filled" onclick="pickFile('reframeRef')">
              <div class="rf-ref-thumb-row">
                <img src="${esc(v.reframeRefImageThumbUrl || v.reframeRefImageUrl)}" alt="replace ref" />
                <div class="rf-ref-meta"><b data-i18n-skip>${esc(v.reframeRefImageName || '替换参考图')}</b><span class="sub">H3-Image 将融合此图进首帧，Ref2VA 同步锁特征</span></div>
                <button type="button" class="btn btn-sm" onclick="event.stopPropagation();pickFile('reframeRef')">更换</button>
                <button type="button" class="btn btn-sm" onclick="event.stopPropagation();clearReframeReplaceRef()">清除</button>
              </div>
            </div>`
          : `<div class="drop rf-ref-drop" onclick="pickFile('reframeRef')"><div style="font-size:12px;font-weight:600;">拖入或点击上传替换参考图（PNG / JPG / WebP）</div><div class="sub">留空 = 纯擦除补背景；上传后将自动作为 &lt;Picture 2&gt; 融入涂抹区</div></div>`}
      </div>`
    : '';

  const bodyHtml = rm === 'outpaint'
    ? `<div class="rf-aspect-row">${_RF_ASPECTS.map(([val, lbl]) => `<button type="button" class="rf-aspect-btn ${(v.reframeTargetAspect || '16:9') === val ? 'active' : ''}" onclick="setReframeAspect('${val}')">${lbl}</button>`).join('')}</div>
      <div class="rf-canvas-wrap${v.reframeFrame0Url ? '' : ' is-empty'}">${v.reframeFrame0Url ? `<canvas id="${pfx}RfCanvas"></canvas>` : `<div class="rf-canvas-empty" role="button" tabindex="0" onclick="pickFile('vidCanvas')">拖入视频到此处，或点击上传原视频底板（MP4 / MOV / MKV / WebM）· 实时预览平灰 RGB(128,128,128) 扩画幅构图</div>`}</div>
      <div class="rf-sliders">
        <label>水平位置 <span class="mono" id="${pfx}RfAxLbl">${Math.round((v.reframeAnchorX ?? 0.5) * 100)}%</span><input type="range" min="0" max="1" step="0.02" value="${v.reframeAnchorX ?? 0.5}" oninput="setReframeField('anchorX',this.value)" /></label>
        <label>垂直位置 <span class="mono" id="${pfx}RfAyLbl">${Math.round((v.reframeAnchorY ?? 0.5) * 100)}%</span><input type="range" min="0" max="1" step="0.02" value="${v.reframeAnchorY ?? 0.5}" oninput="setReframeField('anchorY',this.value)" /></label>
        <label>源画面缩放 <span class="mono" id="${pfx}RfZmLbl">${Number(v.reframeZoom ?? 1).toFixed(2)}×</span><input type="range" min="0.4" max="1.6" step="0.02" value="${v.reframeZoom ?? 1}" oninput="setReframeField('zoom',this.value)" /></label>
      </div>
      <div class="rf-quick-anchors">
        <button type="button" class="btn btn-sm" onclick="setReframeQuickAnchor(0.5,0.5)">居中</button>
        <button type="button" class="btn btn-sm" onclick="setReframeQuickAnchor(0,0.5)">左置</button>
        <button type="button" class="btn btn-sm" onclick="setReframeQuickAnchor(1,0.5)">右置</button>
        <button type="button" class="btn btn-sm" onclick="setReframeQuickAnchor(0.5,0)">置顶</button>
        <button type="button" class="btn btn-sm" onclick="setReframeQuickAnchor(0.5,1)">置底</button>
        <span class="rf-meta-pill mono">${tw}×${th}${alignedF ? ` · ${alignedF}f` : ''}</span>
      </div>`
    : `<div class="rf-toolbar">
        <div class="seg" style="padding:2px;">
          <button type="button" class="seg-item ${tool === 'brush' ? 'active' : ''}" onclick="setReframeField('tool','brush')">🖌️ 自由涂抹</button>
          <button type="button" class="seg-item ${tool === 'rect' ? 'active' : ''}" onclick="setReframeField('tool','rect')">⬜ 矩形框选</button>
          <button type="button" class="seg-item ${tool === 'eraser' ? 'active' : ''}" onclick="setReframeField('tool','eraser')">🧹 橡皮擦</button>
        </div>
        <div style="display:flex;gap:5px;align-items:center;">
          <button type="button" class="btn btn-sm" onclick="undoReframeRegion()" ${regions.length ? '' : 'disabled'}>撤销</button>
          <button type="button" class="btn btn-sm" onclick="clearReframeRegions()" ${regions.length ? '' : 'disabled'}>清空</button>
        </div>
      </div>
      <div class="rf-brush-row">
        ${(tool === 'brush' || tool === 'eraser') ? `<label class="rf-brush-size"><span>笔刷粗细</span><input type="range" min="10" max="140" step="2" value="${Math.round(numOr(v.reframeBrushSize, 40))}" oninput="setReframeField('brushSize',this.value)" /><span class="mono" id="${pfx}RfBrushLbl">${Math.round(numOr(v.reframeBrushSize, 40))}px</span></label>` : ''}
        <div class="rf-check-row">
          <label><input type="checkbox" ${v.reframeShowGrid !== false ? 'checked' : ''} onchange="setReframeField('showGrid',this.checked)" /> 显示 32×32 对齐格</label>
          <label><input type="checkbox" ${v.reframeBlockifyBrush ? 'checked' : ''} onchange="setReframeField('blockifyBrush',this.checked)" /> 纯擦人时自动矩形化</label>
        </div>
      </div>
      <div class="rf-canvas-wrap${v.reframeFrame0Url ? '' : ' is-empty'}">${v.reframeFrame0Url ? `<canvas id="${pfx}RfCanvas"></canvas>` : `<div class="rf-canvas-empty" role="button" tabindex="0" onclick="pickFile('vidCanvas')">拖入视频到此处，或点击上传原视频底板 · 载入首帧后直接自由涂抹或框选区域</div>`}</div>
      <div class="rf-notice hidden" id="${pfx}RfMaskTip" style="margin-top:4px;"></div>
      <div class="sub">自由涂抹保留真实笔迹形状（闭合圈自动填实），外扩 24px 缓冲带后贴合 32×32×(1+4+4) 潜空间方格；虚线黄格即实际重绘单元。</div>
      ${regions.length ? `<div class="rf-region-list">${regions.map((r, i) => `<div class="rf-region-item">${_rfRegionBadge(r, i)}<span class="mono">[${Math.round(r.x0)},${Math.round(r.y0)}–${Math.round(r.x1)},${Math.round(r.y1)}]</span><label>起帧 <input type="number" class="mono" min="0" value="${r.start_frame ?? 0}" oninput="updateReframeRegionSpan(${i},'start_frame',this.value)" /></label><label>止帧 <input type="number" class="mono" min="0" value="${r.end_frame ?? ''}" oninput="updateReframeRegionSpan(${i},'end_frame',this.value)" /></label><button type="button" class="btn btn-sm" onclick="removeReframeRegion(${i})">删</button></div>`).join('')}</div>` : ''}
      ${refDropHtml}`;

  const prepHtml = prep
    ? `<div class="rf-preview-grid">
        <div class="rf-preview-card"><span>灰底粗剪 rough_cut 首帧</span><img src="${esc(prep.rough_cut_f0_url)}" alt="rough cut" /></div>
        <div class="rf-preview-card"><span>${v.reframeFirstFrameUrl ? '首帧补全 picture_1（将直接复用）' : '32×32 无损对齐遮罩首帧'}</span><img src="${esc(v.reframeFirstFrameUrl || prep.aligned_mask_f0_url)}" alt="preview" /></div>
      </div>
      <div class="rf-actions">
        ${prep.suggested_prompt ? `<button type="button" class="btn btn-sm" onclick="applyReframeSuggestedPrompt()">填入推荐 6 段式提示词</button>` : ''}
        ${v.reframeFirstFrameUrl ? `<span class="badge b-green">✓ 生成视频时将直接复用此首帧</span><button type="button" class="btn btn-sm" onclick="clearReframeFirstFrame()">清除首帧</button>` : ''}
      </div>`
    : '';

  const aiBusy = _rfMem.busyAiAnalyze || _rfMem.busyAiPolish;
  const targetLabel = rm === 'outpaint'
    ? '外扩边缘内容提示（可选，支持中文）'
    : (hasRepImg ? '替换融合说明（可选，支持中文）' : '擦除后背景填补提示（可选，支持中文）');
  const targetPh = rm === 'outpaint'
    ? '如 延续两侧暗色调舞台墙面与木地板'
    : (hasRepImg ? '如 自然放在桌面右侧，匹配顶光阴影' : '如 空置的深色地板与栏杆');

  return `<div class="rf-panel">
    <div class="rf-notice"><span>⚠️</span><span>${_RF_REALISTIC_NOTICE}</span></div>
    ${missHtml}
    ${bodyHtml}
    <div class="rf-ai-bar">
      <button type="button" class="btn btn-sm btn-blue" onclick="runReframeAiAnalyze(this)" ${aiBusy || !v.canvasPath ? 'disabled' : ''}>${_rfMem.busyAiAnalyze ? '识别中...' : '✨ AI 看图自动识别'}</button>
      <button type="button" class="btn btn-sm" onclick="runReframeAiPolish(this)" ${aiBusy ? 'disabled' : ''}>${_rfMem.busyAiPolish ? '扩写中...' : '✨ AI 扩写并编译双词'}</button>
      <span class="badge b-green ${v.reframeFirstFramePrompt ? '' : 'hidden'}" id="${pfx}RfCompiledBadge">✓ 已编译首帧 + 六段式双词 <button type="button" class="btn btn-sm" style="padding:0 5px;margin-left:3px;" onclick="clearReframeFirstFramePrompt()">重置</button></span>
    </div>
    <div class="g2">
      <div><div class="lbl">场景环境描述（支持中文，可点 AI 自动识别）</div><input type="text" value="${esc(v.reframeSceneDesc || '')}" placeholder="如 昏暗室内舞台，冷色聚光灯慢推镜头" oninput="setReframeField('sceneDesc',this.value)" /></div>
      <div><div class="lbl">${targetLabel}</div><input type="text" value="${esc(v.reframeTargetDesc || '')}" placeholder="${targetPh}" oninput="setReframeField('targetDesc',this.value)" /></div>
    </div>
    <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
      <input type="checkbox" ${v.reframeAutoFirstFrame !== false ? 'checked' : ''} onchange="setReframeField('autoFirstFrame',this.checked)" />
      <span>自动用 H3-Image 补全首帧（强烈推荐，大幅提升整段稳定性）</span>
    </label>
    <div class="rf-actions">
      <button type="button" class="btn btn-sm" onclick="runReframePreparePreview()" ${_rfMem.busyPrep ? 'disabled' : ''}>${_rfMem.busyPrep ? '生成中...' : '预览灰底与 32px 遮罩'}</button>
      <button type="button" class="btn btn-sm btn-blue" onclick="runReframeFirstFramePreview()" ${_rfMem.busyFirstFrame ? 'disabled' : ''}>${_rfMem.busyFirstFrame ? 'H3-Image 补全中...' : '生成并预览首帧补全 (H3-Image)'}</button>
    </div>
    ${prepHtml}
  </div>`;
}

export function renderReframePanel() {
  const m = state.video.reframeMode || 'classic';
  const showReframe = m === 'outpaint' || m === 'erase';
  [['b', 'bv'], ['p', 'pv']].forEach(([sp, lp]) => {
    const bar = document.getElementById(lp + 'ReframeModeBar');
    if (bar) bar.innerHTML = _rfBuildModeBarHtml();
    const classic = document.getElementById(lp + 'ClassicInpaintWrap');
    if (classic) classic.classList.toggle('hidden', showReframe);
    const root = document.getElementById(lp + 'ReframeRoot');
    if (root) {
      root.classList.toggle('hidden', !showReframe);
      if (showReframe) {
        root.innerHTML = _rfBuildPanelHtml(sp);
        _rfBindCanvasEvents(sp + 'RfCanvas');
      } else {
        root.innerHTML = '';
      }
    }
  });
  if (showReframe) {
    if (state.video.reframeFrame0Url) _rfEnsureImageLoaded(state.video.reframeFrame0Url);
    _rfRedrawAllCanvases();
  }
}

export function initVideoReframe() {
  renderReframePanel();
}

registerActions({
  initVideoReframe,
  renderReframePanel,
  onReframeCanvasChanged,
  onReframeReplaceRefChanged,
  clearReframeReplaceRef,
  clearReframeFirstFramePrompt,
  setVideoReframeMode,
  setReframeAspect,
  setReframeField,
  setReframeQuickAnchor,
  undoReframeRegion,
  clearReframeRegions,
  removeReframeRegion,
  updateReframeRegionSpan,
  clearReframeFirstFrame,
  applyReframeSuggestedPrompt,
  runReframeAiAnalyze,
  runReframeAiPolish,
  runReframePreparePreview,
  runReframeFirstFramePreview,
  applyReframePresetParams,
  applyReframeReplayParams,
  getReframeTargetInfo,
});
