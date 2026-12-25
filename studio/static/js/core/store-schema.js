/* ============================================================================
 * Tela Studio Core Store, Constants, Field Schema & Workspace Prefs Migrator
 * ========================================================================== */

export const VIDEO_SIZES = {
  '0.1':  { '16:9':'448x256',  '21:9':'512x224', '9:16':'256x448',  '4:3':'384x288',  '3:4':'288x384',  '1:1':'320x320' },
  '0.38': { '16:9':'832x480',  '21:9':'928x416',  '9:16':'480x832',  '4:3':'704x544',  '3:4':'544x704',  '1:1':'608x608' },
  '0.4':  { '16:9':'832x480',  '21:9':'960x416',  '9:16':'480x832',  '4:3':'736x544',  '3:4':'544x736',  '1:1':'640x640' },
  '0.5':  { '16:9':'928x544',  '21:9':'1088x448', '9:16':'544x928',  '4:3':'832x608',  '3:4':'608x832',  '1:1':'704x704' },
  '0.57': { '16:9':'1024x576', '21:9':'1120x480', '9:16':'576x1024', '4:3':'864x640',  '3:4':'640x864',  '1:1':'768x768' },
  '0.7':  { '16:9':'1120x640', '21:9':'1280x544', '9:16':'640x1120', '4:3':'960x736',  '3:4':'736x960',  '1:1':'832x832' },
  '0.98': { '16:9':'1312x736', '21:9':'1504x640', '9:16':'736x1312', '4:3':'1152x864', '3:4':'864x1152', '1:1':'992x992' },
  '1.5':  { '16:9':'1632x928', '21:9':'1856x800', '9:16':'928x1632', '4:3':'1408x1056','3:4':'1056x1408','1:1':'1216x1216' },
  '2.0':  { '16:9':'1888x1056','21:9':'2144x928', '9:16':'1056x1888','4:3':'1632x1216','3:4':'1216x1632','1:1':'1408x1408' },
};

export const IMAGE_SIZES = {
  '9:16|1mp':'736x1312',  '9:16|2mp':'1088x1920', '9:16|4mp':'1536x2720', '9:16|6mp':'1856x3296', '9:16|8mp':'2144x3808', '9:16|12mp':'2592x4608', '9:16|16mp':'3072x5440',
  '3:4|1mp':'864x1152',   '3:4|2mp':'1248x1664',  '3:4|4mp':'1728x2304',  '3:4|6mp':'2112x2816',  '3:4|8mp':'2432x3264',  '3:4|12mp':'3008x4000',  '3:4|16mp':'3456x4608',
  '4:3|1mp':'1152x864',   '4:3|2mp':'1664x1248',  '4:3|4mp':'2304x1728',  '4:3|6mp':'2816x2112',  '4:3|8mp':'3264x2432',  '4:3|12mp':'4000x3008',  '4:3|16mp':'4608x3456',
  '16:9|1mp':'1312x736',  '16:9|2mp':'1920x1088', '16:9|4mp':'2560x1440', '16:9|6mp':'3296x1856', '16:9|8mp':'3840x2176', '16:9|12mp':'4608x2592', '16:9|16mp':'5120x2880',
  '21:9|1mp':'1536x672',  '21:9|2mp':'2176x928',  '21:9|4mp':'3040x1312', '21:9|6mp':'3744x1600', '21:9|8mp':'4320x1856', '21:9|12mp':'5280x2272', '21:9|16mp':'6112x2624',
  '1:1|1mp':'1024x1024',  '1:1|2mp':'1408x1408',  '1:1|4mp':'2048x2048',  '1:1|6mp':'2464x2464',  '1:1|8mp':'2816x2816',  '1:1|12mp':'3456x3456',  '1:1|16mp':'4096x4096',
};

export const PIKA_6STEP_KNOTS = '1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0';
export const GAL_PAGE_SIZE = 8;
export const MAX_TERM_LINES = 2000;
export const DEFAULT_STEP = { swap: 'ps-2', video: 'pv-2', image: 'pi-2', upscale: 'pu-1' };
export const HW_DOCK_STORAGE_KEY = 'tela.ui.hwDockCollapsed';
export const TELA_REF_DRAG_MIME = 'application/x-tela-ref-idx';
export const ANSI_16 = [
  '#1e293b', '#ef4444', '#22c55e', '#eab308', '#3b82f6', '#a855f7', '#06b6d4', '#e2e8f0',
  '#64748b', '#f87171', '#4ade80', '#facc15', '#60a5fa', '#c084fc', '#22d3ee', '#ffffff'
];
export const downloadStateLabels = {
  pending: '未开始', downloading: '下载中', verifying: '校验并入库中',
  installed: '已入库', failed: '失败', cancelled: '已取消'
};
export const MODEL_DOWNLOAD_SOURCE_NAMES = {
  auto: '自动智能',
  hf_mirror: 'HF-Mirror 国内镜像',
  huggingface: 'HuggingFace 官方直连',
  modelscope: 'ModelScope 魔搭直连（默认）'
};
export const WORKSPACE_PREFS_KEY = 'tela.ui.workspace_prefs.v1';

export const lastDraftSent = { video: '', swap: '', image: '' };
export const refPopState = { el: null, at: 0, items: [], idx: 0 };

