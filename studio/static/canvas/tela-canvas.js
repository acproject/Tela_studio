/* Tela LibTV-style local infinite canvas. No external API or paid service. */
(function () {
  'use strict';

  const LS_KEY = 'tela_libtv_canvas_v1';
  const PRESET_KEY = 'tela_libtv_prompt_presets_v1';
  const CONFIG_CENTER_KEY = 'tela_libtv_config_center_v1';
  const PATCH_CURRENT_VERSION = '1.0.12';
  const CONFIG_ALLOWED_FIELDS = new Set([
    'prompt', 'title', 'audioMode', 'keepRaw',
    'aspect', 'mp', 'seconds', 'batch', 'seed', 'seedMode'
  ]);
  const CONFIG_MEDIA_ACTIONS = new Set([
    'pick-ref', 'pick-first', 'pick-last', 'pick-audio', 'pick-canvas', 'pick-mask',
    'remove-ref', 'remove-first', 'remove-last', 'remove-audio', 'remove-canvas', 'remove-mask',
    'edit-mask', 'mask-clear', 'mask-save', 'pick-frame', 'use-frame', 'cancel-pick-frame',
    'open-stage', 'generate', 'create-continuation'
  ]);
  const PATCH_REPO_OWNER = 'Alice414';
  const PATCH_REPO_NAME = 'tela-infinite-canvas';
  const PATCH_REPO_BRANCH = 'main';
  const PATCH_MANIFEST_PATH = 'patch-manifest.json';
  const PATCH_MANIFEST_URLS = [
    `https://raw.githubusercontent.com/${PATCH_REPO_OWNER}/${PATCH_REPO_NAME}/${PATCH_REPO_BRANCH}/${PATCH_MANIFEST_PATH}`,
    `https://cdn.jsdelivr.net/gh/${PATCH_REPO_OWNER}/${PATCH_REPO_NAME}@${PATCH_REPO_BRANCH}/${PATCH_MANIFEST_PATH}`,
    `https://cdn.statically.io/gh/${PATCH_REPO_OWNER}/${PATCH_REPO_NAME}/${PATCH_REPO_BRANCH}/${PATCH_MANIFEST_PATH}`
  ];
  const PATCH_REPO_URL = `https://github.com/${PATCH_REPO_OWNER}/${PATCH_REPO_NAME}`;
  const patchUpdate = {
    status: 'idle',
    checkedAt: '',
    latest: '',
    notes: '',
    releaseUrl: PATCH_REPO_URL,
    updateAvailable: false,
    compatible: true,
    reason: '',
    error: '',
    assetUrl: '',
    expectedSha256: '',
    manifestFiles: [],
    install: { phase: 'idle', pct: 0, message: '', ok: false, error: '', backupName: '' },
    backups: []
  };
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const TYPE_META = {
    text: { label: '文本', icon: 'T', width: 300 },
    script: { label: '脚本分镜', icon: '剧', width: 350 },
    image: { label: '图片生成', icon: '图', width: 330 },
    video: { label: '视频生成', icon: '影', width: 350 },
    audio: { label: '音频素材', icon: '音', width: 300 },
    asset: { label: '角色/场景/素材', icon: '材', width: 310 },
    continuation: { label: '视频续写', icon: '续', width: 320 }
  };

  let canvas = null;
  let stage = null;
  let world = null;
  let edgeSvg = null;
  let tempPath = null;
  let marqueeEl = null;
  let menu = null;
  let toastWrap = null;
  let state = { project: '未命名画布', canvasMode: 'free', foolproof: true, nodes: [], edges: [], groups: [], view: { x: 80, y: 70, z: 1 }, selectedId: null, selectedIds: [], selectedEdgeId: null };
  let configPresetCache = [];
  let configTaskFilter = 'all';
  let configModelStatus = null;
  let configOpenPreviousMode = 'free';
  let configSelectionCommitted = false;
  let undoStack = [];
  let undoGuard = false;
  let historyEnabled = false;
  let editHistoryPushed = new Set();
  let assetAllItems = [];
  let assetItems = [];
  let assetPage = 1;
  let assetTotalPages = 1;
  let assetLoading = false;
  let assetCategory = 'video';
  let assetSelectMode = false;
  const selectedAssetKeys = new Set();
  const nodeEls = new Map();
  const pollTimers = new Map();
  let edgeObserver = null;
  let edgeRaf = 0;
  let mentionPopup = null;
  let mentionState = null;
  let saveTimer = null;
  let drag = null;
  let fileDragDepth = 0;
  let connecting = null;
  let fileTarget = null;
  let playerEl = null;
  let playerNodeId = '';
  let playerTimer = null;
  let playerHudSource = null;
  let playerStartedAt = 0;
  let playerElapsed = 0;
  let playerMove = null;
  let playerResize = null;

  function uid(prefix = 'n') {
    return prefix + '_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, ch => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[ch]);
  }

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function clamp(v, min, max) { return Math.max(min, Math.min(max, Number(v) || 0)); }

  function toast(msg, type = '') {
    if (!toastWrap) return;
    const el = document.createElement('div');
    el.className = 'tc-toast ' + type;
    el.textContent = msg;
    toastWrap.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transform = 'translateY(-4px)'; setTimeout(() => el.remove(), 220); }, 3600);
  }

  function apiJson(url, opts = {}) {
    if (window.apiJson) return window.apiJson(url, opts);
    return fetch(url, { cache: 'no-store', headers: { 'Content-Type': 'application/json' }, ...opts }).then(async r => {
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.detail || data.message || ('HTTP ' + r.status));
      return data;
    });
  }

  function compareVersions(left, right) {
    const norm = v => String(v || '').replace(/^v/i, '').split('.').map(n => Number.parseInt(n, 10) || 0);
    const a = norm(left);
    const b = norm(right);
    for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
      const av = a[i] || 0;
      const bv = b[i] || 0;
      if (av > bv) return 1;
      if (av < bv) return -1;
    }
    return 0;
  }

  function readStudioVersion() {
    const tag = document.getElementById('verTag');
    const match = String(tag?.textContent || '').match(/v?(\d+\.\d+\.\d+)/);
    return match ? match[1] : '';
  }

  function satisfiesConstraint(version, constraint) {
    if (!version) return true;
    const match = constraint.trim().match(/^([<>=!~]+)?\s*(.+)$/);
    if (!match) return true;
    const op = match[1] || '>=';
    const target = match[2];
    const cmp = compareVersions(version, target);
    if (op === '>=') return cmp >= 0;
    if (op === '<=') return cmp <= 0;
    if (op === '>') return cmp > 0;
    if (op === '<') return cmp < 0;
    if (op === '=') return cmp === 0;
    return true;
  }

  function satisfiesRange(version, range) {
    if (!range || !version) return true;
    return String(range).split(/\s+/).filter(Boolean).every(c => satisfiesConstraint(version, c));
  }

  function checkPatchCompatibility(manifest) {
    const compat = manifest.compatible || {};
    const studio = readStudioVersion();
    const studioRange = compat.tela_studio || compat.compatible_tela || '';
    if (studioRange && !satisfiesRange(studio, studioRange)) {
      return { ok: false, reason: `补丁仅支持 Tela Studio ${studioRange}，当前为 ${studio || '未知版本'}。` };
    }
    if (Number(compat.canvas_schema) && Number(compat.canvas_schema) !== 1) {
      return { ok: false, reason: '当前画布存档结构与补丁版本不匹配。' };
    }
    return { ok: true, reason: '' };
  }

  function renderPatchUpdate() {
    if (!canvas) return;
    const btn = $('#tcUpdateCheck', canvas);
    const badge = $('#tcUpdateBadge', canvas);
    const latest = $('#tcUpdateLatest', canvas);
    const time = $('#tcUpdateTime', canvas);
    const summary = $('#tcUpdateSummary', canvas);
    const notesWrap = $('#tcUpdateNotesWrap', canvas);
    const notes = $('#tcUpdateNotes', canvas);
    const applyBtn = $('#tcUpdateApply', canvas);
    const releaseLink = $('#tcUpdateRelease', canvas);
    const progressWrap = $('#tcUpdateProgressWrap', canvas);
    const progressBar = $('#tcUpdateProgressBar', canvas);
    const progressText = $('#tcUpdateProgressText', canvas);
    const progressMsg = $('#tcUpdateProgressMsg', canvas);
    const backupsWrap = $('#tcUpdateBackupsWrap', canvas);
    const backupsList = $('#tcUpdateBackupsList', canvas);
    if (!btn || !badge) return;

    btn.classList.toggle('has-update', patchUpdate.updateAvailable && patchUpdate.compatible);
    const dot = $('.tc-update-dot', btn);
    if (dot) dot.hidden = !(patchUpdate.updateAvailable && patchUpdate.compatible);

    if (latest) latest.textContent = patchUpdate.latest ? `v${patchUpdate.latest}` : '--';
    if (time) time.textContent = patchUpdate.checkedAt ? `上次检查 ${patchUpdate.checkedAt}` : '';
    if (releaseLink) releaseLink.href = patchUpdate.releaseUrl || PATCH_REPO_URL;

    badge.className = 'tc-update-badge';
    if (patchUpdate.status === 'checking') {
      badge.classList.add('b-blue');
      badge.textContent = '检查中';
      summary.textContent = '正在检查画布补丁版本与兼容信息...';
    } else if (patchUpdate.status === 'error') {
      badge.classList.add('b-amber');
      badge.textContent = '网络暂不可达';
      summary.textContent = patchUpdate.error || '暂时无法连接补丁仓库，请检查网络或代理后重试。';
    } else if (patchUpdate.updateAvailable && !patchUpdate.compatible) {
      badge.classList.add('b-amber');
      badge.textContent = '不兼容';
      summary.textContent = patchUpdate.reason || '当前版本与该补丁不兼容，已停止自动安装。';
    } else if (patchUpdate.updateAvailable) {
      badge.classList.add('b-amber');
      badge.textContent = '发现新补丁';
      summary.textContent = `检测到画布补丁 v${patchUpdate.latest}，当前为 v${PATCH_CURRENT_VERSION}。`;
    } else if (patchUpdate.status === 'latest') {
      badge.classList.add('b-green');
      badge.textContent = '已是最新补丁';
      summary.textContent = `当前画布补丁 v${PATCH_CURRENT_VERSION} 已是最新版本。`;
    } else {
      badge.textContent = '尚未检查';
      summary.textContent = '打开画布后会自动检查补丁版本。';
    }

    const hasNotes = !!patchUpdate.notes && patchUpdate.notes.trim();
    if (notesWrap) notesWrap.hidden = !hasNotes;
    if (notes) notes.textContent = patchUpdate.notes;

    const installing = ['checking', 'downloading', 'validating', 'backup', 'applying', 'rollback'].includes(patchUpdate.install.phase);
    if (applyBtn) {
      applyBtn.hidden = !(patchUpdate.updateAvailable && patchUpdate.compatible);
      applyBtn.disabled = installing;
      applyBtn.textContent = installing ? '正在处理…' : '下载并安装补丁';
    }

    if (progressWrap) {
      const showProgress = installing || patchUpdate.install.phase === 'done' || patchUpdate.install.phase === 'error';
      progressWrap.hidden = !showProgress;
      if (progressBar) progressBar.style.width = `${Math.max(0, Math.min(100, Number(patchUpdate.install.pct) || 0))}%`;
      if (progressText) progressText.textContent = `${Math.max(0, Math.min(100, Number(patchUpdate.install.pct) || 0))}%`;
      if (progressMsg) progressMsg.textContent = patchUpdate.install.message || patchUpdate.install.error || '';
    }

    if (backupsWrap && backupsList) {
      const hasBackups = Array.isArray(patchUpdate.backups) && patchUpdate.backups.length > 0;
      backupsWrap.hidden = !hasBackups;
      if (hasBackups) {
        backupsList.innerHTML = patchUpdate.backups.map(b => {
          const name = esc(b.backup_name || '');
          const time = esc(b.created_at || '');
          const size = Number(b.size_kb || 0).toFixed(1);
          return `<div class="tc-update-backup-row">
            <div><strong>${name}</strong><span class="sub">${time} · ${size} KB</span></div>
            <button type="button" class="tc-btn" data-patch-rollback="${name}">回滚</button>
          </div>`;
        }).join('');
      }
    }
  }

  async function fetchPatchManifest() {
    let lastError = null;
    for (const url of PATCH_MANIFEST_URLS) {
      try {
        const resp = await fetch(url, { cache: 'no-store' });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (!data || typeof data !== 'object') throw new Error('清单 JSON 结构无效');
        return data;
      } catch (err) {
        lastError = err;
      }
    }
    throw lastError || new Error('无法连接补丁清单源');
  }

  async function checkPatchUpdate({ silent = false } = {}) {
    if (!canvas || patchUpdate.status === 'checking') return;
    patchUpdate.status = 'checking';
    patchUpdate.error = '';
    patchUpdate.reason = '';
    renderPatchUpdate();
    try {
      const manifest = await fetchPatchManifest();
      patchUpdate.latest = String(manifest.latest_version || '').replace(/^v/i, '');
      patchUpdate.notes = String(manifest.release_notes || '');
      patchUpdate.releaseUrl = String(manifest.release_url || PATCH_REPO_URL);
      patchUpdate.assetUrl = String(manifest.asset_url || '');
      patchUpdate.expectedSha256 = String(manifest.expected_sha256 || manifest.sha256 || '');
      patchUpdate.manifestFiles = Array.isArray(manifest.files) ? manifest.files.map(String) : [];
      const compatibility = checkPatchCompatibility(manifest);
      patchUpdate.compatible = compatibility.ok;
      patchUpdate.reason = compatibility.reason;
      patchUpdate.updateAvailable = compareVersions(patchUpdate.latest, PATCH_CURRENT_VERSION) > 0;
      patchUpdate.status = 'latest';
      patchUpdate.checkedAt = new Date().toLocaleString('zh-CN', { hour12: false });
      if (!silent && patchUpdate.updateAvailable && patchUpdate.compatible) toast(`发现新画布补丁 v${patchUpdate.latest}`, 'success');
    } catch (err) {
      patchUpdate.status = 'error';
      patchUpdate.error = err.message || String(err);
      patchUpdate.updateAvailable = false;
      patchUpdate.checkedAt = new Date().toLocaleString('zh-CN', { hour12: false });
      if (!silent) toast('画布补丁检查失败：' + patchUpdate.error);
    }
    renderPatchUpdate();
  }

  let patchStatusTimer = null;

  async function syncPatchInstallStatus() {
    const status = await apiJson('/canvas/patch/status');
    patchUpdate.install = {
      phase: status.phase || 'idle',
      pct: Number(status.pct) || 0,
      message: status.message || '',
      ok: !!status.ok,
      error: status.error || '',
      backupName: status.backup_name || ''
    };
    renderPatchUpdate();
    return status;
  }

  async function loadPatchBackups() {
    try {
      const res = await apiJson('/canvas/patch/backups');
      patchUpdate.backups = res.backups || [];
    } catch {
      patchUpdate.backups = [];
    }
    renderPatchUpdate();
  }

  async function installPatch() {
    if (!canvas) return;
    if (!patchUpdate.assetUrl) {
      toast('补丁包尚未发布，暂不能安装。');
      return;
    }
    patchUpdate.install = { phase: 'downloading', pct: 0, message: '正在请求安装补丁…', ok: false, error: '', backupName: '' };
    renderPatchUpdate();
    try {
      await apiJson('/canvas/patch/install', { method: 'POST', body: '{}' });
      if (patchStatusTimer) clearInterval(patchStatusTimer);
      patchStatusTimer = setInterval(async () => {
        try {
          const st = await syncPatchInstallStatus();
          if (['done', 'error'].includes(st.phase)) {
            if (patchStatusTimer) clearInterval(patchStatusTimer);
            patchStatusTimer = null;
            if (st.ok) {
              // 磁盘补丁已替换，但当前页面仍运行旧版内置版本号；直接标记为最新，
              // 避免再用旧版本号复查而误报“发现新补丁”。刷新页面后新内置版本号生效。
              patchUpdate.updateAvailable = false;
              patchUpdate.compatible = true;
              patchUpdate.status = 'latest';
              patchUpdate.install.phase = 'done';
              renderPatchUpdate();
              toast('画布补丁安装完成，刷新页面后生效', 'success');
              void loadPatchBackups();
            }
          }
        } catch (err) {
          if (patchStatusTimer) clearInterval(patchStatusTimer);
          patchStatusTimer = null;
          patchUpdate.install = { phase: 'error', pct: 0, message: '', ok: false, error: err.message || String(err), backupName: '' };
          renderPatchUpdate();
          toast('补丁安装失败：' + (patchUpdate.install.error));
        }
      }, 900);
    } catch (err) {
      patchUpdate.install = { phase: 'error', pct: 0, message: '', ok: false, error: err.message || String(err), backupName: '' };
      renderPatchUpdate();
      toast('补丁安装失败：' + patchUpdate.install.error);
    }
  }

  async function rollbackPatch(backupName) {
    if (!backupName) return;
    try {
      await apiJson('/canvas/patch/rollback', { method: 'POST', body: JSON.stringify({ backup_name: backupName }) });
      toast('已回滚到选定备份', 'success');
      void loadPatchBackups();
      void checkPatchUpdate({ silent: true });
    } catch (err) {
      toast('回滚失败：' + (err.message || err));
    }
  }

  function openPatchUpdateModal() {
    if (!canvas) return;
    $('#tcUpdateModal', canvas).hidden = false;
    renderPatchUpdate();
    void checkPatchUpdate({ silent: false });
    void loadPatchBackups();
  }

  function closePatchUpdateModal() {
    if (!canvas) return;
    $('#tcUpdateModal', canvas).hidden = true;
  }

  function optionValues(id) {
    const el = document.getElementById(id);
    if (!el) return [];
    return Array.from(el.options || []).map(o => o.value).filter(v => v !== '' && v != null);
  }

  function optionPairs(id) {
    const el = document.getElementById(id);
    if (!el) return [];
    return Array.from(el.options || []).map(o => [o.value, o.textContent.trim()]).filter(([v]) => v !== '' && v != null);
  }

  function optionsPairHtml(pairs, current) {
    return pairs.map(([value, label]) => `<option value="${esc(value)}" ${String(value) === String(current) ? 'selected' : ''}>${esc(label || value)}</option>`).join('');
  }

  function pairSelectHtml(id, current, opts = {}) {
    const pairs = optionPairs(id);
    const hasAuto = pairs.some(([value]) => value === 'auto');
    const head = opts.allowEmpty
      ? `<option value="" ${current === '' || current == null ? 'selected' : ''}>${esc(opts.emptyLabel || '自动')}</option>`
      : (hasAuto ? '' : `<option value="auto" ${current === 'auto' ? 'selected' : ''}>${esc(opts.autoLabel || '自动')}</option>`);
    return head + optionsPairHtml(pairs, current);
  }

  function setDomValue(id, value) {
    const el = document.getElementById(id);
    if (el && value !== undefined && value !== null) el.value = value;
  }

  function inferMediaType(pathOrUrl = '') {
    const s = String(pathOrUrl).split('?')[0].toLowerCase();
    if (/\.(mp4|webm|mov|mkv|avi|m4v)$/.test(s)) return 'video';
    if (/\.(mp3|wav|m4a|aac|flac|ogg)$/.test(s)) return 'audio';
    if (/\.(png|jpe?g|webp|gif|bmp|avif)$/.test(s)) return 'image';
    return 'file';
  }

  function defaultData(type) {
    const base = { title: TYPE_META[type]?.label || '节点', status: 'idle', error: '', results: [], current: null };
    if (type === 'text') return { ...base, text: '' };
    if (type === 'script') return { ...base, text: '', shots: [] };
    if (type === 'image') return {
      ...base, prompt: '', aspect: '16:9', mp: '4mp', lora: 'none', loraStr: 0.8,
      batch: 1, seed: -1, seedMode: 'random', cfg: 1, steps: 0, directRefs: [], extraLoras: [],
      imgSubmode: 'standard', canvas: null, mask: null, editImages: [], activeEditImageId: '',
      denoise: 0.75, maskGrow: 0, maskFeather: 12, diffDiffusion: 'auto',
      maskInvert: false, facefix: false,
      checkpoint: 'auto', imgVae: 'auto', textEnc: '', keepRaw: false,
      customW: '', customH: '',
      upscaler: 'off', upScale: 2, upQuant: 'int8', upDetail: 1, upColorFix: 'lab', upTile: 0,
      colorMatch: 'off', extraArgs: '',
      presetId: '', presetValue: '', presetName: '', presetTask: 'image', presetApply: '', presetLocked: false
    };
    if (type === 'video') return {
      ...base, prompt: '', negativePrompt: '', submode: 'standard', aspect: '16:9', mp: '4', seconds: 5,
      lora: 'none', loraStr: 1, extraLoras: [], steps: 0, cfg: 1, shift: '', sampler: 'auto', knots: '',
      presetId: '', presetValue: '', presetName: '', presetTask: 'video', presetApply: '', presetLocked: false,
      batch: 1, seed: -1, seedMode: 'random', audioMode: 'generate',
      checkpoint: 'auto', ditQuant: 'auto', attnQuant: 'auto', textEnc: '',
      lora2: '', lora2Str: 0.8, loraMode: 'auto', dwd: '',
      vaeEnc: 'auto', vaeDec: 'int8', crf: 16, pixFmt: 'yuv420p', cudaGraph: 'auto',
      refVlmDrop: 'auto', refCache: 'off', keepRaw: true,
      customW: '', customH: '',
      sparkMode: 'auto', sparkTau: '', sparkWarm: '', sparkMinRows: '', sparkReblock: 'on',
      stepCache: 'off', scheduler: '', windowBlend: 'auto', windowRope: 'local',
      windowMode: 'auto', windowFrames: 141, windowOverlap: 39, extraArgs: '',
      dualPassEnabled: false, dualPassSplitStep: 0, dualPassSampler: '', dualPassSparkMode: '',
      dualPassLora: '', dualPassLoraStrength: 0.8, dualPassExtraLoras: [],
      latentUpscaler: 'off', latentMode: 'split', latentS1: '', latentS2: '', latentSigma: '',
      latentDenoise: 0.45, latentScale: 2, latentSize: '',
      upscaler: 'off', upScale: 2, upQuant: 'int8', upDetail: 1, upInterval: 15,
      upColorFix: 'lab', upTile: 0,
      directRefs: []
    };
    if (type === 'continuation') return {
      ...base, sourceId: '', capturedFrame: null, frameNodeId: '', frameMode: '', selectTime: ''
    };
    if (type === 'audio') return { ...base, media: null };
    return { ...base, category: 'image', description: '', media: null };
  }

  function loadState() {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        state = {
          project: parsed.project || '未命名画布',
          canvasMode: parsed.canvasMode === 'config' ? 'config' : 'free',
          foolproof: parsed.foolproof !== false,
          nodes: Array.isArray(parsed.nodes) ? parsed.nodes : [],
          edges: Array.isArray(parsed.edges) ? parsed.edges : [],
          groups: Array.isArray(parsed.groups) ? parsed.groups : [],
          view: parsed.view || { x: 80, y: 70, z: 1 },
          selectedId: null,
          selectedIds: [],
          selectedEdgeId: null
        };
        const nodeIds = new Set(state.nodes.map(n => n.id));
        state.groups = state.groups
          .filter(g => g && g.id && Array.isArray(g.nodeIds))
          .map(g => ({
            id: String(g.id),
            name: String(g.name || '分组'),
            nodeIds: [...new Set(g.nodeIds.filter(id => nodeIds.has(id)))],
            color: String(g.color || '#8b7cff')
          }))
          .filter(g => g.nodeIds.length);
        state.nodes.forEach(n => {
          n.data = { ...defaultData(n.type), ...(n.data || {}) };
          if (n.type === 'image' && n.data.mp && /^\d+(?:\.\d+)?$/.test(String(n.data.mp))) {
            n.data.mp = `${n.data.mp}mp`;
          }
          if (n.data.groupId && !state.groups.some(g => g.id === n.data.groupId)) n.data.groupId = '';
          if (n.type === 'image') {
            if (!Array.isArray(n.data.editImages)) n.data.editImages = [];
            if (!n.data.editImages.length && n.data.canvas) {
              n.data.editImages = [{
                id: `edit_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
                image: n.data.canvas,
                mask: n.data.mask || null
              }];
            }
            if (!n.data.activeEditImageId && n.data.editImages[0]) n.data.activeEditImageId = n.data.editImages[0].id;
            const activeEdit = n.data.editImages.find(x => x.id === n.data.activeEditImageId) || n.data.editImages[0];
            if (activeEdit) {
              n.data.activeEditImageId = activeEdit.id;
              n.data.canvas = activeEdit.image || n.data.canvas || null;
              n.data.mask = activeEdit.mask || null;
            }
          }
          if (n.type === 'video') {
            if (!Array.isArray(n.data.extraLoras)) n.data.extraLoras = [];
            if (!Array.isArray(n.data.dualPassExtraLoras)) n.data.dualPassExtraLoras = [];
          }
        });
      }
    } catch (e) { console.warn('canvas load failed', e); }
  }

  function saveState() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      try {
        localStorage.setItem(LS_KEY, JSON.stringify({
          project: state.project,
          canvasMode: state.canvasMode || 'free',
          foolproof: state.foolproof !== false,
          nodes: state.nodes, edges: state.edges, groups: state.groups, view: state.view
        }));
      } catch (e) { toast('画布自动保存失败：本地存储空间可能不足', 'error'); }
    }, 250);
  }

  function canvasSnapshot() {
    return JSON.stringify({ nodes: state.nodes, edges: state.edges, groups: state.groups || [] });
  }

  let historyBatchDepth = 0;
  let historyBatchSnapshot = '';

  function pushHistory(snapshot) {
    if (!historyEnabled || undoGuard) return;
    const snap = snapshot || canvasSnapshot();
    if (historyBatchDepth > 0) {
      if (!historyBatchSnapshot) historyBatchSnapshot = snap;
      return;
    }
    if (undoStack[undoStack.length - 1] === snap) return;
    undoStack.push(snap);
    if (undoStack.length > 60) undoStack.shift();
  }

  function beginHistoryBatch() {
    if (!historyEnabled || undoGuard) return;
    if (historyBatchDepth === 0) historyBatchSnapshot = canvasSnapshot();
    historyBatchDepth++;
  }

  function endHistoryBatch() {
    if (historyBatchDepth <= 0) return;
    historyBatchDepth--;
    if (historyBatchDepth === 0) {
      const snap = historyBatchSnapshot;
      historyBatchSnapshot = '';
      if (snap && undoStack[undoStack.length - 1] !== snap) {
        undoStack.push(snap);
        if (undoStack.length > 60) undoStack.shift();
      }
    }
  }

  function undoCanvas() {
    if (!historyEnabled || !undoStack.length) {
      toast('没有可撤销的画布操作', '');
      return;
    }
    const snap = undoStack.pop();
    try {
      const parsed = JSON.parse(snap);
      undoGuard = true;
      state.nodes = Array.isArray(parsed.nodes) ? parsed.nodes : [];
      state.edges = Array.isArray(parsed.edges) ? parsed.edges : [];
      state.groups = Array.isArray(parsed.groups) ? parsed.groups : [];
      state.selectedIds = [];
      state.selectedId = null;
      state.selectedEdgeId = null;
      renderAll();
      saveState();
      toast('已撤销上一步画布操作', 'success');
    } catch (e) {
      toast('撤销失败：历史记录已损坏', 'error');
    } finally {
      undoGuard = false;
    }
  }

  function getNode(id) { return state.nodes.find(n => n.id === id); }

  function selectedNodeIds() {
    const ids = Array.isArray(state.selectedIds) ? state.selectedIds.filter(Boolean) : [];
    if (!ids.length && state.selectedId) ids.push(state.selectedId);
    return [...new Set(ids)];
  }

  function syncSelectionUi() {
    const ids = new Set(selectedNodeIds());
    $$('.tc-node').forEach(el => el.classList.toggle('selected', ids.has(el.dataset.nodeId)));
    const bar = $('#tcSelectionBar');
    if (bar) {
      bar.classList.toggle('show', ids.size > 1);
      const count = bar.querySelector('[data-selection-count]');
      if (count) count.textContent = String(ids.size);
    }
  }

  function selectNodes(ids, primaryId) {
    const unique = [...new Set((ids || []).filter(Boolean))];
    state.selectedIds = unique;
    state.selectedId = primaryId && unique.includes(primaryId) ? primaryId : (unique[unique.length - 1] || null);
    state.selectedEdgeId = null;
    syncSelectionUi();
    renderEdges();
  }

  function addNode(type, x, y, data = {}, options = {}) {
    pushHistory();
    const meta = TYPE_META[type] || TYPE_META.text;
    const n = {
      id: uid('node'), type, x: Math.round(x), y: Math.round(y), width: meta.width,
      data: { ...defaultData(type), ...data }
    };
    if (!n.data.title || n.data.title === meta.label) n.data.title = meta.label;
    state.nodes.push(n);
    if (!options.silent) {
      state.selectedIds = [n.id];
      state.selectedId = n.id;
      renderAll();
    }
    saveState();
    return n;
  }

  function deleteNodes(ids) {
    const remove = new Set((ids || []).filter(Boolean));
    if (!remove.size) return;
    pushHistory();
    remove.forEach(id => stopPolling(id));
    state.nodes = state.nodes.filter(x => !remove.has(x.id));
    state.edges = state.edges.filter(e => !remove.has(e.from) && !remove.has(e.to));
    state.groups = (state.groups || [])
      .map(g => ({ ...g, nodeIds: g.nodeIds.filter(id => !remove.has(id)) }))
      .filter(g => g.nodeIds.length);
    state.nodes.forEach(n => {
      if (n.data.groupId && !state.groups.some(g => g.id === n.data.groupId)) n.data.groupId = '';
    });
    state.selectedIds = [];
    state.selectedId = null;
    state.selectedEdgeId = null;
    renderAll();
    saveState();
  }

  function deleteNode(id) {
    deleteNodes([id]);
  }

  function duplicateNode(id, opts = {}) {
    const src = getNode(id);
    if (!src) return null;
    pushHistory();
    const copy = JSON.parse(JSON.stringify(src));
    copy.id = uid('node');
    copy.x += opts.offsetX ?? 36;
    copy.y += opts.offsetY ?? 36;
    copy.data.taskId = ''; copy.data.status = 'idle'; copy.data.error = '';
    copy.data.groupId = '';
    copy.data.results = copy.data.results || [];
    state.nodes.push(copy);
    if (!opts.silent) {
      state.selectedIds = [copy.id];
      state.selectedId = copy.id;
      renderAll();
    }
    saveState();
    return copy;
  }

  function addEdge(from, to, toPort = 'refs', options = {}) {
    if (from === to) return;
    const port = toPort || 'refs';
    pushHistory();
    if (port !== 'refs') state.edges = state.edges.filter(e => !(e.to === to && e.toPort === port));
    const exists = state.edges.some(e => e.from === from && e.to === to && e.toPort === port);
    if (exists) return;
    state.edges.push({ id: uid('edge'), from, to, toPort: port });
    if (!options.silent) {
      renderEdges();
      replaceNode(to);
    }
    saveState();
  }

  function deleteEdge(id) {
    const removed = state.edges.find(e => e.id === id);
    if (!removed) return;
    pushHistory();
    state.edges = state.edges.filter(e => e.id !== id);
    state.selectedEdgeId = null;
    renderEdges();
    saveState();
    if (removed) replaceNode(removed.to);
  }

  function incomingEdges(nodeId) { return state.edges.filter(e => e.to === nodeId); }

  function nodeMedia(n) {
    if (!n) return null;
    if (n.data.current && (n.data.current.url || n.data.current.path)) return n.data.current;
    if (n.data.media && (n.data.media.url || n.data.media.path)) return n.data.media;
    const last = (n.data.results || []).slice(-1)[0];
    return last || null;
  }

  function mediaUrl(m) {
    if (!m) return '';
    return m.url || (m.path ? '/outputs/' + String(m.path).replace(/^.*outputs[\\/]/i, '') : '');
  }

  function continuationSource(n) {
    const edge = incomingEdges(n.id).find(e => e.toPort === 'refs');
    return edge ? getNode(edge.from) : null;
  }

  function captureVideoFrame(media, mode, customTime) {
    return new Promise((resolve, reject) => {
      const url = mediaUrl(media);
      if (!url) { reject(new Error('上游视频暂无可用画面')); return; }
      const video = document.createElement('video');
      video.crossOrigin = 'anonymous';
      video.muted = true;
      video.preload = 'metadata';
      video.src = url;
      const cleanup = () => { video.pause(); video.removeAttribute('src'); };
      video.addEventListener('loadedmetadata', () => {
        const dur = video.duration || 0;
        const t = mode === 'first' ? 0 : mode === 'last' ? Math.max(0, dur - 0.05) : (Number(customTime) || 0);
        video.currentTime = Math.min(Math.max(t, 0), dur);
      });
      video.addEventListener('seeked', () => {
        try {
          const w = video.videoWidth, h = video.videoHeight;
          if (!w || !h) throw new Error('视频画面尚未解码');
          const c = document.createElement('canvas');
          c.width = w; c.height = h;
          c.getContext('2d').drawImage(video, 0, 0, w, h);
          c.toBlob(blob => { cleanup(); blob ? resolve(blob) : reject(new Error('静帧导出失败')); }, 'image/png');
        } catch (err) { cleanup(); reject(err); }
      });
      video.addEventListener('error', () => { cleanup(); reject(new Error('视频加载失败，无法取帧')); });
    });
  }

  async function captureFrameFromContinuation(n, mode) {
    const src = continuationSource(n);
    const srcMedia = src ? nodeMedia(src) : null;
    if (!src || !srcMedia || src.data.status !== 'done') {
      toast('等待上游视频任务完成后再取帧', 'error'); return;
    }
    let time = '';
    if (mode === 'custom') {
      const videoEl = nodeEls.get(n.id)?.querySelector('video[data-cont-video]');
      if (!videoEl || !videoEl.duration) { toast('请先在舞台视频上点击选取画面', 'error'); return; }
      time = videoEl.currentTime;
    }
    try {
      const blob = await captureVideoFrame(srcMedia, mode, time);
      const file = new File([blob], `frame_${Date.now()}.png`, { type: 'image/png' });
      let frameNode = n.data.frameNodeId ? getNode(n.data.frameNodeId) : null;
      if (!frameNode) {
        frameNode = addNode('asset', n.x + n.width + 60, n.y, { category: 'image', title: '静帧参考' });
      }
      const frameMedia = await uploadFile(file, frameNode, 'media');
      n.data.capturedFrame = frameMedia;
      n.data.frameNodeId = frameNode.id;
      n.data.frameMode = mode;
      n.data.selectTime = String(time);
      n.data.pickingFrame = false;
      if (!state.edges.some(e => e.from === n.id && e.to === frameNode.id && e.toPort === 'refs')) {
        addEdge(n.id, frameNode.id, 'refs');
      }
      replaceNode(n.id);
      toast('已提取静帧并创建参考节点', 'success');
    } catch (err) {
      toast(err.message || '取帧失败', 'error');
    }
  }

  function createContinuationNode(src) {
    if (!src) return null;
    const cont = addNode('continuation', src.x + src.width + 60, src.y, { sourceId: src.id });
    addEdge(src.id, cont.id, 'refs');
    toast('已创建视频续写节点并连线', 'success');
    return cont;
  }

  let maskEditor = null;

  function closeMaskEditor() {
    if (maskEditor) { maskEditor.remove(); maskEditor = null; }
  }

  function maskEditorCoords(canvas, e) {
    const rect = canvas.getBoundingClientRect();
    return {
      x: (e.clientX - rect.left) * (canvas.width / rect.width),
      y: (e.clientY - rect.top) * (canvas.height / rect.height)
    };
  }

  function setActiveEditImage(n, imageId) {
    const items = Array.isArray(n.data.editImages) ? n.data.editImages : [];
    const item = items.find(x => x.id === imageId) || items[0];
    if (!item?.image) return null;
    n.data.activeEditImageId = item.id;
    n.data.canvas = item.image;
    n.data.mask = item.mask || null;
    return item;
  }

  function closeImagePicker() {
    document.querySelectorAll('.tc-image-picker-mask').forEach(el => el.remove());
  }

  function chooseEditImageThenEdit(n) {
    const items = Array.isArray(n.data.editImages) ? n.data.editImages.filter(x => x?.image) : [];
    if (!items.length) {
      toast('请先上传图片，再打开图片编辑', 'error');
      return;
    }
    closeImagePicker();
    const overlay = document.createElement('div');
    overlay.className = 'tc-image-picker-mask';
    overlay.innerHTML = `
      <div class="tc-image-picker-dialog" role="dialog" aria-modal="true" aria-label="选择要编辑的图片">
        <div class="tc-image-picker-head">
          <b>选择要涂鸦的图片</b>
          <button type="button" class="tc-mini" data-picker-close>取消</button>
        </div>
        <div class="tc-image-picker-grid">
          ${items.map((item, idx) => `
            <button type="button" class="tc-image-picker-card" data-picker-id="${esc(item.id)}">
              ${mediaThumb(item.image)}
              <span>${esc(item.image.name || `图片 ${idx + 1}`)}</span>
              ${item.mask ? '<em>已有遮罩</em>' : ''}
            </button>`).join('')}
        </div>
      </div>`;
    (canvas || document.body).appendChild(overlay);
    overlay.addEventListener('click', e => {
      if (e.target === overlay || e.target.closest('[data-picker-close]')) {
        closeImagePicker();
        return;
      }
      const card = e.target.closest('[data-picker-id]');
      if (!card) return;
      const id = card.dataset.pickerId;
      closeImagePicker();
      openMaskEditor(n, id);
    });
  }

  async function saveMaskBlobLocally(blob, filename) {
    if (window.showSaveFilePicker) {
      const handle = await window.showSaveFilePicker({
        suggestedName: filename,
        types: [{ description: 'PNG 遮罩', accept: { 'image/png': ['.png'] } }]
      });
      const writable = await handle.createWritable();
      await writable.write(blob);
      await writable.close();
      return 'picker';
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return 'download';
  }

  function openMaskEditor(n, imageId) {
    if (imageId) setActiveEditImage(n, imageId);
    const base = n.data.canvas;
    if (!base) { toast('请先上传原图，再打开图片编辑', 'error'); return; }
    closeMaskEditor();

    const wrap = document.createElement('div');
    wrap.className = 'tc-mask-editor';
    wrap.innerHTML = `
      <div class="tc-mask-toolbar">
        <b>遮罩编辑器</b>
        <button type="button" class="tc-mini active" data-mask-tool="brush" title="笔刷：白色=重绘区域">笔刷</button>
        <button type="button" class="tc-mini" data-mask-tool="eraser" title="橡皮：擦除为保留区域">橡皮</button>
        <label class="tc-mask-slider">笔刷 <input type="range" min="5" max="200" value="40" data-mask-size /></label>
        <label class="tc-mask-slider">羽化 <input type="range" min="0" max="64" value="12" data-mask-feather /></label>
        <button type="button" class="tc-mini" data-mask-act="undo">撤销</button>
        <button type="button" class="tc-mini" data-mask-act="clear">清空</button>
        <span class="tc-mask-spacer"></span>
        <button type="button" class="tc-mini" data-mask-act="cancel">取消</button>
        <button type="button" class="tc-mini primary" data-mask-act="save">保存遮罩</button>
      </div>
      <div class="tc-mask-stage" data-mask-stage>
        <img class="tc-mask-img" draggable="false" alt="原图" />
        <canvas class="tc-mask-canvas"></canvas>
      </div>`;
    document.body.appendChild(wrap);
    maskEditor = wrap;

    const img = $('.tc-mask-img', wrap);
    const canvas = $('.tc-mask-canvas', wrap);
    const ctx = canvas.getContext('2d');
    const state = { tool: 'brush', size: 40, feather: 12, drawing: false, last: null, stack: [] };

    const pushUndo = () => {
      try { state.stack.push(ctx.getImageData(0, 0, canvas.width, canvas.height)); } catch {}
      if (state.stack.length > 30) state.stack.shift();
    };

    const stamp = (x, y) => {
      const r = state.size / 2;
      const inner = Math.max(0.05, 0.15 - state.feather / 160);
      const g = ctx.createRadialGradient(x, y, r * inner, x, y, r);
      if (state.tool === 'eraser') {
        ctx.globalCompositeOperation = 'destination-out';
        g.addColorStop(0, 'rgba(0,0,0,1)');
        g.addColorStop(1, 'rgba(0,0,0,0)');
      } else {
        ctx.globalCompositeOperation = 'source-over';
        g.addColorStop(0, 'rgba(255,255,255,.85)');
        g.addColorStop(1, 'rgba(255,255,255,0)');
      }
      ctx.fillStyle = g;
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
    };

    const drawTo = (x, y) => {
      if (!state.last) { stamp(x, y); }
      else {
        const dx = x - state.last.x, dy = y - state.last.y;
        const dist = Math.hypot(dx, dy);
        const step = Math.max(1, state.size / 8);
        const steps = Math.ceil(dist / step);
        for (let i = 1; i <= steps; i++) stamp(state.last.x + dx * i / steps, state.last.y + dy * i / steps);
      }
      state.last = { x, y };
    };

    const loadMaskInto = (srcImg) => {
      ctx.globalCompositeOperation = 'source-over';
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (srcImg) {
        const tmp = document.createElement('canvas');
        tmp.width = canvas.width; tmp.height = canvas.height;
        const tctx = tmp.getContext('2d');
        tctx.drawImage(srcImg, 0, 0, tmp.width, tmp.height);
        const imgData = tctx.getImageData(0, 0, tmp.width, tmp.height);
        const d = imgData.data;
        for (let i = 0; i < d.length; i += 4) {
          const lum = (d[i] + d[i + 1] + d[i + 2]) / 3;
          d[i] = 255; d[i + 1] = 255; d[i + 2] = 255;
          d[i + 3] = lum;
        }
        ctx.putImageData(imgData, 0, 0);
      }
      state.stack = [];
      pushUndo();
    };

    img.onload = () => {
      canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
      if (n.data.mask) {
        const mImg = new Image();
        mImg.onload = () => loadMaskInto(mImg);
        mImg.onerror = () => loadMaskInto(null);
        mImg.src = mediaUrl(n.data.mask);
      } else {
        loadMaskInto(null);
      }
    };
    img.src = mediaUrl(base);

    $$('[data-mask-tool]', wrap).forEach(btn => btn.addEventListener('click', () => {
      state.tool = btn.dataset.maskTool;
      $$('[data-mask-tool]', wrap).forEach(b => b.classList.toggle('active', b === btn));
    }));
    $('[data-mask-size]', wrap).addEventListener('input', e => { state.size = Number(e.target.value); });
    $('[data-mask-feather]', wrap).addEventListener('input', e => { state.feather = Number(e.target.value); });

    canvas.addEventListener('pointerdown', e => {
      e.preventDefault(); canvas.setPointerCapture(e.pointerId);
      pushUndo();
      state.drawing = true; state.last = null;
      const p = maskEditorCoords(canvas, e); drawTo(p.x, p.y);
    });
    canvas.addEventListener('pointermove', e => {
      if (!state.drawing) return;
      const p = maskEditorCoords(canvas, e); drawTo(p.x, p.y);
    });
    const end = () => { state.drawing = false; state.last = null; };
    canvas.addEventListener('pointerup', end);
    canvas.addEventListener('pointercancel', end);

    $('[data-mask-act="undo"]', wrap).addEventListener('click', () => {
      const prev = state.stack.pop();
      if (prev) ctx.putImageData(prev, 0, 0);
    });
    $('[data-mask-act="clear"]', wrap).addEventListener('click', () => {
      pushUndo(); ctx.fillStyle = '#000'; ctx.fillRect(0, 0, canvas.width, canvas.height);
    });
    $('[data-mask-act="cancel"]', wrap).addEventListener('click', closeMaskEditor);
    $('[data-mask-act="save"]', wrap).addEventListener('click', () => {
      const out = document.createElement('canvas');
      out.width = canvas.width; out.height = canvas.height;
      const octx = out.getContext('2d');
      octx.fillStyle = '#000';
      octx.fillRect(0, 0, out.width, out.height);
      octx.drawImage(canvas, 0, 0);
      out.toBlob(async blob => {
        if (!blob) { toast('遮罩导出失败', 'error'); return; }
        const filename = `mask_${Date.now()}.png`;
        let localSaved = false;
        try {
          const saveKind = await saveMaskBlobLocally(blob, filename);
          localSaved = true;
          toast(saveKind === 'picker' ? '遮罩已写入所选文件，正在回填画布…' : '遮罩已开始下载，正在回填画布…', '');
        } catch (localErr) {
          if (localErr?.name === 'AbortError') {
            const continueUpload = window.confirm('已取消选择本地保存位置。是否仍将遮罩回填到当前画布节点？');
            if (!continueUpload) return;
          } else {
            console.warn('local mask save failed', localErr);
          }
        }
        const file = new File([blob], filename, { type: 'image/png' });
        try {
          await uploadFile(file, n, 'mask');
          closeMaskEditor();
          replaceNode(n.id);
          toast(localSaved ? '遮罩已保存到所选位置并回填节点' : '遮罩已回填节点', 'success');
        } catch (err) { toast(err.message || '遮罩回填失败', 'error'); }
      }, 'image/png');
    });

    const onKey = e => {
      if (e.key === 'Escape') { closeMaskEditor(); window.removeEventListener('keydown', onKey); }
    };
    window.addEventListener('keydown', onKey);
  }

  function mediaHtml(n) {
    const m = nodeMedia(n);
    if (!m) {
      return `<div class="tc-media-empty">${n.type === 'audio' ? '上传音频，或从音频节点连线' : '上传图片/视频，或从素材节点连线'}</div>`;
    }
    const url = m.url || (m.path ? '/outputs/' + String(m.path).replace(/^.*outputs[\\/]/i, '') : '');
    const kind = m.media_type || inferMediaType(m.path || m.url || m.name);
    if (kind === 'audio') return `<audio controls preload="metadata" draggable="false" src="${esc(url)}"></audio>`;
    if (kind === 'video') return `<video controls preload="metadata" draggable="false" src="${esc(url)}"></video>`;
    return `<img draggable="false" src="${esc(url)}" alt="${esc(m.name || '')}" />`;
  }

  function directRefsHtml(n) {
    const refs = n.data.directRefs || [];
    if (!refs.length) return '';
    return `<div class="tc-result-strip">${refs.map((r, i) => {
      const kind = r.media_type || inferMediaType(r.path || r.url || r.name);
      const url = r.url || '';
      return kind === 'video'
        ? `<video class="tc-result-video" draggable="false" src="${esc(url)}" muted preload="metadata" title="${esc(r.name || '')}"></video>`
        : `<img class="tc-result-thumb" draggable="false" src="${esc(url)}" title="${esc(r.name || '')}" />`;
    }).join('')}</div>`;
  }

  function resultStrip(n) {
    const results = n.data.results || [];
    if (!results.length) return '';
    return `<div class="tc-result-strip">${results.map((r, i) => {
      const url = r.url || '';
      const isVideo = (r.media_type || inferMediaType(r.path || r.output_rel || r.name)) === 'video';
      const active = n.data.current && (n.data.current.id === r.id || n.data.current.path === r.path);
      return isVideo
        ? `<video class="tc-result-video ${active ? 'active' : ''}" draggable="false" data-act="select-result" data-idx="${i}" src="${esc(url)}" muted preload="metadata"></video>`
        : `<img class="tc-result-thumb ${active ? 'active' : ''}" draggable="false" data-act="select-result" data-idx="${i}" src="${esc(url)}" />`;
    }).join('')}</div>`;
  }

  function portLines(type, submode = 'standard') {
    if (type === 'video') {
      const activePorts = submode === 'fl2va'
        ? new Set(['first', 'last', 'audio', 'prompt'])
        : submode === 'multiref'
          ? new Set(['refs', 'audio', 'prompt'])
          : new Set(['refs', 'prompt']);
      return [
        ['refs', '参考素材'], ['first', '首帧'], ['last', '尾帧'], ['audio', '音频'], ['prompt', '文本/脚本']
      ].map(([p, label]) => `<div class="tc-port-line ${activePorts.has(p) ? 'is-active' : ''}"><span class="tc-port in" data-port="${p}"></span><span>${label}</span></div>`).join('');
    }
    if (type === 'image') {
      return [['refs', '参考图'], ['prompt', '文本']]
        .map(([p, label]) => `<div class="tc-port-line is-active"><span class="tc-port in" data-port="${p}"></span><span>${label}</span></div>`).join('');
    }
    if (type === 'continuation') {
      return [['refs', '上游视频']]
        .map(([p, label]) => `<div class="tc-port-line is-active"><span class="tc-port in" data-port="${p}"></span><span>${label}</span></div>`).join('');
    }
    return '';
  }

  function optionsHtml(values, current, allowCustom = false) {
    const list = values.length ? values : (allowCustom ? [current] : []);
    return list.map(v => `<option value="${esc(v)}" ${String(v) === String(current) ? 'selected' : ''}>${esc(v)}</option>`).join('');
  }

  function audioOptionsHtml(values, current) {
    const labels = {
      generate: 'AI 生成 32kHz 立体声',
      forced: '继承参考视频原声',
      none: '静音输出',
      custom_file: '外部音轨驱动'
    };
    const list = Array.from(new Set([...(values || []), 'custom_file']));
    if (current && !list.includes(current)) list.push(current);
    return list.map(v => `<option value="${esc(v)}" ${String(v) === String(current) ? 'selected' : ''}>${esc(labels[v] || v)}</option>`).join('');
  }

  function paramChip(group, label, openGroup) {
    const active = openGroup === group;
    return `<button type="button" class="tc-chip ${active ? 'active' : ''}" data-act="toggle-group" data-group="${group}">
      <span>${label}</span><span class="tc-chip-arrow">${active ? '▴' : '▾'}</span>
    </button>`;
  }

  function paramPanel(group, openGroup, inner) {
    return `<div class="tc-param-panel" data-panel="${group}" ${openGroup === group ? '' : 'hidden'}>${inner}</div>`;
  }

  function toggleParamGroup(nodeEl, n, group) {
    if (!nodeEl || !n) return;
    n.data.ui = n.data.ui || {};
    const nextGroup = n.data.ui.openGroup === group ? null : group;
    n.data.ui.openGroup = nextGroup;

    nodeEl.querySelectorAll('.tc-param-panel').forEach(panel => {
      panel.hidden = panel.dataset.panel !== nextGroup;
    });
    nodeEl.querySelectorAll('.tc-chip').forEach(chip => {
      const active = chip.dataset.group === nextGroup;
      chip.classList.toggle('active', active);
      const arrow = chip.querySelector('.tc-chip-arrow');
      if (arrow) arrow.textContent = active ? '▴' : '▾';
    });

    if (nextGroup) {
      const panel = nodeEl.querySelector(`.tc-param-panel[data-panel="${nextGroup}"]`);
      const scrollEl = nodeEl.querySelector('.tc-node-scroll');
      if (panel && scrollEl) {
        requestAnimationFrame(() => {
          const containerRect = scrollEl.getBoundingClientRect();
          const panelRect = panel.getBoundingClientRect();
          if (panelRect.top < containerRect.top + 8) {
            scrollEl.scrollBy({ top: panelRect.top - containerRect.top - 8, behavior: 'smooth' });
          } else if (panelRect.bottom > containerRect.bottom - 8) {
            scrollEl.scrollBy({ top: panelRect.bottom - containerRect.bottom + 8, behavior: 'smooth' });
          }
        });
      }
    }
    saveState();
  }

  function submodeHint(mode) {
    if (mode === 'multiref') return '多参考模式：可从「参考素材」端口接入多张图片、视频或音频，也可直接上传多个素材；生成时会按多参考流程送入 Tela。';
    if (mode === 'fl2va') return '首尾帧模式：分别连接「首帧」「尾帧」端口，或直接上传首尾帧；音频仍可从「音频」端口接入。';
    return '标准模式：从「参考素材」端口接入单张参考图，或直接上传素材；若接入首尾帧、多素材或音频，生成时会自动切换对应流程。';
  }

  function presetOptions() {
    const presets = getPresets();
    return `<option value="">提示词模板…</option>` + presets.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join('');
  }

  function configFoolproofOn() {
    return state.canvasMode === 'config' && state.foolproof !== false;
  }

  function isPresetLocked(n) {
    return !!(n && n.data && n.data.presetLocked && configFoolproofOn());
  }

  function lockBlocksControl(n, target) {
    if (!isPresetLocked(n) || !target || !target.closest) return false;
    if (target.closest('.tc-node-head,.tc-param-actions,.tc-port-stack,.tc-chips')) return false;
    if (target.closest('input[type="file"],[data-ref-field],[data-upload-role],.tc-ref-list,.tc-ref-group')) return false;
    const fieldEl = target.closest('[data-field]');
    if (fieldEl && CONFIG_ALLOWED_FIELDS.has(fieldEl.dataset.field)) return false;
    const actEl = target.closest('[data-act]');
    if (actEl) {
      const act = String(actEl.dataset.act || '');
      if (CONFIG_MEDIA_ACTIONS.has(act) || act.startsWith('pick-') || act.startsWith('remove-') || act.includes('mask') || act === 'generate' || act === 'open-stage' || act === 'create-continuation') return false;
      return true;
    }
    return !!fieldEl;
  }

  function applyCanvasModeUi() {
    if (!canvas) return;
    canvas.classList.toggle('tc-mode-config', state.canvasMode === 'config');
    canvas.classList.toggle('tc-mode-free', state.canvasMode !== 'config');
    $$('[data-canvas-mode]', canvas).forEach(btn => {
      btn.classList.toggle('active', btn.dataset.canvasMode === state.canvasMode);
    });
    const fool = $('#tcFoolproof', canvas);
    if (fool) fool.checked = state.foolproof !== false;
    const foolWrap = $('#tcFoolproofWrap', canvas);
    if (foolWrap) foolWrap.hidden = state.canvasMode !== 'config';
    const openBtn = $('#tcConfigOpen', canvas);
    if (openBtn) openBtn.hidden = state.canvasMode !== 'config';
    $$('.tc-node', canvas).forEach(el => {
      const n = getNode(el.dataset.nodeId);
      el.classList.toggle('preset-locked', !!n && isPresetLocked(n));
    });
  }

  function setCanvasMode(mode, options = {}) {
    const previousMode = state.canvasMode;
    state.canvasMode = mode === 'config' ? 'config' : 'free';
    saveState();
    applyCanvasModeUi();
    renderAll();
    if (state.canvasMode === 'config') void openConfigCenter(options.previousMode || previousMode);
    else closeConfigCenter();
  }

  function setFoolproof(on) {
    state.foolproof = !!on;
    saveState();
    applyCanvasModeUi();
    renderAll();
    toast(state.foolproof ? '防呆联动已开启：关键参数跟随工作台预设锁定' : '防呆联动已关闭：可手动修改节点参数', state.foolproof ? 'success' : '');
  }

  function closeConfigCenter() {
    const modal = $('#tcConfigModal', canvas);
    if (modal) modal.hidden = true;
  }

  function cancelConfigCenter() {
    const shouldRevert = !configSelectionCommitted && configOpenPreviousMode === 'free';
    closeConfigCenter();
    if (shouldRevert && state.canvasMode === 'config') {
      setCanvasMode('free');
    }
  }

  function nativePresetBars() {
    const out = [];
    [['video', '视频'], ['image', '超清生图'], ['swap', '视频换人']].forEach(([task, label]) => {
      const sel = document.querySelector(`#proPresetBar-${task} select`);
      if (!sel) return;
      Array.from(sel.options || []).forEach(opt => {
        const value = String(opt.value || '');
        if (!value || !value.includes(':')) return;
        out.push({ task, taskLabel: label, value, name: opt.textContent.trim() });
      });
    });
    return out;
  }

  async function loadConfigPresets() {
    if (typeof window.pwSyncProPresetBars === 'function') {
      try { window.pwSyncProPresetBars(); } catch {}
    }
    let recipes = [];
    try {
      const data = await apiJson('/api/recipes');
      recipes = Array.isArray(data.recipes) ? data.recipes : [];
    } catch { recipes = []; }

    const cards = [];
    const seen = new Set();
    const push = card => {
      const key = `${card.task}|${card.apply}|${card.value}|${card.id}`;
      if (seen.has(key)) return;
      seen.add(key);
      cards.push(card);
    };

    recipes.forEach(r => {
      const task = r.target_task || 'video';
      const id = String(r.id || '');
      if (!id) return;
      const isBuiltin = !!r.builtin;
      push({
        id,
        task,
        taskLabel: task === 'image' ? '超清生图' : (task === 'swap' ? '视频换人' : '视频'),
        name: r.short_name || r.name || id,
        fullName: r.name || r.short_name || id,
        desc: r.desc || '',
        badge: r.badge || (isBuiltin ? '官方' : '我的'),
        apply: task === 'video' ? 'recipe' : 'pw',
        value: task === 'video' ? id : `saved:${id}`,
        recipe: r
      });
    });

    nativePresetBars().forEach(o => {
      const [kind, id] = o.value.split(':');
      const recipe = recipes.find(r => String(r.id) === String(id)) || null;
      if (o.task === 'video' && kind === 'saved') return; // 已由 /api/recipes 提供
      push({
        id: `${o.task}:${o.value}`,
        nativeId: id,
        task: o.task,
        taskLabel: o.taskLabel,
        name: recipe?.short_name || o.name.replace(/^.*?[:：]\s*/, ''),
        fullName: recipe?.name || o.name,
        desc: recipe?.desc || (kind === 'builtin' ? 'Tela 工作台内置场景预设' : '我保存的工作台配置'),
        badge: recipe?.badge || (kind === 'builtin' ? '工作台' : '我的'),
        apply: 'pw',
        value: o.value,
        recipe
      });
    });

    configPresetCache = cards;
    return cards;
  }

  function configCardMatches(card, q) {
    if (configTaskFilter !== 'all' && card.task !== configTaskFilter) return false;
    if (!q) return true;
    const hay = `${card.name} ${card.fullName} ${card.desc} ${card.badge} ${card.taskLabel}`.toLowerCase();
    return hay.includes(q.toLowerCase());
  }

  async function loadConfigModelStatus() {
    try {
      const status = await apiJson('/api/status');
      if (status?.models) return status.models;
    } catch (_) {}
    return window.appStatus?.models || window.__telaState?.models || null;
  }

  function modelFileStem(value) {
    return String(value || '')
      .split(/[\\/]/).pop()
      .replace(/\.(safetensors|gguf|ckpt|pt|pth|bin|sft)$/i, '')
      .toLowerCase()
      .trim();
  }

  function modelDisplayName(value) {
    return String(value || '').split(/[\\/]/).pop().trim();
  }

  function isModelFileName(value) {
    return /\.(safetensors|gguf|ckpt|pt|pth|bin|sft)$/i.test(String(value || ''));
  }

  function collectConfigReferencedModels(card) {
    const refs = new Set();
    const root = card?.recipe || {};
    const wantedKeys = /(lora|checkpoint|ckpt|dit|model|vae|encoder|upscaler|adapter|dwd|refmod|controlnet)/i;
    const skipKeys = /(strength|mode|scale|denoise|steps|preset|family|role|quant|policy|enabled|version|id)$/i;

    function walk(value, key = '') {
      if (value == null) return;
      if (typeof value === 'string') {
        const v = value.trim();
        if (!v || ['auto', 'none', 'null', 'undefined'].includes(v.toLowerCase())) return;
        if (isModelFileName(v)) refs.add(v);
        else if (key && wantedKeys.test(key) && !skipKeys.test(key) && /\.(safetensors|gguf|ckpt|pt|pth)$/i.test(v)) refs.add(v);
        return;
      }
      if (typeof value === 'number' || typeof value === 'boolean') return;
      if (Array.isArray(value)) {
        value.forEach(item => walk(item, key));
        return;
      }
      if (typeof value === 'object') {
        Object.entries(value).forEach(([k, v]) => walk(v, k));
      }
    }

    walk(root.slots || {}, 'slots');
    walk(root.params || {}, 'params');
    (Array.isArray(root.required_models) ? root.required_models : []).forEach(m => {
      if (typeof m === 'string' && m.trim()) refs.add(m.trim());
    });
    return [...refs];
  }

  function detectConfigMissingModels(card, models) {
    if (!models) return [];
    const installedGroups = [
      models.available_loras,
      models.available_dit,
      models.available_text_encoders,
      models.available_image_vaes,
      models.available_vaes,
      models.available_dwd_adapters,
      models.available_controlnets
    ].filter(Array.isArray);
    const installedItems = installedGroups.flat();
    const installedStems = installedItems
      .map(m => modelFileStem(m?.filename || m?.name || m?.id || ''))
      .filter(Boolean);
    const catalog = Array.isArray(models.catalog) ? models.catalog : [];
    const missing = [];
    const seen = new Set();

    function add(label) {
      const text = String(label || '').trim();
      const key = text.toLowerCase();
      if (!text || seen.has(key)) return;
      const tokensOf = value => new Set(String(value).toLowerCase().match(/[a-z0-9]{8,}/g) || []);
      const tokens = tokensOf(text);
      for (const existing of missing) {
        const existingTokens = tokensOf(existing);
        let duplicateByModelToken = false;
        tokens.forEach(token => {
          if (existingTokens.has(token)) duplicateByModelToken = true;
        });
        if (duplicateByModelToken) return;
      }
      seen.add(key);
      missing.push(text);
    }

    collectConfigReferencedModels(card).forEach(ref => {
      if (isModelFileName(ref)) {
        const stem = modelFileStem(ref);
        const hit = installedStems.some(name => name === stem
          || (stem.length >= 8 && name.includes(stem))
          || (name.length >= 8 && stem.includes(name)));
        if (!hit) add(modelDisplayName(ref));
        return;
      }

      const catalogItem = catalog.find(c => String(c.id || '').toLowerCase() === ref.toLowerCase()
        || String(c.name || '').toLowerCase() === ref.toLowerCase());
      if (catalogItem) {
        if (catalogItem.installed === false) add(catalogItem.name || catalogItem.id || ref);
        return;
      }

      const stem = modelFileStem(ref);
      if (stem && /(lora|vae|encoder|checkpoint|dit|adapter|upscaler|model)/i.test(ref)) {
        const hit = installedStems.some(name => name === stem || name.includes(stem) || stem.includes(name));
        if (!hit && isModelFileName(ref)) add(modelDisplayName(ref));
      }
    });

    return missing.slice(0, 8);
  }

  function openTelaModelManager() {
    closeConfigCenter();
    closeCanvas();
    setTimeout(() => {
      if (typeof window.openModal === 'function') {
        window.openModal('modelsModal');
        return;
      }
      const btn = document.querySelector('[onclick*="modelsModal"]');
      if (btn) btn.click();
      else toast('请在 Tela 工作台点击“模型管家”', '');
    }, 120);
  }

  function renderConfigCenter() {
    const grid = $('#tcConfigGrid', canvas);
    const empty = $('#tcConfigEmpty', canvas);
    if (!grid) return;
    const q = String($('#tcConfigSearch', canvas)?.value || '').trim();
    const cards = configPresetCache.filter(c => configCardMatches(c, q));
    if (empty) empty.hidden = cards.length > 0;
    grid.innerHTML = cards.map(c => {
      const missing = detectConfigMissingModels(c, configModelStatus);
      const missingHtml = missing.length ? `
        <div class="tc-config-missing">
          <div class="tc-config-missing-title">⚠ 检测到 ${missing.length} 个缺失模型 / LoRA</div>
          <div class="tc-config-missing-list">${missing.map(m => `<span>${esc(m)}</span>`).join('')}</div>
          <button type="button" class="tc-config-model-btn" data-config-models>打开 Tela 模型管家下载 →</button>
        </div>` : (configModelStatus ? '<div class="tc-config-ready">✓ 已检测到显式引用模型</div>' : '');
      return `
      <div class="tc-config-card" data-config-use="${esc(c.id)}" role="button" tabindex="0">
        <div class="tc-config-card-top">
          <span class="tc-config-task">${esc(c.taskLabel)}</span>
          <span class="tc-config-badge">${esc(c.badge || '预设')}</span>
        </div>
        <b>${esc(c.name)}</b>
        <p>${esc(c.desc || '参数、LoRA、采样与二采配置与 Tela 工作台保持一致。')}</p>
        ${missingHtml}
        <span class="tc-config-use">建立已连线节点 →</span>
      </div>`;
    }).join('');
  }

  async function importConfigJsonFile(file) {
    if (!file) return;
    try {
      const raw = await file.text();
      const parsed = JSON.parse(raw);
      const bodies = [];

      if (parsed?.bundle && Array.isArray(parsed.recipes)) {
        parsed.recipes.filter(x => x && typeof x === 'object' && (x.params || x.slots)).forEach((item, i) => {
          bodies.push({
            name: String(item.name || `${file.name} #${i + 1}`),
            desc: item.desc || '从画布配置中心导入的配置合集',
            author: item.author || '',
            origin: item.origin || 'imported',
            badge: item.badge || '导入配置',
            source: item.source || 'tela_preset_v2',
            schema_version: item.schema_version || 2,
            target_task: item.target_task || 'video',
            recommended_vram_gb: item.recommended_vram_gb || 12,
            required_models: item.required_models || [],
            scene_tags: item.scene_tags || ['导入配置'],
            slots: item.slots || {},
            params: item.params || {}
          });
        });
      } else if (parsed && typeof parsed === 'object' && (parsed.params || parsed.slots || parsed.schema_version)) {
        bodies.push({
          ...parsed,
          name: String(parsed.name || file.name.replace(/\.json$/i, '')),
          desc: parsed.desc || '从画布配置中心导入的 JSON 配置',
          origin: parsed.origin || 'imported',
          badge: parsed.badge || '导入配置',
          source: parsed.source || parsed.origin || 'tela_preset_v2',
          schema_version: parsed.schema_version || 2,
          target_task: parsed.target_task || 'video',
          required_models: parsed.required_models || [],
          scene_tags: parsed.scene_tags || ['导入配置'],
          slots: parsed.slots || {},
          params: parsed.params || {}
        });
      } else {
        const comfy = await apiJson('/api/recipes/parse-comfy', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ raw_json: raw })
        });
        bodies.push({
          name: comfy.suggested_name || file.name.replace(/\.json$/i, ''),
          desc: '从 ComfyUI JSON 工作流提取的配置',
          origin: 'comfyui',
          badge: 'ComfyUI 提取',
          source: 'comfyui',
          schema_version: 2,
          target_task: 'video',
          required_models: comfy.params?.referenced_models || [],
          scene_tags: ['ComfyUI提取'],
          slots: {},
          params: comfy.params || {}
        });
      }

      if (!bodies.length) throw new Error('JSON 中没有可导入的 Tela 配置');
      let lastRecipes = null;
      for (const body of bodies) {
        const res = await apiJson('/api/recipes', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        });
        if (res?.recipes) lastRecipes = res.recipes;
      }
      if (lastRecipes) {
        globalThis.recipes = lastRecipes;
      }
      if (typeof window.pwSyncProPresetBars === 'function') {
        try { window.pwSyncProPresetBars(); } catch {}
      }
      await loadConfigPresets();
      renderConfigCenter();
      toast(`已导入 ${bodies.length} 套 JSON 配置`, 'success');
    } catch (err) {
      console.error(err);
      toast(`JSON 导入失败：${err.message || err}`, 'error');
    }
  }

  async function openConfigCenter(previousMode) {
    const modal = $('#tcConfigModal', canvas);
    if (!modal) return;
    configOpenPreviousMode = previousMode || (state.canvasMode === 'config' ? 'config' : 'free');
    configSelectionCommitted = false;
    modal.hidden = false;
    const grid = $('#tcConfigGrid', canvas);
    if (grid) grid.innerHTML = '<div class="tc-config-loading">正在读取 Tela 工作台预设与模型状态…</div>';
    try {
      const [, status] = await Promise.all([
        loadConfigPresets(),
        loadConfigModelStatus()
      ]);
      configModelStatus = status;
      renderConfigCenter();
    } catch (err) {
      if (grid) grid.innerHTML = `<div class="tc-config-loading">读取预设失败：${esc(err.message || err)}</div>`;
    }
  }

  function payloadParams(payload) {
    if (!payload) return {};
    if (payload.params && typeof payload.params === 'object') return payload.params;
    return payload;
  }

  function mapWorkbenchPayloadToNodeData(payload, card) {
    const p = payloadParams(payload);
    const videoMap = {
      video_submode: 'submode', submode: 'submode', aspect: 'aspect', mp: 'mp', seconds: 'seconds',
      negative_prompt: 'negativePrompt', seed: 'seed', batch_size: 'batch', batch: 'batch',
      cfg: 'cfg', steps: 'steps', sampler: 'sampler', shift: 'shift', knots: 'knots',
      lora: 'lora', lora_strength: 'loraStr', lora2: 'lora2', lora2_strength: 'lora2Str',
      dwd_adapter: 'dwd', lora_mode: 'loraMode', dit_quant: 'ditQuant', attn_quant: 'attnQuant',
      text_encoder: 'textEnc', vae_enc_quant: 'vaeEnc', vae_dec_quant: 'vaeDec',
      audio_mode: 'audioMode', spark_mode: 'sparkMode', spark_tau: 'sparkTau',
      spark_warmup: 'sparkWarm', spark_min_rows: 'sparkMinRows', spark_reblock_reuse: 'sparkReblock',
      step_cache: 'stepCache', window_mode: 'windowMode', window_frames: 'windowFrames',
      window_overlap: 'windowOverlap', scheduler: 'scheduler', ref_cache: 'refCache',
      latent_upscaler: 'latentUpscaler', latent_upscaler_mode: 'latentMode', latent_mode: 'latentMode',
      latent_upscaler_scale: 'latentScale', latent_scale: 'latentScale',
      latent_upscaler_denoise: 'latentDenoise', latent_denoise: 'latentDenoise',
      upscaler: 'upscaler', upscaler_scale: 'upScale', up_scale: 'upScale',
      upscaler_detail: 'upDetail', upscaler_color_fix: 'upColorFix', upscaler_tile: 'upTile',
      denoise: 'denoise', mask_grow: 'maskGrow', mask_feather: 'maskFeather',
      diff_diffusion: 'diffDiffusion', facefix: 'facefix', prefer_role: 'preferRole',
      role_input_mode: 'roleInputMode', keyframe_until: 'keyframeUntil',
      dual_pass_enabled: 'dualPassEnabled', dual_pass_split_step: 'dualPassSplitStep',
      dual_pass_sampler: 'dualPassSampler', dual_pass_spark_mode: 'dualPassSparkMode',
      dual_pass_lora: 'dualPassLora', dual_pass_lora_strength: 'dualPassLoraStrength',
      dual_pass_extra_loras: 'dualPassExtraLoras'
    };
    const imageMap = {
      image_submode: 'imgSubmode', submode: 'imgSubmode', aspect: 'aspect', mp: 'mp', seed: 'seed',
      batch_size: 'batch', batch: 'batch', cfg: 'cfg', steps: 'steps', sampler: 'sampler',
      lora: 'lora', lora_strength: 'loraStr', checkpoint: 'checkpoint', dit_quant: 'ditQuant',
      attn_quant: 'attnQuant', text_encoder: 'textEnc', image_vae: 'imgVae',
      denoise: 'denoise', mask_grow: 'maskGrow', mask_feather: 'maskFeather',
      diff_diffusion: 'diffDiffusion', facefix: 'facefix', upscaler: 'upscaler', up_scale: 'upScale'
    };
    const map = card.task === 'image' ? imageMap : videoMap;
    const d = {};
    Object.entries(map).forEach(([from, to]) => {
      if (p[from] !== undefined && p[from] !== null && p[from] !== '') d[to] = p[from];
    });
    const normalizeLoras = list => Array.isArray(list) ? list.map(x => ({
      file: x.file || x.filename || x.name || '',
      strength: Number(x.strength ?? x.lora_strength ?? 0.8),
      mode: x.mode || x.lora_mode || 'auto'
    })).filter(x => x.file) : null;
    const extra = normalizeLoras(p.extra_loras ?? p.loras?.extra);
    if (extra) d.extraLoras = extra;
    const dualExtra = normalizeLoras(p.dual_pass_extra_loras ?? p.dual_pass?.pass2_extra_loras);
    if (dualExtra) d.dualPassExtraLoras = dualExtra;
    if (p.dual_pass_enabled !== undefined) d.dualPassEnabled = !!p.dual_pass_enabled;
    if (p.dual_pass_split_step !== undefined) d.dualPassSplitStep = Number(p.dual_pass_split_step) || 0;
    if (p.dual_pass_sampler !== undefined) d.dualPassSampler = p.dual_pass_sampler;
    if (p.dual_pass_spark_mode !== undefined) d.dualPassSparkMode = p.dual_pass_spark_mode;
    if (card.task === 'image' && /^\d+(?:\.\d+)?$/.test(String(d.mp || ''))) d.mp = `${d.mp}mp`;
    if (d.lora2 === 'none') d.lora2 = '';
    if (d.dualPassLora === 'none') d.dualPassLora = '';
    return d;
  }

  function mergeMappedPresetData(primary, fallback) {
    const a = primary && typeof primary === 'object' ? primary : {};
    const b = fallback && typeof fallback === 'object' ? fallback : {};
    const out = { ...b, ...a };
    ['extraLoras', 'dualPassExtraLoras', 'directRefs'].forEach(key => {
      const aHas = Array.isArray(a[key]) && a[key].some(x => x && (x.file || x.path || x.url || x.name));
      const bHas = Array.isArray(b[key]) && b[key].some(x => x && (x.file || x.path || x.url || x.name));
      if (!aHas && bHas) out[key] = b[key];
    });
    return out;
  }

  function recipePayloadForMapping(card) {
    const recipe = card?.recipe;
    if (!recipe) return null;
    if (recipe.params && typeof recipe.params === 'object' && Object.keys(recipe.params).length) {
      return { params: recipe.params };
    }
    const slots = recipe.slots;
    if (!slots || typeof slots !== 'object') return null;
    const flat = {};
    ['base', 'sampling', 'loras', 'upscale', 'hardware', 'bonus', 'dual_pass'].forEach(group => {
      const s = slots[group];
      if (!s || typeof s !== 'object') return;
      Object.entries(s).forEach(([k, v]) => {
        if (v !== undefined && v !== null && v !== '') flat[k] = v;
      });
    });
    if (slots.loras) {
      if (slots.loras.primary !== undefined) flat.lora = slots.loras.primary;
      if (slots.loras.primary_strength !== undefined) flat.lora_strength = slots.loras.primary_strength;
      if (slots.loras.secondary !== undefined) flat.lora2 = slots.loras.secondary;
      if (slots.loras.secondary_strength !== undefined) flat.lora2_strength = slots.loras.secondary_strength;
      if (Array.isArray(slots.loras.extra)) flat.extra_loras = slots.loras.extra;
    }
    if (slots.upscale) {
      flat.latent_upscaler = slots.upscale.latent_enabled ? (slots.upscale.latent || 'on') : 'off';
      flat.upscaler = slots.upscale.pixel_enabled ? (slots.upscale.pixel || 'on') : 'off';
    }
    if (slots.dual_pass) {
      const dp = slots.dual_pass;
      flat.dual_pass_enabled = !!dp.enabled;
      flat.dual_pass_split_step = dp.split_step ?? dp.splitStep ?? 0;
      flat.dual_pass_sampler = dp.pass2_sampler ?? dp.sampler ?? '';
      flat.dual_pass_spark_mode = dp.pass2_spark_mode ?? dp.sparkMode ?? '';
      flat.dual_pass_lora = dp.pass2_lora ?? dp.lora ?? '';
      flat.dual_pass_lora_strength = dp.pass2_lora_strength ?? dp.lora_strength ?? dp.loraStrength ?? 0.8;
      flat.dual_pass_extra_loras = dp.pass2_extra_loras ?? dp.extra_loras ?? dp.extraLoras ?? [];
    }
    return { params: flat };
  }

  function planConfigInputs(card, data) {
    const text = `${card.name} ${card.fullName} ${card.desc} ${JSON.stringify(card.recipe?.params || {})} ${JSON.stringify(card.recipe?.slots || {})}`.toLowerCase();
    const sub = String(data.submode || data.imgSubmode || '').toLowerCase();
    if (sub === 'fl2va' || text.includes('首尾帧')) {
      return [
        { port: 'first', title: '首帧素材', kind: 'asset' },
        { port: 'last', title: '尾帧素材', kind: 'asset' }
      ];
    }
    if (sub === 'inpaint' || text.includes('扩画幅') || text.includes('去杂物') || text.includes('涂抹') || text.includes('救片')) {
      return [{ port: 'refs', title: '待处理视频/图片', kind: 'asset' }];
    }
    if (card.task === 'image') return [{ port: 'refs', title: '参考图（可选）', kind: 'asset', category: 'image' }];
    if (card.task === 'swap') {
      return [
        { port: 'refs', title: '角色照片 / 融图', kind: 'asset', category: 'image' },
        { port: 'refs', title: '原动作视频', kind: 'asset', category: 'video' }
      ];
    }
    if (sub === 'multiref' || sub === 'ref2va' || text.includes('ref2va') || text.includes('换人') || text.includes('多参') || text.includes('图生') || text.includes('参考')) {
      return [{ port: 'refs', title: '参考素材（可多选）', kind: 'asset' }];
    }
    if (data.audioMode === 'custom_file' || text.includes('音频驱动') || text.includes('对口型')) {
      return [{ port: 'audio', title: '驱动音频', kind: 'audio' }];
    }
    return [];
  }

  async function applyConfigCardToWorkbench(card) {
    if (card.apply === 'pw' && typeof window.pwApplyPresetToPro === 'function') {
      await window.pwApplyPresetToPro(card.task, card.value);
    } else if (typeof window.applyRecipe === 'function') {
      const ret = window.applyRecipe(card.id, { preserveCanvas: true });
      if (ret && typeof ret.then === 'function') await ret;
    } else {
      throw new Error('Tela 工作台预设接口尚未就绪，请先在主工作台打开一次预设中心');
    }
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    await new Promise(resolve => setTimeout(resolve, 90));
  }

  async function createPresetGraph(cardId) {
    const card = configPresetCache.find(c => String(c.id) === String(cardId) || c.value === cardId);
    if (!card) return;
    const useBtn = $(`[data-config-use="${CSS.escape(card.id)}"]`, canvas);
    if (useBtn) { useBtn.disabled = true; useBtn.textContent = '正在建立预设…'; }
    beginHistoryBatch();
    try {
      await applyConfigCardToWorkbench(card);
      const recipePayload = recipePayloadForMapping(card);
      const recipeMapped = recipePayload ? mapWorkbenchPayloadToNodeData(recipePayload, card) : {};
      let liveMapped = {};
      try {
        const payload = typeof window.buildTaskPayload === 'function' ? window.buildTaskPayload(true) : null;
        if (payload) liveMapped = mapWorkbenchPayloadToNodeData(payload, card);
      } catch (err) { console.warn('payload hydrate failed', err); }
      const mapped = mergeMappedPresetData(liveMapped, recipeMapped);

      const rect = stage.getBoundingClientRect();
      const center = screenToWorld(rect.left + rect.width / 2, rect.top + rect.height / 2);
      const genType = card.task === 'image' ? 'image' : 'video';
      const gen = addNode(genType, center.x + 80, center.y - 40, {
        ...mapped,
        title: card.name,
        presetId: card.apply === 'recipe' ? card.id : (card.recipe?.id || card.nativeId || ''),
        presetValue: card.value,
        presetName: card.fullName || card.name,
        presetTask: card.task,
        presetApply: card.apply,
        presetLocked: true,
        ui: { openGroup: 'ref' }
      }, { silent: true });

      const inputs = planConfigInputs(card, mapped);
      inputs.forEach((spec, i) => {
        const assetData = { title: spec.title };
        if (spec.category) assetData.category = spec.category;
        const asset = addNode(spec.kind, center.x - 430, center.y - 80 + i * 190, assetData, { silent: true });
        addEdge(asset.id, gen.id, spec.port, { silent: true });
      });
      const promptNode = addNode('text', center.x - 430, center.y - 250, { title: '提示词', text: '' }, { silent: true });
      addEdge(promptNode.id, gen.id, 'prompt', { silent: true });

      state.canvasMode = 'config';
      state.foolproof = state.foolproof !== false;
      saveState();
      applyCanvasModeUi();
      configSelectionCommitted = true;
      closeConfigCenter();
      selectNodes([gen.id], gen.id);
      renderAll();
      toast(`已按工作台预设建立「${card.name}」节点`, 'success');
    } catch (err) {
      console.error(err);
      toast(err.message || String(err), 'error');
      if (useBtn) { useBtn.disabled = false; useBtn.textContent = '建立已连线节点 →'; }
    } finally {
      endHistoryBatch();
    }
  }

  async function applyBoundPresetBeforeRun(n, force = false) {
    if (!n.data.presetValue && !n.data.presetId) return;
    if (!force && !isPresetLocked(n)) return;
    try {
      if (n.data.presetApply === 'pw' && typeof window.pwApplyPresetToPro === 'function') {
        await window.pwApplyPresetToPro(n.data.presetTask || 'video', n.data.presetValue);
      } else if (typeof window.applyRecipe === 'function' && n.data.presetId) {
        const ret = window.applyRecipe(n.data.presetId, { preserveCanvas: true });
        if (ret && typeof ret.then === 'function') await ret;
      }
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      await new Promise(resolve => setTimeout(resolve, 90));
    } catch (err) {
      console.warn('apply bound preset failed', err);
    }
  }

  function shotTable(n) {
    const shots = n.data.shots || [];
    if (!shots.length) return `<div class="tc-media-empty">粘贴剧本后点击“解析分镜”，将自动拆成可编辑镜头。</div>`;
    return `<div class="tc-script-table">${shots.map((s, i) => `
      <div class="tc-shot">
        <div class="tc-shot-head">
          <span class="tc-shot-title">镜头 ${i + 1}</span>
          <input class="tc-input" style="width:74px;height:26px" type="number" min="0.5" step="0.5" value="${esc(s.seconds || 5)}" data-shot="${i}" data-key="seconds" title="时长秒" />
        </div>
        <textarea class="tc-textarea" data-shot="${i}" data-key="prompt" placeholder="镜头提示词">${esc(s.prompt || '')}</textarea>
      </div>`).join('')}</div>`;
  }

  function nodeHtml(n) {
    const d = n.data;
    const statusText = { idle: '就绪', queued: '排队中', running: '生成中', done: '已完成', error: '失败' }[d.status] || '就绪';
    const head = `
      <div class="tc-node-head" title="拖动移动；按住 Alt 拖动可复制节点">
        <span class="tc-node-icon">${TYPE_META[n.type].icon}</span>
        <span class="tc-node-title" data-field="title" title="双击重命名">${esc(d.title)}</span>
        <span class="tc-node-status">${esc(statusText)}</span>
        ${n.type === 'video' ? `<button class="tc-node-continue" data-act="create-continuation" title="创建视频续写节点">续</button>` : ''}
        <button class="tc-node-close" data-act="delete-node" title="删除节点">×</button>
        <span class="tc-port out" data-port="out" title="拖出连线"></span>
      </div>`;

    let body = '';
    if (n.type === 'text') {
      body = `<div class="tc-field"><textarea class="tc-textarea" style="min-height:118px" data-field="text" placeholder="输入文本、台词、画面描述或 H3 提示词…">${esc(d.text)}</textarea></div>`;
    } else if (n.type === 'script') {
      body = `
        <div class="tc-field"><textarea class="tc-textarea" style="min-height:120px" data-field="text" placeholder="粘贴完整剧本，支持“镜头1 / 第1镜 / Shot 1”分段，也支持按空行分段。">${esc(d.text)}</textarea></div>
        <div class="tc-actions">
          <button class="tc-mini" data-act="parse-script">解析分镜</button>
          <button class="tc-mini" data-act="batch-video">批量建视频节点</button>
          <button class="tc-mini" data-act="run-shots">全部生成</button>
        </div>
        ${shotTable(n)}`;
    } else if (n.type === 'image' || n.type === 'video') {
      const isVideo = n.type === 'video';
      const aspectVals = optionValues(isVideo ? 'bVidAspect' : 'bImgAspect');
      const mpVals = optionValues(isVideo ? 'bVidMp' : 'bImgMp');
      const loraVals = optionValues(isVideo ? 'pvLora' : 'bImgLora');
      const audioVals = optionValues('bVidAudio');
      const openGroup = d.ui?.openGroup || null;
      const refPanel = paramPanel('ref', openGroup, `
        ${isVideo ? `<div class="tc-field">
          <span class="tc-label">生成模式</span>
          <select class="tc-select" data-field="submode">
            <option value="standard" ${d.submode === 'standard' ? 'selected' : ''}>标准 / 单图参考</option>
            <option value="multiref" ${d.submode === 'multiref' ? 'selected' : ''}>多参考 / 多图视频</option>
            <option value="fl2va" ${d.submode === 'fl2va' ? 'selected' : ''}>首尾帧</option>
          </select>
        </div>` : ''}
        ${directListHtml(n)}
        ${connectedListHtml(n, 'refs', '连线参考素材')}
        ${isVideo ? connectedListHtml(n, 'first', '首帧') + connectedListHtml(n, 'last', '尾帧') + connectedListHtml(n, 'audio', '音频') : ''}
        <button type="button" class="tc-mini" data-act="pick-ref" data-multiple="1">添加参考素材</button>
        <div class="tc-inline-hint">${submodeHint(d.submode)}</div>
      `);
      const customSizeRow = d.aspect === 'custom' ? `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">自定义宽 W</span><input class="tc-input" type="number" min="256" step="32" data-field="customW" value="${esc(d.customW || '')}" placeholder="自动" /></div>
          <div class="tc-field"><span class="tc-label">自定义高 H</span><input class="tc-input" type="number" min="256" step="32" data-field="customH" value="${esc(d.customH || '')}" placeholder="自动" /></div>
        </div>` : '';
      const seedModeRow = `
        <div class="tc-field"><span class="tc-label">种子模式</span><select class="tc-select" data-field="seedMode">
          <option value="random" ${d.seedMode !== 'same' ? 'selected' : ''}>每条随机</option>
          <option value="same" ${d.seedMode === 'same' ? 'selected' : ''}>多条相同种子</option>
        </select></div>`;
      const mediaPanel = isVideo ? paramPanel('video', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">比例</span><select class="tc-select" data-field="aspect">${optionsHtml(aspectVals, d.aspect, true)}</select></div>
          <div class="tc-field"><span class="tc-label">MP</span><select class="tc-select" data-field="mp">${optionsHtml(mpVals, d.mp, true)}</select></div>
        </div>
        ${customSizeRow}
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">时长秒</span><input class="tc-input" type="number" min="0.5" max="600" step="0.5" data-field="seconds" value="${esc(d.seconds)}" /></div>
          <div class="tc-field"><span class="tc-label">数量</span><input class="tc-input" type="number" min="1" max="10" data-field="batch" value="${esc(d.batch)}" /></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">种子（-1 随机）</span><input class="tc-input" type="number" data-field="seed" value="${esc(d.seed)}" /></div>
          ${seedModeRow}
        </div>
      `) : paramPanel('image', openGroup, `
        <div class="tc-field"><span class="tc-label">生成模式</span><select class="tc-select" data-field="imgSubmode">
          <option value="standard" ${d.imgSubmode !== 'inpaint' ? 'selected' : ''}>文生 / 多图参考</option>
          <option value="inpaint" ${d.imgSubmode === 'inpaint' ? 'selected' : ''}>局部重绘 / FaceFix</option>
        </select></div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">比例</span><select class="tc-select" data-field="aspect">${optionsHtml(aspectVals, d.aspect, true)}</select></div>
          <div class="tc-field"><span class="tc-label">MP</span><select class="tc-select" data-field="mp">${optionsHtml(mpVals, d.mp, true)}</select></div>
        </div>
        ${customSizeRow}
        ${(d.aspect === 'source' || d.mp === 'source') ? '<div class="tc-inline-hint">已启用参考图跟随：比例或像素按首张参考图匹配，出图后自动还原精确尺寸。</div>' : ''}
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">数量</span><input class="tc-input" type="number" min="1" max="10" data-field="batch" value="${esc(d.batch)}" /></div>
          <div class="tc-field"><span class="tc-label">种子</span><input class="tc-input" type="number" data-field="seed" value="${esc(d.seed)}" /></div>
        </div>
        ${seedModeRow}
      `);
      const audioPanel = isVideo ? paramPanel('audio', openGroup, `
        <div class="tc-field"><span class="tc-label">音频输出</span><select class="tc-select" data-field="audioMode">${audioOptionsHtml(audioVals, d.audioMode)}</select></div>
        <div class="tc-inline-hint">接入音频节点后会自动切换为外部音轨驱动；也可手动选择继承原声或静音。</div>
      `) : '';
      const loraSelectId = isVideo ? 'pvLora' : 'piLora';
      const loraRowsHtml = (listKey, list) => (Array.isArray(list) ? list : []).map((item, idx) => `
        <div class="tc-extra-row">
          <select class="tc-select" data-lora-list="${listKey}" data-extra-idx="${idx}" data-extra-field="file">${pairSelectHtml(loraSelectId, item.file || '', { allowEmpty: true, emptyLabel: '选择 LoRA…' })}</select>
          <input class="tc-input" type="number" min="0" max="2" step="0.05" data-lora-list="${listKey}" data-extra-idx="${idx}" data-extra-field="strength" value="${esc(item.strength ?? 0.8)}" title="强度" />
          <select class="tc-select" data-lora-list="${listKey}" data-extra-idx="${idx}" data-extra-field="mode" title="挂载模式">
            <option value="auto" ${(item.mode || 'auto') === 'auto' ? 'selected' : ''}>auto</option>
            <option value="branch" ${item.mode === 'branch' ? 'selected' : ''}>branch</option>
            <option value="fold" ${item.mode === 'fold' ? 'selected' : ''}>fold</option>
            <option value="ref" ${item.mode === 'ref' ? 'selected' : ''}>ref</option>
          </select>
          <button type="button" class="tc-icon-btn tc-extra-remove" data-act="remove-lora-row" data-list="${listKey}" data-idx="${idx}" title="移除">×</button>
        </div>`).join('');
      const extraLoraBlock = `
        <div class="tc-extra-head">
          <span>附加 LoRA（不限数量）</span>
          <button type="button" class="tc-mini" data-act="add-lora-row" data-list="extraLoras">+ 添加 LoRA</button>
        </div>
        ${loraRowsHtml('extraLoras', d.extraLoras) || '<div class="tc-inline-hint">主/副 LoRA 之外可继续叠加多个 LoRA，每个独立设置强度和挂载模式。</div>'}
      `;
      const secondaryLoraBlock = isVideo ? `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">副 LoRA</span><select class="tc-select" data-field="lora2">${pairSelectHtml(loraSelectId, d.lora2 || '', { allowEmpty: true, emptyLabel: '不使用副 LoRA' })}</select></div>
          <div class="tc-field"><span class="tc-label">强度</span><input class="tc-input" type="number" min="0" max="2" step="0.05" data-field="lora2Str" value="${esc(d.lora2Str ?? 0.8)}" /></div>
        </div>` : '';
      const dualLoraBlock = isVideo ? `
        <div class="tc-dual-lora">
          <label class="tc-check"><input type="checkbox" data-field="dualPassEnabled" ${d.dualPassEnabled ? 'checked' : ''} /> 双采第二段 LoRA</label>
          <div class="tc-row">
            <div class="tc-field"><span class="tc-label">二采主 LoRA</span><select class="tc-select" data-field="dualPassLora" ${d.dualPassEnabled ? '' : 'disabled'}>${pairSelectHtml(loraSelectId, d.dualPassLora || '', { allowEmpty: true, emptyLabel: '跟随工作台 / 不指定' })}</select></div>
            <div class="tc-field"><span class="tc-label">强度</span><input class="tc-input" type="number" min="0" max="2" step="0.05" data-field="dualPassLoraStrength" value="${esc(d.dualPassLoraStrength ?? 0.8)}" ${d.dualPassEnabled ? '' : 'disabled'} /></div>
          </div>
          <div class="tc-extra-head">
            <span>二采附加 LoRA</span>
            <button type="button" class="tc-mini" data-act="add-lora-row" data-list="dualPassExtraLoras" ${d.dualPassEnabled ? '' : 'disabled'}>+ 添加</button>
          </div>
          ${loraRowsHtml('dualPassExtraLoras', d.dualPassExtraLoras) || '<div class="tc-inline-hint">启用双采后，这里对应工作台第二段接力 LoRA。</div>'}
        </div>` : '';
      const loraPanel = paramPanel('lora', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">主 LoRA</span><select class="tc-select" data-field="lora">${optionsHtml(loraVals, d.lora, true)}</select></div>
          <div class="tc-field"><span class="tc-label">强度</span><input class="tc-input" type="number" step="0.05" data-field="loraStr" value="${esc(d.loraStr)}" /></div>
        </div>
        ${secondaryLoraBlock}
        ${extraLoraBlock}
        ${dualLoraBlock}
      `);
      const modelPanel = isVideo ? paramPanel('model', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">主模型 DiT</span><select class="tc-select" data-field="checkpoint">${pairSelectHtml('pvCkpt', d.checkpoint || 'auto')}</select></div>
          <div class="tc-field"><span class="tc-label">DiT 精度</span><select class="tc-select" data-field="ditQuant">
            <option value="auto" ${d.ditQuant === 'auto' ? 'selected' : ''}>自动</option>
            <option value="nvfp4" ${d.ditQuant === 'nvfp4' ? 'selected' : ''}>nvfp4</option>
            <option value="nvfp4a8" ${d.ditQuant === 'nvfp4a8' ? 'selected' : ''}>nvfp4a8</option>
            <option value="w4a8" ${d.ditQuant === 'w4a8' ? 'selected' : ''}>w4a8</option>
            <option value="int8" ${d.ditQuant === 'int8' ? 'selected' : ''}>int8</option>
            <option value="bf16" ${d.ditQuant === 'bf16' ? 'selected' : ''}>bf16</option>
          </select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">注意力精度</span><select class="tc-select" data-field="attnQuant">
            <option value="auto" ${d.attnQuant === 'auto' ? 'selected' : ''}>自动</option>
            <option value="fp4" ${d.attnQuant === 'fp4' ? 'selected' : ''}>fp4</option>
            <option value="fp8" ${d.attnQuant === 'fp8' ? 'selected' : ''}>fp8</option>
            <option value="int8" ${d.attnQuant === 'int8' ? 'selected' : ''}>int8</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">文本编码器</span><select class="tc-select" data-field="textEnc">${pairSelectHtml('pvTextEnc', d.textEnc || '', { allowEmpty: true, emptyLabel: '自动' })}</select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">LoRA 挂载</span><select class="tc-select" data-field="loraMode">
            <option value="auto" ${d.loraMode === 'auto' ? 'selected' : ''}>auto</option>
            <option value="branch" ${d.loraMode === 'branch' ? 'selected' : ''}>branch</option>
            <option value="fold" ${d.loraMode === 'fold' ? 'selected' : ''}>fold</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">DWD 适配器</span><select class="tc-select" data-field="dwd">${pairSelectHtml('pvDwd', d.dwd || '', { allowEmpty: true, emptyLabel: '不使用' })}</select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">VAE 编码</span><select class="tc-select" data-field="vaeEnc">
            <option value="auto" ${d.vaeEnc === 'auto' ? 'selected' : ''}>auto</option>
            <option value="int8" ${d.vaeEnc === 'int8' ? 'selected' : ''}>int8</option>
            <option value="fp16" ${d.vaeEnc === 'fp16' ? 'selected' : ''}>fp16</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">VAE 解码</span><select class="tc-select" data-field="vaeDec">
            <option value="int8" ${d.vaeDec === 'int8' ? 'selected' : ''}>int8</option>
            <option value="int8:bf16" ${d.vaeDec === 'int8:bf16' ? 'selected' : ''}>int8:bf16</option>
            <option value="int4" ${d.vaeDec === 'int4' ? 'selected' : ''}>int4</option>
          </select></div>
        </div>
      `) : paramPanel('model', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">生图主模型</span><select class="tc-select" data-field="checkpoint">${pairSelectHtml('piCkpt', d.checkpoint || 'auto')}</select></div>
          <div class="tc-field"><span class="tc-label">2D VAE</span><select class="tc-select" data-field="imgVae">${pairSelectHtml('piImgVae', d.imgVae || 'auto')}</select></div>
        </div>
        <div class="tc-field"><span class="tc-label">文本编码器</span><select class="tc-select" data-field="textEnc">${pairSelectHtml('piTextEnc', d.textEnc || '', { allowEmpty: true, emptyLabel: '自动' })}</select></div>
        <label class="tc-check"><input type="checkbox" data-field="keepRaw" ${d.keepRaw ? 'checked' : ''} /> 保持原提示词纯净，不自动补前缀</label>
      `);
      const editImages = Array.isArray(d.editImages) ? d.editImages : [];
      const activeEditImage = editImages.find(x => x.id === d.activeEditImageId) || editImages[0] || null;
      const editGalleryHtml = editImages.length ? `
        <div class="tc-edit-gallery">
          ${editImages.map((item, idx) => `
            <div class="tc-edit-thumb ${activeEditImage?.id === item.id ? 'active' : ''}" data-act="select-edit-image" data-id="${esc(item.id)}" title="点击切换为当前编辑图片">
              ${mediaThumb(item.image)}
              <b>${esc(item.image?.name || `图片 ${idx + 1}`)}</b>
              ${item.mask ? '<i class="tc-edit-has-mask">遮罩</i>' : ''}
              <button type="button" class="tc-icon-btn tc-edit-remove" data-act="remove-edit-image" data-id="${esc(item.id)}" title="移除该图">×</button>
            </div>`).join('')}
        </div>` : '<div class="tc-inline-hint">可一次上传多张待修图片，并在图片列表中选择当前要涂鸦的一张。</div>';
      const inpaintPanel = !isVideo ? paramPanel('inpaint', openGroup, `
        <div class="tc-row">
          <button type="button" class="tc-mini" data-act="pick-upload" data-role="canvas" data-multiple="true">${d.canvas ? '继续添加图片' : '上传图片'}</button>
          <button type="button" class="tc-mini" data-act="pick-upload" data-role="mask">${d.mask ? '替换当前遮罩' : '上传遮罩'}</button>
          <button type="button" class="tc-mini primary" data-act="open-mask-editor" ${d.canvas ? '' : 'disabled'} title="从已上传图片中选择并涂鸦">图片编辑</button>
        </div>
        ${editGalleryHtml}
        <div class="tc-ref-list">
          ${activeEditImage?.mask ? `<div class="tc-ref-item">${mediaThumb(activeEditImage.mask)}<div class="tc-ref-meta"><b>${esc(activeEditImage.mask.name || '当前遮罩')}</b><span>白=重绘区域，黑=保留区域</span></div></div>` : ''}
        </div>
        <div class="tc-row three">
          <div class="tc-field"><span class="tc-label">denoise</span><input class="tc-input" type="number" min="0.05" max="1" step="0.05" data-field="denoise" value="${esc(d.denoise ?? 0.75)}" /></div>
          <div class="tc-field"><span class="tc-label">grow</span><input class="tc-input" type="number" min="0" max="64" data-field="maskGrow" value="${esc(d.maskGrow ?? 0)}" /></div>
          <div class="tc-field"><span class="tc-label">feather</span><input class="tc-input" type="number" min="0" max="64" data-field="maskFeather" value="${esc(d.maskFeather ?? 12)}" /></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">diffusion</span><select class="tc-select" data-field="diffDiffusion">
            <option value="auto" ${d.diffDiffusion === 'auto' ? 'selected' : ''}>auto</option>
            <option value="on" ${d.diffDiffusion === 'on' ? 'selected' : ''}>on</option>
            <option value="off" ${d.diffDiffusion === 'off' ? 'selected' : ''}>off</option>
          </select></div>
          <label class="tc-check"><input type="checkbox" data-field="maskInvert" ${d.maskInvert ? 'checked' : ''} /> invert</label>
        </div>
        <label class="tc-check"><input type="checkbox" data-field="facefix" ${d.facefix ? 'checked' : ''} /> FaceFix 人脸修复</label>
      `) : '';
      const samplerPairs = optionPairs('pvSampler');
      const samplePanel = paramPanel('sample', openGroup, isVideo ? `
        <div class="tc-field"><span class="tc-label">采样器</span><select class="tc-select" data-field="sampler">${optionsPairHtml(samplerPairs.length ? samplerPairs : [['auto', '自动']], d.sampler || 'auto')}</select></div>
        <div class="tc-row three">
          <div class="tc-field"><span class="tc-label">步数</span><input class="tc-input" type="number" min="0" data-field="steps" value="${esc(d.steps)}" /></div>
          <div class="tc-field"><span class="tc-label">CFG</span><input class="tc-input" type="number" step="0.1" data-field="cfg" value="${esc(d.cfg)}" /></div>
          <div class="tc-field"><span class="tc-label">Shift</span><input class="tc-input" data-field="shift" value="${esc(d.shift || '')}" placeholder="自动" /></div>
        </div>
      ` : `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">步数（0=原生）</span><input class="tc-input" type="number" min="0" data-field="steps" value="${esc(d.steps || 0)}" /></div>
          <div class="tc-field"><span class="tc-label">CFG</span><input class="tc-input" type="number" step="0.1" data-field="cfg" value="${esc(d.cfg)}" /></div>
        </div>
      `);
      const latentPairs = optionPairs('pvLatentUpscaler');
      const upscalerPairs = optionPairs('pvUpscaler');
      const latentDisabled = d.latentUpscaler === 'off' ? 'disabled' : '';
      const upDisabled = d.upscaler === 'off' ? 'disabled' : '';
      const latentPanel = isVideo ? paramPanel('latent', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">二采模型</span><select class="tc-select" data-field="latentUpscaler">${optionsPairHtml(latentPairs.length ? latentPairs : [['off', '关闭'], ['3d_conv_v1', '3D-Conv v1'], ['lms_v01', 'LMS v0.1']], d.latentUpscaler)}</select></div>
          <div class="tc-field"><span class="tc-label">调度模式</span><select class="tc-select" data-field="latentMode" ${latentDisabled}>
            <option value="split" ${d.latentMode === 'split' ? 'selected' : ''}>split 换模型二采</option>
            <option value="refine" ${d.latentMode === 'refine' ? 'selected' : ''}>refine 同模型二采</option>
            <option value="upscale_only" ${d.latentMode === 'upscale_only' ? 'selected' : ''}>upscale_only 纯放大</option>
          </select></div>
        </div>
        <div class="tc-row three">
          <div class="tc-field"><span class="tc-label">倍率</span><select class="tc-select" data-field="latentScale" ${latentDisabled}>
            <option value="2" ${String(d.latentScale) === '2' ? 'selected' : ''}>2×</option>
            <option value="1.5" ${String(d.latentScale) === '1.5' ? 'selected' : ''}>1.5×</option>
            <option value="custom" ${String(d.latentScale) === 'custom' || d.latentSize ? 'selected' : ''}>自定义 W×H</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">S1 步数</span><input class="tc-input" type="number" min="0" data-field="latentS1" value="${esc(d.latentS1)}" placeholder="自动" ${latentDisabled} /></div>
          <div class="tc-field"><span class="tc-label">S2 步数</span><input class="tc-input" type="number" min="0" data-field="latentS2" value="${esc(d.latentS2)}" placeholder="自动" ${latentDisabled} /></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">分界 sigma</span><input class="tc-input" type="number" step="0.05" min="0.05" max="0.95" data-field="latentSigma" value="${esc(d.latentSigma)}" placeholder="自动" ${latentDisabled} /></div>
          <div class="tc-field"><span class="tc-label">重绘强度</span><input class="tc-input" type="number" step="0.05" min="0.05" max="1" data-field="latentDenoise" value="${esc(d.latentDenoise)}" ${latentDisabled} /></div>
        </div>
        <div class="tc-field"><span class="tc-label">自定义尺寸 W×H</span><input class="tc-input" data-field="latentSize" value="${esc(d.latentSize)}" placeholder="如 1920x1088" ${latentDisabled} /></div>
      `) : '';
      const upscalePanel = isVideo ? paramPanel('upscale', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">超分引擎</span><select class="tc-select" data-field="upscaler">${optionsPairHtml(upscalerPairs.length ? upscalerPairs : [['off', '关闭'], ['relayvsr', 'RelayVSR ×2'], ['relayvsr-x4', 'RelayVSR ×4'], ['seedvr2-3b', 'SeedVR2 3B'], ['seedvr2-7b', 'SeedVR2 7B']], d.upscaler)}</select></div>
          <div class="tc-field"><span class="tc-label">倍率</span><select class="tc-select" data-field="upScale" ${upDisabled}>
            <option value="2" ${String(d.upScale) === '2' ? 'selected' : ''}>2×</option>
            <option value="4" ${String(d.upScale) === '4' ? 'selected' : ''}>4×</option>
          </select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">权重精度</span><select class="tc-select" data-field="upQuant" ${upDisabled}>
            <option value="int8" ${d.upQuant === 'int8' ? 'selected' : ''}>INT8 / 自动 ConvRot</option>
            <option value="bf16" ${d.upQuant === 'bf16' ? 'selected' : ''}>BF16 原精度</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">色彩校准</span><select class="tc-select" data-field="upColorFix" ${upDisabled}>
            <option value="lab" ${d.upColorFix === 'lab' ? 'selected' : ''}>lab 自然肤色</option>
            <option value="wavelet" ${d.upColorFix === 'wavelet' ? 'selected' : ''}>wavelet</option>
            <option value="adain" ${d.upColorFix === 'adain' ? 'selected' : ''}>adain</option>
            <option value="off" ${d.upColorFix === 'off' ? 'selected' : ''}>off</option>
          </select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">细节</span><input class="tc-input" type="number" step="0.05" min="0" max="1" data-field="upDetail" value="${esc(d.upDetail)}" ${upDisabled} /></div>
          <div class="tc-field"><span class="tc-label">关键帧间隔</span><input class="tc-input" type="number" min="1" max="120" data-field="upInterval" value="${esc(d.upInterval)}" ${upDisabled} /></div>
        </div>
        <div class="tc-field"><span class="tc-label">空间分块 tile</span><select class="tc-select" data-field="upTile" ${upDisabled}>
          <option value="0" ${String(d.upTile) === '0' ? 'selected' : ''}>自动全图</option>
          <option value="512" ${String(d.upTile) === '512' ? 'selected' : ''}>512px</option>
          <option value="768" ${String(d.upTile) === '768' ? 'selected' : ''}>768px</option>
          <option value="1024" ${String(d.upTile) === '1024' ? 'selected' : ''}>1024px</option>
        </select></div>
      `) : '';
      const imgUpPairs = optionPairs('piUpscaler');
      const colorPairs = optionPairs('piColorMatch');
      const imageQualityPanel = !isVideo ? paramPanel('quality', openGroup, `
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">超分引擎</span><select class="tc-select" data-field="upscaler">${optionsPairHtml(imgUpPairs.length ? imgUpPairs : [['off', '关闭'], ['relayvsr', 'RelayVSR ×2']], d.upscaler)}</select></div>
          <div class="tc-field"><span class="tc-label">倍率</span><select class="tc-select" data-field="upScale" ${d.upscaler === 'off' ? 'disabled' : ''}>
            <option value="2" ${String(d.upScale) === '2' ? 'selected' : ''}>2×</option>
            <option value="4" ${String(d.upScale) === '4' ? 'selected' : ''}>4×</option>
          </select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">权重精度</span><select class="tc-select" data-field="upQuant" ${d.upscaler === 'off' ? 'disabled' : ''}>
            <option value="int8" ${d.upQuant === 'int8' ? 'selected' : ''}>INT8 / 自动 ConvRot</option>
            <option value="bf16" ${d.upQuant === 'bf16' ? 'selected' : ''}>BF16 原精度</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">色彩校准</span><select class="tc-select" data-field="upColorFix" ${d.upscaler === 'off' ? 'disabled' : ''}>
            <option value="lab" ${d.upColorFix === 'lab' ? 'selected' : ''}>lab 自然肤色</option>
            <option value="wavelet" ${d.upColorFix === 'wavelet' ? 'selected' : ''}>wavelet</option>
            <option value="adain" ${d.upColorFix === 'adain' ? 'selected' : ''}>adain</option>
            <option value="off" ${d.upColorFix === 'off' ? 'selected' : ''}>off</option>
          </select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">锐度细节</span><input class="tc-input" type="number" step="0.05" min="0" max="1" data-field="upDetail" value="${esc(d.upDetail)}" ${d.upscaler === 'off' ? 'disabled' : ''} /></div>
          <div class="tc-field"><span class="tc-label">空间分块</span><select class="tc-select" data-field="upTile" ${d.upscaler === 'off' ? 'disabled' : ''}>
            <option value="0" ${String(d.upTile) === '0' ? 'selected' : ''}>自动全图</option>
            <option value="512" ${String(d.upTile) === '512' ? 'selected' : ''}>512px</option>
            <option value="768" ${String(d.upTile) === '768' ? 'selected' : ''}>768px</option>
            <option value="1024" ${String(d.upTile) === '1024' ? 'selected' : ''}>1024px</option>
          </select></div>
        </div>
        <div class="tc-field"><span class="tc-label">参考图色彩匹配</span><select class="tc-select" data-field="colorMatch">${optionsPairHtml(colorPairs.length ? colorPairs : [['off', '关闭'], ['reinhard', 'Reinhard']], d.colorMatch || 'off')}</select></div>
      `) : '';
      const sparkPairs = optionPairs('pvSpark');
      const winPairs = optionPairs('pvWinMode');
      const advancedPanel = isVideo ? paramPanel('advanced', openGroup, `
        <div class="tc-field"><span class="tc-label">负向提示词（CFG &gt; 1 时生效）</span><input class="tc-input" data-field="negativePrompt" value="${esc(d.negativePrompt || '')}" placeholder="blurry, distorted face, low quality" /></div>
        <div class="tc-field"><span class="tc-label">手动 Sigmas / Knots</span><input class="tc-input" data-field="knots" value="${esc(d.knots || '')}" placeholder="如 1.0,0.8,0.5,0.2" /></div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">Spark 模式</span><select class="tc-select" data-field="sparkMode">${optionsPairHtml(sparkPairs.length ? sparkPairs : [['auto', '自动'], ['on', '开启'], ['off', '关闭']], d.sparkMode || 'auto')}</select></div>
          <div class="tc-field"><span class="tc-label">长视频窗口</span><select class="tc-select" data-field="windowMode">${optionsPairHtml(winPairs.length ? winPairs : [['auto', '自动'], ['manual', '手动'], ['off', '关闭']], d.windowMode || 'auto')}</select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">窗口帧数</span><input class="tc-input" type="number" min="1" data-field="windowFrames" value="${esc(d.windowFrames || 141)}" /></div>
          <div class="tc-field"><span class="tc-label">重叠帧数</span><input class="tc-input" type="number" min="0" data-field="windowOverlap" value="${esc(d.windowOverlap || 39)}" /></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">调度器预设</span><select class="tc-select" data-field="scheduler">${pairSelectHtml('pvScheduler', d.scheduler || '', { allowEmpty: true, emptyLabel: '引擎默认' })}</select></div>
          <div class="tc-field"><span class="tc-label">步间缓存</span><select class="tc-select" data-field="stepCache">
            <option value="off" ${d.stepCache === 'off' ? 'selected' : ''}>关闭</option>
            <option value="tea" ${d.stepCache === 'tea' ? 'selected' : ''}>tea</option>
            <option value="taylor" ${d.stepCache === 'taylor' ? 'selected' : ''}>taylor</option>
            <option value="reuse" ${d.stepCache === 'reuse' ? 'selected' : ''}>reuse</option>
            <option value="reuse+tea" ${d.stepCache === 'reuse+tea' ? 'selected' : ''}>reuse+tea</option>
          </select></div>
        </div>
        <div class="tc-row three">
          <div class="tc-field"><span class="tc-label">Tau</span><input class="tc-input" data-field="sparkTau" value="${esc(d.sparkTau || '')}" placeholder="自动" /></div>
          <div class="tc-field"><span class="tc-label">Warmup</span><input class="tc-input" data-field="sparkWarm" value="${esc(d.sparkWarm || '')}" placeholder="自动" /></div>
          <div class="tc-field"><span class="tc-label">Min Rows</span><input class="tc-input" data-field="sparkMinRows" value="${esc(d.sparkMinRows || '')}" placeholder="自动" /></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">Spark 块序复用</span><select class="tc-select" data-field="sparkReblock">
            <option value="on" ${d.sparkReblock !== 'off' ? 'selected' : ''}>on</option>
            <option value="off" ${d.sparkReblock === 'off' ? 'selected' : ''}>off</option>
          </select></div>
          <div class="tc-field"><span class="tc-label">窗口混合/rope</span><select class="tc-select" data-field="windowBlend">${pairSelectHtml('pvWinBlend', d.windowBlend || 'auto')}</select></div>
        </div>
        <div class="tc-field"><span class="tc-label">窗口 RoPE</span><select class="tc-select" data-field="windowRope">${pairSelectHtml('pvWinRope', d.windowRope || 'local')}</select></div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">CRF</span><input class="tc-input" type="number" min="0" max="51" data-field="crf" value="${esc(d.crf ?? 16)}" /></div>
          <div class="tc-field"><span class="tc-label">色彩格式</span><select class="tc-select" data-field="pixFmt">${pairSelectHtml('pvPixFmt', d.pixFmt || 'yuv420p')}</select></div>
        </div>
        <div class="tc-row">
          <div class="tc-field"><span class="tc-label">CUDA Graph</span><select class="tc-select" data-field="cudaGraph">${pairSelectHtml('pvCudaGraph', d.cudaGraph || 'auto')}</select></div>
          <div class="tc-field"><span class="tc-label">Ref VLM Drop</span><select class="tc-select" data-field="refVlmDrop">${pairSelectHtml('pvRefVlmDrop', d.refVlmDrop || 'auto')}</select></div>
        </div>
        <div class="tc-field"><span class="tc-label">参考缓存</span><select class="tc-select" data-field="refCache">${pairSelectHtml('pvRefCache', d.refCache || 'off')}</select></div>
        <div class="tc-field"><span class="tc-label">附加 CLI 参数</span><input class="tc-input" data-field="extraArgs" value="${esc(d.extraArgs || '')}" placeholder="可选，原样传给 Tela" /></div>
      `) : paramPanel('advanced', openGroup, `
        <div class="tc-field"><span class="tc-label">附加 CLI 参数</span><input class="tc-input" data-field="extraArgs" value="${esc(d.extraArgs || '')}" placeholder="可选，原样传给 Tela" /></div>
      `);
      const chips = isVideo ? [
        ['ref', '多参合拍'], ['video', '视频参数'], ['audio', '音频输出'], ['model', '模型精度'], ['lora', 'LoRA'], ['sample', '采样器'], ['latent', '潜空间二采'], ['upscale', '像素超分'], ['advanced', '高级']
      ] : [
        ['ref', '参考图'], ['image', '图片参数'],
        ...(d.imgSubmode === 'inpaint' ? [['inpaint', '局部重绘']] : []),
        ['model', '模型编码'], ['lora', 'LoRA'], ['sample', '采样器'], ['quality', '画质超分'], ['advanced', '高级']
      ];
      body = `
        <div class="tc-node-top">
          <div class="tc-port-stack">${portLines(n.type, d.submode)}</div>
          <div class="tc-field">
            <div class="tc-preset-row">
              <select class="tc-select" data-act="load-preset">${presetOptions()}</select>
              <button class="tc-mini" data-act="save-preset">存模板</button>
              <button class="tc-mini tc-ai" data-act="ai-expand">AI 写词/扩写</button>
              ${isVideo ? '<button class="tc-mini" data-act="insert-dialogue" title="插入说话人台词模板">+ 台词</button>' : ''}
            </div>
          </div>
          ${mentionBarHtml(n)}
          <div class="tc-field">
            <textarea class="tc-textarea" style="min-height:76px" data-field="prompt" placeholder="输入画面、动作、镜头、光线、声音等提示词；输入 @ 可按类型和顺序选择已连接素材，也可点上方标签插入引用。">${esc(d.prompt)}</textarea>
            ${isVideo ? `<label class="tc-check"><input type="checkbox" data-field="keepRaw" ${d.keepRaw !== false ? 'checked' : ''} /> 保持原剧本纯净，不自动拼接英文前缀</label>` : ''}
          </div>
        </div>
        <div class="tc-node-scroll">
          ${refPanel}
          ${mediaPanel}
          ${inpaintPanel}
          ${audioPanel}
          ${modelPanel}
          ${loraPanel}
          ${samplePanel}
          ${latentPanel}
          ${upscalePanel}
          ${imageQualityPanel}
          ${advancedPanel}
          <input type="file" hidden data-file-input data-upload-role="refs" multiple accept="${isVideo ? 'image/*,video/*,audio/*' : 'image/*'}" />
          ${!isVideo ? `<input type="file" hidden data-file-input data-upload-role="canvas" accept="image/*" multiple />
          <input type="file" hidden data-file-input data-upload-role="mask" accept="image/*" />` : ''}
          ${d.error ? `<div class="tc-node-error"><div class="tc-toast error" style="position:static;max-width:none">${esc(d.error)}</div>${d.errorCode === 'model_not_ready' ? '<button type="button" class="tc-mini tc-error-action" data-act="open-models">打开模型管家</button>' : ''}</div>` : ''}
          ${mediaHtml(n)}
          ${resultStrip(n)}
        </div>
        <div class="tc-param-bar">
          <div class="tc-chips">
            ${chips.map(([group, label]) => paramChip(group, label, openGroup)).join('')}
          </div>
          <div class="tc-param-actions ${(d.status === 'running' || d.status === 'queued' || d.status === 'error' || d.current || (d.results && d.results.length)) ? 'has-stage' : ''}">
            ${(d.status === 'running' || d.status === 'queued' || d.status === 'error' || d.current || (d.results && d.results.length)) ? `<button type="button" class="tc-stage-open" data-act="open-stage" title="打开生成舞台">舞台</button>` : ''}
            <button type="button" class="tc-generate" data-act="generate" ${d.status === 'running' || d.status === 'queued' ? 'disabled' : ''}>${d.status === 'running' || d.status === 'queued' ? '生成中…' : '＋ 生成'}</button>
          </div>
        </div>`;
    } else if (n.type === 'continuation') {
      const src = continuationSource(n);
      const srcMedia = src ? nodeMedia(src) : null;
      const srcBusy = src && (src.data.status === 'running' || src.data.status === 'queued');
      const ready = !!(src && srcMedia && src.data.status === 'done');
      const srcUrl = srcMedia ? (srcMedia.url || (srcMedia.path ? '/outputs/' + String(srcMedia.path).replace(/^.*outputs[\\/]/i, '') : '')) : '';
      const picking = !!d.pickingFrame;
      body = `
        <div class="tc-cont-stage ${ready ? 'is-ready' : 'is-waiting'} ${picking ? 'picking' : ''}">
          ${ready && srcUrl
            ? `<video ${picking ? '' : 'controls'} muted preload="metadata" draggable="false" src="${esc(srcUrl)}" data-cont-video="${n.id}"></video>`
            : `<div class="tc-cont-wait">${srcBusy ? '上游视频生成中…' : '等待视频任务完成中'}</div>`}
          ${picking && ready ? `<div class="tc-cont-scrub"><div class="tc-cont-scrub-fill"></div><span class="tc-cont-scrub-time">0.00 / 0.00s</span></div>` : ''}
        </div>
        ${d.capturedFrame ? `<div class="tc-cont-frame">${mediaThumb(d.capturedFrame)}<span>已取静帧 · 从右侧圆点连线到视频节点即可引用</span></div>` : ''}
        <div class="tc-cont-actions">
          <button type="button" class="tc-mini" data-act="capture-frame" data-mode="first" ${ready ? '' : 'disabled'}>取首帧</button>
          <button type="button" class="tc-mini" data-act="capture-frame" data-mode="last" ${ready ? '' : 'disabled'}>取尾帧</button>
          <button type="button" class="tc-mini" data-act="capture-frame" data-mode="custom" ${ready ? '' : 'disabled'}>自定义选帧</button>
        </div>`;
    } else if (n.type === 'audio') {
      body = `
        <div class="tc-media">${mediaHtml(n)}</div>
        <div class="tc-actions"><button class="tc-mini" data-act="pick-file">上传/替换音频</button></div>
        <input type="file" hidden data-file-input accept="audio/*" />`;
    } else {
      body = `
        <div class="tc-field">
          <select class="tc-select" data-field="category">
            <option value="image" ${d.category === 'image' ? 'selected' : ''}>图片素材</option>
            <option value="video" ${d.category === 'video' ? 'selected' : ''}>视频素材</option>
            <option value="audio" ${d.category === 'audio' ? 'selected' : ''}>音频素材</option>
            <option value="character" ${d.category === 'character' ? 'selected' : ''}>角色资产</option>
            <option value="scene" ${d.category === 'scene' ? 'selected' : ''}>场景资产</option>
            <option value="prop" ${d.category === 'prop' ? 'selected' : ''}>道具资产</option>
          </select>
        </div>
        <div class="tc-field"><textarea class="tc-textarea" style="min-height:58px" data-field="description" placeholder="角色/场景/道具描述，可作为提示词引用">${esc(d.description || '')}</textarea></div>
        <div class="tc-media">${mediaHtml(n)}</div>
        <div class="tc-actions"><button class="tc-mini" data-act="pick-file">上传/替换素材</button></div>
        <input type="file" hidden data-file-input accept="image/*,video/*,audio/*" />`;
    }

    const locked = isPresetLocked(n);
    const lockBanner = locked ? `<div class="tc-preset-lock"><span>🔒 ${esc(d.presetName || '工作台预设')} · 关键参数已锁定</span><small>可改提示词、替换/连接素材；关闭顶部“防呆联动”后可解锁</small></div>` : '';
    return `<div class="tc-node ${d.status === 'running' || d.status === 'queued' ? 'running' : ''} ${d.status === 'done' ? 'done' : ''} ${d.status === 'error' ? 'error' : ''} ${locked ? 'preset-locked' : ''}" data-node-id="${n.id}" data-node-type="${n.type}" style="left:${n.x}px;top:${n.y}px;width:${n.width}px">
      ${head}<div class="tc-node-body">${lockBanner}${body}</div>
    </div>`;
  }

  function renderAll() {
    if (!world) return;
    closeMentionPopup();
    nodeEls.forEach(el => edgeObserver?.unobserve(el));
    $$('.tc-node', world).forEach(el => el.remove());
    nodeEls.clear();
    state.nodes.forEach(n => {
      const wrap = document.createElement('div');
      wrap.innerHTML = nodeHtml(n);
      const el = wrap.firstElementChild;
      world.appendChild(el);
      nodeEls.set(n.id, el);
      observeNodeEdges(el);
    });
    renderGroups();
    requestAnimationFrame(() => { renderEdges(); renderGroups(); syncSelectionUi(); });
  }

  function replaceNode(id) {
    const n = getNode(id);
    const old = nodeEls.get(id);
    if (!n || !old) return;
    closeMentionPopup();
    edgeObserver?.unobserve(old);
    const wrap = document.createElement('div');
    wrap.innerHTML = nodeHtml(n);
    const fresh = wrap.firstElementChild;
    old.replaceWith(fresh);
    nodeEls.set(id, fresh);
    observeNodeEdges(fresh);
    requestAnimationFrame(() => { renderEdges(); renderGroups(); });
  }

  function refreshDependents(sourceId, seen = new Set()) {
    if (!sourceId || seen.has(sourceId)) return;
    seen.add(sourceId);
    state.edges.filter(e => e.from === sourceId).forEach(e => {
      replaceNode(e.to);
      refreshDependents(e.to, seen);
    });
  }

  function updateNodeStatus(id) {
    const n = getNode(id);
    const el = nodeEls.get(id);
    if (!n || !el) return;
    el.classList.toggle('running', n.data.status === 'running' || n.data.status === 'queued');
    el.classList.toggle('done', n.data.status === 'done');
    el.classList.toggle('error', n.data.status === 'error');
    const status = el.querySelector('.tc-node-status');
    if (status) status.textContent = { idle: '就绪', queued: '排队中', running: '生成中', done: '已完成', error: '失败' }[n.data.status] || '就绪';
    const btn = el.querySelector('[data-act="generate"]');
    if (btn) {
      const busy = n.data.status === 'running' || n.data.status === 'queued';
      btn.disabled = busy;
      btn.textContent = busy ? '生成中…' : (n.type === 'image' ? '生成图片' : '生成视频');
    }
    refreshDependents(id);
  }

  function portPosition(nodeId, port, side = 'in') {
    const nodeEl = nodeEls.get(nodeId);
    const stageRect = stage.getBoundingClientRect();
    let p = nodeEl?.querySelector(`.tc-port[data-port="${port}"]`);
    if (!p && side === 'out') p = nodeEl?.querySelector('.tc-port.out');
    if (!p) {
      const n = getNode(nodeId);
      return { x: n.x + (side === 'out' ? n.width : 0), y: n.y + 42 };
    }
    const r = p.getBoundingClientRect();
    return {
      x: (r.left + r.width / 2 - stageRect.left - state.view.x) / state.view.z,
      y: (r.top + r.height / 2 - stageRect.top - state.view.y) / state.view.z
    };
  }

  function edgePath(a, b) {
    const dx = Math.max(42, Math.abs(b.x - a.x) * 0.52);
    return `M ${a.x} ${a.y} C ${a.x + dx} ${a.y}, ${b.x - dx} ${b.y}, ${b.x} ${b.y}`;
  }

  function scheduleEdges() {
    if (edgeRaf) return;
    edgeRaf = requestAnimationFrame(() => {
      edgeRaf = 0;
      renderEdges();
      renderGroups();
    });
  }

  function observeNodeEdges(el) {
    if (!el || typeof ResizeObserver === 'undefined') return;
    if (!edgeObserver) {
      edgeObserver = new ResizeObserver(() => scheduleEdges());
    }
    edgeObserver.observe(el);
    el.querySelectorAll('.tc-node-top,.tc-node-scroll,.tc-node-body').forEach(scrollEl => {
      scrollEl.addEventListener('scroll', scheduleEdges, { passive: true });
    });
  }

  function renderEdges() {
    if (!edgeSvg) return;
    edgeSvg.innerHTML = '';
    state.edges.forEach(e => {
      const a = portPosition(e.from, 'out', 'out');
      const b = portPosition(e.to, e.toPort || 'refs', 'in');
      const d = edgePath(a, b);
      const hit = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      hit.setAttribute('d', d);
      hit.setAttribute('class', 'tc-edge-hit');
      hit.dataset.edgeId = e.id;
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', d);
      path.setAttribute('class', 'tc-edge-path' + (state.selectedEdgeId === e.id ? ' selected' : ''));
      path.dataset.edgeId = e.id;
      edgeSvg.appendChild(hit);
      edgeSvg.appendChild(path);
    });
    if (connecting && tempPath) {
      const a = portPosition(connecting.from, 'out', 'out');
      tempPath.setAttribute('d', edgePath(a, connecting.point));
      edgeSvg.appendChild(tempPath);
    }
  }

  function renderGroups() {
    const layer = world?.querySelector('#tcGroups');
    if (!layer) return;
    layer.innerHTML = '';
    (state.groups || []).forEach(group => {
      const members = group.nodeIds.map(getNode).filter(Boolean);
      if (!members.length) return;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      members.forEach(n => {
        const el = nodeEls.get(n.id);
        const w = el?.offsetWidth || n.width || 348;
        const h = el?.offsetHeight || 220;
        minX = Math.min(minX, n.x);
        minY = Math.min(minY, n.y);
        maxX = Math.max(maxX, n.x + w);
        maxY = Math.max(maxY, n.y + h);
      });
      const padX = 16, padTop = 40, padBottom = 18;
      const x = minX - padX, y = minY - padTop;
      const w = maxX - minX + padX * 2;
      const h = maxY - minY + padTop + padBottom;
      const box = document.createElement('div');
      box.className = 'tc-group';
      box.dataset.groupId = group.id;
      box.title = '按住分组背景拖动整组';
      box.style.cssText = `left:${x}px;top:${y}px;width:${w}px;height:${h}px;--group-color:${group.color || '#8b7cff'}`;
      box.innerHTML = `
        <div class="tc-group-label">
          <input class="tc-group-name" data-group-name="${group.id}" value="${escapeHtml(group.name)}" aria-label="分组名称" />
          <button type="button" class="tc-group-ungroup" data-group-ungroup="${group.id}" title="解散分组（保留节点）">×</button>
        </div>`;
      layer.appendChild(box);
    });
  }

  function createGroupFromSelection(idsArg = null, options = {}) {
    const ids = Array.isArray(idsArg) && idsArg.length ? [...new Set(idsArg)] : selectedNodeIds();
    if (ids.length < 2 && !options.allowSingle) {
      toast('请先框选至少 2 个节点', 'error');
      return null;
    }
    if (!options.skipHistory) pushHistory();
    state.groups = (state.groups || []).filter(g => {
      const overlap = g.nodeIds.some(id => ids.includes(id));
      if (overlap) g.nodeIds = g.nodeIds.filter(id => !ids.includes(id));
      return g.nodeIds.length;
    });
    const group = {
      id: uid('group'),
      name: options.name || `分组 ${state.groups.length + 1}`,
      nodeIds: ids,
      color: ['#8b7cff', '#22c55e', '#38bdf8', '#f59e0b', '#ec4899'][state.groups.length % 5]
    };
    state.groups.push(group);
    ids.forEach(id => {
      const n = getNode(id);
      if (n) n.data.groupId = group.id;
    });
    if (options.renderAll) renderAll();
    else renderGroups();
    saveState();
    if (options.focusName !== false) {
      requestAnimationFrame(() => {
        const input = world?.querySelector(`[data-group-name="${group.id}"]`);
        if (input) { input.focus(); input.select(); }
      });
    }
    if (!options.silentToast) toast(`已创建分组：${group.name}，可直接在分组标题中命名`, 'success');
    return group;
  }

  function alignSelectedNodesToGrid(ids) {
    const nodes = ids.map(getNode).filter(Boolean);
    if (nodes.length < 2) return;
    const gapX = 46;
    const gapY = 46;
    const sizes = nodes.map(n => {
      const el = world?.querySelector(`.tc-node[data-node-id="${CSS.escape(n.id)}"]`);
      return {
        w: Math.max(280, el?.offsetWidth || n.width || 348),
        h: Math.max(180, el?.offsetHeight || 360)
      };
    });
    const cellW = Math.max(...sizes.map(s => s.w));
    const cellH = Math.max(...sizes.map(s => s.h));
    const cols = Math.max(1, Math.ceil(Math.sqrt(nodes.length)));
    const rows = Math.ceil(nodes.length / cols);
    const totalW = cols * cellW + (cols - 1) * gapX;
    const totalH = rows * cellH + (rows - 1) * gapY;
    const minX = Math.min(...nodes.map(n => n.x));
    const minY = Math.min(...nodes.map(n => n.y));
    const maxX = Math.max(...nodes.map((n, i) => n.x + sizes[i].w));
    const maxY = Math.max(...nodes.map((n, i) => n.y + sizes[i].h));
    const startX = Math.round(minX + ((maxX - minX) - totalW) / 2);
    const startY = Math.round(minY + ((maxY - minY) - totalH) / 2);
    nodes.forEach((n, i) => {
      const col = i % cols;
      const row = Math.floor(i / cols);
      n.x = startX + col * (cellW + gapX);
      n.y = startY + row * (cellH + gapY);
    });
    renderAll();
    saveState();
  }

  function alignAndGroupSelection() {
    const ids = selectedNodeIds();
    if (ids.length < 2) {
      toast('请先框选至少 2 个节点，再对齐并建组', 'error');
      return;
    }
    beginHistoryBatch();
    try {
      alignSelectedNodesToGrid(ids);
      createGroupFromSelection(ids, { skipHistory: true, renderAll: true });
      endHistoryBatch();
    } catch (err) {
      endHistoryBatch();
      console.warn('align group failed', err);
      toast('对齐建组失败', 'error');
    }
  }

  function renameGroup(id, name) {
    const group = state.groups.find(g => g.id === id);
    if (!group) return;
    group.name = String(name || '未命名分组').trim().slice(0, 40) || '未命名分组';
    saveState();
  }

  function ungroup(id) {
    const group = state.groups.find(g => g.id === id);
    if (!group) return;
    pushHistory();
    group.nodeIds.forEach(nodeId => {
      const n = getNode(nodeId);
      if (n && n.data.groupId === id) n.data.groupId = '';
    });
    state.groups = state.groups.filter(g => g.id !== id);
    renderGroups();
    saveState();
    toast('已解散分组，节点保留', 'success');
  }

  function applyView() {
    if (!world) return;
    world.style.transform = `translate(${state.view.x}px,${state.view.y}px) scale(${state.view.z})`;
    const grid = $('.tc-grid', canvas);
    if (grid) grid.style.backgroundPosition = `${state.view.x}px ${state.view.y}px`;
    if (grid) grid.style.backgroundSize = `${24 * state.view.z}px ${24 * state.view.z}px`;
    const zoomLabel = $('#tcZoomReset', canvas);
    if (zoomLabel) zoomLabel.textContent = `${Math.round((Number(state.view.z) || 1) * 100)}%`;
  }

  function fitView() {
    if (!state.nodes.length) { state.view = { x: 90, y: 80, z: 1 }; applyView(); return; }
    const rect = stage.getBoundingClientRect();
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    state.nodes.forEach(n => {
      minX = Math.min(minX, n.x); minY = Math.min(minY, n.y);
      maxX = Math.max(maxX, n.x + n.width); maxY = Math.max(maxY, n.y + 260);
    });
    const w = Math.max(1, maxX - minX), h = Math.max(1, maxY - minY);
    const z = clamp(Math.min((rect.width - 120) / w, (rect.height - 140) / h), 0.35, 1.15);
    state.view.z = z;
    state.view.x = (rect.width - w * z) / 2 - minX * z;
    state.view.y = (rect.height - h * z) / 2 - minY * z + 10;
    applyView();
  }

  function screenToWorld(clientX, clientY) {
    const r = stage.getBoundingClientRect();
    return { x: (clientX - r.left - state.view.x) / state.view.z, y: (clientY - r.top - state.view.y) / state.view.z };
  }

  function showMenu(clientX, clientY) {
    if (!menu) return;
    menu.classList.add('open');
    const r = canvas.getBoundingClientRect();
    menu.style.left = Math.min(clientX - r.left, r.width - 224) + 'px';
    menu.style.top = Math.min(clientY - r.top, r.height - 330) + 'px';
  }

  function hideMenu() { menu?.classList.remove('open'); }

  function getPresets() {
    try { return JSON.parse(localStorage.getItem(PRESET_KEY) || '[]'); } catch { return []; }
  }

  function savePreset(n) {
    const name = window.prompt('模板名称', n.data.title + ' 提示词');
    if (!name) return;
    const presets = getPresets();
    presets.push({
      name, type: n.type, prompt: n.data.prompt,
      aspect: n.data.aspect, mp: n.data.mp, seconds: n.data.seconds,
      lora: n.data.lora, loraStr: n.data.loraStr, steps: n.data.steps, cfg: n.data.cfg, shift: n.data.shift
    });
    localStorage.setItem(PRESET_KEY, JSON.stringify(presets));
    toast('已保存提示词模板', 'success');
    replaceNode(n.id);
  }

  function loadPreset(n, idx) {
    const p = getPresets()[Number(idx)];
    if (!p) return;
    Object.assign(n.data, {
      prompt: p.prompt || n.data.prompt, aspect: p.aspect || n.data.aspect, mp: p.mp || n.data.mp,
      seconds: p.seconds || n.data.seconds, lora: p.lora || n.data.lora, loraStr: p.loraStr ?? n.data.loraStr,
      steps: p.steps ?? n.data.steps, cfg: p.cfg ?? n.data.cfg, shift: p.shift ?? n.data.shift
    });
    replaceNode(n.id);
    saveState();
  }

  function fileMediaType(file) {
    const name = String(file?.name || '');
    const mime = String(file?.type || '').toLowerCase();
    if (mime.startsWith('video/') || /\.(mp4|webm|mov|mkv|avi|m4v)$/i.test(name)) return 'video';
    if (mime.startsWith('audio/') || /\.(mp3|wav|m4a|aac|flac|ogg)$/i.test(name)) return 'audio';
    if (mime.startsWith('image/') || /\.(png|jpe?g|webp|gif|bmp|avif)$/i.test(name)) return 'image';
    return '';
  }

  async function importDroppedFiles(files, clientX, clientY) {
    const list = Array.from(files || []).filter(f => fileMediaType(f));
    if (!list.length) {
      toast('请拖入图片、视频或音频文件', 'error');
      return;
    }
    const point = screenToWorld(clientX, clientY);
    toast(`正在导入 ${list.length} 个文件…`);
    for (let i = 0; i < list.length; i++) {
      const file = list[i];
      const kind = fileMediaType(file);
      const type = kind === 'audio' ? 'audio' : 'asset';
      const n = addNode(type, point.x + i * 30, point.y + i * 30, {
        title: file.name,
        category: kind
      });
      try {
        await uploadFile(file, n, 'media');
      } catch (err) {
        n.data.status = 'error';
        n.data.error = err.message || '上传失败';
        replaceNode(n.id);
        toast(`${file.name} 上传失败：${err.message || err}`, 'error');
      }
    }
    toast(`已创建 ${list.length} 个素材节点`, 'success');
  }

  async function uploadFile(file, n, role = 'media') {
    if (!file) return null;
    const fd = new FormData();
    fd.append('file', file);
    const resp = await fetch('/api/upload', { method: 'POST', body: fd });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || '上传失败');
    const media = { path: data.path, url: data.url, name: data.orig_name || file.name, media_type: data.media_type || inferMediaType(data.path || file.name) };
    if (role === 'refs') {
      n.data.directRefs = n.data.directRefs || [];
      n.data.directRefs.push(media);
    } else if (role === 'canvas') {
      n.data.editImages = Array.isArray(n.data.editImages) ? n.data.editImages : [];
      const item = {
        id: uid('editimg'),
        image: media,
        mask: null
      };
      n.data.editImages.push(item);
      n.data.activeEditImageId = item.id;
      n.data.canvas = media;
      n.data.mask = null;
    } else if (role === 'mask') {
      n.data.mask = media;
      const active = (n.data.editImages || []).find(x => x.id === n.data.activeEditImageId)
        || (n.data.editImages || [])[0];
      if (active) {
        active.mask = media;
        n.data.activeEditImageId = active.id;
      }
    } else {
      n.data.media = media;
      if (n.type === 'asset' && (!n.data.category || n.data.category === 'image')) {
        n.data.category = media.media_type === 'video' ? 'video' : media.media_type === 'audio' ? 'audio' : 'image';
      }
    }
    replaceNode(n.id);
    refreshDependents(n.id);
    saveState();
    return media;
  }

  function parseScript(n) {
    const raw = String(n.data.text || '').trim();
    if (!raw) { toast('请先粘贴剧本', 'error'); return; }
    const blocks = raw.split(/\n\s*\n/).map(s => s.trim()).filter(Boolean);
    let chunks = [];
    if (/^\s*(?:镜头|第\s*\d+\s*镜|Shot)\s*\d+/im.test(raw)) {
      chunks = raw.split(/\n(?=\s*(?:镜头|第\s*\d+\s*镜|Shot)\s*\d+)/i).map(s => s.trim()).filter(Boolean);
    } else {
      chunks = blocks;
    }
    n.data.shots = chunks.map((text, i) => {
      const secMatch = text.match(/(?:时长|duration|秒)\s*[:：]?\s*([\d.]+)/i);
      const titleMatch = text.match(/^\s*(?:镜头|第\s*\d+\s*镜|Shot)\s*([0-9]+)/i);
      return {
        id: uid('shot'),
        title: titleMatch ? `镜头 ${titleMatch[1]}` : `镜头 ${i + 1}`,
        seconds: secMatch ? Number(secMatch[1]) : 5,
        prompt: text
      };
    });
    replaceNode(n.id);
    saveState();
    toast(`已解析 ${n.data.shots.length} 个镜头`, 'success');
  }

  function createShotVideoNodes(scriptNode) {
    const shots = scriptNode.data.shots || [];
    if (!shots.length) { toast('请先解析分镜', 'error'); return; }
    const startX = scriptNode.x + scriptNode.width + 70;
    const created = [];
    shots.forEach((s, i) => {
      const v = addNode('video', startX, scriptNode.y + i * 390, {
        title: s.title || `镜头 ${i + 1}`, prompt: s.prompt, seconds: s.seconds || 5
      });
      addEdge(scriptNode.id, v.id, 'prompt');
      created.push(v);
    });
    fitView();
    toast(`已创建 ${created.length} 个视频节点`, 'success');
    return created;
  }

  function connectedMedia(n, port = 'refs') {
    const out = [];
    incomingEdges(n.id).filter(e => e.toPort === port || (!port && e.toPort === 'refs')).forEach(e => {
      const src = getNode(e.from);
      if (!src) return;
      const m = nodeMedia(src);
      if (m && (m.path || m.url)) {
        const mods = e.mods || {};
        out.push({
          ...m,
          sourceId: src.id,
          sourceType: src.type,
          edgeId: e.id,
          sourceTitle: src.data?.title || '素材节点',
          sizeMode: mods.sizeMode || '',
          promptOnly: !!mods.promptOnly
        });
      }
    });
    return out;
  }

  function mediaKind(m) {
    return m?.media_type || inferMediaType(m?.path || m?.url || m?.name);
  }

  function mediaThumb(m, cls = 'tc-ref-thumb') {
    const kind = mediaKind(m);
    const url = m?.url || (m?.path ? '/outputs/' + String(m.path).replace(/^.*outputs[\\/]/i, '') : '');
    if (!url || kind === 'audio') return `<span class="${cls} tc-ref-icon">${kind === 'audio' ? '♪' : kind === 'video' ? '▶' : '图'}</span>`;
    if (kind === 'video') return `<video class="${cls}" src="${esc(url)}" muted preload="metadata"></video>`;
    return `<img class="${cls}" src="${esc(url)}" alt="${esc(m.name || '')}" />`;
  }

  function referenceEntries(n) {
    if (!n || !['image', 'video'].includes(n.type)) return [];
    const entries = [];
    const seen = new Set();
    const add = (m, port) => {
      if (!m) return;
      const key = `${m.edgeId || ''}|${m.path || m.url || m.name || ''}|${port || ''}`;
      if (seen.has(key)) return;
      seen.add(key);
      entries.push({ ...m, port: port || 'refs' });
    };
    if (n.type === 'video' && n.data.submode === 'fl2va') {
      connectedMedia(n, 'first').forEach(m => add(m, 'first'));
      connectedMedia(n, 'last').forEach(m => add(m, 'last'));
      connectedMedia(n, 'audio').forEach(m => add(m, 'audio'));
    } else {
      (n.data.directRefs || []).forEach(m => add(m, 'refs'));
      connectedMedia(n, 'refs').forEach(m => add(m, 'refs'));
      if (n.type === 'video') {
        connectedMedia(n, 'first').forEach(m => add(m, 'first'));
        connectedMedia(n, 'last').forEach(m => add(m, 'last'));
        connectedMedia(n, 'audio').forEach(m => add(m, 'audio'));
      }
    }
    const counters = { image: 0, video: 0, audio: 0 };
    entries.forEach(entry => {
      const kind = mediaKind(entry);
      counters[kind] = (counters[kind] || 0) + 1;
      if (kind === 'image') entry.token = `<Picture ${counters.image}>`;
      else if (kind === 'video') entry.token = `<Video ${counters.video}>`;
      else if (kind === 'audio') entry.token = `<Audio ${counters.audio}>`;
      else entry.token = '';
    });
    return entries;
  }

  function referenceTokenFor(n, m, port = 'refs') {
    if (n.type !== 'image' && n.type !== 'video') return '';
    const entries = referenceEntries(n);
    const matched = entries.find(e => {
      if (m.edgeId && e.edgeId && e.edgeId === m.edgeId) return true;
      const a = e.path || e.url || '';
      const b = m.path || m.url || '';
      return a && b && a === b;
    });
    if (matched?.token) return matched.token;
    const kind = mediaKind(m);
    const sameKind = entries.filter(x => mediaKind(x) === kind);
    const ordinal = Math.max(1, sameKind.findIndex(x => (x.path || x.url) === (m.path || m.url)) + 1);
    if (kind === 'image') return `<Picture ${ordinal}>`;
    if (kind === 'video') return `<Video ${ordinal}>`;
    if (kind === 'audio') return `<Audio ${ordinal}>`;
    return '';
  }

  function referenceItemHtml(item, opts = {}) {
    const kind = mediaKind(item);
    const label = kind === 'audio' ? '音频' : kind === 'video' ? '视频' : '图片';
    const idx = opts.idx;
    const edgeId = opts.edgeId || item.edgeId;
    const direct = !!opts.direct;
    const modAttrs = direct ? `data-ref-idx="${idx}"` : `data-edge-id="${esc(edgeId || '')}"`;
    const removeAct = direct ? 'remove-direct-ref' : 'remove-edge';
    const removeVal = direct ? `data-idx="${idx}"` : `data-edge-id="${esc(edgeId || '')}"`;
    return `<div class="tc-ref-item ${kind}">
      ${mediaThumb(item)}
      <div class="tc-ref-meta">
        <div class="tc-ref-name" title="${esc(item.name || item.sourceTitle || '')}">${esc(item.name || item.sourceTitle || label)}</div>
        <div class="tc-ref-source">${esc(item.sourceTitle || label)}${item.token ? ` · <b>${esc(item.token)}</b>` : ''}</div>
        ${kind === 'image' || kind === 'video' ? `<div class="tc-ref-mods">
          <select data-ref-field="sizeMode" ${modAttrs} title="参考素材尺寸模式">
            <option value=""${item.sizeMode === '' ? ' selected' : ''}>Auto</option>
            <option value="match"${item.sizeMode === 'match' ? ' selected' : ''}>:match</option>
            <option value="max"${item.sizeMode === 'max' ? ' selected' : ''}>:max</option>
          </select>
          <label class="tc-ref-prompt-only"><input type="checkbox" data-ref-field="promptOnly" ${item.promptOnly ? 'checked' : ''} ${modAttrs}/> 仅语义</label>
        </div>` : ''}
      </div>
      <button type="button" class="tc-ref-remove" data-act="${removeAct}" ${removeVal} title="移除引用">×</button>
    </div>`;
  }

  function connectedListHtml(n, port, title) {
    const items = connectedMedia(n, port);
    if (!items.length) return '';
    return `<div class="tc-ref-group">
      <div class="tc-ref-group-title">${esc(title)} · ${items.length}</div>
      <div class="tc-ref-list">${items.map((m) => referenceItemHtml({ ...m, token: referenceTokenFor(n, m, port) }, { edgeId: m.edgeId })).join('')}</div>
    </div>`;
  }

  function directListHtml(n) {
    const items = n.data.directRefs || [];
    if (!items.length) return '';
    return `<div class="tc-ref-group">
      <div class="tc-ref-group-title">本节点上传 · ${items.length}</div>
      <div class="tc-ref-list">${items.map((m, i) => referenceItemHtml({ ...m, token: referenceTokenFor(n, m, 'refs') }, { direct: true, idx: i })).join('')}</div>
    </div>`;
  }

  function mentionBarHtml(n) {
    if (!['image', 'video'].includes(n.type)) return '';
    const tokens = referenceEntries(n).filter(x => x.token);
    if (!tokens.length) return '';
    return `<div class="tc-mention-bar"><span>引用标签</span>${tokens.map(t => `<button type="button" class="tc-mention" data-act="insert-mention" data-token="${esc(t.token)}" title="${esc(t.name || t.sourceTitle || t.token)}">${esc(t.token)}</button>`).join('')}<small>输入 @ 选择素材，或点标签插入</small></div>`;
  }

  function closeMentionPopup() {
    mentionPopup?.remove();
    mentionPopup = null;
    mentionState = null;
  }

  function textareaCaretXY(ta) {
    const rect = ta.getBoundingClientRect();
    const style = getComputedStyle(ta);
    const mirror = document.createElement('div');
    const copyProps = [
      'boxSizing', 'width', 'fontFamily', 'fontSize', 'fontWeight', 'lineHeight',
      'letterSpacing', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
      'borderTopWidth', 'borderRightWidth', 'borderBottomWidth', 'borderLeftWidth',
      'whiteSpace', 'wordWrap', 'wordBreak'
    ];
    copyProps.forEach(key => { mirror.style[key] = style[key]; });
    mirror.style.position = 'absolute';
    mirror.style.top = '0';
    mirror.style.left = '-9999px';
    mirror.style.visibility = 'hidden';
    mirror.textContent = ta.value.slice(0, ta.selectionStart);
    const tail = document.createElement('span');
    tail.textContent = ta.value.slice(ta.selectionStart) || '.';
    mirror.appendChild(tail);
    document.body.appendChild(mirror);
    const x = tail.offsetLeft;
    const y = tail.offsetTop;
    mirror.remove();
    return { x, y, lineHeight: parseFloat(style.lineHeight) || 18, rect };
  }

  function positionMentionPopup() {
    if (!mentionPopup || !mentionState) return;
    const { nodeEl, ta } = mentionState;
    const nodeRect = nodeEl.getBoundingClientRect();
    const caret = textareaCaretXY(ta);
    const popupWidth = Math.min(286, nodeRect.width - 20);
    let left = ta.getBoundingClientRect().left - nodeRect.left + caret.x;
    left = Math.max(8, Math.min(left, nodeRect.width - popupWidth - 8));
    let top = ta.getBoundingClientRect().top - nodeRect.top + caret.y + caret.lineHeight + 5;
    if (top + 230 > nodeRect.height) top = Math.max(8, top - 245);
    mentionPopup.style.width = `${popupWidth}px`;
    mentionPopup.style.left = `${left}px`;
    mentionPopup.style.top = `${top}px`;
  }

  function updateMentionActive() {
    if (!mentionPopup || !mentionState) return;
    mentionPopup.querySelectorAll('.tc-mention-item').forEach((el, idx) => {
      el.classList.toggle('active', idx === mentionState.active);
      if (idx === mentionState.active) el.scrollIntoView({ block: 'nearest' });
    });
  }

  function openMentionPopup(nodeEl, n, ta, query, atStart) {
    closeMentionPopup();
    const entries = referenceEntries(n).filter(x => x.token);
    const q = String(query || '').trim().toLowerCase();
    const filtered = entries.filter(x => {
      if (!q) return true;
      const hay = `${x.token} ${x.name || ''} ${x.sourceTitle || ''} ${mediaKind(x)}`.toLowerCase();
      return hay.includes(q);
    });
    if (!filtered.length) return;
    mentionState = { nodeEl, n, ta, start: atStart, query, items: filtered, active: 0 };
    mentionPopup = document.createElement('div');
    mentionPopup.className = 'tc-mention-popup';
    mentionPopup.innerHTML = filtered.map((item, idx) => {
      const kind = mediaKind(item);
      const typeLabel = kind === 'audio' ? '音频' : kind === 'video' ? '视频' : '图片';
      const name = item.name || item.sourceTitle || typeLabel;
      return `<button type="button" class="tc-mention-item ${idx === 0 ? 'active' : ''}" data-index="${idx}" title="${esc(name)}">
        ${mediaThumb(item, 'tc-mention-thumb')}
        <span class="tc-mention-token">${esc(item.token)}</span>
        <span class="tc-mention-name">${esc(name)}</span>
        <span class="tc-mention-type">${typeLabel}</span>
      </button>`;
    }).join('');
    nodeEl.appendChild(mentionPopup);
    mentionPopup.addEventListener('mousedown', e => {
      e.preventDefault();
      const itemEl = e.target.closest('.tc-mention-item');
      if (itemEl) selectMentionToken(Number(itemEl.dataset.index));
    });
    positionMentionPopup();
  }

  function selectMentionToken(index) {
    if (!mentionState) return;
    const state = mentionState;
    const item = state.items[index ?? state.active];
    if (!item?.token) return;
    const ta = state.ta;
    const start = state.start;
    const end = ta.selectionEnd ?? ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const prefix = before && !/\s$/.test(before) ? ' ' : '';
    const insertion = `${prefix}${item.token} `;
    ta.value = before + insertion + after;
    state.n.data.prompt = ta.value;
    const pos = (before + insertion).length;
    ta.focus();
    ta.setSelectionRange(pos, pos);
    closeMentionPopup();
    saveState();
  }

  function handlePromptMentionInput(e) {
    if (e.target?.dataset?.field !== 'prompt') return;
    const ta = e.target;
    const nodeEl = ta.closest('.tc-node');
    const n = nodeEl && getNode(nodeEl.dataset.nodeId);
    if (!nodeEl || !n) return;
    const pos = ta.selectionStart ?? ta.value.length;
    const before = ta.value.slice(0, pos);
    const match = /@([^\s@<]*)$/.exec(before);
    if (match) {
      openMentionPopup(nodeEl, n, ta, match[1], pos - match[0].length);
    } else {
      closeMentionPopup();
    }
  }

  function handlePromptMentionKeydown(e) {
    if (!mentionPopup || !mentionState) return false;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      mentionState.active = (mentionState.active + 1) % mentionState.items.length;
      updateMentionActive();
      return true;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      mentionState.active = (mentionState.active - 1 + mentionState.items.length) % mentionState.items.length;
      updateMentionActive();
      return true;
    }
    if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault();
      selectMentionToken(mentionState.active);
      return true;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      closeMentionPopup();
      return true;
    }
    return false;
  }

  function resolvePrompt(n) {
    let prompt = String(n.data.prompt || '').trim();
    incomingEdges(n.id).filter(e => e.toPort === 'prompt').forEach(e => {
      const src = getNode(e.from);
      if (!src) return;
      const text = src.type === 'script'
        ? (src.data.shots?.[0]?.prompt || src.data.text || '')
        : (src.data.text || src.data.prompt || '');
      if (text && !prompt) prompt = String(text).trim();
    });
    return prompt;
  }

  function mediaToRef(m) {
    const ref = {
      path: m.path,
      url: m.url,
      name: m.name || '',
      media_type: m.media_type || inferMediaType(m.path || m.url || m.name)
    };
    if (m.sizeMode) ref.sizeMode = m.sizeMode;
    if (m.promptOnly) ref.promptOnly = true;
    return ref;
  }

  async function expandPrompt(n, btn) {
    const isVideo = n.type === 'video';
    const fn = isVideo ? window.aiVideoPrompt : window.aiImagePrompt;
    if (typeof fn !== 'function') {
      toast('当前 Tela 版本没有可用的 AI 写词接口', 'error');
      return;
    }
    const promptText = resolvePrompt(n);
    const telaState = window.__telaState || createNativeStateProxy(n.type);
    if (isVideo) {
      const refs = [
        ...(n.data.directRefs || []),
        ...connectedMedia(n, 'refs')
      ].map(mediaToRef);
      const first = connectedMedia(n, 'first')[0] || null;
      const last = connectedMedia(n, 'last')[0] || null;
      let vMode = n.data.submode || 'standard';
      if (first || last) vMode = (vMode === 'multiref' && refs.length > 0) ? 'multiref' : 'fl2va';
      else if (vMode !== 'fl2va' && (refs.length > 1 || refs.some(m => m.media_type === 'video' || m.media_type === 'audio'))) vMode = 'multiref';
      telaState.video.submode = vMode;
      telaState.video.multiItems = refs;
      telaState.video.singlePath = refs[0]?.path || '';
      telaState.video.singleUrl = refs[0]?.url || '';
      telaState.video.singleName = refs[0]?.name || '';
      telaState.video.firstPath = first?.path || '';
      telaState.video.firstUrl = first?.url || '';
      telaState.video.firstName = first?.name || '';
      telaState.video.lastPath = last?.path || '';
      telaState.video.lastUrl = last?.url || '';
      telaState.video.lastName = last?.name || '';
      telaState.video.canvasPath = n.data.canvas?.path || '';
      telaState.video.seconds = Number(n.data.seconds) || 5;
      telaState.video.prompt = promptText;
      window.syncVidField?.('prompt', promptText);
    } else {
      const refs = [
        ...(n.data.directRefs || []),
        ...connectedMedia(n, 'refs').filter(m => (m.media_type || inferMediaType(m.path)) === 'image')
      ].map(mediaToRef);
      telaState.image.submode = n.data.imgSubmode || 'standard';
      telaState.image.refs = refs;
      telaState.image.canvasPath = n.data.canvas?.path || '';
      telaState.image.canvasUrl = n.data.canvas?.url || '';
      telaState.image.canvasName = n.data.canvas?.name || '';
      telaState.image.aspect = n.data.aspect || telaState.image.aspect || '';
      telaState.image.facefix = !!n.data.facefix;
      telaState.image.prompt = promptText;
      window.syncImgField?.('prompt', promptText);
    }
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = '扩写中…';
    try {
      await fn(btn);
      const generated = window.__telaState?.[n.type]?.prompt || telaState?.[n.type]?.prompt;
      if (generated && String(generated).trim()) {
        n.data.prompt = String(generated).trim();
        replaceNode(n.id);
        saveState();
        toast('已写回节点提示词', 'success');
      } else {
        toast('AI 没有返回提示词，请检查本地模型或接口状态', 'error');
      }
    } catch (err) {
      toast(err?.message || 'AI 写词失败', 'error');
    } finally {
      if (btn.isConnected) {
        btn.disabled = false;
        btn.textContent = original;
      }
    }
  }

  function insertDialogueTemplate(btn) {
    const nodeEl = btn.closest('.tc-node');
    const ta = nodeEl?.querySelector('textarea[data-field="prompt"]');
    if (!ta) return;
    const snippet = '(S1) says: <d>[Chinese] 台词</d>';
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    const before = ta.value.slice(0, start);
    const after = ta.value.slice(end);
    const prefix = before && !/\s$/.test(before) ? '\n' : '';
    const suffix = after && !/^\s/.test(after) ? '\n' : '';
    ta.value = before + prefix + snippet + suffix + after;
    ta.focus();
    const caret = (before + prefix + snippet).length;
    ta.setSelectionRange(caret, caret);
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function nativeMediaPayload(m) {
    if (!m) return null;
    const url = m.url || mediaUrlOf(m);
    return {
      path: m.path || '',
      url,
      thumb_url: m.thumbUrl || m.thumb_url || url,
      orig_name: m.name || m.orig_name || '',
      media_type: m.media_type || inferMediaType(m.path || url || m.name)
    };
  }

  function clickNativeRemove(selectors) {
    selectors.forEach(sel => {
      document.querySelectorAll(sel).forEach(btn => {
        if (btn && typeof btn.click === 'function') btn.click();
      });
    });
  }

  function applyNativeUploadTarget(target, media) {
    const d = nativeMediaPayload(media);
    if (!d || !d.path) return;
    if (typeof window.applyUploadedFile === 'function') window.applyUploadedFile(target, d);
  }

  function syncNativeExtraLoras(kind, items) {
    const listId = kind === 'image' ? '#piExtraLorasList' : '#pvExtraLorasList';
    clickNativeRemove([`${listId} .extra-lora-row button`]);
    (Array.isArray(items) ? items : []).forEach((item, idx) => {
      if (typeof window.addExtraLora === 'function') window.addExtraLora(kind);
      if (typeof window.updateExtraLora === 'function') {
        window.updateExtraLora(kind, idx, 'file', item.file || '');
        window.updateExtraLora(kind, idx, 'strength', Number(item.strength) || 0.8);
        window.updateExtraLora(kind, idx, 'mode', item.mode || 'auto');
      }
    });
  }

  function createNativeStateProxy(kind) {
    const root = {};
    const videoData = {};
    const imageData = {};
    root.video = videoData;
    root.image = imageData;
    const pending = new Set();
    const flush = () => {
      const data = kind === 'image' ? imageData : videoData;
      pending.forEach(key => {
        if (key === 'videoSingle') applyNativeUploadTarget('vidSingle', { path: data.singlePath, url: data.singleUrl, name: data.singleName });
        if (key === 'videoFirst') applyNativeUploadTarget('vidFirst', { path: data.firstPath, url: data.firstUrl, name: data.firstName });
        if (key === 'videoLast') applyNativeUploadTarget('vidLast', { path: data.lastPath, url: data.lastUrl, name: data.lastName });
        if (key === 'videoAudio') applyNativeUploadTarget('vidAudio', { path: data.audioPath, name: data.audioName });
        if (key === 'videoCanvas') applyNativeUploadTarget('vidCanvas', { path: data.canvasPath, url: data.canvasUrl, name: data.canvasName });
        if (key === 'videoMask') applyNativeUploadTarget('vidMask', { path: data.maskPath, url: data.maskUrl, name: data.maskName });
        if (key === 'imageCanvas') applyNativeUploadTarget('imgCanvas', { path: data.canvasPath, url: data.canvasUrl, name: data.canvasName });
        if (key === 'imageMask') applyNativeUploadTarget('imgMask', { path: data.maskPath, url: data.maskUrl, name: data.maskName });
      });
      pending.clear();
    };
    const schedule = key => {
      pending.add(key);
      queueMicrotask(flush);
    };
    const makeScopeProxy = (data, scope) => new Proxy(data, {
      get(target, prop) {
        if (prop === Symbol.toPrimitive) return () => target[prop];
        return target[prop];
      },
      set(target, prop, value) {
        target[prop] = value;
        if (scope === 'image' && prop === 'refs') {
          clickNativeRemove(['#bImgRefList .ref-chip button', '#pImgRefList .ref-chip button']);
          (value || []).forEach(m => applyNativeUploadTarget('imgRef', m));
        }
        if (scope === 'video' && prop === 'multiItems') {
          clickNativeRemove(['#bVidMultiList .ref-chip button', '#pVidMultiList .ref-chip button']);
          (value || []).forEach(m => applyNativeUploadTarget('vidMulti', m));
        }
        if (scope === 'video' && prop === 'singlePath') schedule('videoSingle');
        if (scope === 'video' && prop === 'firstPath') schedule('videoFirst');
        if (scope === 'video' && prop === 'lastPath') schedule('videoLast');
        if (scope === 'video' && prop === 'audioPath') schedule('videoAudio');
        if (scope === 'video' && prop === 'canvasPath') schedule('videoCanvas');
        if (scope === 'video' && prop === 'maskPath') schedule('videoMask');
        if (scope === 'image' && prop === 'canvasPath') schedule('imageCanvas');
        if (scope === 'image' && prop === 'maskPath') schedule('imageMask');
        if (prop === 'extraLoras') syncNativeExtraLoras(scope, value);
        if (prop === 'outName' && typeof window.syncBatchField === 'function') window.syncBatchField('outName', value);
        if (prop === 'sparkReblockReuse' && typeof window.syncSparkReblockReuse === 'function') window.syncSparkReblockReuse(scope, value);
        return true;
      }
    });
    const videoProxy = makeScopeProxy(videoData, 'video');
    const imageProxy = makeScopeProxy(imageData, 'image');
    return new Proxy(root, {
      get(target, prop) {
        if (prop === 'video') return videoProxy;
        if (prop === 'image') return imageProxy;
        return target[prop];
      },
      set(target, prop, value) {
        target[prop] = value;
        return true;
      }
    });
  }

  function mediaUrlOf(m) {
    if (!m) return '';
    if (m.url) return m.url;
    if (m.path) return '/outputs/' + String(m.path).replace(/^.*outputs[\\/]/i, '');
    return '';
  }

  function formatClock(sec) {
    const total = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = v => String(v).padStart(2, '0');
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function playerBackdropHtml(n) {
    // Tela 当前只提供终端 HUD/进度，不提供渲染中的解码帧。
    // 不再把参考图或上一版成片模糊后伪装成实时预览。
    return '';
  }

  function playerLoraText(n) {
    const d = n.data;
    const items = [];
    if (d.lora && !['none', 'auto', ''].includes(String(d.lora).toLowerCase())) {
      items.push(`主 ${d.lora} · ${Number(d.loraStr) || 0}`);
    }
    if (d.lora2 && !['none', 'auto', ''].includes(String(d.lora2).toLowerCase())) {
      items.push(`副 ${d.lora2} · ${Number(d.lora2Str) || 0}`);
    }
    (d.extraLoras || []).forEach(l => {
      if (l?.file && !['none', 'auto'].includes(String(l.file).toLowerCase())) {
        items.push(`${l.file} · ${Number(l.strength) || 0}`);
      }
    });
    if (d.dualPassEnabled) {
      if (d.dualPassLora && !['none', 'auto', ''].includes(String(d.dualPassLora).toLowerCase())) {
        items.push(`二采 ${d.dualPassLora} · ${Number(d.dualPassLoraStrength) || 0}`);
      }
      (d.dualPassExtraLoras || []).forEach(l => {
        if (l?.file && !['none', 'auto'].includes(String(l.file).toLowerCase())) {
          items.push(`二采 ${l.file} · ${Number(l.strength) || 0}`);
        }
      });
    }
    return items.length ? items.join('；') : '无';
  }

  function playerMetaHtml(n, item) {
    const d = n.data;
    const p = item?.params || {};
    const isVideo = n.type === 'video';
    const elapsed = Number(item?.elapsed_sec ?? d.elapsedSec ?? playerElapsed) || 0;
    const width = p.width || p.target_width || p.image_width || p.video_width || '';
    const height = p.height || p.target_height || p.image_height || p.video_height || '';
    const size = width && height ? `${width}×${height}` : `${d.aspect || '16:9'} · ${d.mp || 'auto'}MP`;
    const mode = isVideo
      ? ({ standard: '标准/单图参考', multiref: '多参考', fl2va: '首尾帧' }[d.submode] || d.submode || '标准')
      : ({ standard: '文生/多图参考', inpaint: '局部重绘/FaceFix' }[d.imgSubmode] || d.imgSubmode || '标准');
    const rows = [
      ['生成耗时', `${formatClock(elapsed)}${item?.elapsed_text ? `（${esc(item.elapsed_text)}）` : ''}`],
      ['任务状态', esc(item?.status || d.status || '—')],
      ['生成模式', esc(mode)],
      ['模型', esc(d.checkpoint || p.checkpoint || 'auto')],
      [isVideo ? 'DIT / 文本编码' : 'VAE / 文本编码', `${esc(d.ditQuant || d.imgVae || 'auto')} / ${esc(d.textEnc || 'auto')}`],
      ['尺寸 / 时长', isVideo ? `${esc(size)} · ${esc(d.seconds || p.seconds || '—')}s${p.frames ? ` · ${p.frames}帧` : ''}` : esc(size)],
      ['采样参数', `${esc(d.sampler || 'auto')} · ${d.steps || p.steps || '自动'}步 · CFG ${esc(d.cfg ?? p.cfg ?? '—')}`],
      ['种子 / 数量', `${esc(d.seed ?? '随机')} · ${d.batch || 1}条`],
      ['LoRA', esc(playerLoraText(n))],
      [isVideo ? '音频 / 窗口' : '超分 / 色彩', isVideo
        ? `${esc(d.audioMode || 'generate')} · ${esc(d.windowMode || 'auto')}${d.windowFrames ? ` / ${d.windowFrames}f` : ''}`
        : `${esc(d.upscaler || 'off')} · ${esc(d.colorMatch || 'off')}`],
      ['输出文件', esc(item?.output_path || d.current?.path || d.current?.output_rel || '—')]
    ];
    const prompt = String(d.prompt || '').trim();
    return `
      <div class="tc-player-meta-grid">
        ${rows.map(([k, v]) => `<div class="tc-player-meta-item"><span>${k}</span><b title="${v}">${v}</b></div>`).join('')}
      </div>
      ${prompt ? `<div class="tc-player-prompt"><span>提示词</span><p title="${esc(prompt)}">${esc(prompt)}</p></div>` : ''}
    `;
  }

  function normalizeTaskPrompt(value) {
    return String(value || '').trim().replace(/\s+/g, ' ').toLowerCase();
  }

  function extractTaskId(res) {
    if (!res || res.__error) return '';
    return res.task_ids?.[0]
      || res.task_id
      || res.tasks?.[0]?.id
      || res.tasks?.[0]?.task_id
      || res.task?.id
      || res.task?.task_id
      || '';
  }

  function taskResultFromItem(item = {}) {
    const url = item.result_url || item.result?.url || '';
    const path = item.output_path || item.result?.path || '';
    const outputRel = item.output_rel || item.output_name || item.result?.output_rel || item.result?.rel || '';
    return {
      id: item.id || '',
      url,
      path,
      output_rel: outputRel,
      name: item.output_name || item.result?.name || outputRel,
      media_type: item.kind === 'image' ? 'image' : inferMediaType(outputRel || item.output_name || url),
      finished_at: item.finished_at || '',
      elapsed_sec: Number(item.elapsed_sec) || 0
    };
  }

  function applyTaskDone(n, item) {
    if (!n) return;
    const result = taskResultFromItem(item);
    n.data.results = Array.isArray(n.data.results) ? n.data.results : [];
    if (!n.data.results.some(r => r.id === result.id || r.path === result.path || r.url === result.url)) {
      n.data.results.push(result);
    }
    n.data.current = result;
    n.data.taskId = item.id || n.data.taskId;
    n.data.status = 'done';
    n.data.error = '';
    n.data.elapsedSec = serverElapsedFromItem(item) || Number(n.data.elapsedSec) || currentPlayerElapsed();
    stopPolling(n.id);
    replaceNode(n.id);
    refreshDependents(n.id);
    saveState();
    showPlayerResult(n, item);
    if (!$('#tcAssetPanel')?.hidden) void loadAssets(true);
  }

  function applyTaskFailed(n, item) {
    if (!n) return;
    stopPolling(n.id);
    n.data.taskId = item.id || n.data.taskId;
    n.data.status = 'error';
    n.data.error = item.error || item.message || '生成失败或被取消';
    replaceNode(n.id);
    saveState();
    showPlayerError(n, n.data.error);
  }

  function historyTaskPrompt(item) {
    return item?.prompt || item?.params?.prompt || item?.result?.prompt || '';
  }

  function taskCreatedAt(item) {
    return Date.parse(item?.created_at || item?.started_at || item?.finished_at || '');
  }

  function collectQueueTasks(queue) {
    const out = [];
    const push = item => {
      if (item && item.id && !out.some(x => x.id === item.id)) out.push(item);
    };
    push(queue?.active);
    (queue?.pending || []).forEach(push);
    (queue?.tasks || []).forEach(push);
    push(queue?.queue?.active);
    (queue?.queue?.pending || []).forEach(push);
    (queue?.queue?.tasks || []).forEach(push);
    return out;
  }

  function matchTaskCandidates(items, n, prompt, sinceMs, allowTimeFallback = false) {
    const wanted = normalizeTaskPrompt(prompt);
    const since = Number.isFinite(sinceMs) ? sinceMs : 0;
    const sameKind = (items || []).filter(it => {
      if (!it || (it.kind || it.type) !== n.type) return false;
      const ts = taskCreatedAt(it);
      if (Number.isFinite(ts) && since && ts < since) return false;
      return true;
    }).sort((a, b) => taskCreatedAt(b) - taskCreatedAt(a));

    const exact = sameKind.find(it => {
      const actual = normalizeTaskPrompt(historyTaskPrompt(it));
      return !wanted || !actual || actual === wanted;
    });
    if (exact) return exact;

    if (allowTimeFallback) {
      const activeLike = sameKind.find(it => ['queued', 'running', 'pending'].includes(String(it.status || '').toLowerCase()));
      if (activeLike) return activeLike;
      if (since && Date.now() - since <= 10 * 60 * 1000) return sameKind[0] || null;
    }
    return null;
  }

  async function fetchHistoryItems() {
    const hist = await apiJson('/api/history?limit=200');
    return hist.items || [];
  }

  async function fetchTaskById(taskId) {
    if (!taskId) return null;
    try {
      const detail = await apiJson(`/api/history/${encodeURIComponent(taskId)}`);
      return detail.task || detail;
    } catch (e) {
      return null;
    }
  }

  function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  async function recoverSubmittedTask(n, prompt, manual = false, retries = 1) {
    const submittedAt = n.data.submittedAt ? Date.parse(n.data.submittedAt) : NaN;
    const since = manual
      ? 0
      : (Number.isFinite(submittedAt) ? submittedAt - 120000 : Date.now() - 30 * 60 * 1000);
    const allowTimeFallback = manual || !Number.isFinite(submittedAt) || Date.now() - submittedAt <= 10 * 60 * 1000;

    for (let attempt = 0; attempt < Math.max(1, retries); attempt++) {
      let queue = null;
      try {
        queue = await apiJson('/api/queue');
      } catch (e) {
        queue = null;
      }
      const queueItem = matchTaskCandidates(collectQueueTasks(queue), n, prompt, since, allowTimeFallback);
      if (queueItem) return queueItem;

      try {
        const items = await fetchHistoryItems();
        const historyItem = matchTaskCandidates(items, n, prompt, since, allowTimeFallback);
        if (historyItem) return historyItem;
      } catch (e) {}

      if (attempt < retries - 1) await sleep(1500);
    }
    return null;
  }

  function setPlayerLoading(n, text = '生成中') {
    if (!playerEl || playerNodeId !== n.id) return;
    if (playerEl.classList.contains('is-done') || n.data.status === 'done') return;
    playerEl.classList.remove('is-error', 'is-done');
    $('#tcPlayerLoading', playerEl).hidden = false;
    $('#tcPlayerError', playerEl).hidden = true;
    $('#tcPlayerControls', playerEl).hidden = true;
    $('#tcPlayerVideo', playerEl).style.display = 'none';
    $('#tcPlayerImage', playerEl).style.display = 'none';
    $('#tcPlayerLoadingTitle', playerEl).textContent = text;
    $('#tcPlayerProgress', playerEl).textContent = '';
    const noteEl = $('#tcPlayerPreviewNote', playerEl);
    if (noteEl) noteEl.hidden = false;
    const track = $('#tcPlayerProgressTrack', playerEl);
    const bar = $('#tcPlayerProgressBar', playerEl);
    if (track) track.classList.add('is-indeterminate');
    if (bar) bar.style.width = '38%';
    const timer = $('#tcPlayerTimer', playerEl);
    if (timer) timer.textContent = formatClock(currentPlayerElapsed());
  }

  async function reconcileNode(n, manual = false) {
    if (!n || playerNodeId !== n.id) return;
    setPlayerLoading(n, manual ? '正在核对 Tela 历史...' : '正在核对 Tela 队列与历史...');
    try {
      let item = await fetchTaskById(n.data.taskId);
      if (!item) item = await recoverSubmittedTask(n, resolvePrompt(n), manual, manual ? 3 : 12);
      if (playerNodeId !== n.id) return;
      if (!item) {
        stopPlayerTimer();
        showPlayerError(n, n.data.error || '未在 Tela 队列或历史中找到对应任务，请确认任务是否已提交。');
        return;
      }
      n.data.taskId = item.id || n.data.taskId;
      if (item.status === 'done') {
        applyTaskDone(n, item);
        return;
      }
      if (item.status === 'failed' || item.status === 'error' || item.status === 'canceled') {
        applyTaskFailed(n, item);
        return;
      }
      n.data.status = item.status === 'queued' ? 'queued' : 'running';
      updateNodeStatus(n.id);
      pollTask(n.id, n.data.taskId);
      setPlayerLive(n, item);
    } catch (e) {
      if (playerNodeId !== n.id) return;
      stopPlayerTimer();
      showPlayerError(n, e?.message || '核对 Tela 任务状态失败');
    }
  }

  function currentPlayerElapsed() {
    if (!playerStartedAt) return playerElapsed;
    return playerElapsed + Math.max(0, (Date.now() - playerStartedAt) / 1000);
  }

  function serverElapsedFromItem(item = {}) {
    const explicit = Number(item.elapsed_sec);
    const started = Date.parse(item.started_at || '');
    const created = Date.parse(item.created_at || '');
    const finished = Date.parse(item.finished_at || item.completed_at || '');

    // 运行中以真实 started_at 为准，避免旧任务的 elapsed_sec 被继续累加。
    if (item.status === 'running') {
      if (Number.isFinite(started)) return Math.max(0, (Date.now() - started) / 1000);
      if (Number.isFinite(explicit) && explicit > 0) return explicit;
      return 0;
    }
    if (Number.isFinite(explicit) && explicit > 0) return explicit;
    if (Number.isFinite(started) && Number.isFinite(finished) && finished >= started) {
      return (finished - started) / 1000;
    }
    if (Number.isFinite(created) && Number.isFinite(finished) && finished >= created) {
      return (finished - created) / 1000;
    }
    return 0;
  }

  function startPlayerTimer(baseSeconds = playerElapsed) {
    stopPlayerTimer();
    playerElapsed = Math.max(0, Number(baseSeconds) || 0);
    playerStartedAt = Date.now();
    const tick = () => {
      if (!playerEl) return;
      const timer = $('#tcPlayerTimer', playerEl);
      if (timer) timer.textContent = formatClock(currentPlayerElapsed());
    };
    tick();
    playerTimer = setInterval(tick, 250);
  }

  function stopPlayerTimer() {
    if (playerTimer) clearInterval(playerTimer);
    playerTimer = null;
    playerStartedAt = 0;
    stopPlayerHud();
  }

  function syncPlayerClock(item = {}) {
    const hasAuthoritativeStart = item.status === 'running'
      && Number.isFinite(Date.parse(item.started_at || ''));
    const serverElapsed = serverElapsedFromItem(item);
    const next = hasAuthoritativeStart
      ? serverElapsed
      : Math.max(currentPlayerElapsed(), serverElapsed);
    playerElapsed = next;
    playerStartedAt = Date.now();
    if (!playerTimer) startPlayerTimer(next);
    const timer = $('#tcPlayerTimer', playerEl);
    if (timer) timer.textContent = formatClock(next);
  }

  function updatePlayerProgressBar(item = {}) {
    const bar = $('#tcPlayerProgressBar', playerEl);
    const track = $('#tcPlayerProgressTrack', playerEl);
    if (!bar || !track) return;
    const text = String(item.progress_text || item.message || '');
    let pct = null;
    const percent = /(\d+(?:\.\d+)?)\s*%/.exec(text);
    if (percent) pct = Number(percent[1]);
    const step = /step\s*(\d+)\s*\/\s*(\d+)/i.exec(text);
    if (pct == null && step) {
      const current = Number(step[1]);
      const total = Number(step[2]);
      if (total > 0) pct = Math.min(99, (current / total) * 100);
    }
    if (pct == null) {
      track.classList.add('is-indeterminate');
      bar.style.width = '38%';
    } else {
      track.classList.remove('is-indeterminate');
      bar.style.width = `${Math.max(2, Math.min(100, pct))}%`;
    }
  }

  function stripAnsi(text) {
    return String(text || '').replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, '');
  }

  function updatePlayerHud(lines) {
    const hud = $('#tcPlayerHud', playerEl);
    if (!hud) return;
    const clean = (Array.isArray(lines) ? lines : [lines])
      .map(stripAnsi)
      .map(x => x.replace(/\s+$/g, ''))
      .filter(Boolean)
      .slice(-7);
    if (!clean.length) {
      hud.hidden = true;
      hud.textContent = '';
      return;
    }
    hud.hidden = false;
    hud.textContent = clean.join('\n');
    hud.scrollTop = hud.scrollHeight;
  }

  function startPlayerHud() {
    if (!playerEl || playerHudSource || typeof EventSource === 'undefined') return;
    try {
      playerHudSource = new EventSource('/api/logs/stream');
      playerHudSource.onmessage = ev => {
        if (!playerEl || playerNodeId === '') return;
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.clear_hud) updatePlayerHud([]);
        if (Array.isArray(msg.hud_lines)) updatePlayerHud(msg.hud_lines);
      };
      playerHudSource.onerror = () => {
        stopPlayerHud();
      };
    } catch {
      playerHudSource = null;
    }
  }

  function stopPlayerHud() {
    if (playerHudSource) {
      try { playerHudSource.close(); } catch {}
      playerHudSource = null;
    }
  }

  function setPlayerLive(n, item = {}) {
    if (!playerEl || playerNodeId !== n.id) return;
    if (playerEl.classList.contains('is-done') || n.data.status === 'done') return;
    const status = item.status || n.data.status;
    const stateEl = $('#tcPlayerState', playerEl);
    const titleEl = $('#tcPlayerTitle', playerEl);
    const progressEl = $('#tcPlayerProgress', playerEl);
    const loadingTitle = $('#tcPlayerLoadingTitle', playerEl);
    const noteEl = $('#tcPlayerPreviewNote', playerEl);
    const label = { queued: '排队中', running: '生成中', done: '已完成', error: '生成失败', canceled: '已取消' }[status] || '生成中';
    if (titleEl) titleEl.textContent = `${n.data.title || '生成节点'} · ${label}`;
    if (stateEl) stateEl.textContent = label;
    if (loadingTitle) loadingTitle.textContent = label;
    if (progressEl) progressEl.textContent = item.progress_text || item.message || '';
    if (noteEl) noteEl.hidden = status === 'done' || status === 'error' || status === 'canceled';
    const errorEl = $('#tcPlayerError', playerEl);
    const loadingEl = $('#tcPlayerLoading', playerEl);
    if (errorEl) errorEl.hidden = true;
    if (loadingEl) loadingEl.hidden = false;
    updatePlayerProgressBar(item);

    if (status === 'running') {
      if (item.started_at && n.data.startedAt !== item.started_at) {
        n.data.startedAt = item.started_at;
        saveState();
      }
      syncPlayerClock(item);
      startPlayerHud();
    } else if (status === 'queued') {
      stopPlayerTimer();
      playerElapsed = 0;
      const timer = $('#tcPlayerTimer', playerEl);
      if (timer) timer.textContent = '00:00';
    }
  }

  function openPlayer(n, options = {}) {
    if (!playerEl || !n || (n.type !== 'image' && n.type !== 'video')) return;
    playerNodeId = n.id;
    playerStartedAt = 0;
    playerElapsed = n.data.status === 'running' && n.data.startedAt
      ? serverElapsedFromItem({ status: 'running', started_at: n.data.startedAt })
      : 0;
    playerEl.hidden = false;
    playerEl.classList.remove('is-done', 'is-error', 'is-fullscreen');
    $('#tcPlayerTitle', playerEl).textContent = `${n.data.title || '生成节点'} · 准备中`;
    $('#tcPlayerState', playerEl).textContent = '准备中';
    $('#tcPlayerLoading', playerEl).hidden = false;
    $('#tcPlayerError', playerEl).hidden = true;
    $('#tcPlayerControls', playerEl).hidden = true;
    const resetVideo = $('#tcPlayerVideo', playerEl);
    const resetImage = $('#tcPlayerImage', playerEl);
    resetVideo.pause?.();
    resetVideo.removeAttribute('src');
    resetVideo.load?.();
    resetImage.removeAttribute('src');
    resetVideo.style.display = 'none';
    resetImage.style.display = 'none';
    $('#tcPlayerMeta', playerEl).innerHTML = playerMetaHtml(n, {});
    $('#tcPlayerBg', playerEl).innerHTML = playerBackdropHtml(n);
    updatePlayerHud([]);

    const hasResult = !!(n.data.current || (n.data.results || []).length);
    if (n.data.status === 'done' && hasResult) {
      showPlayerResult(n, { ...(n.data.current || {}), elapsed_sec: n.data.elapsedSec });
      return;
    }
    if (n.data.status === 'error') {
      showPlayerError(n, n.data.error || '生成失败');
      if (!hasResult && (!n.data.taskId || /未取得任务 ID|轮询超时|找不到指定任务|提交未完成/.test(n.data.error || ''))) {
        void reconcileNode(n, false);
      }
      return;
    }
    if (n.data.status === 'queued' || n.data.status === 'running') {
      setPlayerLoading(n, n.data.status === 'queued' ? '排队中' : '生成中');
      if (n.data.status === 'running') startPlayerTimer(playerElapsed);
      if (n.data.taskId) pollTask(n.id, n.data.taskId);
      else if (!options.fresh) void reconcileNode(n, false);
      return;
    }
    startPlayerTimer(0);
  }

  function showPlayerResult(n, item = {}) {
    if (!playerEl || playerNodeId !== n.id) return;
    stopPlayerTimer();
    playerElapsed = serverElapsedFromItem(item) || Number(n.data.elapsedSec) || currentPlayerElapsed();
    const result = n.data.current || (n.data.results || []).slice(-1)[0] || item;
    const url = item.result_url || mediaUrlOf(result);
    const kind = item.kind === 'image' || result.media_type === 'image'
      ? 'image'
      : (result.media_type || inferMediaType(item.output_rel || item.output_name || url));
    const loading = $('#tcPlayerLoading', playerEl);
    const error = $('#tcPlayerError', playerEl);
    const video = $('#tcPlayerVideo', playerEl);
    const image = $('#tcPlayerImage', playerEl);
    const controls = $('#tcPlayerControls', playerEl);
    loading.hidden = true;
    error.hidden = true;
    const noteEl = $('#tcPlayerPreviewNote', playerEl);
    const hudEl = $('#tcPlayerHud', playerEl);
    if (noteEl) noteEl.hidden = true;
    if (hudEl) hudEl.hidden = true;
    playerEl.classList.remove('is-error');
    playerEl.classList.add('is-done');
    $('#tcPlayerTitle', playerEl).textContent = `${n.data.title || '生成节点'} · 已完成`;
    $('#tcPlayerState', playerEl).textContent = '已完成';
    $('#tcPlayerMeta', playerEl).innerHTML = playerMetaHtml(n, { ...item, ...result });

    if (kind === 'video' && url) {
      image.style.display = 'none';
      video.style.display = 'block';
      video.src = url;
      video.currentTime = 0;
      controls.hidden = false;
      $('#tcPlayerSeek', playerEl).value = 0;
      $('#tcPlayerCur', playerEl).textContent = '00:00';
      $('#tcPlayerDur', playerEl).textContent = '00:00';
      $('#tcPlayerPlay', playerEl).textContent = '▶';
    } else if (url) {
      video.style.display = 'none';
      controls.hidden = true;
      image.style.display = 'block';
      image.src = url;
    } else {
      showPlayerError(n, '任务已完成，但未找到可显示的成片地址。');
    }
  }

  function showPlayerError(n, message) {
    if (!playerEl || playerNodeId !== n.id) return;
    stopPlayerTimer();
    playerEl.classList.remove('is-done');
    playerEl.classList.add('is-error');
    $('#tcPlayerLoading', playerEl).hidden = true;
    $('#tcPlayerControls', playerEl).hidden = true;
    $('#tcPlayerVideo', playerEl).style.display = 'none';
    $('#tcPlayerImage', playerEl).style.display = 'none';
    const error = $('#tcPlayerError', playerEl);
    error.hidden = false;
    error.textContent = message || '生成失败';
    $('#tcPlayerTitle', playerEl).textContent = `${n.data.title || '生成节点'} · 失败`;
    $('#tcPlayerState', playerEl).textContent = '失败';
    $('#tcPlayerMeta', playerEl).innerHTML = playerMetaHtml(n, { status: 'error' });
  }

  function closePlayer() {
    if (!playerEl) return;
    stopPlayerTimer();
    playerEl.hidden = true;
    playerNodeId = '';
  }

  function initPlayerEvents() {
    if (!playerEl) return;
    const head = $('#tcPlayerHead', playerEl);
    const closeBtn = $('#tcPlayerClose', playerEl);
    const refreshBtn = $('#tcPlayerRefresh', playerEl);
    const fsBtn = $('#tcPlayerFull', playerEl);
    const fsCtrlBtn = $('#tcPlayerFs', playerEl);
    const playBtn = $('#tcPlayerPlay', playerEl);
    const seek = $('#tcPlayerSeek', playerEl);
    const video = $('#tcPlayerVideo', playerEl);

    closeBtn.addEventListener('click', closePlayer);
    refreshBtn?.addEventListener('click', () => {
      const n = getNode(playerNodeId);
      if (n) void reconcileNode(n, true);
    });
    const toggleFullscreen = () => {
      if (document.fullscreenElement) {
        document.exitFullscreen?.().catch(() => {});
      } else if (playerEl.requestFullscreen) {
        playerEl.requestFullscreen().catch(() => playerEl.classList.toggle('is-fullscreen'));
      } else {
        playerEl.classList.toggle('is-fullscreen');
      }
    };
    fsBtn.addEventListener('click', toggleFullscreen);
    fsCtrlBtn.addEventListener('click', toggleFullscreen);
    document.addEventListener('fullscreenchange', () => {
      const full = !!document.fullscreenElement;
      playerEl.classList.toggle('is-fullscreen', full);
      fsBtn.textContent = full ? '退出' : '⛶';
      fsCtrlBtn.textContent = full ? '退出全屏' : '全屏';
    });

    head.addEventListener('pointerdown', e => {
      if (e.target.closest('button')) return;
      e.preventDefault();
      const r = playerEl.getBoundingClientRect();
      playerMove = { sx: e.clientX, sy: e.clientY, left: r.left, top: r.top };
      try { playerEl.setPointerCapture(e.pointerId); } catch (_) {}
    });

    $$('.tc-player-resize', playerEl).forEach(corner => {
      corner.addEventListener('pointerdown', e => {
        e.preventDefault();
        e.stopPropagation();
        const r = playerEl.getBoundingClientRect();
        playerResize = {
          corner: corner.dataset.corner,
          sx: e.clientX, sy: e.clientY,
          left: r.left, top: r.top,
          w: r.width, h: r.height,
          ratio: r.width / r.height
        };
        try { playerEl.setPointerCapture(e.pointerId); } catch (_) {}
      });
    });

    playerEl.addEventListener('pointermove', e => {
      if (playerMove) {
        const left = clamp(playerMove.left + e.clientX - playerMove.sx, -playerEl.offsetWidth + 140, window.innerWidth - 140);
        const top = clamp(playerMove.top + e.clientY - playerMove.sy, 70, window.innerHeight - 100);
        playerEl.style.left = `${left}px`;
        playerEl.style.top = `${top}px`;
        playerEl.style.right = 'auto';
        playerEl.style.bottom = 'auto';
      }
      if (playerResize) {
        const dx = e.clientX - playerResize.sx;
        const dy = e.clientY - playerResize.sy;
        let rawW = playerResize.corner.includes('e') ? playerResize.w + dx : playerResize.w - dx;
        let rawH = playerResize.corner.includes('s') ? playerResize.h + dy : playerResize.h - dy;
        let scale = Math.max(rawW / playerResize.w, rawH / playerResize.h);
        const maxScale = Math.min(
          (window.innerWidth - 24) / playerResize.w,
          (window.innerHeight - 24) / playerResize.h
        );
        scale = clamp(scale, 0.45, Math.max(0.45, maxScale));
        const w = playerResize.w * scale;
        const h = playerResize.h * scale;
        let left = playerResize.left;
        let top = playerResize.top;
        if (playerResize.corner.includes('w')) left += playerResize.w - w;
        if (playerResize.corner.includes('n')) top += playerResize.h - h;
        left = clamp(left, -w + 160, window.innerWidth - 160);
        top = clamp(top, 64, window.innerHeight - 120);
        playerEl.style.width = `${w}px`;
        playerEl.style.height = `${h}px`;
        playerEl.style.left = `${left}px`;
        playerEl.style.top = `${top}px`;
        playerEl.style.right = 'auto';
        playerEl.style.bottom = 'auto';
      }
    });
    const endPointer = () => { playerMove = null; playerResize = null; };
    playerEl.addEventListener('pointerup', endPointer);
    playerEl.addEventListener('pointercancel', endPointer);

    const togglePlay = () => {
      if (!video.src) return;
      if (video.paused) video.play().catch(() => {});
      else video.pause();
    };
    playBtn.addEventListener('click', togglePlay);
    video.addEventListener('click', togglePlay);
    video.addEventListener('play', () => { playBtn.textContent = '❚❚'; });
    video.addEventListener('pause', () => { playBtn.textContent = '▶'; });
    video.addEventListener('ended', () => { playBtn.textContent = '▶'; });
    video.addEventListener('loadedmetadata', () => {
      $('#tcPlayerDur', playerEl).textContent = formatClock(video.duration);
    });
    video.addEventListener('timeupdate', () => {
      if (!video.duration) return;
      seek.value = Math.round((video.currentTime / video.duration) * 1000);
      $('#tcPlayerCur', playerEl).textContent = formatClock(video.currentTime);
    });
    seek.addEventListener('input', () => {
      if (!video.duration) return;
      video.currentTime = (Number(seek.value) / 1000) * video.duration;
      $('#tcPlayerCur', playerEl).textContent = formatClock(video.currentTime);
    });
  }

  async function acceptSubmittedTask(n, res, prompt) {
    if (res?.__error) throw new Error(res.__error);
    let taskId = extractTaskId(res);
    if (!taskId) {
      const recovered = await recoverSubmittedTask(n, prompt, false, 12);
      if (recovered?.id) {
        if (recovered.status === 'done') {
          applyTaskDone(n, recovered);
          return;
        }
        if (recovered.status === 'failed' || recovered.status === 'error' || recovered.status === 'canceled') {
          applyTaskFailed(n, recovered);
          throw new Error(recovered.error || '生成失败或被取消');
        }
        taskId = recovered.id;
      }
    }
    if (!taskId) {
      throw new Error('提交未完成：Tela 未返回任务 ID，且最近队列/历史中没有匹配任务。请查看 Tela 页面提示后重试。');
    }
    const submittedTask = Array.isArray(res?.tasks) ? res.tasks.find(x => x?.id === taskId) || res.tasks[0] : null;
    n.data.taskId = taskId;
    n.data.status = 'queued';
    n.data.error = '';
    n.data.submitting = false;
    n.data.elapsedSec = 0;
    n.data.startedAt = submittedTask?.started_at || '';
    n.data.createdAt = submittedTask?.created_at || n.data.createdAt || new Date().toISOString();
    updateNodeStatus(n.id);
    pollTask(n.id, taskId);
  }

  async function runGeneration(n) {
    if (!n || (n.type !== 'image' && n.type !== 'video')) return;
    if (n.data.status === 'running' || n.data.status === 'queued') return;
    const prompt = resolvePrompt(n);
    if (!prompt && n.data.presetTask !== 'swap') { toast('请先填写提示词或连接文本/脚本节点', 'error'); return; }

    await applyBoundPresetBeforeRun(n, false);

    n.data.submittedAt = new Date().toISOString();
    n.data.status = 'running';
    n.data.error = '';
    n.data.errorCode = '';
    n.data.elapsedSec = 0;
    n.data.startedAt = '';
    n.data.taskId = '';
    n.data.current = null;
    n.data.submitting = true;
    stopPolling(n.id);
    updateNodeStatus(n.id);
    openPlayer(n, { fresh: true });
    try {
      if (window.setMode) window.setMode('pro', true);
      const telaState = window.__telaState || createNativeStateProxy(n.type);
      if (n.type === 'image') {
        window.setTask('image');
        const refs = [
          ...(n.data.directRefs || []),
          ...connectedMedia(n, 'refs').filter(m => (m.media_type || inferMediaType(m.path)) === 'image')
        ].map(mediaToRef);
        if (window.setImgSubmode) window.setImgSubmode(n.data.imgSubmode || 'standard');
        telaState.image.refs = refs;
        if (n.data.imgSubmode === 'inpaint') {
          telaState.image.canvasPath = n.data.canvas?.path || '';
          telaState.image.canvasName = n.data.canvas?.name || '';
          telaState.image.maskPath = n.data.mask?.path || '';
          telaState.image.maskName = n.data.mask?.name || '';
          ['denoise', 'maskGrow', 'maskFeather', 'diffDiffusion', 'maskInvert', 'facefix'].forEach(field => {
            if (window.syncInpaintField) window.syncInpaintField('image', field, n.data[field]);
          });
        }
        const imageMp = /^\d+(?:\.\d+)?$/.test(String(n.data.mp || '')) ? `${n.data.mp}mp` : (n.data.mp || '4mp');
        window.syncImgField('prompt', prompt);
        window.syncImgField('aspect', n.data.aspect || '16:9');
        window.syncImgField('mp', imageMp);
        window.syncImgField('lora', n.data.lora || 'none');
        window.syncImgField('loraStr', Number(n.data.loraStr) || 0.8);
        telaState.image.extraLoras = Array.isArray(n.data.extraLoras) ? n.data.extraLoras : [];
        setDomValue('piCkpt', n.data.checkpoint || 'auto');
        setDomValue('piImgVae', n.data.imgVae || 'auto');
        setDomValue('piTextEnc', n.data.textEnc || '');
        const piKeepRaw = document.getElementById('piKeepRaw');
        if (piKeepRaw) piKeepRaw.checked = !!n.data.keepRaw;
        if (n.data.aspect === 'custom' && window.syncCustomSize) {
          if (Number(n.data.customW) > 0) window.syncCustomSize('image', 'w', n.data.customW, { align: true });
          if (Number(n.data.customH) > 0) window.syncCustomSize('image', 'h', n.data.customH, { align: true });
        }
        setDomValue('piSteps', n.data.steps || 0);
        setDomValue('piCfg', n.data.cfg);
        setDomValue('piSeed', n.data.seed);
        setDomValue('piExtra', n.data.extraArgs || '');
        if (window.syncImgField) window.syncImgField('colorMatch', n.data.colorMatch || 'off');
        if (window.syncChainedUpscale) {
          window.syncChainedUpscale('image', 'upscaler', n.data.upscaler || 'off');
          window.syncChainedUpscale('image', 'scale', n.data.upScale || 2);
          window.syncChainedUpscale('image', 'quant', n.data.upQuant || 'int8');
          window.syncChainedUpscale('image', 'detail', n.data.upDetail ?? 1);
          window.syncChainedUpscale('image', 'colorFix', n.data.upColorFix || 'lab');
          window.syncChainedUpscale('image', 'tile', n.data.upTile || 0);
        }
        window.syncBatchField('count', n.data.batch || 1);
        window.syncBatchField('seedMode', n.data.seedMode || (Number(n.data.seed) >= 0 ? 'same' : 'random'));
        const payload = window.buildTaskPayload(true);
        await preflight('image', payload);
        const res = await window.submitGeneration(true, false);
        await acceptSubmittedTask(n, res, prompt);
      } else if (n.data.presetTask === 'swap') {
        window.setTask('swap');
        const rawRefs = [
          ...(n.data.directRefs || []),
          ...connectedMedia(n, 'refs')
        ];
        const mediaKind = m => m.media_type || inferMediaType(m.path || m.url || '');
        const roleMedia = rawRefs.find(m => mediaKind(m) === 'image');
        const guideMedia = rawRefs.find(m => mediaKind(m) === 'video');
        if (!roleMedia || !guideMedia) {
          throw new Error('换人节点需要连接或上传 1 张角色图片和 1 个原动作视频');
        }
        const extraRoles = rawRefs
          .filter(m => m !== roleMedia && mediaKind(m) === 'image')
          .map(mediaToRef);
        if (telaState.swap) {
          telaState.swap.rolePath = roleMedia.path || '';
          telaState.swap.roleUrl = roleMedia.url || '';
          telaState.swap.roleName = roleMedia.name || '';
          telaState.swap.vidPath = guideMedia.path || '';
          telaState.swap.vidUrl = guideMedia.url || '';
          telaState.swap.vidName = guideMedia.name || '';
          telaState.swap.extraRefs = extraRoles;
          telaState.swap.customPrompt = prompt || '';
          telaState.swap.outName = n.data.title || 'canvas_swap';
        }
        if (window.syncSwapField) window.syncSwapField('customPrompt', prompt || '');
        setDomValue('pSwapCustomPrompt', prompt || '');
        const swapPayload = window.buildTaskPayload(true);
        await preflight('swap', swapPayload);
        const swapRes = await window.submitGeneration(true, false);
        await acceptSubmittedTask(n, swapRes, prompt || '换人任务');
      } else {
        window.setTask('video');
        const refs = [
          ...(n.data.directRefs || []),
          ...connectedMedia(n, 'refs')
        ].map(mediaToRef);
        const first = connectedMedia(n, 'first')[0] || null;
        const last = connectedMedia(n, 'last')[0] || null;
        const audio = connectedMedia(n, 'audio')[0] || null;

        let mode = n.data.submode || 'standard';
        if (first || last) mode = 'fl2va';
        else if (mode !== 'fl2va' && (refs.length > 1 || refs.some(m => m.media_type === 'video' || m.media_type === 'audio'))) mode = 'multiref';
        if (window.setVidSubmode) window.setVidSubmode(mode);

        telaState.video.submode = mode;
        telaState.video.multiItems = refs;
        telaState.video.singlePath = refs[0]?.path || '';
        telaState.video.singleUrl = refs[0]?.url || '';
        telaState.video.singleName = refs[0]?.name || '';
        telaState.video.firstPath = first?.path || '';
        telaState.video.firstUrl = first?.url || '';
        telaState.video.firstName = first?.name || '';
        telaState.video.lastPath = last?.path || '';
        telaState.video.lastUrl = last?.url || '';
        telaState.video.lastName = last?.name || '';
        telaState.video.audioPath = audio?.path || '';
        telaState.video.audioName = audio?.name || '';
        telaState.video.audioMode = audio ? 'custom_file' : (n.data.audioMode === 'custom_file' ? 'generate' : n.data.audioMode || 'generate');

        window.syncVidField('prompt', prompt);
        window.syncVidField('aspect', n.data.aspect || '16:9');
        window.syncVidField('mp', n.data.mp || '4');
        window.syncVidField('seconds', Number(n.data.seconds) || 5);
        window.syncVidField('lora', n.data.lora || 'none');
        window.syncVidField('loraStr', Number(n.data.loraStr) || 1);
        telaState.video.extraLoras = Array.isArray(n.data.extraLoras) ? n.data.extraLoras : [];
        window.syncVidField('audio', telaState.video.audioMode);
        setDomValue('pvCkpt', n.data.checkpoint || 'auto');
        setDomValue('pvDitQuant', n.data.ditQuant || 'auto');
        setDomValue('pvAttnQuant', n.data.attnQuant || 'auto');
        setDomValue('pvTextEnc', n.data.textEnc || '');
        setDomValue('pvLora2', n.data.lora2 || '');
        setDomValue('pvLora2Str', n.data.lora2Str ?? 0.8);
        setDomValue('pvLoraMode', n.data.loraMode || 'auto');
        if (telaState.video) {
          telaState.video.lora2 = n.data.lora2 || '';
          telaState.video.lora2Strength = Number(n.data.lora2Str) || 0.8;
          telaState.video.dualPass = {
            enabled: !!n.data.dualPassEnabled,
            splitStep: Number(n.data.dualPassSplitStep) || 0,
            sampler: n.data.dualPassSampler || 'euler',
            sparkMode: n.data.dualPassSparkMode || 'off',
            lora: n.data.dualPassLora || 'none',
            loraStrength: Number(n.data.dualPassLoraStrength) || 0.8,
            extraLoras: Array.isArray(n.data.dualPassExtraLoras) ? n.data.dualPassExtraLoras : []
          };
        }
        setDomValue('pvDwd', n.data.dwd || '');
        setDomValue('pvVaeEnc', n.data.vaeEnc || 'auto');
        setDomValue('pvVaeDec', n.data.vaeDec || 'int8');
        setDomValue('pvCrf', n.data.crf ?? 16);
        setDomValue('pvPixFmt', n.data.pixFmt || 'yuv420p');
        setDomValue('pvCudaGraph', n.data.cudaGraph || 'auto');
        setDomValue('pvRefVlmDrop', n.data.refVlmDrop || 'auto');
        setDomValue('pvRefCache', n.data.refCache || 'off');
        const pvKeepRaw = document.getElementById('pvKeepRaw');
        if (pvKeepRaw) pvKeepRaw.checked = n.data.keepRaw !== false;
        if (n.data.aspect === 'custom' && window.syncCustomSize) {
          if (Number(n.data.customW) > 0) window.syncCustomSize('video', 'w', n.data.customW, { align: true });
          if (Number(n.data.customH) > 0) window.syncCustomSize('video', 'h', n.data.customH, { align: true });
        }
        setDomValue('pvSampler', n.data.sampler || 'auto');
        setDomValue('pvSteps', n.data.steps);
        setDomValue('pvCfg', n.data.cfg);
        setDomValue('pvShift', n.data.shift || '');
        setDomValue('pvSeed', n.data.seed);
        setDomValue('pvNeg', n.data.negativePrompt || '');
        setDomValue('pvKnots', n.data.knots || '');
        setDomValue('pvSpark', n.data.sparkMode || 'auto');
        setDomValue('pvWinMode', n.data.windowMode || 'auto');
        setDomValue('pvWinF', n.data.windowFrames || 141);
        setDomValue('pvWinO', n.data.windowOverlap || 39);
        setDomValue('pvScheduler', n.data.scheduler || '');
        setDomValue('pvStepCache', n.data.stepCache || 'off');
        setDomValue('pvTau', n.data.sparkTau || '');
        setDomValue('pvWarm', n.data.sparkWarm || '');
        setDomValue('pvMinRows', n.data.sparkMinRows || '');
        setDomValue('pvSparkReblockReuse', n.data.sparkReblock || 'on');
        setDomValue('pvWinBlend', n.data.windowBlend || 'auto');
        setDomValue('pvWinRope', n.data.windowRope || 'local');
        telaState.video.sparkReblockReuse = n.data.sparkReblock || 'on';
        setDomValue('pvExtra', n.data.extraArgs || '');
        if (typeof window.onSamplerChange === 'function') window.onSamplerChange();
        if (typeof window.onCfgInput === 'function') window.onCfgInput();
        window.syncBatchField('count', n.data.batch || 1);
        window.syncBatchField('seedMode', n.data.seedMode || (Number(n.data.seed) >= 0 ? 'same' : 'random'));
        telaState.video.outName = n.data.title || 'canvas_video';

        if (window.syncLatentUpscale) {
          window.syncLatentUpscale('video', 'latentUpscaler', n.data.latentUpscaler || 'off');
          window.syncLatentUpscale('video', 'mode', n.data.latentMode || 'split');
          window.syncLatentUpscale('video', 'scaleSel', (n.data.latentScale === 'custom' || n.data.latentSize) ? 'custom' : String(n.data.latentScale || 2));
          window.syncLatentUpscale('video', 'size', n.data.latentSize || '');
          window.syncLatentUpscale('video', 's1', n.data.latentS1 ?? '');
          window.syncLatentUpscale('video', 's2', n.data.latentS2 ?? '');
          window.syncLatentUpscale('video', 'splitSigma', n.data.latentSigma ?? '');
          window.syncLatentUpscale('video', 'denoise', n.data.latentDenoise ?? 0.45);
        }
        if (window.syncChainedUpscale) {
          window.syncChainedUpscale('video', 'upscaler', n.data.upscaler || 'off');
          window.syncChainedUpscale('video', 'scale', n.data.upScale || 2);
          window.syncChainedUpscale('video', 'quant', n.data.upQuant || 'int8');
          window.syncChainedUpscale('video', 'detail', n.data.upDetail ?? 1);
          window.syncChainedUpscale('video', 'interval', n.data.upInterval || 15);
          window.syncChainedUpscale('video', 'colorFix', n.data.upColorFix || 'lab');
          window.syncChainedUpscale('video', 'tile', n.data.upTile || 0);
        }

        const payload = window.buildTaskPayload(true);
        await preflight('video', payload);
        const res = await window.submitGeneration(true, false);
        await acceptSubmittedTask(n, res, prompt);
      }
      saveState();
    } catch (err) {
      n.data.submitting = false;
      n.data.status = 'error';
      n.data.error = err.message || String(err);
      n.data.errorCode = err.code || '';
      updateNodeStatus(n.id);
      replaceNode(n.id);
      showPlayerError(n, n.data.error);
      toast(n.data.error, 'error');
    }
  }

  async function preflight(kind, payload) {
    try {
      const pre = await apiJson('/api/preview-cmd', {
        method: 'POST',
        body: JSON.stringify({ task: kind, mode: 'pro', fresh: true, params: payload })
      });
      if (window.renderModelReadiness && pre?.readiness) {
        window.renderModelReadiness(pre.readiness);
      }
      if (pre?.readiness && pre.readiness.ready === false) {
        const reason = pre.readiness.reasons?.[0] || '当前模型尚未就绪';
        const err = new Error(reason);
        err.code = 'model_not_ready';
        throw err;
      }
      if (pre?.has_errors) {
        const errors = pre.errors || pre.conflicts || [];
        const msg = Array.isArray(errors) ? errors.map(x => x.message || x).join('\n') : String(errors);
        const err = new Error(msg || 'Tela 参数校验未通过');
        err.code = 'validation_error';
        throw err;
      }
      return pre;
    } catch (e) {
      if (e?.code === 'model_not_ready' || e?.code === 'validation_error') throw e;
      // 预览接口异常不阻断提交，由生成接口做最终校验。
      console.warn('preview skipped', e);
      return null;
    }
  }

  function stopPolling(nodeId) {
    const t = pollTimers.get(nodeId);
    if (t) clearInterval(t);
    pollTimers.delete(nodeId);
  }

  function pollTask(nodeId, taskId) {
    stopPolling(nodeId);
    let ticks = 0;
    const timer = setInterval(async () => {
      ticks++;
      const n = getNode(nodeId);
      if (!n) { clearInterval(timer); pollTimers.delete(nodeId); return; }
      try {
        const q = await apiJson('/api/queue').catch(() => null);
        const active = q?.active;
        if (active && active.id === taskId) {
          n.data.status = 'running';
          n.data.error = '';
          updateNodeStatus(nodeId);
          setPlayerLive(n, active);
        } else if (q?.pending?.some?.(x => x.id === taskId)) {
          n.data.status = 'queued';
          updateNodeStatus(nodeId);
          setPlayerLive(n, { status: 'queued', progress_text: '排队中' });
        }

        let item = await fetchTaskById(taskId);
        if (!item) {
          const items = await fetchHistoryItems();
          item = items.find(x => x.id === taskId) || null;
        }
        if (item) {
          if (item.status === 'done') {
            clearInterval(timer);
            pollTimers.delete(nodeId);
            applyTaskDone(n, item);
            toast(`${n.data.title} 已完成`, 'success');
            return;
          }
          if (item.status === 'error' || item.status === 'failed' || item.status === 'canceled') {
            clearInterval(timer);
            pollTimers.delete(nodeId);
            applyTaskFailed(n, item);
            return;
          }
          if (item.status === 'running' || item.status === 'queued') {
            n.data.status = item.status;
            updateNodeStatus(nodeId);
            setPlayerLive(n, item);
          }
        }
        if (ticks > 720) { // 30 分钟
          clearInterval(timer);
          pollTimers.delete(nodeId);
          n.data.status = 'error';
          n.data.error = '轮询超时，请在 Tela 历史中确认结果';
          replaceNode(nodeId);
          showPlayerError(n, n.data.error);
        }
      } catch (e) { console.warn('poll error', e); }
    }, 2500);
    pollTimers.set(nodeId, timer);
  }

  async function runScriptBatch(scriptNode) {
    const videos = state.edges
      .filter(e => e.from === scriptNode.id && e.toPort === 'prompt')
      .map(e => getNode(e.to))
      .filter(Boolean);
    if (!videos.length) { toast('请先批量创建视频节点', 'error'); return; }
    for (const v of videos) {
      if (v.data.status === 'running' || v.data.status === 'queued') continue;
      await runGeneration(v);
      await new Promise(r => setTimeout(r, 450));
    }
  }

  function onPointerDown(e) {
    if (e.button !== 0 && e.button !== 1) return;
    if (e.target.closest('#tcPlayer')) return;
    if (e.target.closest('.tc-group-label')) return;

    const pickingVid = e.target.closest('video[data-cont-video]');
    if (pickingVid) {
      const pel = pickingVid.closest('.tc-node');
      const pn = pel ? getNode(pel.dataset.nodeId) : null;
      if (pn && pn.data.pickingFrame) return;
    }

    const groupEl = e.target.closest('.tc-group');
    if (groupEl && !e.target.closest('input,button,textarea,select,a')) {
      const group = state.groups?.find(g => g.id === groupEl.dataset.groupId);
      if (group?.nodeIds?.length) {
        e.preventDefault();
        selectNodes(group.nodeIds, group.nodeIds[group.nodeIds.length - 1]);
        const positions = new Map();
        group.nodeIds.forEach(id => {
          const n = getNode(id);
          if (n) positions.set(id, { x: n.x, y: n.y });
        });
        drag = {
          type: 'group',
          groupId: group.id,
          ids: group.nodeIds.slice(),
          positions,
          sx: e.clientX,
          sy: e.clientY
        };
        stage.classList.add('group-dragging');
        groupEl.classList.add('long-pressing');
        try { stage.setPointerCapture?.(e.pointerId); } catch (_) {}
        return;
      }
    }

    const port = e.target.closest('.tc-port.out');
    if (port) {
      e.preventDefault();
      const nodeEl = port.closest('.tc-node');
      connecting = { from: nodeEl.dataset.nodeId, point: screenToWorld(e.clientX, e.clientY) };
      tempPath = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      tempPath.setAttribute('class', 'tc-edge-path tc-edge-temp');
      edgeSvg.appendChild(tempPath);
      stage.classList.add('connecting');
      renderEdges();
      return;
    }

    const nodeEl = e.target.closest('.tc-node');
    if (nodeEl) {
      const id = nodeEl.dataset.nodeId;
      const isFormControl = !!e.target.closest('input,button,select,textarea');
      if (e.altKey && !isFormControl) {
        e.preventDefault();
        pushHistory();
        const currentIds = selectedNodeIds();
        const sourceIds = currentIds.includes(id) && currentIds.length ? currentIds : [id];
        const copies = [];
        sourceIds.forEach(sourceId => {
          const copy = duplicateNode(sourceId, { silent: true, offsetX: 28, offsetY: 28 });
          if (copy) copies.push(copy);
        });
        if (copies.length) {
          state.selectedIds = copies.map(c => c.id);
          state.selectedId = copies[copies.length - 1].id;
          renderAll();
          const positions = new Map(copies.map(c => [c.id, { x: c.x, y: c.y }]));
          drag = { type: 'node', ids: copies.map(c => c.id), positions, sx: e.clientX, sy: e.clientY };
          stage.classList.add('alt-copying');
          try { stage.setPointerCapture?.(e.pointerId); } catch (_) {}
        }
        return;
      }
      const additive = e.ctrlKey || e.metaKey;
      let ids = selectedNodeIds();
      if (additive) {
        ids = ids.includes(id) ? ids.filter(x => x !== id) : [...ids, id];
      } else if (!(ids.includes(id) && ids.length > 1)) {
        ids = [id];
      }
      selectNodes(ids, id);
      const dragInteractive = e.target.closest('input,button,select,textarea,a,.tc-param-panel,.tc-ref-list,.tc-script-table,.tc-chips,.tc-result-strip,.tc-player');
      const mediaDragSource = (nodeEl.dataset.nodeType === 'asset' || nodeEl.dataset.nodeType === 'audio')
        && !!e.target.closest('.tc-media,img,video,audio');
      const canDragFromBody = (e.target.closest('.tc-node-head') && !dragInteractive)
        || (e.target.closest('.tc-node-body') && !dragInteractive)
        || mediaDragSource;
      if (canDragFromBody) {
        e.preventDefault();
        const positions = new Map();
        ids.forEach(nid => {
          const n = getNode(nid);
          if (n) positions.set(nid, { x: n.x, y: n.y });
        });
        drag = { type: 'node', ids, positions, sx: e.clientX, sy: e.clientY };
        try { stage.setPointerCapture?.(e.pointerId); } catch (_) {}
      }
      return;
    }

    if (e.target.closest('.tc-edge-hit,.tc-edge-path')) return;

    if (e.button === 1) {
      e.preventDefault();
      selectNodes([], null);
      drag = { type: 'pan', sx: e.clientX, sy: e.clientY, ox: state.view.x, oy: state.view.y };
      stage.classList.add('panning');
      try { stage.setPointerCapture?.(e.pointerId); } catch (_) {}
      return;
    }

    e.preventDefault();
    const rect = stage.getBoundingClientRect();
    drag = {
      type: 'marquee',
      startX: e.clientX,
      startY: e.clientY,
      rect,
      initialIds: selectedNodeIds(),
      moved: false
    };
    marqueeEl?.classList.add('show');
    updateMarquee(e);
    try { stage.setPointerCapture?.(e.pointerId); } catch (_) {}
  }

  function updateMarquee(e) {
    if (!drag || drag.type !== 'marquee' || !marqueeEl) return;
    const x = Math.min(e.clientX, drag.startX) - drag.rect.left;
    const y = Math.min(e.clientY, drag.startY) - drag.rect.top;
    const w = Math.abs(e.clientX - drag.startX);
    const h = Math.abs(e.clientY - drag.startY);
    drag.moved = w > 4 || h > 4;
    Object.assign(marqueeEl.style, {
      left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${h}px`
    });
    if (!drag.moved) return;

    const hits = [];
    const sr = stage.getBoundingClientRect();
    state.nodes.forEach(n => {
      const el = nodeEls.get(n.id);
      if (!el) return;
      const r = el.getBoundingClientRect();
      const nx = r.left - sr.left;
      const ny = r.top - sr.top;
      const intersects = nx < x + w && nx + r.width > x && ny < y + h && ny + r.height > y;
      if (intersects) hits.push(n.id);
    });
    const ids = [...new Set([...drag.initialIds, ...hits])];
    state.selectedIds = ids;
    state.selectedId = ids[ids.length - 1] || null;
    syncSelectionUi();
  }

  function onPointerMove(e) {
    if (connecting) {
      connecting.point = screenToWorld(e.clientX, e.clientY);
      const hoverPort = document.elementFromPoint(e.clientX, e.clientY)?.closest?.('.tc-port.in');
      $$('.tc-port.in').forEach(p => p.classList.toggle('connect-target', p === hoverPort));
      renderEdges();
      return;
    }
    if (!drag) return;
    if (drag.type === 'marquee') {
      updateMarquee(e);
      return;
    }
    const dx = (e.clientX - drag.sx) / state.view.z;
    const dy = (e.clientY - drag.sy) / state.view.z;
    if (drag.type === 'pan') {
      state.view.x = drag.ox + (e.clientX - drag.sx);
      state.view.y = drag.oy + (e.clientY - drag.sy);
      applyView();
    } else if (drag.type === 'node' || drag.type === 'group') {
      if (!drag.historyPushed && Math.abs(dx) + Math.abs(dy) > 2) {
        pushHistory();
        drag.historyPushed = true;
      }
      drag.ids.forEach(id => {
        const n = getNode(id);
        const pos = drag.positions?.get(id);
        if (!n || !pos) return;
        n.x = Math.round(pos.x + dx);
        n.y = Math.round(pos.y + dy);
        const el = nodeEls.get(id);
        if (el) { el.style.left = n.x + 'px'; el.style.top = n.y + 'px'; }
      });
      renderEdges();
      if (drag.type === 'group') renderGroups();
    }
  }

  function onPointerUp(e) {
    if (connecting) {
      const targetPort = document.elementFromPoint(e.clientX, e.clientY)?.closest?.('.tc-port.in')
        || e.target.closest?.('.tc-port.in');
      if (targetPort) {
        const targetEl = targetPort.closest('.tc-node');
        const to = targetEl?.dataset.nodeId;
        const toPort = targetPort.dataset.port || 'refs';
        if (to && to !== connecting.from) addEdge(connecting.from, to, toPort);
      }
      $$('.tc-port.in').forEach(p => p.classList.remove('connect-target'));
      tempPath?.remove();
      tempPath = null;
      connecting = null;
      stage.classList.remove('connecting');
      renderEdges();
    }
    if (drag?.type === 'node' || drag?.type === 'group') saveState();
    if (drag?.type === 'group') renderGroups();
    if (drag?.type === 'marquee') {
      marqueeEl?.classList.remove('show');
      marqueeEl?.removeAttribute('style');
      saveState();
    }
    drag = null;
    stage.classList.remove('panning', 'alt-copying', 'group-dragging');
    world?.querySelectorAll('.tc-group.long-pressing').forEach(el => el.classList.remove('long-pressing'));
  }

  function startRenameTitle(nodeEl, n) {
    const titleEl = nodeEl.querySelector('.tc-node-title');
    if (!titleEl || titleEl.tagName === 'INPUT') return;
    const input = document.createElement('input');
    input.className = 'tc-node-title';
    input.value = n.data.title || '';
    input.dataset.field = 'title';
    input.setAttribute('aria-label', '节点名称');
    titleEl.replaceWith(input);
    input.focus();
    input.select();
    let finished = false;
    const toSpan = () => {
      const span = document.createElement('span');
      span.className = 'tc-node-title';
      span.dataset.field = 'title';
      span.title = '双击重命名';
      span.textContent = n.data.title || '';
      input.replaceWith(span);
    };
    const commit = () => {
      if (finished) return;
      finished = true;
      const next = input.value.trim();
      if (next) n.data.title = next;
      saveState();
      toSpan();
    };
    const cancel = () => {
      if (finished) return;
      finished = true;
      toSpan();
    };
    input.addEventListener('blur', commit);
    input.addEventListener('keydown', ev => {
      ev.stopPropagation();
      if (ev.key === 'Enter') { ev.preventDefault(); input.blur(); }
      else if (ev.key === 'Escape') { ev.preventDefault(); cancel(); }
    });
    input.addEventListener('mousedown', ev => ev.stopPropagation());
  }

  function onDblClick(e) {
    const titleEl = e.target.closest('.tc-node-title');
    if (titleEl && titleEl.tagName !== 'INPUT') {
      const nodeEl = titleEl.closest('.tc-node');
      const n = nodeEl ? getNode(nodeEl.dataset.nodeId) : null;
      if (n) { e.preventDefault(); e.stopPropagation(); startRenameTitle(nodeEl, n); return; }
    }
    if (e.target.closest('.tc-node,.tc-topbar,.tc-leftbar,.tc-zoombar,.tc-menu')) return;
    const p = screenToWorld(e.clientX, e.clientY);
    showMenu(e.clientX, e.clientY);
    menu.dataset.x = p.x;
    menu.dataset.y = p.y;
  }

  let titlePointerTrack = { nodeId: '', time: 0 };
  function onTitlePointerDownCapture(e) {
    if (e.button !== 0) return;
    const titleEl = e.target.closest?.('.tc-node-title');
    if (!titleEl || titleEl.tagName === 'INPUT') return;
    const nodeEl = titleEl.closest('.tc-node');
    const nodeId = nodeEl?.dataset.nodeId || '';
    const now = performance.now();
    if (nodeId && titlePointerTrack.nodeId === nodeId && now - titlePointerTrack.time < 480) {
      const n = getNode(nodeId);
      if (n) {
        e.preventDefault();
        e.stopPropagation();
        titlePointerTrack = { nodeId: '', time: 0 };
        startRenameTitle(nodeEl, n);
        return;
      }
    }
    titlePointerTrack = { nodeId, time: now };
  }

  function onGroupNamePointerDownCapture(e) {
    if (e.target.closest?.('.tc-group-name,.tc-group-label button')) e.stopPropagation();
  }

  function onInput(e) {
    const nodeEl = e.target.closest('.tc-node');
    if (!nodeEl) return;
    const n = getNode(nodeEl.dataset.nodeId);
    if (!n) return;
    if (lockBlocksControl(n, e.target)) {
      e.preventDefault();
      replaceNode(n.id);
      toast('该参数由工作台预设锁定；可关闭顶部“防呆联动”后修改。', '');
      return;
    }
    if ((e.target.tagName === 'TEXTAREA' || e.target.type === 'text' || e.target.type === 'number')
      && !editHistoryPushed.has(e.target)) {
      pushHistory();
      editHistoryPushed.add(e.target);
    }
    if (e.target.dataset.extraIdx !== undefined) {
      const listKey = e.target.dataset.loraList || 'extraLoras';
      if (!Array.isArray(n.data[listKey])) n.data[listKey] = [];
      const idx = Number(e.target.dataset.extraIdx);
      const field = e.target.dataset.extraField;
      const row = n.data[listKey][idx];
      if (row && field) {
        row[field] = e.target.type === 'number'
          ? (e.target.value === '' ? 0.8 : Number(e.target.value))
          : e.target.value;
        saveState();
      }
      return;
    }
    const field = e.target.dataset.field;
    if (field === 'title') n.data.title = e.target.value;
    else if (field && field.startsWith('shot')) return;
    else if (field) {
      const optionalNumber = ['latentS1', 'latentS2', 'latentSigma', 'customW', 'customH'].includes(field);
      n.data[field] = e.target.type === 'checkbox'
        ? e.target.checked
        : (e.target.type === 'number'
          ? (e.target.value === '' && optionalNumber ? '' : Number(e.target.value))
          : e.target.value);
      if ((field === 'customW' || field === 'customH') && window.syncCustomSize) {
        window.syncCustomSize(n.type, field === 'customW' ? 'w' : 'h', e.target.value);
      }
    }

    if (e.target.dataset.shot) {
      const idx = Number(e.target.dataset.shot);
      const key = e.target.dataset.key;
      if (n.data.shots?.[idx]) n.data.shots[idx][key] = e.target.type === 'number' ? Number(e.target.value) : e.target.value;
    }
    saveState();
    handlePromptMentionInput(e);
  }

  function onChange(e) {
    const nodeEl = e.target.closest('.tc-node');
    if (!nodeEl) return;
    const n = getNode(nodeEl.dataset.nodeId);
    if (!n) return;
    if (lockBlocksControl(n, e.target)) {
      e.preventDefault();
      replaceNode(n.id);
      toast('该参数由工作台预设锁定；可关闭顶部“防呆联动”后修改。', '');
      return;
    }
    pushHistory();
    if (e.target.dataset.refField) {
      const field = e.target.dataset.refField;
      const value = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
      const idx = e.target.dataset.refIdx;
      const edgeId = e.target.dataset.edgeId;
      if (idx !== undefined && n.data.directRefs?.[Number(idx)]) {
        n.data.directRefs[Number(idx)][field] = value;
      } else if (edgeId) {
        const edge = state.edges.find(x => x.id === edgeId);
        if (edge) {
          edge.mods = edge.mods || {};
          edge.mods[field] = value;
        }
      }
      saveState();
      return;
    }
    if (e.target.dataset.field === 'dualPassEnabled') {
      n.data.dualPassEnabled = !!e.target.checked;
      n.data.ui = n.data.ui || {};
      n.data.ui.openGroup = 'lora';
      replaceNode(n.id);
      saveState();
      return;
    }
    if (e.target.dataset.field === 'imgSubmode') {
      n.data.imgSubmode = e.target.value;
      if (window.setImgSubmode) window.setImgSubmode(n.data.imgSubmode);
      n.data.ui = n.data.ui || {};
      if (n.data.imgSubmode === 'inpaint') n.data.ui.openGroup = 'inpaint';
      replaceNode(n.id);
      saveState();
      return;
    }
    if (e.target.dataset.field === 'aspect') {
      n.data.aspect = e.target.value;
      replaceNode(n.id);
      saveState();
      return;
    }
    if (e.target.dataset.field === 'mp' && n.type === 'image') {
      n.data.mp = e.target.value;
      replaceNode(n.id);
      saveState();
      return;
    }
    if (e.target.dataset.field === 'submode') {
      n.data.submode = e.target.value;
      if (window.setVidSubmode) window.setVidSubmode(n.data.submode);
      if (window.__telaPatchVideo) window.__telaPatchVideo({ submode: n.data.submode });
      replaceNode(n.id);
      saveState();
      return;
    }
    if (['latentUpscaler', 'upscaler', 'latentScale'].includes(e.target.dataset.field)) {
      n.data[e.target.dataset.field] = e.target.value;
      replaceNode(n.id);
      saveState();
      return;
    }
    if (e.target.dataset.field === 'category') {
      n.data.category = e.target.value;
      saveState();
      return;
    }
    if (e.target.dataset.act === 'load-preset') {
      loadPreset(n, e.target.value);
      return;
    }
    if (e.target.type === 'file' && e.target.files?.length) {
      const role = e.target.dataset.uploadRole || 'media';
      const files = Array.from(e.target.files);
      Promise.all(files.map(f => uploadFile(f, n, role))).then(() => {
        e.target.value = '';
        toast('素材已上传', 'success');
      }).catch(err => toast(err.message, 'error'));
    }
  }

  function onClick(e) {
    const edgeHit = e.target.closest('.tc-edge-hit,.tc-edge-path');
    if (edgeHit) {
      selectNodes([], null);
      state.selectedEdgeId = edgeHit.dataset.edgeId;
      renderEdges();
      return;
    }
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const nodeEl = btn.closest('.tc-node');
    const n = nodeEl ? getNode(nodeEl.dataset.nodeId) : null;
    const act = btn.dataset.act;

    if (n && lockBlocksControl(n, btn)) {
      toast('该操作会改动锁定的预设参数；可关闭顶部“防呆联动”后再操作。', '');
      return;
    }

    if (act === 'delete-node' && n) { deleteNode(n.id); return; }
    if (act === 'duplicate-node' && n) { duplicateNode(n.id); return; }
    if (act === 'add-lora-row' && n) {
      const listKey = btn.dataset.list || 'extraLoras';
      if (!Array.isArray(n.data[listKey])) n.data[listKey] = [];
      n.data[listKey].push({ file: '', strength: 0.8, mode: 'auto' });
      n.data.ui = n.data.ui || {};
      n.data.ui.openGroup = 'lora';
      replaceNode(n.id);
      saveState();
      return;
    }
    if (act === 'remove-lora-row' && n) {
      const listKey = btn.dataset.list || 'extraLoras';
      const idx = Number(btn.dataset.idx);
      if (Number.isInteger(idx) && Array.isArray(n.data[listKey])) {
        n.data[listKey].splice(idx, 1);
        replaceNode(n.id);
        saveState();
      }
      return;
    }
    if (act === 'toggle-group' && n) {
      toggleParamGroup(nodeEl, n, btn.dataset.group);
      return;
    }
    if (act === 'ai-expand' && n) {
      expandPrompt(n, btn);
      return;
    }
    if (act === 'insert-dialogue') {
      insertDialogueTemplate(btn);
      return;
    }
    if (act === 'generate' && n) { runGeneration(n); return; }
    if (act === 'open-stage' && n) {
      openPlayer(n);
      if (n.data.status === 'done') {
        const result = n.data.current || (n.data.results || []).slice(-1)[0] || {};
        showPlayerResult(n, { ...result, elapsed_sec: n.data.elapsedSec });
      } else if (n.data.status === 'error') {
        showPlayerError(n, n.data.error || '生成失败');
      } else {
        setPlayerLive(n, { status: n.data.status, progress_text: n.data.status === 'queued' ? '排队等待中...' : '正在生成...' });
      }
      return;
    }
    if (act === 'open-models') { window.openModal?.('modelsModal'); return; }
    if (act === 'parse-script' && n) { parseScript(n); return; }
    if (act === 'batch-video' && n) { createShotVideoNodes(n); return; }
    if (act === 'run-shots' && n) { runScriptBatch(n); return; }
    if (act === 'save-preset' && n) { savePreset(n); return; }
    if (act === 'select-result' && n) {
      const idx = Number(btn.dataset.idx);
      n.data.current = n.data.results[idx];
      replaceNode(n.id);
      refreshDependents(n.id);
      saveState();
      return;
    }
    if (act === 'pick-file' && n) {
      const input = nodeEl.querySelector('input[data-file-input]');
      input?.click();
      return;
    }
    if (act === 'pick-ref' && n) {
      const input = nodeEl.querySelector('input[data-upload-role="refs"]');
      input?.click();
      return;
    }
    if (act === 'pick-upload' && n) {
      const role = btn.dataset.role || 'media';
      const input = nodeEl.querySelector(`input[data-upload-role="${role}"]`);
      input?.click();
      return;
    }
    if (act === 'create-continuation' && n) { createContinuationNode(n); return; }
    if (act === 'capture-frame' && n) {
      const mode = btn.dataset.mode || 'first';
      if (mode === 'custom') {
        n.data.pickingFrame = true;
        replaceNode(n.id);
        toast('在舞台视频上点击选取要截取的静帧', 'success');
      } else {
        void captureFrameFromContinuation(n, mode);
      }
      return;
    }
    if (act === 'open-mask-editor' && n) { chooseEditImageThenEdit(n); return; }
    if (act === 'select-edit-image' && n) {
      const id = btn.dataset.id;
      setActiveEditImage(n, id);
      replaceNode(n.id);
      saveState();
      return;
    }
    if (act === 'remove-edit-image' && n) {
      const id = btn.dataset.id;
      n.data.editImages = (n.data.editImages || []).filter(x => x.id !== id);
      if (n.data.activeEditImageId === id || !n.data.editImages.length) {
        const next = n.data.editImages[0] || null;
        n.data.activeEditImageId = next?.id || '';
        n.data.canvas = next?.image || null;
        n.data.mask = next?.mask || null;
      }
      replaceNode(n.id);
      saveState();
      return;
    }
    if (act === 'remove-direct-ref' && n) {
      const idx = Number(btn.dataset.idx);
      if (Number.isInteger(idx)) {
        n.data.directRefs?.splice(idx, 1);
        replaceNode(n.id);
        saveState();
      }
      return;
    }
    if (act === 'remove-edge' && n) {
      const edgeId = btn.dataset.edgeId;
      if (edgeId) {
        deleteEdge(edgeId);
        replaceNode(n.id);
      }
      return;
    }
    if (act === 'insert-mention' && n) {
      const token = btn.dataset.token || '';
      const ta = nodeEl.querySelector('textarea[data-field="prompt"]');
      if (!ta || !token) return;
      const start = ta.selectionStart ?? ta.value.length;
      const end = ta.selectionEnd ?? ta.value.length;
      const before = ta.value.slice(0, start);
      const after = ta.value.slice(end);
      const prefix = before && !/\s$/.test(before) ? ' ' : '';
      const next = before + prefix + token + ' ' + after;
      ta.value = next;
      n.data.prompt = next;
      const pos = (before + prefix + token + ' ').length;
      ta.focus();
      ta.setSelectionRange(pos, pos);
      saveState();
      return;
    }
  }

  function onKeyDown(e) {
    if (!canvas?.classList.contains('open')) return;
    const configModal = $('#tcConfigModal', canvas);
    if (e.key === 'Escape' && configModal && !configModal.hidden) {
      e.preventDefault();
      cancelConfigCenter();
      return;
    }
    if (e.key === 'Escape') {
      fileDragDepth = 0;
      stage?.classList.remove('file-drag');
    }
    const tag = (document.activeElement?.tagName || '').toLowerCase();
    const isEditable = tag === 'input' || tag === 'textarea' || tag === 'select';
    if ((e.ctrlKey || e.metaKey) && (e.key || '').toLowerCase() === 'z' && !e.shiftKey && !isEditable) {
      e.preventDefault();
      undoCanvas();
      return;
    }
    if (isEditable) return;
    if (e.key === 'Delete' || e.key === 'Backspace') {
      if (state.selectedEdgeId) deleteEdge(state.selectedEdgeId);
      else {
        const ids = selectedNodeIds();
        if (ids.length) deleteNodes(ids);
      }
      e.preventDefault();
    }
    if (e.key === 'Escape') {
      hideMenu();
      selectNodes([], null);
    }
  }

  function addFromMenu(type) {
    const x = Number(menu.dataset.x || 160);
    const y = Number(menu.dataset.y || 120);
    addNode(type, x, y);
    hideMenu();
  }

  function exportCanvas() {
    const blob = new Blob([JSON.stringify({ project: state.project, nodes: state.nodes, edges: state.edges, groups: state.groups, view: state.view }, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `tela-canvas-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function importCanvas(file) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const data = JSON.parse(reader.result);
        pushHistory();
        state.project = data.project || '导入的画布';
        state.nodes = data.nodes || [];
        state.edges = data.edges || [];
        state.groups = Array.isArray(data.groups) ? data.groups : [];
        state.view = data.view || state.view;
        const importedIds = new Set(state.nodes.map(n => n.id));
        state.groups = state.groups
          .filter(g => g && g.id && Array.isArray(g.nodeIds))
          .map(g => ({ ...g, nodeIds: [...new Set(g.nodeIds.filter(id => importedIds.has(id)))] }))
          .filter(g => g.nodeIds.length);
        state.nodes.forEach(n => {
          n.data = { ...defaultData(n.type), ...(n.data || {}) };
          if (n.type === 'image' && n.data.mp && /^\d+(?:\.\d+)?$/.test(String(n.data.mp))) {
            n.data.mp = `${n.data.mp}mp`;
          }
          if (n.data.groupId && !state.groups.some(g => g.id === n.data.groupId)) n.data.groupId = '';
          if (n.type === 'image') {
            if (!Array.isArray(n.data.editImages)) n.data.editImages = [];
            if (!n.data.editImages.length && n.data.canvas) {
              n.data.editImages = [{
                id: `edit_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
                image: n.data.canvas,
                mask: n.data.mask || null
              }];
            }
            if (!n.data.activeEditImageId && n.data.editImages[0]) n.data.activeEditImageId = n.data.editImages[0].id;
            const activeEdit = n.data.editImages.find(x => x.id === n.data.activeEditImageId) || n.data.editImages[0];
            if (activeEdit) {
              n.data.activeEditImageId = activeEdit.id;
              n.data.canvas = activeEdit.image || n.data.canvas || null;
              n.data.mask = activeEdit.mask || null;
            }
          }
          if (n.type === 'video') {
            if (!Array.isArray(n.data.extraLoras)) n.data.extraLoras = [];
            if (!Array.isArray(n.data.dualPassExtraLoras)) n.data.dualPassExtraLoras = [];
          }
        });
        renderAll();
        saveState();
        fitView();
        toast('画布已导入', 'success');
      } catch (err) { toast('导入失败：JSON 格式不正确', 'error'); }
    };
    reader.readAsText(file);
  }

  function assetKey(item) {
    return `${item.kind || 'video'}:${item.rel || item.name || item.path || ''}`;
  }

  function formatAssetTime(item) {
    const d = item.mtime ? new Date(Number(item.mtime) * 1000) : null;
    if (d && !Number.isNaN(d.getTime())) {
      const pad = n => String(n).padStart(2, '0');
      return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
    return String(item.time_str || '').replace(/^\d{4}-/, '');
  }

  function filteredAssets() {
    if (assetCategory === 'fav') return assetAllItems.filter(x => x.starred);
    return assetAllItems.filter(x => (x.kind || 'video') === assetCategory);
  }

  function assetPageItems() {
    const size = 10;
    const start = (assetPage - 1) * size;
    return assetItems.slice(start, start + size);
  }

  function updateAssetChrome() {
    const panel = $('#tcAssetPanel');
    if (!panel) return;
    panel.querySelectorAll('[data-asset-cat]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.assetCat === assetCategory);
    });
    const selectBtn = $('#tcAssetSelect');
    const bulkBar = $('#tcAssetBulkBar');
    if (selectBtn) selectBtn.hidden = assetSelectMode;
    if (bulkBar) bulkBar.hidden = !assetSelectMode;
    const count = selectedAssetKeys.size;
    const countEl = $('#tcAssetSelectedCount');
    if (countEl) countEl.textContent = String(count);
    const exportBtn = $('#tcAssetExport');
    const deleteBtn = $('#tcAssetDelete');
    if (exportBtn) exportBtn.disabled = count < 1;
    if (deleteBtn) deleteBtn.disabled = count < 1;
    const grid = $('#tcAssetGrid');
    grid?.classList.toggle('selecting', assetSelectMode);
  }

  function renderAssets() {
    const grid = $('#tcAssetGrid');
    const pageInfo = $('#tcAssetPageInfo');
    const prev = $('#tcAssetPrev');
    const next = $('#tcAssetNext');
    if (!grid) return;
    updateAssetChrome();
    if (!assetItems.length) {
      const emptyText = assetCategory === 'fav'
        ? '还没有收藏素材。<br/>点击素材左上角的五角星即可收藏。'
        : assetCategory === 'image'
          ? '还没有图片资产。<br/>生成图片后会自动出现在这里。'
          : '还没有视频资产。<br/>生成视频后会自动出现在这里。';
      grid.innerHTML = `<div class="tc-asset-empty">${emptyText}</div>`;
    } else {
      grid.innerHTML = assetPageItems().map(item => {
        const key = assetKey(item);
        const checked = selectedAssetKeys.has(key);
        const isImage = item.kind === 'image';
        const media = isImage
          ? `<img class="tc-asset-thumb" src="${escapeHtml(item.thumb_url || item.url)}" alt="${escapeHtml(item.name)}" loading="lazy" />`
          : `<video class="tc-asset-thumb" src="${escapeHtml(item.url)}#t=0.1" preload="metadata" muted playsinline></video>`;
        return `
        <article class="tc-asset-card ${checked ? 'selected' : ''}" data-asset-key="${escapeHtml(key)}">
          <button type="button" class="tc-asset-badge ${assetSelectMode ? 'is-check' : 'is-star'} ${checked || (!assetSelectMode && item.starred) ? 'is-checked' : ''}"
            data-asset-key="${escapeHtml(key)}" title="${assetSelectMode ? (checked ? '取消选择' : '选择') : (item.starred ? '取消收藏' : '收藏')}"
            aria-label="${assetSelectMode ? '选择素材' : '收藏素材'}">${assetSelectMode ? '' : '★'}</button>
          ${media}
          <div class="tc-asset-name" title="${escapeHtml(item.path || item.name)}">${escapeHtml(item.name)}</div>
          <div class="tc-asset-meta">
            <span class="tc-asset-time">${escapeHtml(formatAssetTime(item))}</span>
            ${item.size_mb ? `<span class="tc-asset-size">${escapeHtml(item.size_mb)}MB</span>` : ''}
          </div>
        </article>`;
      }).join('');
    }
    if (pageInfo) pageInfo.textContent = `${assetPage} / ${assetTotalPages}`;
    if (prev) prev.disabled = assetPage <= 1;
    if (next) next.disabled = assetPage >= assetTotalPages;
  }

  function refreshAssetView() {
    assetItems = filteredAssets();
    assetTotalPages = Math.max(1, Math.ceil(assetItems.length / 10));
    assetPage = Math.min(Math.max(1, assetPage), assetTotalPages);
    renderAssets();
  }

  async function loadAssets(force = false) {
    if (assetLoading && !force) return;
    assetLoading = true;
    const grid = $('#tcAssetGrid');
    if (grid && !assetAllItems.length) grid.innerHTML = '<div class="tc-asset-empty">正在读取 Tela 素材资产…</div>';
    try {
      const [videoRes, imageRes] = await Promise.allSettled([
        apiJson('/api/gallery?kind=video&limit=500'),
        apiJson('/api/gallery?kind=image&limit=500')
      ]);
      const videos = videoRes.status === 'fulfilled' && Array.isArray(videoRes.value.items) ? videoRes.value.items : [];
      const images = imageRes.status === 'fulfilled' && Array.isArray(imageRes.value.items) ? imageRes.value.items : [];
      assetAllItems = [...videos, ...images].sort((a, b) => Number(b.mtime || 0) - Number(a.mtime || 0));
      const validKeys = new Set(assetAllItems.map(assetKey));
      [...selectedAssetKeys].forEach(key => { if (!validKeys.has(key)) selectedAssetKeys.delete(key); });
      refreshAssetView();
    } catch (err) {
      if (grid) grid.innerHTML = `<div class="tc-asset-empty">读取失败：${escapeHtml(err.message || err)}</div>`;
    } finally {
      assetLoading = false;
    }
  }

  function toggleAssetPanel(force) {
    const panel = $('#tcAssetPanel');
    const btn = document.querySelector('[data-toggle="assets"]');
    if (!panel) return;
    const open = typeof force === 'boolean' ? force : panel.hidden;
    panel.hidden = !open;
    btn?.classList.toggle('active', open);
    if (open) void loadAssets(true);
  }

  function setAssetCategory(category) {
    assetCategory = category;
    assetPage = 1;
    selectedAssetKeys.clear();
    refreshAssetView();
  }

  function toggleAssetSelectMode() {
    assetSelectMode = !assetSelectMode;
    if (!assetSelectMode) selectedAssetKeys.clear();
    updateAssetChrome();
    renderAssets();
  }

  function selectedAssetItems() {
    return assetAllItems.filter(item => selectedAssetKeys.has(assetKey(item)));
  }

  async function toggleAssetStar(item) {
    const next = !item.starred;
    item.starred = next;
    renderAssets();
    try {
      await apiJson('/api/gallery/star', {
        method: 'POST',
        body: JSON.stringify({ kind: item.kind || 'video', rel: item.rel, name: item.name, starred: next })
      });
    } catch (err) {
      item.starred = !next;
      renderAssets();
      toast(`收藏失败：${err.message || err}`, 'error');
    }
  }

  async function deleteSelectedAssets() {
    const items = selectedAssetItems();
    if (!items.length) return;
    if (!confirm(`确定永久删除选中的 ${items.length} 个本地素材文件？同名 meta 记录也会一起删除，且不可恢复。`)) return;

    const deleteBtn = $('#tcAssetDelete');
    if (deleteBtn) deleteBtn.disabled = true;
    const succeeded = [];
    const failed = [];
    for (const item of items) {
      try {
        const result = await apiJson('/api/gallery/delete', {
          method: 'POST',
          body: JSON.stringify({ kind: item.kind || 'video', rel: item.rel, name: item.name })
        });
        if (result && result.ok === false) throw new Error(result.detail || '接口返回失败');
        succeeded.push(item);
        selectedAssetKeys.delete(assetKey(item));
      } catch (err) {
        failed.push({ item, message: err.message || String(err) });
      }
    }

    const successKeys = new Set(succeeded.map(assetKey));
    if (successKeys.size) {
      assetAllItems = assetAllItems.filter(item => !successKeys.has(assetKey(item)));
      if (assetCategory === 'fav') assetPage = 1;
      refreshAssetView();
    }
    if (failed.length) {
      toast(`已删除 ${succeeded.length} 个，${failed.length} 个失败：${failed[0].item.name}（${failed[0].message}）`, 'error');
    } else {
      toast(`已永久删除 ${succeeded.length} 个素材`, 'success');
    }
    await loadAssets(true);
  }

  async function exportSelectedAssets() {
    const files = selectedAssetItems().map(item => ({
      kind: item.kind || 'video',
      rel: item.rel,
      name: item.name,
      path: item.path
    }));
    if (!files.length) return;
    const isSingle = files.length === 1;
    const extension = String(files[0].name || '').split('.').pop() || '';
    let destination = '';
    try {
      const chooseRes = await fetch('/canvas/choose-export-location', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(isSingle
          ? { mode: 'file', default_name: files[0].name, extension }
          : { mode: 'folder' })
      });
      const chooseData = await chooseRes.json().catch(() => ({}));
      if (!chooseRes.ok) throw new Error(chooseData.detail || `HTTP ${chooseRes.status}`);
      if (!chooseData.path) {
        toast('已取消导出', 'info');
        return;
      }
      destination = chooseData.path;
    } catch (err) {
      toast(`无法打开保存位置：${err.message || err}`, 'error');
      return;
    }
    try {
      const res = await fetch('/canvas/export-assets', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          files,
          destination,
          destination_type: isSingle ? 'file' : 'folder'
        })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || data.message || `HTTP ${res.status}`);
      if (isSingle) {
        toast(`已按原格式保存到：${data.path || destination}`, 'success');
      } else {
        toast(`已导出 ${data.count || files.length} 个原格式素材到：${data.folder || destination}`, 'success');
      }
    } catch (err) {
      toast(`导出失败：${err.message || err}`, 'error');
    }
  }

  async function stopTodayTasks() {
    if (!confirm('结束当前队列中的生成任务？排队任务会清空，正在生成的任务会被取消；已经完成的视频不会删除。')) return;
    let queue = null;
    try { queue = await apiJson('/api/queue'); } catch {}
    const tasks = collectQueueTasks(queue);
    let stopped = 0;
    for (const task of tasks) {
      try {
        await apiJson(`/api/queue/${encodeURIComponent(task.id)}`, { method: 'DELETE' });
        stopped++;
      } catch {
        try {
          await apiJson('/api/task/cancel', {
            method: 'POST',
            body: JSON.stringify({ task_id: task.id, id: task.id })
          });
          stopped++;
        } catch {}
      }
    }
    try { await apiJson('/api/queue/clear', { method: 'POST' }); } catch {}
    const n = getNode(playerNodeId);
    if (n && ['running', 'queued'].includes(n.data.status)) {
      stopPolling(n.id);
      n.data.status = 'canceled';
      n.data.error = '已手动结束当前队列任务';
      updateNodeStatus(n.id);
      replaceNode(n.id);
      showPlayerError(n, n.data.error);
    }
    toast(stopped ? `已结束 ${stopped} 个队列任务` : '当前没有可结束的排队/生成任务', stopped ? 'success' : '');
  }

  function onGroupLayerClick(e) {
    const ungroupBtn = e.target.closest('[data-group-ungroup]');
    if (ungroupBtn) {
      e.preventDefault();
      e.stopPropagation();
      ungroup(ungroupBtn.dataset.groupUngroup);
    }
  }

  function onGroupLayerChange(e) {
    const input = e.target.closest('[data-group-name]');
    if (input) renameGroup(input.dataset.groupName, input.value);
  }

  function buildDom() {
    canvas = document.createElement('div');
    canvas.id = 'telaCanvasOverlay';
    canvas.innerHTML = `
      <div class="tc-topbar">
        <div class="tc-logo"><span class="tc-mark">∞</span><span>Tela 无限画布</span></div>
        <span class="tc-beta-banner" title="实验性测试功能">实验性测试功能 (Beta) · 数据仅存本地，生产任务请以主工作台为准</span>
        <div class="tc-mode-switch" role="tablist" aria-label="画布模式">
          <button type="button" class="tc-mode-btn" data-canvas-mode="free">自由画布</button>
          <button type="button" class="tc-mode-btn" data-canvas-mode="config">配置中心</button>
        </div>
        <label class="tc-foolproof" id="tcFoolproofWrap" hidden><input type="checkbox" id="tcFoolproof" checked /> 防呆联动</label>
        <button class="tc-btn primary" id="tcConfigOpen" hidden>＋ 从配置中心建节点</button>
        <span class="tc-credit" title="版权署名">Tela无限画布由抖音@筑梦空间 开发，禁止商用或倒卖！</span>
        <div class="tc-top-actions">
          <button class="tc-btn" id="tcFit">适应画布</button>
          <button class="tc-btn" id="tcExport">导出</button>
          <button class="tc-btn" id="tcImport">导入</button>
          <button class="tc-btn danger" id="tcClear">清空</button>
          <button class="tc-btn" id="tcUpdateCheck" title="检查画布补丁更新"><span class="tc-update-dot" hidden>!</span><span>检查更新</span></button>
          <button class="tc-btn primary" id="tcClose">返回 Tela</button>
        </div>
      </div>
      <div class="tc-stage" id="tcStage">
        <div class="tc-grid"></div>
        <div class="tc-world" id="tcWorld">
          <div class="tc-groups" id="tcGroups"></div>
          <svg class="tc-edges" id="tcEdges" xmlns="http://www.w3.org/2000/svg"></svg>
        </div>
        <div class="tc-marquee" id="tcMarquee"></div>
      </div>
      <div class="tc-leftbar">
        <button class="tc-tool" data-add="text" data-tip="文本节点">T</button>
        <button class="tc-tool" data-add="script" data-tip="脚本分镜">剧</button>
        <button class="tc-tool" data-add="image" data-tip="图片生成">图</button>
        <button class="tc-tool" data-add="video" data-tip="视频生成">影</button>
        <button class="tc-tool" data-add="audio" data-tip="音频节点">音</button>
        <button class="tc-tool" data-add="asset" data-tip="角色/场景/素材">材</button>
        <button class="tc-tool" data-toggle="assets" data-tip="素材资产库">库</button>
      </div>
      <aside class="tc-asset-panel" id="tcAssetPanel" hidden>
        <div class="tc-asset-head">
          <b>素材资产库</b>
          <div class="tc-asset-head-actions">
            <button type="button" id="tcAssetSelect" class="tc-asset-select-btn">选择</button>
            <button type="button" id="tcAssetRefresh" title="刷新">↻</button>
            <button type="button" id="tcAssetClose" title="关闭">×</button>
          </div>
        </div>
        <div class="tc-asset-tabs">
          <button type="button" data-asset-cat="video" class="active">视频</button>
          <button type="button" data-asset-cat="image">图片</button>
          <button type="button" data-asset-cat="fav">仅看收藏</button>
        </div>
        <div class="tc-asset-bulkbar" id="tcAssetBulkBar" hidden>
          <span>已选 <b id="tcAssetSelectedCount">0</b></span>
          <button type="button" id="tcAssetDone">完成</button>
          <button type="button" id="tcAssetExport" class="primary" disabled>导出</button>
          <button type="button" id="tcAssetDelete" class="danger" disabled>删除</button>
        </div>
        <div class="tc-asset-grid" id="tcAssetGrid"></div>
        <div class="tc-asset-pager">
          <button type="button" class="tc-btn" id="tcAssetPrev">上一页</button>
          <span id="tcAssetPageInfo">1 / 1</span>
          <button type="button" class="tc-btn" id="tcAssetNext">下一页</button>
        </div>
      </aside>
      <div class="tc-zoombar">
        <button class="tc-btn" id="tcZoomOut">−</button>
        <button class="tc-btn" id="tcZoomReset">100%</button>
        <button class="tc-btn" id="tcZoomIn">＋</button>
      </div>
      <div class="tc-selection-bar" id="tcSelectionBar">
        <span>已选 <b data-selection-count>0</b> 个节点</span>
        <button type="button" class="tc-btn primary" id="tcAlignGroup">对齐节点并建组</button>
        <button type="button" class="tc-btn" id="tcCreateGroup">仅建分组</button>
        <button type="button" class="tc-btn danger" id="tcDeleteSelected">删除</button>
        <button type="button" class="tc-btn" id="tcClearSelection">取消选择</button>
      </div>
      <div class="tc-hint">左键空白拖框多选 · 中键空白拖动平移 · Ctrl/单击加选 · 双击节点标题重命名 · 素材节点按住左键或中键拖动 · Alt+拖动节点复制 · 拖动右侧圆点连线 · 滚轮缩放 · Ctrl+Z 撤销 · Delete 删除</div>
      <div class="tc-watermark">Tela无限画布由抖音@筑梦空间 开发，禁止商用或倒卖！</div>
      <div class="tc-update-mask" id="tcUpdateModal" hidden>
        <div class="tc-update-dialog" role="dialog" aria-modal="true" aria-label="画布补丁更新">
          <div class="tc-update-h">
            <div><b>画布补丁更新</b><span class="sub">仅检查本画布补丁，不替换 Tela Studio 本体</span></div>
            <button type="button" class="tc-btn" id="tcUpdateClose" title="关闭">×</button>
          </div>
          <div class="tc-update-b">
            <div class="tc-update-card">
              <div class="tc-update-row">
                <div class="tc-update-title"><strong>Tela 画布补丁</strong><span class="tc-update-badge" id="tcUpdateBadge">尚未检查</span></div>
                <button type="button" class="tc-btn" id="tcUpdateRefresh">立即检查</button>
              </div>
              <div class="tc-update-versions">
                <span>当前版本 <code id="tcUpdateCurrent">v${PATCH_CURRENT_VERSION}</code></span>
                <span>最新版本 <code id="tcUpdateLatest">--</code></span>
                <span class="sub" id="tcUpdateTime"></span>
              </div>
              <div class="sub" id="tcUpdateSummary">打开画布后会自动检查补丁版本。</div>
              <div id="tcUpdateNotesWrap" hidden>
                <div class="lbl"><span>版本更新日志</span></div>
                <pre class="tc-update-notes" id="tcUpdateNotes"></pre>
              </div>
              <div class="tc-update-actions">
                <button type="button" class="tc-btn primary" id="tcUpdateApply" hidden>下载并安装补丁</button>
                <a class="tc-btn" id="tcUpdateRelease" href="${PATCH_REPO_URL}" target="_blank" rel="noopener">前往补丁仓库 ↗</a>
              </div>
              <div id="tcUpdateProgressWrap" hidden>
                <div class="tc-update-progress-head"><span id="tcUpdateProgressMsg">准备安装…</span><span id="tcUpdateProgressText">0%</span></div>
                <div class="tc-update-progress-track"><div class="tc-update-progress-bar" id="tcUpdateProgressBar" style="width:0%"></div></div>
              </div>
              <div id="tcUpdateBackupsWrap" hidden>
                <div class="lbl"><span>本地旧版备份（一键回滚）</span></div>
                <div class="tc-update-backups" id="tcUpdateBackupsList"></div>
              </div>
              <div class="sub tc-update-safe">安装前会校验 SHA-256 与文件路径白名单，自动备份当前画布文件；失败或异常时可从备份回滚。</div>
            </div>
          </div>
        </div>
      </div>
      <div class="tc-config-mask" id="tcConfigModal" hidden>
        <div class="tc-config-dialog" role="dialog" aria-modal="true" aria-label="画布配置中心">
          <div class="tc-config-head">
            <div><b>配置中心</b><span class="sub">名称、参数、LoRA、双采与二采方案同步自 Tela Studio 工作台</span></div>
            <button type="button" class="tc-btn" id="tcConfigClose" title="关闭">×</button>
          </div>
          <div class="tc-config-tools">
            <input class="tc-input" id="tcConfigSearch" placeholder="搜索预设名称、用途或 LoRA…" />
            <button type="button" class="tc-btn tc-config-import-btn" id="tcConfigImport">导入 JSON</button>
            <input type="file" id="tcConfigImportFile" accept="application/json,.json" hidden />
            <div class="tc-config-tabs" id="tcConfigTabs">
              <button type="button" class="active" data-config-filter="all">全部</button>
              <button type="button" data-config-filter="video">视频</button>
              <button type="button" data-config-filter="image">生图</button>
              <button type="button" data-config-filter="swap">换人</button>
            </div>
          </div>
          <div class="tc-config-tip">选择预设后会自动建立提示词、素材/首尾帧/音频和生成节点并连线；防呆开启时仅可调整比例、MP、时长、数量、种子、种子模式，以及素材、提示词和输入连线，其余参数保持锁定。</div>
          <div class="tc-config-grid" id="tcConfigGrid"></div>
          <div class="tc-config-empty" id="tcConfigEmpty" hidden>没有匹配的工作台预设。</div>
        </div>
      </div>
      <div class="tc-menu" id="tcMenu">
        <div class="tc-menu-title">添加节点</div>
        ${Object.keys(TYPE_META).filter(k => k !== 'continuation').map(k => `<button class="tc-menu-item" data-menu-add="${k}"><span class="ic">${TYPE_META[k].icon}</span>${TYPE_META[k].label}</button>`).join('')}
      </div>
      <div class="tc-toast-wrap" id="tcToasts"></div>
      <div class="tc-player" id="tcPlayer" hidden>
        <div class="tc-player-head" id="tcPlayerHead">
          <div class="tc-player-title"><span class="tc-player-dot"></span><b id="tcPlayerTitle">生成舞台</b><span id="tcPlayerState">就绪</span></div>
          <div class="tc-player-head-actions">
            <button type="button" id="tcPlayerStopToday" class="tc-player-stop" title="取消当前生成并清空排队任务">结束今日任务</button>
            <button type="button" id="tcPlayerRefresh" title="重新核对任务状态">↻</button>
            <button type="button" id="tcPlayerFull" title="全屏">⛶</button>
            <button type="button" id="tcPlayerClose" title="关闭舞台">×</button>
          </div>
        </div>
        <div class="tc-player-screen" id="tcPlayerScreen">
          <div class="tc-player-bg" id="tcPlayerBg"></div>
          <div class="tc-player-loading" id="tcPlayerLoading">
            <div class="tc-player-spinner"></div>
            <div class="tc-player-loading-title" id="tcPlayerLoadingTitle">生成中</div>
            <div class="tc-player-timer" id="tcPlayerTimer">00:00</div>
            <div class="tc-player-progress" id="tcPlayerProgress"></div>
            <div class="tc-player-progress-track" id="tcPlayerProgressTrack"><i id="tcPlayerProgressBar"></i></div>
            <div class="tc-player-preview-note" id="tcPlayerPreviewNote">Tela 当前不提供渲染中的解码帧；下方是实时阶段/HUD，成片完成后自动显示。</div>
            <pre class="tc-player-hud" id="tcPlayerHud" hidden></pre>
          </div>
          <video class="tc-player-video" id="tcPlayerVideo" playsinline preload="metadata"></video>
          <img class="tc-player-image" id="tcPlayerImage" alt="生成结果" />
          <div class="tc-player-error" id="tcPlayerError" hidden></div>
        </div>
        <div class="tc-player-controls" id="tcPlayerControls" hidden>
          <button type="button" class="tc-player-play" id="tcPlayerPlay" title="播放/暂停">▶</button>
          <span class="tc-player-time" id="tcPlayerCur">00:00</span>
          <input class="tc-player-seek" id="tcPlayerSeek" type="range" min="0" max="1000" value="0" step="1" aria-label="播放进度" />
          <span class="tc-player-time" id="tcPlayerDur">00:00</span>
          <button type="button" class="tc-player-fs" id="tcPlayerFs">全屏</button>
        </div>
        <div class="tc-player-meta" id="tcPlayerMeta"></div>
        <div class="tc-player-resize nw" data-corner="nw"></div>
        <div class="tc-player-resize ne" data-corner="ne"></div>
        <div class="tc-player-resize sw" data-corner="sw"></div>
        <div class="tc-player-resize se" data-corner="se"></div>
      </div>
      <input type="file" id="tcImportFile" accept="application/json,.json" hidden />
    `;
    document.body.appendChild(canvas);
    stage = $('#tcStage', canvas);
    world = $('#tcWorld', canvas);
    edgeSvg = $('#tcEdges', canvas);
    marqueeEl = $('#tcMarquee', canvas);
    menu = $('#tcMenu', canvas);
    toastWrap = $('#tcToasts', canvas);
    playerEl = $('#tcPlayer', canvas);
    initPlayerEvents();

    $('#tcClose', canvas).addEventListener('click', closeCanvas);
    $('#tcDeleteSelected', canvas).addEventListener('click', () => {
      const ids = selectedNodeIds();
      if (ids.length && confirm(`确定删除选中的 ${ids.length} 个节点？相关连线也会一并移除。`)) deleteNodes(ids);
    });
    $('#tcCreateGroup', canvas).addEventListener('click', () => createGroupFromSelection());
    $('#tcAlignGroup', canvas).addEventListener('click', alignAndGroupSelection);
    $('#tcClearSelection', canvas).addEventListener('click', () => selectNodes([], null));
    document.querySelector('[data-toggle="assets"]', canvas)?.addEventListener('click', () => toggleAssetPanel());
    $('#tcAssetClose', canvas).addEventListener('click', () => toggleAssetPanel(false));
    $('#tcAssetRefresh', canvas).addEventListener('click', () => loadAssets(true));
    $('#tcAssetSelect', canvas).addEventListener('click', toggleAssetSelectMode);
    $('#tcAssetDone', canvas).addEventListener('click', toggleAssetSelectMode);
    $('#tcAssetExport', canvas).addEventListener('click', exportSelectedAssets);
    $('#tcAssetDelete', canvas).addEventListener('click', deleteSelectedAssets);
    canvas.querySelectorAll('[data-asset-cat]').forEach(btn => {
      btn.addEventListener('click', () => setAssetCategory(btn.dataset.assetCat));
    });
    $('#tcAssetPrev', canvas).addEventListener('click', () => { assetPage = Math.max(1, assetPage - 1); renderAssets(); });
    $('#tcAssetNext', canvas).addEventListener('click', () => { assetPage = Math.min(assetTotalPages, assetPage + 1); renderAssets(); });
    $('#tcAssetGrid', canvas).addEventListener('click', e => {
      const badge = e.target.closest('.tc-asset-badge');
      const card = e.target.closest('.tc-asset-card');
      if (!card) return;
      const key = card.dataset.assetKey;
      const item = assetAllItems.find(x => assetKey(x) === key);
      if (badge) {
        e.stopPropagation();
        if (assetSelectMode) {
          if (selectedAssetKeys.has(key)) selectedAssetKeys.delete(key);
          else selectedAssetKeys.add(key);
          renderAssets();
        } else if (item) {
          void toggleAssetStar(item);
        }
        return;
      }
      if (assetSelectMode) {
        e.stopPropagation();
        if (selectedAssetKeys.has(key)) selectedAssetKeys.delete(key);
        else selectedAssetKeys.add(key);
        renderAssets();
        return;
      }
      if ((e.target.tagName === 'VIDEO' || e.target.tagName === 'IMG') && item?.url) {
        window.open(item.url, '_blank');
      }
    });
    $('#tcPlayerStopToday', canvas).addEventListener('click', stopTodayTasks);
    $('#tcFit', canvas).addEventListener('click', fitView);
    $('#tcZoomIn', canvas).addEventListener('click', () => zoomAt(1.15));
    $('#tcZoomOut', canvas).addEventListener('click', () => zoomAt(0.87));
    $('#tcZoomReset', canvas).addEventListener('click', () => { state.view.z = 1; applyView(); });
    $('#tcExport', canvas).addEventListener('click', exportCanvas);
    $('#tcImport', canvas).addEventListener('click', () => $('#tcImportFile', canvas).click());
    $('#tcImportFile', canvas).addEventListener('change', e => e.target.files[0] && importCanvas(e.target.files[0]));
    $('#tcClear', canvas).addEventListener('click', () => {
      if (!confirm('确定清空当前画布？建议先导出 JSON 备份。')) return;
      pushHistory();
      state.nodes = []; state.edges = []; state.groups = []; state.selectedId = null; state.selectedIds = []; state.selectedEdgeId = null;
      renderAll(); saveState();
    });
    $$('[data-canvas-mode]', canvas).forEach(btn => btn.addEventListener('click', () => setCanvasMode(btn.dataset.canvasMode)));
    $('#tcFoolproof', canvas)?.addEventListener('change', e => setFoolproof(e.target.checked));
    $('#tcConfigOpen', canvas)?.addEventListener('click', () => void openConfigCenter('config'));
    $('#tcConfigClose', canvas)?.addEventListener('click', cancelConfigCenter);
    $('#tcConfigModal', canvas)?.addEventListener('click', e => { if (e.target === $('#tcConfigModal', canvas)) cancelConfigCenter(); });
    $('#tcConfigImport', canvas)?.addEventListener('click', () => $('#tcConfigImportFile', canvas)?.click());
    $('#tcConfigImportFile', canvas)?.addEventListener('change', e => {
      const f = e.target.files?.[0];
      if (f) void importConfigJsonFile(f);
      e.target.value = '';
    });
    $('#tcConfigSearch', canvas)?.addEventListener('input', renderConfigCenter);
    $$('[data-config-filter]', canvas).forEach(btn => btn.addEventListener('click', () => {
      configTaskFilter = btn.dataset.configFilter || 'all';
      $$('[data-config-filter]', canvas).forEach(x => x.classList.toggle('active', x === btn));
      renderConfigCenter();
    }));
    $('#tcConfigGrid', canvas)?.addEventListener('click', e => {
      const modelBtn = e.target.closest('[data-config-models]');
      if (modelBtn) {
        e.preventDefault();
        e.stopPropagation();
        openTelaModelManager();
        return;
      }
      const card = e.target.closest('[data-config-use]');
      if (card) void createPresetGraph(card.dataset.configUse);
    });
    $('#tcConfigGrid', canvas)?.addEventListener('keydown', e => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const card = e.target.closest?.('[data-config-use]');
      if (card && e.target === card) {
        e.preventDefault();
        void createPresetGraph(card.dataset.configUse);
      }
    });
    $('#tcUpdateCheck', canvas).addEventListener('click', openPatchUpdateModal);
    $('#tcUpdateClose', canvas).addEventListener('click', closePatchUpdateModal);
    $('#tcUpdateRefresh', canvas).addEventListener('click', () => checkPatchUpdate({ silent: false }));
    $('#tcUpdateModal', canvas).addEventListener('click', e => { if (e.target === $('#tcUpdateModal', canvas)) closePatchUpdateModal(); });
    $('#tcUpdateApply', canvas).addEventListener('click', () => void installPatch());
    $('#tcUpdateBackupsList', canvas).addEventListener('click', e => {
      const btn = e.target.closest('[data-patch-rollback]');
      if (btn) void rollbackPatch(btn.dataset.patchRollback);
    });

    $$('[data-add]', canvas).forEach(b => b.addEventListener('click', () => {
      const r = stage.getBoundingClientRect();
      const p = screenToWorld(r.left + r.width / 2 + (Math.random() * 40 - 20), r.top + r.height / 2 + (Math.random() * 40 - 20));
      addNode(b.dataset.add, p.x - 150, p.y - 80);
    }));
    $$('[data-menu-add]', canvas).forEach(b => b.addEventListener('click', () => addFromMenu(b.dataset.menuAdd)));

    stage.addEventListener('pointerdown', onTitlePointerDownCapture, true);
    stage.addEventListener('pointerdown', onPointerDown);
    world.addEventListener('pointerdown', onGroupNamePointerDownCapture, true);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('pointercancel', onPointerUp);
    window.addEventListener('resize', scheduleEdges);
    stage.addEventListener('dragstart', e => e.preventDefault());
    const hasFiles = e => {
      const types = e?.dataTransfer?.types;
      return !!types && Array.from(types).includes('Files');
    };
    const clearFileDrag = () => {
      fileDragDepth = 0;
      stage?.classList.remove('file-drag');
    };
    window.addEventListener('dragenter', e => {
      if (!canvas?.classList.contains('open') || !hasFiles(e)) return;
      e.preventDefault();
      fileDragDepth += 1;
      stage?.classList.add('file-drag');
    }, true);
    window.addEventListener('dragover', e => {
      if (!canvas?.classList.contains('open') || !hasFiles(e)) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
      stage?.classList.add('file-drag');
    }, true);
    window.addEventListener('dragleave', e => {
      if (!canvas?.classList.contains('open')) return;
      if (!e.relatedTarget) clearFileDrag();
      else {
        fileDragDepth = Math.max(0, fileDragDepth - 1);
        if (!fileDragDepth) stage?.classList.remove('file-drag');
      }
    }, true);
    window.addEventListener('dragend', clearFileDrag, true);
    window.addEventListener('drop', e => {
      if (!canvas?.classList.contains('open')) return;
      if (!hasFiles(e) || !e.dataTransfer?.files?.length) return;
      e.preventDefault();
      e.stopPropagation();
      clearFileDrag();
      const files = Array.from(e.dataTransfer.files);
      importDroppedFiles(files, e.clientX, e.clientY);
    }, true);
    stage.addEventListener('dblclick', onDblClick);
    stage.addEventListener('wheel', e => {
      if (e.deltaY === 0) return;
      let el = e.target;
      while (el && el !== stage) {
        if (el.scrollHeight > el.clientHeight + 2) {
          const atTop = e.deltaY < 0 && el.scrollTop <= 0;
          const atBottom = e.deltaY > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 2;
          if (!atTop && !atBottom) return;
        }
        el = el.parentElement;
      }
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      zoomAt(factor, e.clientX, e.clientY);
    }, { passive: false });
    world.addEventListener('click', onGroupLayerClick);
    world.addEventListener('change', onGroupLayerChange);
    world.addEventListener('input', onGroupLayerChange);
    world.addEventListener('input', onInput);
    world.addEventListener('change', onChange);
    world.addEventListener('click', onClick);
    world.addEventListener('mousemove', e => {
      const video = e.target.closest('video[data-cont-video]');
      if (!video) return;
      const nodeEl = video.closest('.tc-node');
      const n = nodeEl ? getNode(nodeEl.dataset.nodeId) : null;
      if (!n || !n.data.pickingFrame) return;
      const dur = video.duration || 0;
      if (dur <= 0) return;
      const rect = video.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
      const t = ratio * dur;
      video.currentTime = t;
      const stage = video.closest('.tc-cont-stage');
      const fill = stage?.querySelector('.tc-cont-scrub-fill');
      const timeEl = stage?.querySelector('.tc-cont-scrub-time');
      if (fill) fill.style.width = (ratio * 100).toFixed(1) + '%';
      if (timeEl) timeEl.textContent = t.toFixed(2) + ' / ' + dur.toFixed(2) + 's';
    });
    world.addEventListener('click', e => {
      const video = e.target.closest('video[data-cont-video]');
      if (!video) return;
      const nodeEl = video.closest('.tc-node');
      const n = nodeEl ? getNode(nodeEl.dataset.nodeId) : null;
      if (n && n.data.pickingFrame) {
        e.preventDefault();
        void captureFrameFromContinuation(n, 'custom');
      }
    });
    world.addEventListener('keydown', e => {
      if (handlePromptMentionKeydown(e)) e.stopPropagation();
    });
    window.addEventListener('keydown', onKeyDown);
    canvas.addEventListener('focusin', e => {
      if (e.target.matches?.('input,textarea,select')) editHistoryPushed.delete(e.target);
    });
    canvas.addEventListener('focusout', e => {
      if (e.target.matches?.('input,textarea,select')) editHistoryPushed.delete(e.target);
    });
    canvas.addEventListener('click', e => { if (!e.target.closest('.tc-menu,.tc-tool')) hideMenu(); });
  }

  function zoomAt(factor, clientX, clientY) {
    const r = stage.getBoundingClientRect();
    const cx = clientX ? clientX - r.left : r.width / 2;
    const cy = clientY ? clientY - r.top : r.height / 2;
    const wx = (cx - state.view.x) / state.view.z;
    const wy = (cy - state.view.y) / state.view.z;
    state.view.z = clamp(state.view.z * factor, 0.25, 2.4);
    state.view.x = cx - wx * state.view.z;
    state.view.y = cy - wy * state.view.z;
    applyView();
  }

  async function resumeRunningNodes() {
    const pendingNodes = state.nodes.filter(
      n => n?.data && (n.data.status === 'running' || n.data.status === 'queued') && !pollTimers.has(n.id)
    );
    if (!pendingNodes.length) return;
    const queue = await apiJson('/api/queue').catch(() => null);
    for (const n of pendingNodes) {
      try {
        let item = n.data.taskId ? await fetchTaskById(n.data.taskId) : null;
        if (!item && n.data.taskId && queue) {
          if (queue.active?.id === n.data.taskId) item = { ...queue.active, status: 'running' };
          else {
            const pend = (queue.pending || []).find(x => x?.id === n.data.taskId);
            if (pend) item = { ...pend, status: 'queued' };
          }
        }
        if (!item) item = await recoverSubmittedTask(n, resolvePrompt(n), false, 1);
        if (item) {
          n.data.taskId = item.id || n.data.taskId;
          const st = String(item.status || '').toLowerCase();
          if (st === 'done') {
            applyTaskDone(n, item);
          } else if (['failed', 'error', 'canceled'].includes(st)) {
            applyTaskFailed(n, item);
          } else {
            n.data.status = st === 'queued' ? 'queued' : 'running';
            updateNodeStatus(n.id);
            if (n.data.taskId) pollTask(n.id, n.data.taskId);
          }
        } else {
          n.data.status = 'idle';
          updateNodeStatus(n.id);
          saveState();
        }
      } catch (e) {
        console.warn('resumeRunningNodes error', e);
      }
    }
  }

  function openCanvas() {
    if (!canvas) buildDom();
    loadState();
    undoStack = [];
    historyBatchDepth = 0;
    historyBatchSnapshot = '';
    historyEnabled = true;
    canvas.classList.add('open');
    applyCanvasModeUi();
    applyView();
    renderAll();
    requestAnimationFrame(() => { applyCanvasModeUi(); applyView(); fitView(); });
    document.getElementById('btnOpenCanvas')?.classList.add('active');
    void resumeRunningNodes();
    void checkPatchUpdate({ silent: true });
  }

  function closeCanvas() {
    historyEnabled = false;
    historyBatchDepth = 0;
    historyBatchSnapshot = '';
    canvas?.classList.remove('open');
    document.getElementById('btnOpenCanvas')?.classList.remove('active');
    saveState();
  }

  window.openTelaCanvas = openCanvas;
  window.closeTelaCanvas = closeCanvas;

  loadState();
})();