export const state = {
  swap: {
    engine: 'ref2va',
    rolePath: '', roleUrl: '', roleName: '',
    vidPath: '', vidUrl: '', vidName: '', vidMeta: null,
    extraRefs: [], refmods: [], maskPath: '', maskName: '',
    pins: '', keyframeUntil: 0.9, roleInputMode: 'character', lastCutInfo: null,
    target: '', roleDesc: '', charType: 'realistic', isTurnaround: false, blurMode: 'none',
    aspect: 'auto', mp: '0.98', customW: 736, customH: 1312, durMode: 'preview_5s', startSec: 0,
    lora: 'auto', loraStr: 1.0, extraLoras: [], customPrompt: '', sceneNote: '',
    sparkReblockReuse: 'on', spectral: 'off',
    dualPass: { enabled: false, splitStep: 0, sampler: 'euler', sparkMode: 'off', lora: 'none', loraStrength: 1.0, extraLoras: [] },
    upscaleMode: 'off',
    upscaler: 'off', upscalerScale: 2, upscalerQuant: 'int8',
    upscalerDetail: 1.0, upscalerInterval: 15, upscalerColorFix: 'lab', upscalerTile: 0, lastUpscaler: 'relayvsr',
    latentUpscaler: 'off', lastLatentUpscaler: '3d_conv_v1', latentUpscalerMode: 'split',
    latentUpscalerS1: 0, latentUpscalerS2: 0, latentUpscalerSplitSigma: '',
    latentUpscalerDenoise: 0.45, latentUpscalerScale: 2, latentUpscalerSize: '', latentUpscalerSteps: 0,
    controlnet: 'off', controlMedia: '', controlName: '', controlStrength: 1.0, controlStart: 0.0, controlEnd: 1.0,
    dials: [],
    activePreset: null,
    begPlugins: { latent: false, pixel: false },
    outName: '', batchCount: 1, batchSeedMode: 'random'
  },
  video: {
    submode: 'standard',
    singlePath: '', singleUrl: '', singleName: '',
    multiItems: [], // {path, url, name, media_type, sizeMode, promptOnly}
    firstPath: '', firstUrl: '', firstName: '',
    lastPath: '', lastUrl: '', lastName: '',
    audioPath: '', audioName: '',
    canvasPath: '', canvasUrl: '', canvasName: '',
    maskPath: '', maskUrl: '', maskName: '',
    dubPath: '', dubName: '', dubUrl: '', dubMeta: null,
    extendPath: '', extendName: '', extendUrl: '', extendMeta: null,
    extendFrames: 0, extendAt: '', extendNoAudio: false, extendSoft: false,
    maskInvert: false, maskGrow: 0, maskFeather: 8, denoise: 0.85, diffDiffusion: 'auto', facefix: false,
    reframeMode: 'classic', // 'classic' | 'outpaint' | 'erase'
    reframeTargetAspect: '16:9',
    reframeAnchorX: 0.5,
    reframeAnchorY: 0.5,
    reframeZoom: 1.0,
    reframeRegions: [], // [{x0,y0,x1,y1,start_frame,end_frame}]
    reframeMaskBlendBand: 24,
    reframeAutoFirstFrame: true,
    reframeFirstFramePath: '',
    reframeFirstFrameUrl: '',
    reframePrepPreview: null,
    reframeFrame0Url: '',
    reframeFrame0Meta: null,
    reframeSceneDesc: '',
    reframeTargetDesc: '',
    reframeTool: 'brush', // 'brush' | 'rect' | 'eraser'
    reframeBrushSize: 40,
    reframeBlockifyBrush: false,
    reframeShowGrid: true,
    reframeRefImagePath: '',
    reframeRefImageUrl: '',
    reframeRefImageThumbUrl: '',
    reframeRefImageName: '',
    reframeFirstFramePrompt: '',
    refmods: [],
    shotsMode: 'frames', // frames | refmod
    shotsFollowFirst: true,
    shotsSplitExport: false,
    shotsRefs: [], // {path, url, name, media_type, sizeMode, promptOnly}
    shots: [{ prompt: '', seconds: 5, chain: true }, { prompt: '', seconds: 5, chain: true }],
    prompt: '', aspect: '16:9', mp: '0.98', customW: 1280, customH: 736, seconds: 5, durCustomMode: false,
    audioMode: 'generate', lora: 'auto', loraStr: 1.0, extraLoras: [],
    sparkReblockReuse: 'on', spectral: 'off',
    dualPass: { enabled: false, splitStep: 0, sampler: 'euler', sparkMode: 'off', lora: 'none', loraStrength: 1.0, extraLoras: [] },
    upscaleMode: 'off',
    upscaler: 'off', upscalerScale: 2, upscalerQuant: 'int8',
    upscalerDetail: 1.0, upscalerInterval: 15, upscalerColorFix: 'lab', upscalerTile: 0, lastUpscaler: 'relayvsr',
    latentUpscaler: 'off', lastLatentUpscaler: '3d_conv_v1', latentUpscalerMode: 'split',
    latentUpscalerS1: 0, latentUpscalerS2: 0, latentUpscalerSplitSigma: '',
    latentUpscalerDenoise: 0.45, latentUpscalerScale: 2, latentUpscalerSize: '', latentUpscalerSteps: 0,
    controlnet: 'off', controlMedia: '', controlName: '', controlStrength: 1.0, controlStart: 0.0, controlEnd: 1.0,
    dials: [],
    proCustomized: false,
    activePreset: null,
    begPlugins: { latent: false, pixel: false },
    outName: '', batchCount: 1, batchSeedMode: 'random'
  },
  image: {
    submode: 'standard',
    refs: [], // {path, url, name, sizeMode, promptOnly}
    canvasPath: '', canvasUrl: '', canvasName: '',
    maskPath: '', maskUrl: '', maskName: '',
    maskInvert: false, maskGrow: 0, maskFeather: 12, denoise: 0.75, diffDiffusion: 'auto', facefix: false,
    refmods: [],
    prompt: '', aspect: '9:16', mp: '4mp', customW: 1536, customH: 2720, lora: 'none', loraStr: 0.8, extraLoras: [],
    colorMatch: 'off', upscaler: 'off', upscalerScale: 2, upscalerQuant: 'int8',
    upscalerDetail: 1.0, upscalerInterval: 15, upscalerColorFix: 'lab', upscalerTile: 0, lastUpscaler: 'relayvsr',
    dials: [],
    activePreset: null,
    begPlugins: { latent: false, pixel: false },
    outName: '', batchCount: 1, batchSeedMode: 'random'
  },
  upscale: {
    inputPath: '', inputUrl: '', inputThumbUrl: '', inputName: '', inputMediaType: '', inputMeta: null,
    upscaler: 'relayvsr', scale: 2, quant: 'int8',
    detail: 1.0, interval: 15, colorFix: 'lab', batchSize: 0, overlap: 2, tile: 0, tileOverlap: 64, noise: 1.0,
    relayvsrChunkMode: 'auto', relayvsrChunkSec: 30, relayvsrChunkOverlap: 0,
    outName: '', batchCount: 1, batchSeedMode: 'random'
  }
};

export class EventBus {
  constructor() {
    this._listeners = new Map();
  }
  on(event, fn) {
    if (typeof fn !== 'function') return () => {};
    let set = this._listeners.get(event);
    if (!set) {
      set = new Set();
      this._listeners.set(event, set);
    }
    set.add(fn);
    return () => this.off(event, fn);
  }
  off(event, fn) {
    this._listeners.get(event)?.delete(fn);
  }
  emit(event, payload) {
    const set = this._listeners.get(event);
    if (!set || !set.size) return;
    for (const fn of [...set]) {
      try { fn(payload); } catch {}
    }
  }
}

const MUTABLE_STORE_DEFAULTS = {
  appStatus: () => null,
  recipes: () => [],
  promptBank: () => ({ temp: [], saved: [] }),
  galleryItems: () => [],
  galPageByTask: () => ({ swap: 1, video: 1, image: 1, upscale: 1 }),
  galStarredOnly: () => false,
  stagePromptExpandedByTask: () => ({}),
  autoShutdownSnap: () => ({ enabled: false, delay_sec: 180, countdown_active: false, remaining_sec: 0, shutdown_at_epoch: null, reason: '' }),
  _autoShutdownTimer: () => null,
  _shutdownPromptedOnce: () => false,
  activeStageItem: () => null,
  mode: () => 'beginner',
  task: () => 'swap',
  activeRecipeId: () => '',
  expertOverride: () => false,
  lastPreviewPlan: () => null,
  previewTimer: () => null,
  previewSeq: () => 0,
  mgrPrec: () => 'int4',
  mgrPkgs: () => new Set(['swap']),
  parsedComfyCache: () => null,
  filePickTarget: () => '',
  sseSource: () => null,
  taskPollTimer: () => null,
  taskLogText: () => '',
  logAutoScroll: () => true,
  _logScrollRaf: () => 0,
  _logProgrammaticScroll: () => false,
  _logProgTimer: () => null,
  taskLogRawLines: () => [],
  refmodDraftRefs: () => [],
  pendingShotRefmodAttach: () => null,
  pendingSingleShotIdx: () => -1,
  queueSnap: () => ({ paused: false, active: null, pending: [], pending_count: 0, total_queued: 0, history_count: 0, system_busy: false, system_title: '' }),
  historyItems: () => [],
  historySelected: () => new Set(),
  historySearchTimer: () => null,
  taskDrawerTab: () => 'queue',
  mcpStatus: () => null,
  pendingQueueMode: () => false,
  lastSeenCompletionSeq: () => 0,
  _galleryReloadPromise: () => null,
  _submittingGen: () => false,
  aiVidPromptFailed: () => false,
  _promptExpandTarget: () => null,
  _promptExpandShotIdx: () => -1,
  _promptExpandNoCut: () => false,
  _layoutStickyObserver: () => null,
  _hwTimer: () => null,
  activeRefDrag: () => null,
  readinessKey: () => '',
  modelReadiness: () => null,
  preflightPlan: () => null,
  userCollapsedLog: () => false,
  modelDownloadTask: () => null,
  _swapPipState: () => null,
  cfgVramBudgetMode: () => 'recommended',
  activeSettingsTab: () => 'models',
  _settingsSnapshot: () => null,
  _settingsAutoSaving: () => false,
  updateInfo: () => null,
  updateChecking: () => false,
  _integrityLocked: () => false,
  _ackedBootId: () => '',
  _workspacePrefsReady: () => false,
  _wsSaveTimer: () => null,
};

export class StudioStore {
  constructor() {
    this.bus = new EventBus();
    this._batchDepth = 0;
    this._batchChanged = new Set();
    this._data = {
      state,
      lastDraftSent,
      refPopState,
    };
    for (const [k, init] of Object.entries(MUTABLE_STORE_DEFAULTS)) {
      this._data[k] = init();
      Object.defineProperty(this, k, {
        configurable: true,
        enumerable: true,
        get: () => this._data[k],
        set: (val) => {
          if (Object.is(this._data[k], val)) return;
          this._data[k] = val;
          if (this._batchDepth > 0) {
            this._batchChanged.add(k);
          } else {
            this.bus.emit(`change:${k}`, val);
            this.bus.emit('change', { keys: [k] });
          }
        },
      });
    }
    ['state', 'lastDraftSent', 'refPopState'].forEach(refKey => {
      Object.defineProperty(this, refKey, {
        configurable: true,
        enumerable: true,
        get: () => this._data[refKey],
      });
    });
  }

  get(key) {
    return this._data[key];
  }

  set(key, val) {
    if (key in MUTABLE_STORE_DEFAULTS) {
      this[key] = val;
    } else {
      if (Object.is(this._data[key], val)) return;
      this._data[key] = val;
      if (this._batchDepth > 0) this._batchChanged.add(key);
      else {
        this.bus.emit(`change:${key}`, val);
        this.bus.emit('change', { keys: [key] });
      }
    }
  }

  batch(fn) {
    this._batchDepth += 1;
    try {
      return fn(this);
    } finally {
      this._batchDepth -= 1;
      if (this._batchDepth === 0 && this._batchChanged.size > 0) {
        const keys = [...this._batchChanged];
        this._batchChanged.clear();
        for (const k of keys) this.bus.emit(`change:${k}`, this._data[k]);
        this.bus.emit('change', { keys });
      }
    }
  }

  on(event, fn) { return this.bus.on(event, fn); }
  off(event, fn) { return this.bus.off(event, fn); }
  emit(event, payload) { return this.bus.emit(event, payload); }
}

export const store = new StudioStore();

// Install configurable live globalThis getters/setters forwarding directly to store.<key>
// so both ESM modules and Node VM / CJS harness evaluations share identical mutable state.
const _globalDescriptors = {};
for (const k of Object.keys(MUTABLE_STORE_DEFAULTS)) {
  _globalDescriptors[k] = {
    configurable: true,
    enumerable: true,
    get() { return store._data[k]; },
    set(val) { store[k] = val; },
  };
}
Object.defineProperties(globalThis, _globalDescriptors);
Object.assign(globalThis, {
  VIDEO_SIZES,
  IMAGE_SIZES,
  PIKA_6STEP_KNOTS,
  GAL_PAGE_SIZE,
  MAX_TERM_LINES,
  DEFAULT_STEP,
  HW_DOCK_STORAGE_KEY,
  TELA_REF_DRAG_MIME,
  ANSI_16,
  downloadStateLabels,
  MODEL_DOWNLOAD_SOURCE_NAMES,
  WORKSPACE_PREFS_KEY,
  lastDraftSent,
  refPopState,
  state,
  EventBus,
  StudioStore,
  store,
});

export const DEPRECATED_UI_ALIASES = {
  root: {
    expert_override: 'expertOverride',
    ui_mode: 'mode',
    active_task: 'task',
  },
  video: {
    video_submode: 'submode',
    shots_mode: 'shotsMode',
    shots_follow_first: 'shotsFollowFirst',
    shots_split_export: 'shotsSplitExport',
    audio_mode: 'audioMode',
    lora_strength: 'loraStr',
    spark_reblock_reuse: 'sparkReblockReuse',
    upscale_mode: 'upscaleMode',
    upscaler_scale: 'upscalerScale',
    upscaler_quant: 'upscalerQuant',
    upscaler_detail: 'upscalerDetail',
    upscaler_interval: 'upscalerInterval',
    upscaler_color_fix: 'upscalerColorFix',
    upscaler_tile: 'upscalerTile',
    latent_upscaler: 'latentUpscaler',
    latent_upscaler_mode: 'latentUpscalerMode',
    latent_upscaler_s1: 'latentUpscalerS1',
    latent_upscaler_s2: 'latentUpscalerS2',
    latent_upscaler_split_sigma: 'latentUpscalerSplitSigma',
    latent_upscaler_denoise: 'latentUpscalerDenoise',
    latent_upscaler_scale: 'latentUpscalerScale',
    latent_upscaler_size: 'latentUpscalerSize',
    controlnet_strength: 'controlStrength',
    controlnet_start: 'controlStart',
    controlnet_end: 'controlEnd',
    diff_diffusion: 'diffDiffusion',
    mask_grow: 'maskGrow',
    mask_feather: 'maskFeather',
    mask_invert: 'maskInvert',
    extend_frames: 'extendFrames',
    extend_at: 'extendAt',
    extend_no_audio: 'extendNoAudio',
    extend_soft: 'extendSoft',
    batch_count: 'batchCount',
    batch_seed_mode: 'batchSeedMode',
  },
  swap: {
    swap_engine: 'engine',
    char_type: 'charType',
    is_turnaround: 'isTurnaround',
    blur_mode: 'blurMode',
    duration_mode: 'durMode',
    start_sec: 'startSec',
    lora_strength: 'loraStr',
    spark_reblock_reuse: 'sparkReblockReuse',
    upscale_mode: 'upscaleMode',
    upscaler_scale: 'upscalerScale',
    upscaler_quant: 'upscalerQuant',
    upscaler_detail: 'upscalerDetail',
    upscaler_interval: 'upscalerInterval',
    upscaler_color_fix: 'upscalerColorFix',
    upscaler_tile: 'upscalerTile',
    latent_upscaler: 'latentUpscaler',
    latent_upscaler_mode: 'latentUpscalerMode',
    latent_upscaler_s1: 'latentUpscalerS1',
    latent_upscaler_s2: 'latentUpscalerS2',
    latent_upscaler_split_sigma: 'latentUpscalerSplitSigma',
    latent_upscaler_denoise: 'latentUpscalerDenoise',
    latent_upscaler_scale: 'latentUpscalerScale',
    latent_upscaler_size: 'latentUpscalerSize',
    controlnet_strength: 'controlStrength',
    controlnet_start: 'controlStart',
    controlnet_end: 'controlEnd',
    keyframe_until: 'keyframeUntil',
    batch_count: 'batchCount',
    batch_seed_mode: 'batchSeedMode',
  },
  image: {
    image_submode: 'submode',
    lora_strength: 'loraStr',
    color_match: 'colorMatch',
    upscaler_scale: 'upscalerScale',
    upscaler_quant: 'upscalerQuant',
    upscaler_detail: 'upscalerDetail',
    upscaler_interval: 'upscalerInterval',
    upscaler_color_fix: 'upscalerColorFix',
    upscaler_tile: 'upscalerTile',
    diff_diffusion: 'diffDiffusion',
    mask_grow: 'maskGrow',
    mask_feather: 'maskFeather',
    mask_invert: 'maskInvert',
    batch_count: 'batchCount',
    batch_seed_mode: 'batchSeedMode',
  },
  upscale: {
    color_fix: 'colorFix',
    batch_size: 'batchSize',
    tile_overlap: 'tileOverlap',
    batch_count: 'batchCount',
    batch_seed_mode: 'batchSeedMode',
    relayvsr_chunk_mode: 'relayvsrChunkMode',
    relayvsr_chunk_sec: 'relayvsrChunkSec',
    relayvsr_chunk_overlap_frames: 'relayvsrChunkOverlap',
  },
};

const _DISALLOWED_PATH_KEYS = new Set([
  'singlePath', 'singleUrl', 'singleName',
  'firstPath', 'firstUrl', 'firstName',
  'lastPath', 'lastUrl', 'lastName',
  'audioPath', 'audioName',
  'canvasPath', 'canvasUrl', 'canvasName',
  'maskPath', 'maskUrl', 'maskName',
  'dubPath', 'dubUrl', 'dubName', 'dubMeta',
  'extendPath', 'extendUrl', 'extendName', 'extendMeta',
  'rolePath', 'roleUrl', 'roleName',
  'vidPath', 'vidUrl', 'vidName', 'vidMeta',
  'inputPath', 'inputUrl', 'inputName', 'inputMediaType', 'inputMeta',
  'controlMedia', 'controlName',
  'multiItems', 'refs', 'extraRefs', 'shots', 'shotsRefs',
]);

function _sanitizeSection(src, aliasMap) {
  if (!src || typeof src !== 'object') return undefined;
  const out = {};
  for (const [k, v] of Object.entries(src)) {
    if (_DISALLOWED_PATH_KEYS.has(k) || k.endsWith('Path') || k.endsWith('Url')) continue;
    const mapped = aliasMap?.[k] || k;
    if (_DISALLOWED_PATH_KEYS.has(mapped) || mapped.endsWith('Path') || mapped.endsWith('Url')) continue;
    if (!(mapped in out)) out[mapped] = v;
  }
  for (const [k, v] of Object.entries(src)) {
    if (_DISALLOWED_PATH_KEYS.has(k) || k.endsWith('Path') || k.endsWith('Url')) continue;
    if (!aliasMap?.[k]) out[k] = v;
  }
  return out;
}

export const SchemaMigrator = {
  migrateWorkspaceObject(obj) {
    if (!obj || typeof obj !== 'object') return null;
    const out = {};
    for (const [k, v] of Object.entries(obj)) {
      if (k === 'video' || k === 'swap' || k === 'image' || k === 'upscale') continue;
      if (k === 'controls') {
        out.controls = (v && typeof v === 'object') ? { ...v } : {};
        continue;
      }
      const mapped = DEPRECATED_UI_ALIASES.root[k] || k;
      if (!(mapped in out)) out[mapped] = v;
    }
    for (const [k, v] of Object.entries(obj)) {
      if (k === 'video' || k === 'swap' || k === 'image' || k === 'upscale' || k === 'controls') continue;
      if (!DEPRECATED_UI_ALIASES.root[k]) out[k] = v;
    }
    ['video', 'swap', 'image', 'upscale'].forEach(sec => {
      if (obj[sec] && typeof obj[sec] === 'object') {
        out[sec] = _sanitizeSection(obj[sec], DEPRECATED_UI_ALIASES[sec]);
      }
    });
    return out;
  },
};

export const FieldSchema = {
  video: {
    aspect: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: '16:9' },
    mp: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: '0.98' },
    seconds: { scope: 'shared', effectiveWhen: st => st.submode !== 'shots', inactiveFallback: 5 },
    audioMode: { scope: 'shared', effectiveWhen: st => st.submode !== 'inpaint', inactiveFallback: 'generate' },
    lora: { scope: 'recipe_carry', effectiveWhen: () => true, inactiveFallback: 'auto' },
    loraStr: { scope: 'recipe_carry', effectiveWhen: st => st.lora !== 'none', inactiveFallback: 1.0 },
    sparkReblockReuse: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'on' },
    latentUpscaler: { scope: 'shared', effectiveWhen: st => st.submode !== 'inpaint', inactiveFallback: 'off' },
    upscaler: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'off' },
    controlnet: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'off' },
    extendFrames: { scope: 'shared', effectiveWhen: st => st.submode === 'extend', inactiveFallback: 0 },
    extendAt: { scope: 'pro_only', effectiveWhen: st => store.mode === 'pro' && st.submode === 'extend', inactiveFallback: '' },
    extendNoAudio: { scope: 'shared', effectiveWhen: st => st.submode === 'extend', inactiveFallback: false },
    extendSoft: { scope: 'shared', effectiveWhen: st => st.submode === 'extend', inactiveFallback: false },
    pvGuidance: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: '' },
    pvSlg: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: '' },
    pvRefinerRes: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'auto' },
    pvMetaMode: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'embed' },
  },
  swap: {
    engine: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'ref2va' },
    aspect: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'auto' },
    mp: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: '0.98' },
    durMode: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'preview_5s' },
    blurMode: { scope: 'shared', effectiveWhen: st => st.engine !== 'viggle_edit', inactiveFallback: 'none' },
    lora: { scope: 'recipe_carry', effectiveWhen: () => true, inactiveFallback: 'auto' },
    latentUpscaler: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'off' },
    upscaler: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'off' },
    psGuidance: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: '' },
    psSlg: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: '' },
    psRefinerRes: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'auto' },
    psMetaMode: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'embed' },
  },
  image: {
    aspect: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: '9:16' },
    mp: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: '4mp' },
    lora: { scope: 'recipe_carry', effectiveWhen: () => true, inactiveFallback: 'none' },
    colorMatch: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'off' },
    upscaler: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'off' },
    piGuidance: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: '' },
    piSlg: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: '' },
    piRefinerRes: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'auto' },
    piMetaMode: { scope: 'pro_only', effectiveWhen: () => store.mode === 'pro', inactiveFallback: 'embed' },
  },
  upscale: {
    upscaler: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'relayvsr' },
    scale: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 2 },
    quant: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'int8' },
    colorFix: { scope: 'shared', effectiveWhen: () => true, inactiveFallback: 'lab' },
  },
  getMeta(kind, field) {
    return this[kind]?.[field] || null;
  },
  resolveEffectiveValue(kind, field, st) {
    const meta = this.getMeta(kind, field);
    const val = st?.[field];
    if (!meta || typeof meta.effectiveWhen !== 'function') return val;
    return meta.effectiveWhen(st) ? val : meta.inactiveFallback;
  },
};

export function _pickCtrlVals(ids) {
  const out = {};
  ids.forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    if (el.type === 'checkbox') out[id] = !!el.checked;
    else out[id] = el.value ?? '';
  });
  return out;
}

export function captureWorkspacePrefs() {
  return {
    v: 1,
    mode: store.mode,
    task: store.task,
    expertOverride: !!store.expertOverride,
    video: {
      submode: state.video.submode,
      shotsMode: state.video.shotsMode,
      shotsFollowFirst: state.video.shotsFollowFirst !== false,
      shotsSplitExport: !!state.video.shotsSplitExport,
      aspect: state.video.aspect,
      mp: state.video.mp,
      customW: state.video.customW,
      customH: state.video.customH,
      seconds: state.video.seconds,
      durCustomMode: !!state.video.durCustomMode,
      audioMode: state.video.audioMode === 'custom_file' ? 'generate' : (state.video.audioMode || 'generate'),
      lora: state.video.lora,
      loraStr: state.video.loraStr,
      sparkReblockReuse: state.video.sparkReblockReuse || 'on',
      upscaleMode: state.video.upscaleMode || 'off',
      upscaler: state.video.upscaler || 'off',
      upscalerScale: state.video.upscalerScale || 2,
      upscalerQuant: state.video.upscalerQuant || 'int8',
      upscalerDetail: state.video.upscalerDetail ?? 1.0,
      upscalerInterval: state.video.upscalerInterval ?? 15,
      upscalerColorFix: state.video.upscalerColorFix || 'lab',
      upscalerTile: state.video.upscalerTile || 0,
      latentUpscaler: state.video.latentUpscaler || 'off',
      latentUpscalerMode: state.video.latentUpscalerMode || 'split',
      latentUpscalerS1: state.video.latentUpscalerS1 || 0,
      latentUpscalerS2: state.video.latentUpscalerS2 || 0,
      latentUpscalerSplitSigma: state.video.latentUpscalerSplitSigma || '',
      latentUpscalerDenoise: state.video.latentUpscalerDenoise ?? 0.45,
      latentUpscalerScale: state.video.latentUpscalerScale || 2,
      latentUpscalerSize: state.video.latentUpscalerSize || '',
      latentUpscalerSteps: state.video.latentUpscalerSteps || 0,
      spectral: state.video.spectral || 'off',
      // controlnet is session-only: its required control media is never persisted,
      // so restoring a bare model filename would create a blocked half-state.
      controlStrength: state.video.controlStrength ?? 1.0,
      controlStart: state.video.controlStart ?? 0.0,
      controlEnd: state.video.controlEnd ?? 1.0,
      denoise: state.video.denoise ?? 0.85,
      diffDiffusion: state.video.diffDiffusion || 'auto',
      facefix: !!state.video.facefix,
      maskGrow: state.video.maskGrow ?? 0,
      maskFeather: state.video.maskFeather ?? 8,
      maskInvert: !!state.video.maskInvert,
      extendFrames: Math.max(0, Math.round(Number(state.video.extendFrames) || 0)),
      extendAt: state.video.extendAt ?? '',
      extendNoAudio: !!state.video.extendNoAudio,
      extendSoft: !!state.video.extendSoft,
      batchCount: state.video.batchCount || 1,
      batchSeedMode: state.video.batchSeedMode || 'random'
    },
    swap: {
      engine: state.swap.engine || 'ref2va',
      charType: state.swap.charType || 'realistic',
      isTurnaround: !!state.swap.isTurnaround,
      blurMode: state.swap.blurMode || 'none',
      aspect: state.swap.aspect || 'auto',
      mp: state.swap.mp || '0.98',
      customW: state.swap.customW,
      customH: state.swap.customH,
      durMode: state.swap.durMode || 'preview_5s',
      startSec: state.swap.startSec || 0,
      lora: state.swap.lora || 'auto',
      loraStr: state.swap.loraStr ?? 1.0,
      sparkReblockReuse: state.swap.sparkReblockReuse || 'on',
      upscaleMode: state.swap.upscaleMode || 'off',
      upscaler: state.swap.upscaler || 'off',
      upscalerScale: state.swap.upscalerScale || 2,
      upscalerQuant: state.swap.upscalerQuant || 'int8',
      upscalerDetail: state.swap.upscalerDetail ?? 1.0,
      upscalerInterval: state.swap.upscalerInterval ?? 15,
      upscalerColorFix: state.swap.upscalerColorFix || 'lab',
      upscalerTile: state.swap.upscalerTile || 0,
      latentUpscaler: state.swap.latentUpscaler || 'off',
      latentUpscalerMode: state.swap.latentUpscalerMode || 'split',
      latentUpscalerS1: state.swap.latentUpscalerS1 || 0,
      latentUpscalerS2: state.swap.latentUpscalerS2 || 0,
      latentUpscalerSplitSigma: state.swap.latentUpscalerSplitSigma || '',
      latentUpscalerDenoise: state.swap.latentUpscalerDenoise ?? 0.45,
      latentUpscalerScale: state.swap.latentUpscalerScale || 2,
      latentUpscalerSize: state.swap.latentUpscalerSize || '',
      latentUpscalerSteps: state.swap.latentUpscalerSteps || 0,
      spectral: state.swap.spectral || 'off',
      controlStrength: state.swap.controlStrength ?? 1.0,
      controlStart: state.swap.controlStart ?? 0.0,
      controlEnd: state.swap.controlEnd ?? 1.0,
      keyframeUntil: state.swap.keyframeUntil ?? 0.9,
      batchCount: state.swap.batchCount || 1,
      batchSeedMode: state.swap.batchSeedMode || 'random'
    },
    image: {
      submode: state.image.submode || 'standard',
      aspect: state.image.aspect || '9:16',
      mp: state.image.mp || '4mp',
      customW: state.image.customW,
      customH: state.image.customH,
      lora: state.image.lora || 'none',
      loraStr: state.image.loraStr ?? 0.8,
      colorMatch: state.image.colorMatch || 'off',
      upscaler: state.image.upscaler || 'off',
      upscalerScale: state.image.upscalerScale || 2,
      upscalerQuant: state.image.upscalerQuant || 'int8',
      upscalerDetail: state.image.upscalerDetail ?? 1.0,
      upscalerInterval: state.image.upscalerInterval ?? 15,
      upscalerColorFix: state.image.upscalerColorFix || 'lab',
      upscalerTile: state.image.upscalerTile || 0,
      denoise: state.image.denoise ?? 0.75,
      diffDiffusion: state.image.diffDiffusion || 'auto',
      facefix: !!state.image.facefix,
      maskGrow: state.image.maskGrow ?? 0,
      maskFeather: state.image.maskFeather ?? 12,
      maskInvert: !!state.image.maskInvert,
      batchCount: state.image.batchCount || 1,
      batchSeedMode: state.image.batchSeedMode || 'random'
    },
    upscale: {
      upscaler: state.upscale.upscaler || 'relayvsr',
      scale: state.upscale.scale || 2,
      quant: state.upscale.quant || 'int8',
      detail: state.upscale.detail ?? 1.0,
      interval: state.upscale.interval ?? 15,
      colorFix: state.upscale.colorFix || 'lab',
      batchSize: state.upscale.batchSize || 0,
      overlap: state.upscale.overlap ?? 2,
      tile: state.upscale.tile || 0,
      tileOverlap: state.upscale.tileOverlap ?? 64,
      noise: state.upscale.noise ?? 1.0,
      batchCount: state.upscale.batchCount || 1,
      batchSeedMode: state.upscale.batchSeedMode || 'random'
    },
    controls: _pickCtrlVals([
      'pvCkpt', 'pvDitQuant', 'pvAttnQuant', 'pvTextEnc', 'pvLoraMode', 'pvLora2', 'pvLora2Str',
      'pvVaeEnc', 'pvVaeDec', 'pvCudaGraph', 'pvRefVlmDrop', 'pvRefCache', 'pvCrf', 'pvPixFmt',
      'pvSampler', 'pvSteps', 'pvCfg', 'pvShift', 'pvKnots', 'pvScheduler', 'pvSpark',
      'pvTau', 'pvWarm', 'pvMinRows', 'pvStepCache', 'pvSpectral', 'pvLuSteps', 'pvWinMode', 'pvWinF', 'pvWinO', 'pvWinBlend', 'pvDwd',
      'pvGuidance', 'pvSlg', 'pvRefinerRes', 'pvMetaMode',
      'psCkpt', 'psDitQuant', 'psAttnQuant', 'psTextEnc', 'psRefTokens', 'psRefCache', 'psVaeDec',
      'psLoraMode', 'psLora2', 'psLora2Str', 'psSampler', 'psSteps', 'psCfg', 'psShift', 'psKnots',
      'psSpark', 'psTau', 'psWarm', 'psMinRows', 'psStepCache', 'psSpectral', 'psLuSteps', 'psWinMode', 'psWinF', 'psWinO',
      'psWinBlend', 'psAudio', 'psCrf', 'psPixFmt', 'psCudaGraph', 'psGuideMp', 'psStyle', 'psKeepBg',
      'psGuidance', 'psSlg', 'psRefinerRes', 'psMetaMode',
      'piCkpt', 'piDitQuant', 'piAttnQuant', 'piTextEnc', 'piVae', 'piLora2', 'piLora2Str',
      'piSteps', 'piCfg', 'piKeepRaw', 'piGuidance', 'piSlg', 'piRefinerRes', 'piMetaMode',
      'pvKeepRaw', 'puCrf', 'puPixFmt'
    ])
  };
}

export function saveWorkspacePrefs(immediate = false) {
  if (!store._workspacePrefsReady) return;
  const write = () => {
    try { localStorage.setItem(WORKSPACE_PREFS_KEY, JSON.stringify(captureWorkspacePrefs())); } catch {}
  };
  clearTimeout(store._wsSaveTimer);
  if (immediate) write();
  else store._wsSaveTimer = setTimeout(write, 120);
}

export function scheduleSaveWorkspacePrefs() {
  saveWorkspacePrefs(false);
}

export function _applyCtrlVals(map) {
  if (!map || typeof map !== 'object') return;
  Object.entries(map).forEach(([id, val]) => {
    const el = document.getElementById(id);
    if (!el) return;
    if (el.type === 'checkbox') el.checked = !!val;
    else if (el.tagName === 'SELECT') {
      const s = String(val ?? '');
      if ([...(el.options || [])].some(o => o.value === s)) el.value = s;
    } else if (val !== undefined && val !== null) {
      el.value = String(val);
    }
  });
}

export function restoreWorkspacePrefs() {
  try {
    const raw = localStorage.getItem(WORKSPACE_PREFS_KEY);
    if (!raw) return false;
    const parsed = JSON.parse(raw);
    const p = SchemaMigrator.migrateWorkspaceObject(parsed);
    if (!p || typeof p !== 'object') return false;
    const call = (name, ...args) => {
      if (typeof globalThis[name] === 'function') return globalThis[name](...args);
    };
    if (typeof p.expertOverride === 'boolean' && p.expertOverride !== store.expertOverride) {
      call('toggleExpertOverride', p.expertOverride, { skipSave: true });
    }
    if (p.video) {
      const v = p.video;
      if (v.customW) state.video.customW = Number(v.customW);
      if (v.customH) state.video.customH = Number(v.customH);
      if (v.submode) call('setVidSubmode', v.submode);
      if (v.shotsMode) call('setShotsMode', v.shotsMode, { silent: true });
      call('syncShotsFollowFirst', v.shotsFollowFirst !== false);
      call('syncShotsSplitExport', !!v.shotsSplitExport);
      if (v.aspect) call('syncVidField', 'aspect', v.aspect);
      if (v.mp) call('syncVidField', 'mp', v.mp);
      if (v.seconds) call('syncVidField', 'seconds', v.seconds, { keepCustom: !!v.durCustomMode });
      if (v.audioMode) call('syncVidField', 'audio', v.audioMode);
      if (v.lora) call('syncVidField', 'lora', v.lora, { skipAlign: true, silent: true });
      if (v.loraStr != null) call('syncVidField', 'loraStr', v.loraStr);
      if (v.sparkReblockReuse) call('syncSparkReblockReuse', 'video', v.sparkReblockReuse);
      if (v.latentUpscaler) call('syncLatentUpscale', 'video', 'latentUpscaler', v.latentUpscaler);
      if (v.latentUpscalerMode) call('syncLatentUpscale', 'video', 'mode', v.latentUpscalerMode);
      if (v.latentUpscalerDenoise != null) call('syncLatentUpscale', 'video', 'denoise', v.latentUpscalerDenoise);
      if (v.latentUpscalerScale) call('syncLatentUpscale', 'video', 'scaleSel', v.latentUpscalerSize ? 'custom' : v.latentUpscalerScale);
      if (v.latentUpscalerSize) call('syncLatentUpscale', 'video', 'size', v.latentUpscalerSize);
      if (v.latentUpscalerSteps != null) call('syncLatentUpscale', 'video', 'steps', v.latentUpscalerSteps);
      if (v.spectral) state.video.spectral = v.spectral;
      if (v.upscaler) call('syncChainedUpscale', 'video', 'upscaler', v.upscaler);
      // Never restore a persisted controlnet selection: control media is not
      // persisted, so a restored model would hard-block generation with missing --control.
      if (v.extendFrames != null) call('syncExtendField', 'frames', v.extendFrames);
      if (v.extendAt != null) call('syncExtendField', 'at', v.extendAt);
      if (v.extendNoAudio != null) call('syncExtendField', 'noAudio', !!v.extendNoAudio);
      if (v.extendSoft != null) call('syncExtendField', 'soft', !!v.extendSoft);
      state.video.batchCount = Number(v.batchCount) || 1;
      state.video.batchSeedMode = v.batchSeedMode || 'random';
    }
    if (p.swap) {
      const s = p.swap;
      if (s.customW) state.swap.customW = Number(s.customW);
      if (s.customH) state.swap.customH = Number(s.customH);
      if (s.engine) call('setSwapEngine', s.engine, { preserveCkpt: true, preserveMp: true, silent: true });
      if (s.charType) call('setSwapCharType', s.charType);
      if (s.isTurnaround != null) call('syncSwapField', 'turn', !!s.isTurnaround);
      if (s.blurMode) call('syncSwapField', 'blur', s.blurMode);
      if (s.aspect) call('syncSwapField', 'aspect', s.aspect);
      if (s.mp) call('syncSwapField', 'mp', s.mp);
      if (s.durMode) call('syncSwapField', 'dur', s.durMode);
      if (s.startSec != null) call('syncSwapField', 'start', s.startSec);
      if (s.lora) call('syncSwapField', 'lora', s.lora);
      if (s.loraStr != null) call('syncSwapField', 'loraStr', s.loraStr);
      if (s.sparkReblockReuse) call('syncSparkReblockReuse', 'swap', s.sparkReblockReuse);
      if (s.latentUpscaler) call('syncLatentUpscale', 'swap', 'latentUpscaler', s.latentUpscaler);
      if (s.latentUpscalerMode) call('syncLatentUpscale', 'swap', 'mode', s.latentUpscalerMode);
      if (s.latentUpscalerSteps != null) call('syncLatentUpscale', 'swap', 'steps', s.latentUpscalerSteps);
      if (s.spectral) state.swap.spectral = s.spectral;
      if (s.upscaler) call('syncChainedUpscale', 'swap', 'upscaler', s.upscaler);
      state.swap.batchCount = Number(s.batchCount) || 1;
      state.swap.batchSeedMode = s.batchSeedMode || 'random';
    }
    if (p.image) {
      const im = p.image;
      if (im.customW) state.image.customW = Number(im.customW);
      if (im.customH) state.image.customH = Number(im.customH);
      if (im.submode) call('setImgSubmode', im.submode);
      if (im.aspect) call('syncImgField', 'aspect', im.aspect);
      if (im.mp) call('syncImgField', 'mp', im.mp);
      if (im.lora) call('syncImgField', 'lora', im.lora);
      if (im.loraStr != null) call('syncImgField', 'loraStr', im.loraStr);
      if (im.colorMatch) call('syncImgField', 'colorMatch', im.colorMatch);
      if (im.upscaler) call('syncChainedUpscale', 'image', 'upscaler', im.upscaler);
      state.image.batchCount = Number(im.batchCount) || 1;
      state.image.batchSeedMode = im.batchSeedMode || 'random';
    }
    if (p.upscale) {
      const u = p.upscale;
      if (u.upscaler) call('syncUpscaleField', 'upscaler', u.upscaler);
      if (u.scale) call('syncUpscaleField', 'scale', u.scale);
      if (u.quant) call('syncUpscaleField', 'quant', u.quant);
      if (u.colorFix) call('syncUpscaleField', 'colorFix', u.colorFix);
      state.upscale.batchCount = Number(u.batchCount) || 1;
      state.upscale.batchSeedMode = u.batchSeedMode || 'random';
    }
    _applyCtrlVals(p.controls);
    document.getElementById('pvNegWrap')?.classList?.toggle('hidden', Number(document.getElementById('pvCfg')?.value || 1) <= 1);
    document.getElementById('pvWinManualRow')?.classList?.toggle('hidden', document.getElementById('pvWinMode')?.value !== 'manual');
    document.getElementById('psWinManualRow')?.classList?.toggle('hidden', document.getElementById('psWinMode')?.value !== 'manual');
    if (p.mode && (p.mode === 'beginner' || p.mode === 'pro') && p.mode !== store.mode) call('setMode', p.mode);
    if (p.task && ['swap', 'video', 'image', 'upscale'].includes(p.task) && p.task !== store.task) call('setTask', p.task);
    call('syncBatchUiFromState');
    return true;
  } catch {
    return false;
  }
}

export function resetWorkspacePrefs() {
  clearTimeout(store._wsSaveTimer);
  store._workspacePrefsReady = false;
  try {
    if (typeof localStorage.removeItem === 'function') {
      localStorage.removeItem(WORKSPACE_PREFS_KEY);
      localStorage.removeItem('tela_beginner_last_v1');
    } else {
      localStorage.setItem(WORKSPACE_PREFS_KEY, '');
      localStorage.setItem('tela_beginner_last_v1', '');
    }
  } catch {}
  state.video.extendFrames = 0;
  state.video.extendAt = '';
  state.video.extendNoAudio = false;
  state.video.extendSoft = false;
  state.video.spectral = 'off';
  state.swap.spectral = 'off';
  state.video.latentUpscalerSteps = 0;
  state.swap.latentUpscalerSteps = 0;
  _applyCtrlVals({
    pvGuidance: '', pvSlg: '', pvRefinerRes: 'auto', pvMetaMode: 'embed', pvSpectral: 'off', pvLuSteps: '0',
    psGuidance: '', psSlg: '', psRefinerRes: 'auto', psMetaMode: 'embed', psSpectral: 'off', psLuSteps: '0',
    piGuidance: '', piSlg: '', piRefinerRes: 'auto', piMetaMode: 'embed',
  });
  if (typeof globalThis.toast === 'function') globalThis.toast('已恢复默认工作区参数');
  if (typeof window !== 'undefined' && window.location && typeof window.location.reload === 'function') {
    setTimeout(() => { try { window.location.reload(); } catch {} }, 180);
  }
}

Object.assign(globalThis, {
  _pickCtrlVals,
  captureWorkspacePrefs,
  saveWorkspacePrefs,
  scheduleSaveWorkspacePrefs,
  _applyCtrlVals,
  restoreWorkspacePrefs,
  resetWorkspacePrefs,
});
