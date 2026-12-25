/* ============================================================================
 * Tela Studio Shared Panels: Hardware/Model Selectors, Mode/Task/Rail/Accordions,
 * Batch Controls, Latent/Post Upscalers, ControlNet, Dials, Spark, Window & OOM
 * ========================================================================== */

import {
  state,
  store,
  DEFAULT_STEP,
} from '../core/store-schema.js';
import {
  esc,
  numOr,
  toast,
  registerActions,
  invokeAction,
  getActiveCanvasSize,
  syncLayoutStickyOffsets,
  releaseVideosIn,
} from '../core/binding-actions.js';
import { callApiJson } from '../core/api-stream.js';
import { openModal } from '../modals/system-modals.js';

function _spGetI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

function _spFillKeep(id, html, fallback, skipDisabled = false) {
  const el = document.getElementById(id);
  if (!el) return;
  const prev = el.value;
  el.innerHTML = html;
  const hasOpt = (val) => [...(el.options || [])].some(o => o.value === val && (!skipDisabled || !o.disabled));
  if (prev && hasOpt(prev)) el.value = prev;
  else if (fallback != null && hasOpt(fallback)) el.value = fallback;
  else if (skipDisabled) el.value = el.options?.[0]?.value || '';
  syncSearchSelect(el);
}

/* ================= SEARCHABLE LORA SELECT (.ss-*) ================= */

const LORA_SELECT_IDS = ['bSwapLora', 'bVidLora', 'bImgLora', 'pvLora', 'pvLora2', 'psLora', 'piLora'];
const _ssWrappers = new WeakMap();
let _ssDocClickBound = false;

export function syncSearchSelect(sel) {
  const el = typeof sel === 'string' ? document.getElementById(sel) : sel;
  if (!el) return;
  const ctx = _ssWrappers.get(el);
  if (ctx) ctx.sync(true);
}

export function syncAllSearchSelects() {
  LORA_SELECT_IDS.forEach(id => syncSearchSelect(id));
  if (typeof document !== 'undefined' && typeof document.querySelectorAll === 'function') {
    document.querySelectorAll('select[data-ss-enhanced="1"]').forEach(el => syncSearchSelect(el));
  }
}

function _ssCloseAll(exceptWrap = null) {
  if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return;
  document.querySelectorAll('.ss-wrap.open').forEach(w => {
    if (w !== exceptWrap) {
      w.classList.remove('open');
      w.querySelector('.ss-btn')?.setAttribute('aria-expanded', 'false');
    }
  });
}

export function enhanceSearchSelect(sel) {
  if (!sel || typeof document === 'undefined' || typeof document.createElement !== 'function' || !sel.parentNode) {
    return sel;
  }
  const existing = _ssWrappers.get(sel);
  if (existing) {
    existing.sync(true);
    return sel;
  }
  if (!_ssDocClickBound && typeof document.addEventListener === 'function') {
    _ssDocClickBound = true;
    document.addEventListener('click', (e) => {
      if (!e.target?.closest?.('.ss-wrap')) _ssCloseAll(null);
    });
  }

  const wrap = document.createElement('div');
  const isFlexChild = !!(
    (sel.style && sel.style.flex)
    || sel.classList?.contains?.('extra-lora-file-sel')
    || sel.classList?.contains?.('flex-fill-sel')
    || (sel.parentNode?.style?.display === 'flex')
  );
  wrap.className = isFlexChild ? 'ss-wrap ss-flex' : 'ss-wrap';
  if (isFlexChild && wrap.style) {
    wrap.style.flex = '1 1 0%';
    wrap.style.minWidth = '0';
    wrap.style.width = 'auto';
  }
  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);
  sel.classList.add('ss-native-hidden');
  sel.tabIndex = -1;
  sel.setAttribute('aria-hidden', 'true');
  if (sel.dataset) sel.dataset.ssEnhanced = '1';

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'ss-btn';
  btn.setAttribute('aria-haspopup', 'listbox');
  btn.setAttribute('aria-expanded', 'false');
  const btnTxt = document.createElement('span');
  btnTxt.className = 'ss-btn-txt';
  btnTxt.setAttribute('data-i18n-skip', '');
  const caret = document.createElement('span');
  caret.className = 'ss-btn-caret';
  caret.setAttribute('data-i18n-skip', '');
  caret.textContent = '▾';
  btn.appendChild(btnTxt);
  btn.appendChild(caret);

  const menu = document.createElement('div');
  menu.className = 'ss-menu';
  menu.setAttribute('role', 'listbox');

  const search = document.createElement('input');
  search.type = 'text';
  search.className = 'ss-search';
  search.placeholder = '搜索...';
  search.autocomplete = 'off';

  const list = document.createElement('div');
  list.className = 'ss-list';

  menu.appendChild(search);
  menu.appendChild(list);
  wrap.appendChild(btn);
  wrap.appendChild(menu);

  let enabledOpts = [];
  let kbIdx = -1;

  const updateKbHighlight = () => {
    enabledOpts.forEach((b, idx) => b.classList.toggle('kb', idx === kbIdx));
    const cur = kbIdx >= 0 ? enabledOpts[kbIdx] : null;
    if (!cur) return;
    if (typeof cur.offsetTop === 'number' && typeof list.clientHeight === 'number' && list.clientHeight > 0) {
      const top = cur.offsetTop;
      const bottom = top + (cur.offsetHeight || 32);
      if (top < list.scrollTop) list.scrollTop = top;
      else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
    } else if (typeof cur.scrollIntoView === 'function') {
      cur.scrollIntoView({ block: 'nearest' });
    }
  };

  const syncLabel = () => {
    const opts = [...(sel.options || [])];
    const active = sel.selectedOptions?.[0] || opts.find(o => o.value === sel.value) || opts[0];
    btnTxt.textContent = active ? active.textContent : (sel.value || '');
    btn.title = btnTxt.textContent;
    btn.disabled = !!sel.disabled;
    list.querySelectorAll('.ss-opt').forEach(b => {
      b.classList.toggle('sel', b.dataset.val === sel.value);
    });
  };

  const chooseOption = (val) => {
    sel.value = val;
    try {
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    } catch {}
    syncLabel();
    wrap.classList.remove('open');
    btn.setAttribute('aria-expanded', 'false');
    btn.focus();
  };

  const buildList = (query = '') => {
    const terms = String(query || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
    list.innerHTML = '';
    enabledOpts = [];

    const makeOptBtn = (opt) => {
      const ob = document.createElement('button');
      ob.type = 'button';
      ob.className = 'ss-opt';
      if (opt.value === sel.value) ob.classList.add('sel');
      ob.disabled = !!opt.disabled;
      ob.dataset.val = opt.value;
      ob.setAttribute('role', 'option');
      ob.setAttribute('data-i18n-skip', '');
      ob.textContent = opt.textContent;
      ob.title = opt.textContent;
      if (!ob.disabled) {
        ob.addEventListener('click', () => chooseOption(opt.value));
        enabledOpts.push(ob);
      }
      return ob;
    };

    const matchesTerms = (opt, grpLabel = '') => {
      if (!terms.length) return true;
      const hay = `${opt.textContent || ''} ${opt.value || ''} ${grpLabel || ''}`.toLowerCase();
      return terms.every(t => hay.includes(t));
    };

    const children = [...(sel.children || [])];
    if (children.length) {
      children.forEach(ch => {
        if (ch.tagName === 'OPTGROUP') {
          const grpLabel = ch.label || '';
          const matched = [...(ch.children || [])].filter(o => o.tagName === 'OPTION' && matchesTerms(o, grpLabel));
          if (matched.length) {
            const grpEl = document.createElement('div');
            grpEl.className = 'ss-grp';
            grpEl.setAttribute('data-i18n-skip', '');
            grpEl.textContent = grpLabel;
            list.appendChild(grpEl);
            matched.forEach(o => list.appendChild(makeOptBtn(o)));
          }
        } else if (ch.tagName === 'OPTION' && matchesTerms(ch, '')) {
          list.appendChild(makeOptBtn(ch));
        }
      });
    } else {
      [...(sel.options || [])].filter(o => matchesTerms(o, '')).forEach(o => list.appendChild(makeOptBtn(o)));
    }

    if (!list.children.length) {
      const empty = document.createElement('div');
      empty.className = 'ss-empty';
      empty.textContent = '无匹配项';
      list.appendChild(empty);
      kbIdx = -1;
      return;
    }

    const selIdx = enabledOpts.findIndex(b => b.classList.contains('sel'));
    kbIdx = selIdx >= 0 ? selIdx : (enabledOpts.length ? 0 : -1);
    updateKbHighlight();
  };

  const openMenu = () => {
    if (sel.disabled) return;
    _ssCloseAll(wrap);
    menu.classList.remove('ss-align-right', 'ss-align-top');
    if (menu.style) menu.style.maxWidth = '';
    if (list.style) list.style.maxHeight = '';
    wrap.classList.add('open');
    btn.setAttribute('aria-expanded', 'true');
    search.value = '';
    buildList('');
    if (typeof window !== 'undefined' && typeof menu.getBoundingClientRect === 'function') {
      const rect = menu.getBoundingClientRect();
      const winW = Number(window.innerWidth) || 0;
      const winH = Number(window.innerHeight) || 0;
      const btnRect = typeof btn.getBoundingClientRect === 'function' ? btn.getBoundingClientRect() : null;
      if (rect && winW > 0) {
        if (rect.right > winW - 12) {
          menu.classList.add('ss-align-right');
          if (btnRect && btnRect.right > 80 && menu.style) {
            menu.style.maxWidth = `${Math.max(200, Math.min(520, Math.floor(btnRect.right - 16)))}px`;
          }
        } else if (btnRect && btnRect.left >= 0 && menu.style) {
          menu.style.maxWidth = `${Math.max(200, Math.min(520, Math.floor(winW - btnRect.left - 16)))}px`;
        }
      }
      if (rect && winH > 0) {
        const anchorTop = btnRect && Number.isFinite(btnRect.top) ? btnRect.top : rect.top - 40;
        const anchorBottom = btnRect && Number.isFinite(btnRect.bottom) ? btnRect.bottom : rect.top - 4;
        const spaceBelow = winH - anchorBottom - 12;
        const spaceAbove = anchorTop - 12;
        const alignTop = rect.bottom > winH - 12 && spaceBelow < 240 && spaceAbove > spaceBelow;
        if (alignTop) menu.classList.add('ss-align-top');
        const availV = alignTop ? spaceAbove : spaceBelow;
        if (availV > 0 && availV < 376 && list.style) {
          list.style.maxHeight = `${Math.max(120, Math.min(320, Math.floor(availV - 54)))}px`;
        }
      }
    }
    const focusSearch = () => {
      try { search.focus({ preventScroll: true }); } catch { search.focus(); }
    };
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(focusSearch);
    else focusSearch();
  };

  const closeMenu = (refocus = false) => {
    wrap.classList.remove('open');
    btn.setAttribute('aria-expanded', 'false');
    if (refocus) btn.focus();
  };

  btn.addEventListener('click', (e) => {
    e.stopPropagation?.();
    if (wrap.classList.contains('open')) closeMenu(false);
    else openMenu();
  });

  btn.addEventListener('keydown', (e) => {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) {
      e.preventDefault();
      openMenu();
    }
  });

  search.addEventListener('input', () => {
    buildList(search.value);
  });

  search.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (enabledOpts.length) {
        kbIdx = (kbIdx + 1) % enabledOpts.length;
        updateKbHighlight();
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (enabledOpts.length) {
        kbIdx = (kbIdx - 1 + enabledOpts.length) % enabledOpts.length;
        updateKbHighlight();
      }
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const target = enabledOpts[kbIdx] || enabledOpts[0];
      if (target) chooseOption(target.dataset.val);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      closeMenu(true);
    }
  });

  sel.addEventListener('change', () => syncLabel());

  if (typeof HTMLSelectElement !== 'undefined' && sel instanceof HTMLSelectElement) {
    const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
    if (desc?.get && desc?.set) {
      try {
        Object.defineProperty(sel, 'value', {
          configurable: true,
          get() { return desc.get.call(this); },
          set(v) {
            desc.set.call(this, v);
            syncLabel();
          },
        });
      } catch {}
    }
  }

  let obs = null;
  if (typeof MutationObserver === 'function') {
    obs = new MutationObserver(() => {
      syncLabel();
      if (wrap.classList.contains('open')) buildList(search.value);
    });
    try {
      obs.observe(sel, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['disabled', 'label'] });
    } catch {}
  }

  const ctx = {
    wrap,
    sync: (rebuild = false) => {
      syncLabel();
      if (rebuild && wrap.classList.contains('open')) buildList(search.value);
    },
  };
  _ssWrappers.set(sel, ctx);
  syncLabel();
  return sel;
}

export function initSearchableLoraSelects() {
  LORA_SELECT_IDS.forEach(id => {
    const el = document.getElementById(id);
    if (el) enhanceSearchSelect(el);
  });
}

/* ================= HARDWARE CHIP & MODEL/LORA/REFMOD SELECTORS ================= */

export function renderTopHardware() {
  const doc = appStatus?.env?.doctor || {};
  const env = appStatus?.env || {};
  const models = appStatus?.models || {};
  const dot = document.getElementById('topDot');
  const txt = document.getElementById('topGpuTxt');
  const bT = document.getElementById('bMatchTitle');
  const bS = document.getElementById('bMatchSub');
  const hwBanner = document.getElementById('hwUnsupportedBanner');
  const hwBannerTxt = document.getElementById('hwUnsupportedTxt');

  const vram = doc.vram_total_gb || 0;
  const gpu = doc.gpu_name || '未检测到 GPU';
  const cc = doc.gpu_cc || 0;
  const gpus = env.gpus || [];
  const activeDev = Number(env.active_gpu_device ?? doc.gpu_device ?? 0);
  const cudaVis = env.cuda_visible_devices || '';
  const gpuPrefix = gpus.length > 1 ? `GPU #${activeDev} · ` : '';
  const cudaTag = cudaVis ? ` · CVD=${cudaVis}` : '';
  const commitAvail = env.commit_avail_gb || 0;
  const telaVer = doc.tela_version ? ` · tela ${doc.tela_version}` : '';

  if (!doc.cc_supported) {
    dot.className = 'dot err';
    txt.textContent = `${gpuPrefix}${gpu} (sm_${cc})${cudaTag} · 架构不支持`;
    bT.textContent = `${gpuPrefix}显卡架构暂不支持 (sm_${cc})`;
    bS.textContent = '官方 Tela 预编译包需 RTX 30/40/50 系 (sm_86+)，Turing sm_75 需自编译 v0.5.20+';
    if (hwBanner) hwBanner.classList.remove('hidden');
    if (hwBannerTxt) {
      hwBannerTxt.textContent = cc > 0 && cc < 75
        ? `检测到显卡 ${gpu} (sm_${cc})：GTX 10 系 (Pascal sm_61) 及更早架构不受官方 Tela 预编译内核支持（官方二进制仅支持 RTX 30/40/50 sm_86+；RTX 20 sm_75 需自编译 v0.5.20+）。`
        : `检测到显卡 ${gpu} (sm_${cc}) 暂不受当前 Tela 内核支持。`;
    }
    return;
  }
  if (hwBanner) hwBanner.classList.add('hidden');
  const isTuring = cc >= 75 && cc < 86;
  const envOk = env.cublas_ok && env.ffmpeg_ok && env.driver?.driver_ok !== false;
  const anyReady = models.ready_for_swap || models.ready_for_video || models.ready_for_image || models.ready_for_upscale;

  if (!envOk) {
    dot.className = 'dot warn';
    txt.textContent = `${gpuPrefix}${gpu} (${vram}G)${telaVer}${cudaTag} · 需补齐运行库`;
  } else if (isTuring) {
    dot.className = 'dot warn';
    txt.textContent = `${gpuPrefix}${gpu} (sm_${cc} Turing · ${vram}G)${telaVer}${cudaTag} · 需自编译内核`;
  } else if (!anyReady) {
    dot.className = 'dot warn';
    txt.textContent = `${gpuPrefix}${gpu} (${vram}G)${telaVer}${cudaTag} · 待配置模型`;
  } else {
    dot.className = 'dot';
    txt.textContent = `${gpuPrefix}${gpu} (${vram}G)${telaVer}${cudaTag} · 提交 ${commitAvail}G`;
  }

  const installed = (models.catalog || []).filter(item => item.installed).length;
  bT.textContent = `已安装 ${installed} 项模型 · ${gpuPrefix}${gpu} (${vram}G)`;
  bS.textContent = isTuring
    ? 'Turing (sm_75) 兼容 v0.5.20+，请确保使用包含 sm_75 算子的自编译 tela.exe（官方发布包仅含 sm_86/89/120）'
    : (installed
        ? `已发现 ${models.available_dit?.length || 0} 个主模型 · 当前模式能否运行见「开始」按钮上方`
        : '点击右侧「选 / 下模型」关联 ComfyUI 目录或一键下载组合');
}

export function inferLoraFamilyJs(name) {
  const low = String(name || '').trim().toLowerCase();
  if (!low || low === 'none' || low === 'auto') return low || 'none';
  if (low.includes('codecopsd')) return 'codecopsd';
  if (low.includes('dwd') || low.includes('pi_h3')) return 'dwd';
  if (low.includes('anyflow')) return 'anyflow2';
  if (low.includes('dmad')) return low.includes('4step') ? 'dmad_4step' : 'dmad_8step';
  if (low.includes('pika')) return low.includes('8step') ? 'pika_8step' : 'pika';
  if (low.includes('fl2v_turbo_8step') || low.includes('ref2v_turbo_8step') || low.includes('turbo_4step') || low.includes('lightx2v')) return 'lightx2v';
  return 'style';
}

export function inferCkptPrecisionJs(name) {
  const low = String(name || '').toLowerCase();
  if (low.includes('nvfp4')) return 'nvfp4';
  if (low.includes('int4') || low.includes('w4a4') || low.includes('w4a8')) return 'int4';
  if (low.includes('bf16')) return 'bf16';
  return 'int8';
}

export function inferVideoTargetRoleJs() {
  const ckpt = document.getElementById('pvCkpt')?.value || 'auto';
  if (ckpt && ckpt !== 'auto') {
    const low = ckpt.toLowerCase();
    if (low.includes('ref2v') || low.includes('singularity') || low.includes('omniref') || low.includes('fasth3')) return 'ref2va';
    return 'fl2va';
  }
  const sub = state.video.submode || 'standard';
  if (sub === 'multiref' || sub === 'inpaint') return 'ref2va';
  if (sub === 'shots') {
    const hasShotRawRefs = (state.video.shotsRefs || []).length > 0
      || (state.video.shots || []).some(s => s && ((Array.isArray(s.ref) && s.ref.length > 0) || (typeof s.ref === 'string' && s.ref.trim())));
    if (state.video.shotsMode === 'refmod' || hasShotRawRefs) return 'ref2va';
    return 'fl2va';
  }
  if (sub === 'extend') return (state.video.refmods || []).length > 0 ? 'ref2va' : 'fl2va';
  if (sub === 'dub') return 'any';
  const hasStdRef = !!(state.video.singlePath || state.video.refmods.length);
  return (sub === 'fl2va' || !hasStdRef) ? 'fl2va' : 'ref2va';
}

export function buildGroupedLoraHtml(loras, wantRole, allowAuto, isNativeImage = false) {
  const clean = (loras || []).filter(l => l.role !== 'codecopsd' && l.role !== 'dwd_adapter' && !String(l.filename || '').toLowerCase().includes('codecopsd') && !String(l.filename || '').toLowerCase().includes('dwd'));
  let html = (allowAuto ? `<option value="auto">自动匹配推荐 LoRA</option>` : '') +
             `<option value="none">不使用 LoRA（原生去噪）</option>`;
  const good = [], bad = [];
  for (const l of clean) {
    const fam = inferLoraFamilyJs(l.filename);
    if (isNativeImage) {
      if (fam === 'style') good.push(l);
      else bad.push(l);
    } else if (!wantRole || wantRole === 'any' || l.role === wantRole || l.role === 'any' || fam === 'style') {
      good.push(l);
    } else {
      bad.push(l);
    }
  }
  if (good.length) {
    html += `<optgroup label="✓ 匹配当前底座">` +
      good.map(l => `<option value="${esc(l.filename)}" data-i18n-skip>${esc(l.filename)} (${l.size_gb}G)</option>`).join('') +
      `</optgroup>`;
  }
  if (bad.length) {
    const grpLbl = isNativeImage ? '⚠ 视频加速 LoRA（原生生图不适用）' : `⚠ 跨线 LoRA（非 ${String(wantRole).toUpperCase()}）`;
    html += `<optgroup label="${esc(grpLbl)}">` +
      bad.map(l => `<option value="${esc(l.filename)}"${expertOverride ? '' : ' disabled'} data-i18n-skip>${esc(l.filename)} (${l.size_gb}G)</option>`).join('') +
      `</optgroup>`;
  }
  return html;
}

export function _isTaomateLu(uOrVal) {
  if (uOrVal && typeof uOrVal === 'object') {
    if (String(uOrVal.variant || '').toLowerCase() === 'taomate_refvsr') return true;
    uOrVal = uOrVal.filename || '';
  }
  const low = String(uOrVal || '').toLowerCase();
  const base = low.split(/[\\/]/).pop() || '';
  return low.includes('taomate') || low.includes('refvsr') || base === 'upsampler.safetensors';
}

export function populateModelSelectors() {
  const m = appStatus?.models || {};
  const dits = m.available_dit || [];
  const videoDits = dits.filter(d => d.role !== 'image' && d.role !== 'remake_swap' && d.role !== 'remake_edit');
  const swapDits = dits.filter(d => d.role !== 'image');
  const imgDits = dits.filter(d => d.role !== 'remake_swap' && d.role !== 'remake_edit');
  const loras = m.available_loras || [];
  const tes = m.available_text_encoders || [];
  const vaes = m.available_image_vaes || [];
  const dwds = m.available_dwd_adapters || [];

  const optDit = (list, autoLabel) =>
    `<option value="auto">${esc(autoLabel)}</option>` +
    list.map(d => `<option value="${esc(d.filename)}" data-i18n-skip>${esc(d.filename)} (${d.precision.toUpperCase()} · ${d.size_gb}G)</option>`).join('');

  // L1 hard rule: Video & Image exclude Viggle Remake checkpoints; Video & Swap exclude image-only checkpoints
  _spFillKeep('pvCkpt', optDit(videoDits, '自动选择最佳视频底座'), 'auto');
  _spFillKeep('psCkpt', optDit(swapDits, '自动匹配当前换人/编辑底座'), 'auto');
  _spFillKeep('piCkpt', optDit(imgDits, '自动（默认优先 H3-Image，未装时自动降级视频底座）'), 'auto');

  const teHtml = `<option value="">默认 Qwen3-VL 32B INT8</option>` +
    tes.map(t => `<option value="${esc(t.filename)}">${esc(t.label)} (${t.size_gb}G)</option>`).join('');
  ['pvTextEnc', 'psTextEnc', 'piTextEnc'].forEach(id => _spFillKeep(id, teHtml, ''));

  const vaeHtml = `<option value="auto">自动（优先 Ostris 2D 去网格）</option>` +
    vaes.map(v => `<option value="${esc(v.filename)}">${esc(v.label)}</option>`).join('') +
    `<option value="off">关闭（回退 3D Video VAE）</option>`;
  _spFillKeep('piImgVae', vaeHtml, 'auto');

  const dwdHtml = `<option value="">不使用 DWD</option>` +
    dwds.map(d => `<option value="${esc(d.filename)}" data-i18n-skip>${esc(d.filename)}</option>`).join('');
  _spFillKeep('pvDwd', dwdHtml, '');

  const cleanLoras = loras.filter(l => l.role !== 'codecopsd' && l.role !== 'dwd_adapter');
  _spFillKeep('pvLora2', `<option value="">无副 LoRA</option>` + cleanLoras.map(l => `<option value="${esc(l.filename)}" data-i18n-skip>${esc(l.filename)}</option>`).join(''), '');
  ['video', 'swap', 'image'].forEach(k => renderExtraLoras(k));

  const lus = m.available_latent_upscalers || [];
  const has3d = lus.some(u => u.variant === '3d_conv_v1' || (!_isTaomateLu(u) && !String(u.filename || '').toLowerCase().includes('lms')));
  const hasLms = lus.some(u => u.variant === 'lms_v01' || (!_isTaomateLu(u) && String(u.filename || '').toLowerCase().includes('lms')));
  const extraLus = lus.filter(u => {
    const fn = String(u.filename || '').toLowerCase();
    return fn !== 'minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors'
      && fn !== 'minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors'
      && fn !== 'h3_upscaler_lms_v0.1.safetensors'
      && fn !== 'h3_upscaler_lms_v0.1_fp32.safetensors';
  });
  const luExtraOpts = extraLus.map(u => {
    const lbl = _isTaomateLu(u) ? `TaoMate-RefVSR 2K · ${u.filename}` : u.filename;
    return `<option value="${esc(u.filename)}" data-i18n-skip>${esc(lbl)}${u.size_gb != null ? ` (${u.size_gb}G)` : ''}</option>`;
  }).join('');
  const luHtml = `<option value="off">关闭</option><option value="auto">自动选择已装二采模型</option>`
    + `<option value="3d_conv_v1">H3 3D-Conv v1 · 自然通用${has3d ? ' · 已就绪' : ' (未下载)'}</option>`
    + `<option value="lms_v01">H3 LMS v0.1 · 锐度增强${hasLms ? ' · 已就绪' : ' (未下载)'}</option>${luExtraOpts}`;
  _spFillKeep('pvLatentUpscaler', luHtml, state.video.latentUpscaler || 'off');
  _spFillKeep('psLatentUpscaler', luHtml, state.swap.latentUpscaler || 'off');

  const bLuHtml = `<option value="off">关闭（标准单段直出）</option>`
    + `<option value="3d_conv_v1">H3 3D-Conv v1 · 2× 潜空间二采（自然通用）${has3d ? ' · 已就绪' : ' (未下载)'}</option>`
    + `<option value="lms_v01">H3 LMS v0.1 · 2× 潜空间二采（锐度增强）${hasLms ? ' · 已就绪' : ' (未下载)'}</option>${luExtraOpts}`;
  _spFillKeep('bVidLatentUpscaler', bLuHtml, state.video.latentUpscaler || 'off');
  _spFillKeep('bSwapLatentUpscaler', bLuHtml, state.swap.latentUpscaler || 'off');

  const cns = m.available_controlnets || [];
  const cnHtml = `<option value="off">关闭</option><option value="auto">自动选最佳 ControlNet v2</option>` +
    cns.map(c => `<option value="${esc(c.filename)}" data-i18n-skip>${esc(c.filename)} (${c.size_gb}G)</option>`).join('');
  _spFillKeep('pvControlnet', cnHtml, state.video.controlnet || 'off');
  _spFillKeep('psControlnet', cnHtml, state.swap.controlnet || 'off');

  ['video', 'swap', 'image'].forEach(k => renderDialList(k));
  renderControlUi('video');
  renderControlUi('swap');

  populateRefmodSelects();
  invokeAction('renderShotCards');
  refreshCompatibilitySelects();
  _refreshChainedUpscaleUi('video');
  _refreshChainedUpscaleUi('swap');
  updateImgEngineBadge();
  invokeAction('syncBeginnerRecipeSelect');
  invokeAction('schedulePreview');
}

export function renderExtraLoras(kind) {
  const boxId = kind === 'video' ? 'pvExtraLorasList' : (kind === 'swap' ? 'psExtraLorasList' : 'piExtraLorasList');
  const box = document.getElementById(boxId);
  if (!box) return;
  const list = state[kind]?.extraLoras || [];
  const cleanLoras = (appStatus?.models?.available_loras || []).filter(l => l.role !== 'codecopsd' && l.role !== 'dwd_adapter');
  if (!list.length) {
    box.innerHTML = '';
    return;
  }
  const _baseName = (v) => String(v || '').trim().replace(/\\/g, '/').split('/').pop().toLowerCase();
  const _matchLora = (a, b) => {
    const la = String(a || '').trim().toLowerCase();
    const lb = String(b || '').trim().toLowerCase();
    return !!la && !!lb && (la === lb || _baseName(la) === _baseName(lb));
  };
  box.innerHTML = list.map((item, idx) => {
    const curFile = String(item?.file || '');
    let matchedOnce = false;
    const optsBody = cleanLoras.map(l => {
      const isSel = !matchedOnce && _matchLora(curFile, l.filename);
      if (isSel) matchedOnce = true;
      return `<option value="${esc(l.filename)}"${isSel ? ' selected' : ''} data-i18n-skip>${esc(l.filename)}</option>`;
    }).join('');
    const optsHtml = `<option value="">选择 LoRA...</option>`
      + (curFile && !matchedOnce ? `<option value="${esc(curFile)}" selected data-i18n-skip>${esc(curFile)}</option>` : '')
      + optsBody;
    const curMode = String(item?.mode || 'auto');
    const strVal = item?.strength != null ? item.strength : 0.8;
    return `
      <div class="extra-lora-row" style="display:flex;gap:5px;align-items:center;min-width:0;max-width:100%;">
        <select class="extra-lora-file-sel" style="flex:1 1 0%;min-width:0;" onchange="updateExtraLora('${kind}',${idx},'file',this.value)">${optsHtml}</select>
        <input type="number" class="mono" value="${esc(strVal)}" step="0.1" min="0" max="2.0" style="width:58px;flex-shrink:0;" title="LoRA 强度" oninput="updateExtraLora('${kind}',${idx},'strength',this.value)" />
        <select style="width:76px;flex-shrink:0;" title="LoRA 挂载模式" onchange="updateExtraLora('${kind}',${idx},'mode',this.value)">
          <option value="auto"${curMode === 'auto' ? ' selected' : ''}>auto</option>
          <option value="branch"${curMode === 'branch' ? ' selected' : ''}>branch</option>
          <option value="fold"${curMode === 'fold' ? ' selected' : ''}>fold</option>
          <option value="ref"${curMode === 'ref' ? ' selected' : ''}>ref</option>
        </select>
        <button type="button" class="btn btn-sm" style="flex-shrink:0;" onclick="removeExtraLora('${kind}',${idx})" title="移除此 LoRA">×</button>
      </div>`;
  }).join('');
  box.querySelectorAll?.('select.extra-lora-file-sel').forEach(enhanceSearchSelect);
}

export function addExtraLora(kind, item = null) {
  if (!state[kind]) return;
  if (!Array.isArray(state[kind].extraLoras)) state[kind].extraLoras = [];
  state[kind].extraLoras.push({
    file: String(item?.file || ''),
    strength: item?.strength != null ? Math.max(0, Math.min(2, numOr(item.strength, 0.8))) : 0.8,
    mode: String(item?.mode || 'auto'),
  });
  if (kind === 'video') invokeAction('markProCustom');
  renderExtraLoras(kind);
  invokeAction('schedulePreview');
}

export function updateExtraLora(kind, idx, field, val) {
  const row = state[kind]?.extraLoras?.[idx];
  if (!row) return;
  if (field === 'strength') {
    const raw = String(val ?? '').trim();
    if (raw === '' || raw.endsWith('.') || raw === '-') return;
    row.strength = Math.max(0, Math.min(2, numOr(raw, 0.8)));
  } else if (field === 'mode') row.mode = String(val || 'auto');
  else row.file = String(val || '');
  if (kind === 'video') invokeAction('markProCustom');
  invokeAction('schedulePreview');
}

export function removeExtraLora(kind, idx) {
  if (!Array.isArray(state[kind]?.extraLoras)) return;
  state[kind].extraLoras.splice(idx, 1);
  if (kind === 'video') invokeAction('markProCustom');
  renderExtraLoras(kind);
  invokeAction('schedulePreview');
}

export function _serializeExtraLoras(kind) {
  return (state[kind]?.extraLoras || [])
    .filter(x => x && String(x.file || '').trim() && String(x.file).trim().toLowerCase() !== 'none')
    .map(x => ({
      file: String(x.file).trim(),
      strength: Math.max(0, Math.min(2, numOr(x.strength, 0.8))),
      mode: String(x.mode || 'auto'),
    }));
}

export function populateRefmodSelects() {
  const rms = appStatus?.models?.available_refmods || [];
  const html = rms.length
    ? `<option value="">选择已编译 RefMod (${rms.length})...</option>` +
      rms.map(r => `<option value="${esc(r.name)}" data-i18n-skip>${esc(r.name)} (${r.concept || 'latent'} · ${r.size_mb}M)</option>`).join('')
    : `<option value="">暂无已编译 RefMod（点右侧新建）</option>`;
  ['bsRefmodSel', 'psRefmodSel', 'bvRefmodSel', 'pvRefmodSel', 'biRefmodSel', 'piRefmodSel'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.innerHTML = html;
  });
  if (state.video.submode === 'shots') invokeAction('renderShotCards');
}

export function refreshCompatibilitySelects() {
  const m = appStatus?.models || {};
  const loras = m.available_loras || [];
  const cc = appStatus?.env?.doctor?.gpu_cc || 0;

  // Group LoRAs by matching role in BOTH Beginner & Pro; auto-remap cross-role accel LoRA within same family
  const vidRole = inferVideoTargetRoleJs();
  let wantVidLora = state.video.lora;
  if (!expertOverride && (vidRole === 'fl2va' || vidRole === 'ref2va') && wantVidLora && wantVidLora !== 'auto' && wantVidLora !== 'none') {
    const curL = loras.find(l => l.filename === wantVidLora);
    const lLow = String(wantVidLora).toLowerCase();
    const isCross = (curL && curL.role && curL.role !== 'any' && curL.role !== 'general' && curL.role !== vidRole)
      || (!curL && ((vidRole === 'fl2va' && lLow.includes('ref2v')) || (vidRole === 'ref2va' && lLow.includes('fl2v'))));
    if (isCross) {
      const mapped = invokeAction('_findSameFamilyLoraForRole', wantVidLora, vidRole);
      if (mapped) wantVidLora = mapped;
    }
  }
  const vidLoraHtml = buildGroupedLoraHtml(loras, vidRole, true, false);
  _spFillKeep('bVidLora', vidLoraHtml, wantVidLora, true);
  _spFillKeep('pvLora', vidLoraHtml, wantVidLora, true);
  const pvLoraEl = document.getElementById('pvLora');
  state.video.lora = pvLoraEl ? (pvLoraEl.value || 'auto') : (wantVidLora || 'auto');

  const swapLoraHtml = buildGroupedLoraHtml(loras, 'ref2va', true, false);
  _spFillKeep('bSwapLora', swapLoraHtml, state.swap.lora, true);
  _spFillKeep('psLora', swapLoraHtml, state.swap.lora, true);
  state.swap.lora = document.getElementById('psLora')?.value || 'auto';

  const imgCkpt = document.getElementById('piCkpt')?.value || 'auto';
  const isImgInpaint = state.image.submode === 'inpaint';
  const isNativeImg = !isImgInpaint && (imgCkpt === 'auto' ? !!m.has_h3_image_dit : imgCkpt.toLowerCase().includes('image'));
  const imgLoraHtml = isImgInpaint
    ? buildGroupedLoraHtml(loras, 'ref2va', true, false)
    : buildGroupedLoraHtml(loras, 'image', false, isNativeImg);
  _spFillKeep('bImgLora', imgLoraHtml, state.image.lora, true);
  _spFillKeep('piLora', imgLoraHtml, state.image.lora, true);
  state.image.lora = document.getElementById('piLora')?.value || (isImgInpaint ? 'auto' : 'none');

  // Enforce L0 + L2 quant & LoRA mode legal options for pvDitQuant / psDitQuant / pvLoraMode
  const applyQuantGates = (ckptSelId, quantSelId, loraModeSelId) => {
    const ckptVal = document.getElementById(ckptSelId)?.value || 'auto';
    const qSel = document.getElementById(quantSelId);
    const lmSel = loraModeSelId ? document.getElementById(loraModeSelId) : null;
    const explicit = ckptVal && ckptVal !== 'auto';
    const prec = explicit ? inferCkptPrecisionJs(ckptVal) : '';
    if (qSel) {
      for (const opt of qSel.options) {
        const v = opt.value;
        let dis = false;
        if ((v === 'nvfp4' || v === 'nvfp4a8') && cc > 0 && cc < 120) dis = true;
        if (explicit && v !== 'auto') {
          if (prec === 'nvfp4' && v !== 'nvfp4' && v !== 'nvfp4a8') dis = true;
          if (prec === 'int4' && v !== 'w4a8') dis = true;
          if (prec === 'int8' && v !== 'int8') dis = true;
          if (prec === 'bf16' && v !== 'bf16') dis = true;
        }
        opt.disabled = dis;
      }
      if (qSel.selectedOptions[0]?.disabled) qSel.value = 'auto';
    }
    if (lmSel) {
      const isLowbit = explicit && (prec === 'nvfp4' || prec === 'int4');
      for (const opt of lmSel.options) {
        opt.disabled = isLowbit && opt.value === 'fold';
      }
      if (lmSel.selectedOptions[0]?.disabled) lmSel.value = 'auto';
    }
  };
  applyQuantGates('pvCkpt', 'pvDitQuant', 'pvLoraMode');
  applyQuantGates('psCkpt', 'psDitQuant', null);

  const caps = appStatus?.env?.doctor?.tela_caps || {};

  const gateSelect = (ids, fallback, shouldDisable) => {
    ids.forEach(id => {
      const sel = document.getElementById(id);
      if (!sel || !sel.options) return;
      for (const opt of sel.options) opt.disabled = !!shouldDisable(opt.value);
      const curDisabled = sel.selectedOptions?.[0]?.disabled
        || [...sel.options].find(o => o.value === sel.value)?.disabled;
      if (curDisabled) sel.value = fallback;
    });
  };

  // L0 + version gating for Attention quant, Video VAE decode, DnA --ref-cache, LiteCa, Spectral, and samplers
  gateSelect(['pvAttnQuant', 'psAttnQuant'], 'auto', v => v === 'fp4' && ((cc > 0 && cc < 120) || caps.attn_fp4 === false));
  gateSelect(['pvVaeDec', 'psVaeDec'], 'int8', v => (
    (v === 'int4' && cc >= 90)
    || (v === 'int8:bf16' && caps.vae_bf16 === false)
    || (v === 'fp16' && appStatus?.env?.doctor?.tela_exists && caps.vae_video_dec_fp16 === false)
  ));
  gateSelect(['pvRefCache', 'psRefCache'], 'off', v => caps.ref_cache === false && v !== 'off');
  gateSelect(['pvStepCache', 'psStepCache'], 'off', v => v === 'liteca' && caps.step_cache_liteca === false);
  const spectralFb = caps.spectral === false ? 'off' : 'on';
  gateSelect(['pvSpectral', 'psSpectral'], spectralFb, v => (
    (v === 'on' && caps.spectral === false)
    || (v === 'speed' && caps.spectral_speed === false)
  ));
  gateSelect(['pvSampler'], 'auto', v => (
    (v === 'res_multistep' && caps.res_multistep === false)
    || (['euler_ancestral', 'dpmpp_2m', 'dpmpp_2m_sde', 'er_sde', 'dpmpp_3m_sde'].includes(v) && caps.multistep_samplers === false)
  ));

  syncStepCacheKnobVisibility();
  invokeAction('enforceManualFoolproofing');
  syncAllSearchSelects();
}

export function syncStepCacheKnobVisibility() {
  const pvSc = String(document.getElementById('pvStepCache')?.value || 'off').toLowerCase();
  const hidePv = pvSc === 'off' || pvSc === 'liteca';
  ['pvStepCacheThreshWrap', 'pvStepCacheThresh'].forEach(id => {
    document.getElementById(id)?.classList?.toggle('hidden', hidePv);
  });
  const psSc = String(document.getElementById('psStepCache')?.value || 'off').toLowerCase();
  const hidePs = psSc === 'off' || psSc === 'liteca';
  ['psStepCacheThreshWrap', 'psStepCacheThresh'].forEach(id => {
    document.getElementById(id)?.classList?.toggle('hidden', hidePs);
  });
}

export function updateImgEngineBadge() {
  const m = appStatus?.models || {};
  const isInpaint = state.image.submode === 'inpaint';
  const ckpt = document.getElementById('piCkpt')?.value || 'auto';
  const isAuto = ckpt === 'auto';
  const hitsH3Img = !isInpaint && (isAuto ? !!m.has_h3_image_dit : ckpt.toLowerCase().includes('image'));
  const dits = m.available_dit || [];
  const loras = m.available_loras || [];
  const hasAny = dits.length > 0;
  const hasRef2va = dits.some(d => {
    const fn = String(d?.filename || d || '').toLowerCase();
    const rl = String(d?.role || '').toLowerCase();
    return rl === 'ref2va' || fn.includes('ref2v') || fn.includes('singularity') || fn.includes('omniref') || fn.includes('fasth3');
  });
  const hasPika = loras.some(l => {
    const fn = String(l?.filename || l || '').toLowerCase();
    const fm = String(l?.family || '').toLowerCase();
    return fn.includes('pika') || fm.startsWith('pika');
  });
  const hasH3Img = !!m.has_h3_image_dit || dits.some(d => String(d?.role || '').toLowerCase() === 'image' || String(d?.filename || '').toLowerCase().includes('image'));
  const depChip = (lbl, ok, pkgId) => ok
    ? `<span class="dep-chip ok">✓ ${lbl} 已下载</span>`
    : `<button type="button" class="dep-chip miss" onclick="openModelsHighlight('${pkgId}')">⚠ ${lbl} 未下载 · 去下载</button>`;
  const chipsHtml = `<div class="dep-chips">${depChip('Ref2VA', hasRef2va, 'swap')}${depChip('Pika LoRA', hasPika, 'swap')}${depChip('H3-Image', hasH3Img, 'image')}</div>`;

  ['bImgEngineBadge', 'pImgEngineBadge'].forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    if (isInpaint) {
      el.className = 'badge b-blue';
      el.textContent = '局部重绘 · Ref2VA + Pika';
    } else if (hitsH3Img) {
      el.className = 'badge b-green';
      el.textContent = '默认原生 H3-Image · 6步 PDD';
    } else if (hasAny) {
      el.className = 'badge b-amber';
      el.textContent = isAuto ? '已自动降级：视频底座单帧' : '已手动指定：视频底座单帧';
    } else {
      el.className = 'badge b-red';
      el.textContent = '尚未安装生图模型';
    }
  });
  ['bImgEngineNote', 'pImgEngineNote'].forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    if (isInpaint) {
      el.style.color = 'var(--blue)';
      el.innerHTML = `${chipsHtml}<div>静帧局部重绘 / FaceFix 自动匹配 Ref2VA 底座 + Pika LoRA；换背景建议 denoise 0.9–1.0；蒙版白=重绘、黑=锁死。</div>`;
    } else if (hitsH3Img) {
      el.style.color = 'var(--ink-3)';
      el.innerHTML = `${chipsHtml}<div>图像模式默认优先使用 <b>原生 H3-Image</b>（6 步极速 4–16MP）；仅在未安装 H3-Image 时才自动向下降级为视频底座出单帧。</div>`;
    } else if (hasAny) {
      el.style.color = 'var(--amber)';
      el.innerHTML = chipsHtml + (isAuto
        ? '<div>本机未检测到原生 H3-Image，已自动向下降级为视频底座单帧模式。<button type="button" class="dep-link" style="margin-left:6px;" onclick="openModelsHighlight(\'image\')">去模型管家下载 H3-Image</button></div>'
        : '<div>当前已手动指定视频底座出单帧；如需 6 步 16MP 原生体验，请将主模型切回「自动（默认优先 H3-Image）」。</div>');
    } else {
      el.style.color = 'var(--red)';
      el.innerHTML = `${chipsHtml}<div>尚未安装生图底座，请<button type="button" class="dep-link" style="margin:0 3px;" onclick="openModelsHighlight('image')">打开「模型管家」</button>勾选 16MP 超清生图（原生 H3-Image）。</div>`;
    }
  });
}

/* ================= MODE, TASK, STAGE MOUNTING, PRO RAIL & BATCH ================= */

export function mountStage() {
  const host = document.getElementById(mode === 'beginner' ? 'begStageHost' : 'proStageHost');
  const other = document.getElementById(mode === 'beginner' ? 'proStageHost' : 'begStageHost');
  if (other && other.innerHTML) {
    releaseVideosIn(other);
    other.innerHTML = '';
  }
  const hasStage = !!(host && typeof host.querySelector === 'function' && host.querySelector('#st-swap'));
  if (hasStage) {
    ['swap', 'video', 'image', 'upscale'].forEach(k => document.getElementById('st-' + k)?.classList?.toggle('hidden', k !== task));
    invokeAction('releaseStageVideos', task);
    invokeAction('applyStageGalleryCollapseState');
    invokeAction('renderActiveStage');
    invokeAction('renderGallery');
    return;
  }
  const tpl = document.getElementById('tplStage');
  if (host && tpl) host.innerHTML = tpl.innerHTML;
  ['swap', 'video', 'image', 'upscale'].forEach(k => document.getElementById('st-' + k)?.classList?.toggle('hidden', k !== task));
  invokeAction('applyStageGalleryCollapseState');
  invokeAction('renderActiveStage');
  invokeAction('renderGallery');
}

export function renderProRail() {
  const rails = {
    video: [
      ['01', '流派与底座', '配方 · DiT · LoRA', 'pv-1'],
      ['02', '素材与剧本', '参考 · AI写词 · 音轨', 'pv-2'],
      ['03', '画布与滑窗', '官方像素 · 长视频', 'pv-3'],
      ['04', '采样与防冲突', 'Sigmas · Spark · 实验', 'pv-4'],
      ['05', '潜空间二采', '3D-Conv · LMS · SelfLift', 'pv-5'],
      ['06', '像素超分', 'RelayVSR · SeedVR2 · 直出', 'pv-6']
    ],
    swap: [
      ['01', '换人/编辑引擎', 'Ref2VA · Viggle · 缓存', 'ps-1'],
      ['02', '素材与指令', '角色 · 锚点 · AI识别', 'ps-2'],
      ['03', '画幅与防爆', '滑窗 · 试片 · 羽化VAE', 'ps-3'],
      ['04', '潜空间二采', '3D-Conv · LMS · SelfLift', 'ps-4'],
      ['05', '像素超分', 'RelayVSR · SeedVR2 · 直出', 'ps-5']
    ],
    image: [
      ['01', '生图底座', 'H3-Image · 2D VAE', 'pi-1'],
      ['02', '画面与参考图', 'AI写词 · 1–9张合拍', 'pi-2'],
      ['03', '像素与采样', '4K/5K · 步数 · 种子', 'pi-3'],
      ['04', '高清超分', 'RelayVSR · SeedVR2 · 直出', 'pi-4']
    ],
    upscale: [
      ['01', '输入与引擎', 'RelayVSR · SeedVR2', 'pu-1'],
      ['02', '画质与分块', 'detail · tile · 编码', 'pu-2']
    ]
  }[task] || [];
  document.getElementById('proRail').innerHTML = `<div class="rail-cap">管线执行顺序</div>` + rails.map(r => `
    <button type="button" class="rail-btn" data-step="${r[3]}" title="${esc(r[1] + ' · ' + r[2])}" onclick="expandStep('${r[3]}')">
      <span class="rail-num mono">${r[0]}</span>
      <div><div class="rail-t">${r[1]}</div><div class="rail-s">${r[2]}</div></div>
    </button>`).join('');
  syncRailFromDom();
  updateStepSummaries();
  syncLayoutStickyOffsets();
}

export function stepCardsOf(taskKey) {
  const box = document.getElementById('p-' + taskKey);
  return box ? Array.from(box.children).filter(c => c.classList.contains('card')) : [];
}

export function syncRailActive(id) {
  document.querySelectorAll('#proRail .rail-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.step === id);
  });
}

export function syncRailFromDom() {
  const open = stepCardsOf(task).find(c => !c.classList.contains('collapsed'));
  syncRailActive(open ? open.id : '');
}

export function expandStep(id, doScroll = true) {
  const card = document.getElementById(id);
  if (!card) return;
  const box = card.parentElement;
  Array.from(box.children).forEach(c => {
    if (c.classList.contains('card')) c.classList.toggle('collapsed', c.id !== id);
  });
  syncRailActive(id);
  updateStepSummaries();
  if (doScroll) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

export function resetSteps(taskKey) {
  const def = DEFAULT_STEP[taskKey];
  if (!def) return;
  stepCardsOf(taskKey).forEach(c => c.classList.toggle('collapsed', c.id !== def));
  syncRailFromDom();
  updateStepSummaries();
  syncLayoutStickyOffsets();
}

export function setCardSummary(cardId, text) {
  const card = document.getElementById(cardId);
  if (!card) return;
  const hd = card.querySelector(':scope > .pipe-hd');
  if (!hd) return;
  let pill = hd.querySelector(':scope > .step-sum');
  if (!pill) {
    pill = document.createElement('span');
    pill.className = 'step-sum mono';
    hd.appendChild(pill);
  }
  pill.textContent = text || '';
}

export function updateStepSummaries() {
  const i18n = _spGetI18n();
  // Swap cards
  const engLbl = state.swap.engine === 'viggle_edit' ? 'Viggle Edit' : (state.swap.engine === 'viggle_swap' ? 'Viggle 6步' : 'Ref2VA');
  const psCkpt = document.getElementById('psCkpt')?.value || 'auto';
  const swDialCnt = (state.swap.dials || []).length;
  setCardSummary('ps-1', `${engLbl} · ${psCkpt === 'auto' ? 'Auto' : psCkpt.slice(0, 18)}${swDialCnt ? ` · Dial×${swDialCnt}` : ''}`);
  const swapMatParts = [
    state.swap.rolePath ? '参考图 ✓' : '缺参考图',
    state.swap.vidPath ? (state.swap.vidMeta?.duration ? `原片 ${state.swap.vidMeta.duration}s` : '原视频 ✓') : '缺原视频',
  ];
  if (state.swap.extraRefs?.length) swapMatParts.push(`+${state.swap.extraRefs.length}图`);
  if (state.swap.controlnet && state.swap.controlnet !== 'off') swapMatParts.push('CN');
  setCardSummary('ps-2', swapMatParts.join(' · '));
  setCardSummary('ps-3', `${state.swap.aspect === 'custom' ? getActiveCanvasSize('swap') : (state.swap.aspect || 'auto')} · ${state.swap.aspect === 'custom' ? '自定义' : (state.swap.mp || '0.5') + 'MP'} · ${state.swap.durMode === 'preview_5s' ? '5s试片' : '全长'}`);
  const swPipe = _calcPipelineSizeInfo('swap');
  setCardSummary('ps-4', swPipe.luEnabled ? `${swPipe.luLabel} ${swPipe.luScale}× → ${swPipe.stage2Size}` : `关闭 · ${swPipe.baseSize}`);
  setCardSummary('ps-5', swPipe.upEnabled ? `${swPipe.upLabel} ${swPipe.upScale}× → ${swPipe.finalSize}` : `关闭 · ${swPipe.stage2Size}`);

  // Video cards
  const activeR = recipes.find(r => r.id === activeRecipeId);
  const pvCkpt = document.getElementById('pvCkpt')?.value || 'auto';
  const vidDialCnt = (state.video.dials || []).length;
  setCardSummary('pv-1', (activeR ? i18n.protect(activeR.short_name || activeR.name) : (pvCkpt === 'auto' ? 'Auto' : i18n.protect(pvCkpt.slice(0, 22)))) + (vidDialCnt ? ` · Dial×${vidDialCnt}` : ''));
  const vidParts = [];
  if (state.video.submode === 'multiref') vidParts.push(`多参 ${(state.video.multiItems || []).length}项`);
  else if (state.video.submode === 'fl2va') vidParts.push(`首尾帧 ${(state.video.firstPath ? 1 : 0) + (state.video.lastPath ? 1 : 0)}/2`);
  else if (state.video.submode === 'shots') {
    const shCnt = (state.video.shots || []).length;
    const imgCnt = (state.video.firstPath ? 1 : 0) + (state.video.lastPath ? 1 : 0)
      + (state.video.shots || []).filter(s => s.first_frame || s.last_frame).length;
    vidParts.push(`故事板 ${shCnt}镜` + (imgCnt ? ` · ${imgCnt}图` : ''));
  } else if (state.video.submode === 'inpaint') {
    vidParts.push(state.video.canvasPath ? '底板 ✓' : '待选底板');
  } else if (state.video.submode === 'extend') {
    vidParts.push(state.video.extendPath ? '续写片段 ✓' : '待选片段');
  } else if (state.video.submode === 'dub') {
    vidParts.push(state.video.dubPath ? '配音原片 ✓' : '待选视频');
  } else {
    vidParts.push(state.video.singlePath ? '单图 ✓' : '纯文生');
  }
  if (state.video.submode !== 'shots') vidParts.push(state.video.prompt?.trim() ? '提示词 ✓' : '待写词');
  if (state.video.controlnet && state.video.controlnet !== 'off') vidParts.push('CN');
  setCardSummary('pv-2', vidParts.join(' · '));
  const vSize = getActiveCanvasSize('video');
  setCardSummary('pv-3', `${vSize ? vSize + ' · ' : ''}${state.video.aspect === 'custom' ? '自定义' : state.video.mp + 'MP'} · ${state.video.seconds}s`);
  const pvSamp = document.getElementById('pvSampler')?.value || 'auto';
  const pvSteps = Number(document.getElementById('pvSteps')?.value || 0);
  const pvKnotsRaw = (document.getElementById('pvKnots')?.value || '').trim();
  const pvKnotPts = pvKnotsRaw ? pvKnotsRaw.split(/[\s,，]+/).filter(Boolean).length : 0;
  const plan = store?.lastPreviewPlan || globalThis.lastPreviewPlan;
  const effStepDesc = (task === 'video' && plan?.effective?.step_desc) ? plan.effective.step_desc : '自动步';
  const pvStepTxt = pvKnotPts >= 2 ? `${pvKnotPts - 1}步(Sigmas)` : (pvSteps > 0 ? `${pvSteps}步` : effStepDesc);
  const pvCfg = document.getElementById('pvCfg')?.value || '1.0';
  setCardSummary('pv-4', `${pvSamp} · ${pvStepTxt} · CFG ${pvCfg}`);
  const vidPipe = _calcPipelineSizeInfo('video');
  setCardSummary('pv-5', vidPipe.luEnabled ? `${vidPipe.luLabel} ${vidPipe.luScale}× → ${vidPipe.stage2Size}` : `关闭 · ${vidPipe.baseSize}`);
  setCardSummary('pv-6', vidPipe.upEnabled ? `${vidPipe.upLabel} ${vidPipe.upScale}× → ${vidPipe.finalSize}` : `关闭 · ${vidPipe.stage2Size}`);

  // Image cards
  const piCkpt = document.getElementById('piCkpt')?.value || 'auto';
  setCardSummary('pi-1', piCkpt === 'auto' ? 'H3-Image · Auto' : piCkpt.slice(0, 22));
  const imgRefsCnt = (state.image.refs || []).length;
  setCardSummary('pi-2', `${imgRefsCnt ? `参考 ${imgRefsCnt}图 · ` : ''}${state.image.prompt?.trim() ? '提示词 ✓' : '待写词'}`);
  const iSize = getActiveCanvasSize('image');
  const imgMpLabel = state.image.aspect === 'custom' ? '自定义' : (state.image.mp === 'source' ? '原图像素' : (state.image.mp || '4mp').toUpperCase());
  setCardSummary('pi-3', `${iSize ? iSize + ' · ' : ''}${imgMpLabel}`);
  const imgUp = _calcUpscaledSizeLabel('image');
  setCardSummary('pi-4', imgUp.enabled ? `${imgUp.engLabel} ${imgUp.scale}× → ${imgUp.outSize}` : `关闭 · ${imgUp.baseSize}`);

  // Upscale cards
  const u = state.upscale;
  setCardSummary('pu-1', `${u.inputName ? i18n.protect(u.inputName.slice(0, 14)) : '未选输入'} · ${u.upscaler} · ${u.scale}×`);
  setCardSummary('pu-2', `${String(u.quant || 'int8').toUpperCase()} · ${String(u.upscaler || '').startsWith('relay') ? `detail=${u.detail}` : `fix=${u.colorFix}`}`);
}

let _spPipeAccordionBound = false;
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function' && !_spPipeAccordionBound) {
  _spPipeAccordionBound = true;
  document.addEventListener('click', (e) => {
    const hd = e.target?.closest?.('#proView .card > .pipe-hd');
    if (!hd) return;
    const op = e.target?.closest?.('button, a, select, input, summary, label');
    if (op && hd.contains(op)) return;
    const card = hd.parentElement;
    if (card.classList.contains('collapsed')) {
      expandStep(card.id, false);
    } else {
      card.classList.add('collapsed');
      syncRailFromDom();
      updateStepSummaries();
    }
  });
}

export function setMode(m, persist = false) {
  invokeAction('invalidatePendingPreflight');
  invokeAction('closePresetWorkshop', { skipRestoreView: true });
  mode = m;
  document.getElementById('btn-beg').classList.toggle('active', m === 'beginner');
  document.getElementById('btn-pro').classList.toggle('active', m === 'pro');
  document.getElementById('beginnerView').classList.toggle('hidden', m !== 'beginner');
  document.getElementById('proView').classList.toggle('hidden', m !== 'pro');
  mountStage();
  ['swap', 'video', 'image'].forEach(k => invokeAction('renderRefmodLists', k));
  invokeAction('renderShotCards');
  invokeAction('renderUpscaleDrops');
  if (m === 'pro') {
    renderProRail();
    invokeAction('renderRecipePills');
    invokeAction('drawSig');
    resetSteps(task);
  }
  invokeAction('syncBeginnerRecipeSelect');
  invokeAction('renderBeginnerPresetDocks');
  invokeAction('updateBeginnerSyncBanner');
  invokeAction('updateDialogueHint');
  invokeAction('refreshDialogueHighlights');
  invokeAction('schedulePreview', true);
  syncLayoutStickyOffsets();
  if (persist) callApiJson('/api/settings', { method: 'POST', body: JSON.stringify({ user_ui_mode: m }) }).catch(() => {});
}

export function getSwapCtaLabel() {
  if (state.swap.engine === 'viggle_swap') return '开始 Viggle 换人';
  if (state.swap.engine === 'viggle_edit') return '开始 Viggle 视频编辑';
  return '开始人物替换';
}

export function setTask(t) {
  invokeAction('invalidatePendingPreflight');
  const pwEl = document.getElementById('presetWorkshopView');
  if (pwEl && !pwEl.classList.contains('hidden')) {
    invokeAction('closePresetWorkshop');
  }
  invokeAction('pauseAllStageVideos');
  task = t;
  ['swap', 'video', 'image', 'upscale'].forEach(k => {
    document.getElementById('tab-' + k)?.classList.toggle('active', k === t);
    document.getElementById('b-' + k)?.classList.toggle('hidden', k !== t);
    document.getElementById('p-' + k)?.classList.toggle('hidden', k !== t);
  });
  const ctas = { swap: getSwapCtaLabel(), video: '开始生成有声视频', image: '生成超清大图', upscale: '开始原生高清超分' };
  document.getElementById('bCta').textContent = ctas[t] || '开始生成';
  document.getElementById('pCta').textContent = ctas[t] || '开始生成';
  mountStage();
  if (mode === 'pro') { renderProRail(); resetSteps(t); }
  syncBatchUiFromState();
  invokeAction('renderBeginnerPresetDocks');
  invokeAction('updateBeginnerSyncBanner');
  invokeAction('updateDialogueHint');
  invokeAction('refreshDialogueHighlights');
  invokeAction('schedulePreview', true);
  syncLayoutStickyOffsets();
}

export function syncBatchField(field, val) {
  const cur = state[task];
  if (!cur) return;
  if (field === 'count') cur.batchCount = Math.max(1, Math.min(10, Number(val) || 1));
  else if (field === 'seedMode') cur.batchSeedMode = ['random', 'increment', 'same'].includes(val) ? val : 'random';
  else if (field === 'outName') cur.outName = String(val || '');
  syncBatchUiFromState();
}

export function syncBatchUiFromState() {
  const cur = state[task];
  if (!cur) return;
  const cnt = Math.max(1, Math.min(10, Number(cur.batchCount) || 1));
  const sm = cur.batchSeedMode || 'random';
  const out = cur.outName || '';
  ['bBatchCount', 'pBatchCount'].forEach(id => { const el = document.getElementById(id); if (el) el.value = String(cnt); });
  ['bBatchSeedMode', 'pBatchSeedMode'].forEach(id => { const el = document.getElementById(id); if (el) el.value = sm; });
  ['bBatchSeedWrap', 'pBatchSeedWrap'].forEach(id => { const el = document.getElementById(id); if (el) el.classList.toggle('hidden', cnt <= 1); });
  ['bOutName', 'pOutName'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== out) el.value = out; });
}

/* ================= LATENT & POST UPSCALER, CONTROLNET, DIALS, SPARK, WINDOW & OOM ================= */

export function _calcPipelineSizeInfo(kind) {
  const st = state[kind] || {};
  const baseSize = getActiveCanvasSize(kind);
  const lu = String(st.latentUpscaler || 'off').trim();
  const luLow = lu.toLowerCase();
  const luEnabled = (kind === 'video' || kind === 'swap') && !!lu && luLow !== 'off' && luLow !== 'none';
  const luSz = String(st.latentUpscalerSize || '').trim();
  const luScale = luEnabled ? (Number(st.latentUpscalerScale) || 2) : 1;
  let stage2Size = baseSize;
  if (luEnabled) {
    if (/^\d+x\d+$/i.test(luSz)) {
      stage2Size = luSz.toLowerCase();
    } else {
      const m = String(baseSize).match(/^(\d+)x(\d+)$/i);
      if (m) stage2Size = `${Math.round(Number(m[1]) * luScale)}x${Math.round(Number(m[2]) * luScale)}`;
    }
  }
  const luLabel = _isTaomateLu(lu) ? 'TaoMate-RefVSR' : (luLow.includes('lms') ? 'LMS v0.1' : (luLow === '3d_conv_v1' || luLow.includes('3d_conv') ? '3D-Conv v1' : '潜空间二采'));

  const up = String(st.upscaler || 'off').trim();
  const upLow = up.toLowerCase();
  const upEnabled = !!up && upLow !== 'off' && upLow !== 'none';
  const isRelay = !upLow.includes('seedvr2');
  const isRelayX4 = isRelay && (upLow.includes('relayvsr-x4') || upLow.includes('relayvsr_x4'));
  const upScale = upEnabled ? (isRelay ? (isRelayX4 ? 4 : 2) : (Number(st.upscalerScale) || 2)) : 1;
  let finalSize = stage2Size;
  const m2 = String(stage2Size).match(/^(\d+)x(\d+)$/i);
  if (upEnabled && m2) {
    finalSize = `${Math.round(Number(m2[1]) * upScale)}x${Math.round(Number(m2[2]) * upScale)}`;
  }
  const upLabel = upLow.includes('seedvr2-7b') ? 'SeedVR2 7B' : (upLow.includes('seedvr2') ? 'SeedVR2 3B' : 'RelayVSR');
  return {
    baseSize,
    luEnabled,
    luLabel,
    luScale,
    stage2Size,
    upEnabled,
    upLabel,
    upScale,
    isRelay,
    finalSize,
    chainedBoth: luEnabled && upEnabled,
  };
}

export function _calcUpscaledSizeLabel(kind) {
  const p = _calcPipelineSizeInfo(kind);
  if (p.upEnabled) {
    return { enabled: true, mode: 'pixel', baseSize: p.baseSize, outSize: p.finalSize, scale: p.upScale, isRelay: p.isRelay, engLabel: p.upLabel };
  }
  if (p.luEnabled) {
    return { enabled: true, mode: 'latent', baseSize: p.baseSize, outSize: p.stage2Size, scale: p.luScale, isRelay: false, engLabel: p.luLabel };
  }
  return { enabled: false, mode: 'off', baseSize: p.baseSize, outSize: p.baseSize, scale: 2, isRelay: true, engLabel: 'RelayVSR' };
}

export function _resolveBoundLatentUpscaler(selVal) {
  const raw = String(selVal || 'off').trim();
  const low = raw.toLowerCase();
  if (!raw || low === 'off' || low === 'none') return null;
  const lus = appStatus?.models?.available_latent_upscalers || [];
  let hit = lus.find(u => {
    const fn = String(u.filename || '').toLowerCase();
    const bn = fn.split('/').pop();
    return low === fn || low === bn;
  });
  if (!hit && _isTaomateLu(low)) {
    hit = lus.find(u => _isTaomateLu(u));
  } else if (!hit && (low === 'lms_v01' || low === 'lms-v01' || low === 'lms')) {
    hit = lus.find(u => String(u.variant || '').toLowerCase() === 'lms_v01' || (!_isTaomateLu(u) && String(u.filename || '').toLowerCase().includes('lms')));
  } else if (!hit && (low === '3d_conv_v1' || low === '3dconv_v1' || low === '3d-conv-v1')) {
    hit = lus.find(u => String(u.variant || '').toLowerCase() === '3d_conv_v1' || (!_isTaomateLu(u) && !String(u.filename || '').toLowerCase().includes('lms')));
  } else if (!hit && (low === 'auto' || low === 'default' || low === '3dconv' || low === '3d-conv')) {
    hit = lus[0] || null;
  }
  return hit || null;
}

export function _refreshChainedUpscaleUi(kind) {
  const st = state[kind];
  if (!st) return;
  const cfgMap = {
    swap: { bLuRes: 'bSwapLuRes', bLuBindHint: 'bSwapLuBindHint', bRes: 'bSwapUpRes', luSeg: 'psLuSeg', luBadge: 'psLuResBadge', luBindHint: 'psLuBindHint', luBody: 'psLuBody', toggle: 'psUpToggle', seg: 'psUpModeSeg', badge: 'psUpResBadge', chainBanner: 'psChainBanner', body: 'psUpBody', scale: 'psUpScale', relay: 'psUpRelayOpts', seed: 'psUpSeedOpts' },
    video: { bLuRes: 'bVidLuRes', bLuBindHint: 'bVidLuBindHint', bRes: 'bVidUpRes', luSeg: 'pvLuSeg', luBadge: 'pvLuResBadge', luBindHint: 'pvLuBindHint', luBody: 'pvLuBody', toggle: 'pvUpToggle', seg: 'pvUpModeSeg', badge: 'pvUpResBadge', chainBanner: 'pvChainBanner', body: 'pvUpBody', scale: 'pvUpScale', relay: 'pvUpRelayOpts', seed: 'pvUpSeedOpts' },
    image: { bLuRes: '', bLuBindHint: '', bRes: 'bImgUpRes', luSeg: '', luBadge: '', luBindHint: '', luBody: '', toggle: 'piUpToggle', seg: '', badge: 'piUpResBadge', chainBanner: '', body: 'piUpBody', scale: 'piUpScale', relay: 'piUpRelayOpts', seed: 'piUpSeedOpts' }
  }[kind];
  if (!cfgMap) return;
  const pipe = _calcPipelineSizeInfo(kind);

  // Latent Upscaler (Stage 2) controls & badges
  if (cfgMap.luSeg) {
    const luSegEl = document.getElementById(cfgMap.luSeg);
    if (luSegEl && luSegEl.children) {
      for (const btn of luSegEl.children) {
        btn?.classList?.toggle('active', btn?.dataset?.val === (pipe.luEnabled ? 'on' : 'off'));
      }
    }
    document.getElementById(cfgMap.luBody)?.classList?.toggle('hidden', !pipe.luEnabled);
    const luTxt = pipe.luEnabled ? `${pipe.luLabel} ${pipe.luScale}× → ${pipe.stage2Size}` : `直出 ${pipe.baseSize}`;
    [cfgMap.bLuRes, cfgMap.luBadge].forEach(id => {
      if (!id) return;
      const el = document.getElementById(id);
      if (el) {
        el.textContent = luTxt;
        el.className = `badge mono ${pipe.luEnabled ? 'b-green' : 'b-blue'}`;
      }
    });
    const hit = pipe.luEnabled ? _resolveBoundLatentUpscaler(st.latentUpscaler) : null;
    const pxLu = kind === 'video' ? 'pv' : 'ps';
    const isTaomate = pipe.luEnabled && (_isTaomateLu(st.latentUpscaler) || (String(st.latentUpscaler || '').toLowerCase() === 'auto' && _isTaomateLu(hit)));
    document.getElementById(pxLu + 'LuStepsRow')?.classList?.toggle('hidden', !isTaomate);
    const luStepsEl = document.getElementById(pxLu + 'LuSteps');
    if (luStepsEl && document.activeElement !== luStepsEl) luStepsEl.value = String([1, 2].includes(Number(st.latentUpscalerSteps)) ? Number(st.latentUpscalerSteps) : 0);
    const bindHtml = !pipe.luEnabled
      ? ''
      : (hit
        ? `已绑定本地权重：<span class="mono" data-i18n-skip>${esc(hit.filename)} (${esc(String(hit.size_gb ?? '?'))}G · ${esc(String(hit.precision || '').toUpperCase())})</span>`
        : '未检测到本地权重，请点击「模型管家」下载（Tela 仅支持 .safetensors，不支持 .pth）');
    [cfgMap.luBindHint, cfgMap.bLuBindHint].forEach((id, idx) => {
      const el = id ? document.getElementById(id) : null;
      if (!el) return;
      if (idx === 1) el.classList?.toggle('hidden', !pipe.luEnabled);
      el.innerHTML = bindHtml;
      if (el.style) el.style.color = hit ? 'var(--green)' : 'var(--amber)';
    });
  }

  // Pixel Upscaler (Stage 3) controls & badges
  const tEl = document.getElementById(cfgMap.toggle);
  if (tEl) tEl.checked = pipe.upEnabled;
  const segEl = cfgMap.seg ? document.getElementById(cfgMap.seg) : null;
  if (segEl && segEl.children) {
    for (const btn of segEl.children) {
      btn?.classList?.toggle('active', btn?.dataset?.val === (pipe.upEnabled ? 'pixel' : 'off'));
    }
  }
  const bBody = document.getElementById(cfgMap.body);
  if (bBody) bBody.classList.toggle('hidden', !pipe.upEnabled);
  if (cfgMap.chainBanner) {
    document.getElementById(cfgMap.chainBanner)?.classList?.toggle('hidden', !pipe.chainedBoth);
  }
  const upTxt = pipe.upEnabled
    ? (pipe.chainedBoth ? `${pipe.baseSize} → ${pipe.stage2Size} → ${pipe.finalSize}` : `${pipe.upLabel} ${pipe.upScale}× → ${pipe.finalSize}`)
    : `直出 ${pipe.stage2Size}`;
  [cfgMap.bRes, cfgMap.badge].forEach(id => {
    if (!id) return;
    const el = document.getElementById(id);
    if (el) {
      el.textContent = upTxt;
      el.className = `badge mono ${pipe.upEnabled ? 'b-green' : 'b-blue'}`;
    }
  });
  const rEl = document.getElementById(cfgMap.relay);
  const sdEl = document.getElementById(cfgMap.seed);
  if (rEl) rEl.classList.toggle('hidden', !pipe.isRelay);
  if (sdEl) sdEl.classList.toggle('hidden', pipe.isRelay);
  const sEl = document.getElementById(cfgMap.scale);
  if (sEl && pipe.upEnabled && pipe.isRelay) {
    st.upscalerScale = pipe.upScale;
    sEl.value = String(pipe.upScale);
    sEl.disabled = true;
  } else if (sEl) {
    sEl.disabled = false;
  }
  updateStepSummaries();
}

export function setLatentUpscaleEnabled(kind, enabled) {
  const st = state[kind];
  if (!st) return;
  if (enabled) {
    let nextLu = (st.latentUpscaler && st.latentUpscaler !== 'off') ? st.latentUpscaler : st.lastLatentUpscaler;
    if (!nextLu || nextLu === 'off') {
      const lus = appStatus?.models?.available_latent_upscalers || [];
      const has3d = lus.some(u => u.variant === '3d_conv_v1' || (!_isTaomateLu(u) && !String(u.filename || '').toLowerCase().includes('lms')));
      const hasLms = lus.some(u => u.variant === 'lms_v01' || (!_isTaomateLu(u) && String(u.filename || '').toLowerCase().includes('lms')));
      nextLu = has3d ? '3d_conv_v1' : (hasLms ? 'lms_v01' : (lus[0]?.filename || '3d_conv_v1'));
    }
    syncLatentUpscale(kind, 'latentUpscaler', nextLu);
  } else {
    syncLatentUpscale(kind, 'latentUpscaler', 'off');
  }
}

export function setChainedUpscaleMode(kind, mode) {
  const st = state[kind];
  if (!st) return;
  if (mode === 'latent') {
    setLatentUpscaleEnabled(kind, true);
    return;
  }
  if (mode === 'pixel') {
    const next = (st.upscaler && st.upscaler !== 'off') ? st.upscaler : (st.lastUpscaler || 'relayvsr');
    syncChainedUpscale(kind, 'upscaler', next);
  } else {
    syncChainedUpscale(kind, 'upscaler', 'off');
  }
}

export function syncLatentUpscale(kind, field, val) {
  const st = state[kind];
  if (!st) return;
  const px = kind === 'video' ? 'pv' : 'ps';
  if (field === 'latentUpscaler') {
    const v = String(val || 'off');
    st.latentUpscaler = v;
    if (v !== 'off') st.lastLatentUpscaler = v;
    const sel = document.getElementById(px + 'LatentUpscaler');
    if (sel && document.activeElement !== sel) sel.value = v;
    const bEl = document.getElementById(kind === 'video' ? 'bVidLatentUpscaler' : 'bSwapLatentUpscaler');
    if (bEl && document.activeElement !== bEl) {
      const bVal = (v === 'auto') ? '3d_conv_v1' : v;
      if ([...(bEl.options || [])].some(o => o.value === bVal)) bEl.value = bVal;
    }
  } else if (field === 'mode') {
    st.latentUpscalerMode = String(val || 'split');
  } else if (field === 's1' || field === 's2') {
    const s = String(val ?? '').trim();
    st[field === 's1' ? 'latentUpscalerS1' : 'latentUpscalerS2'] = s ? Math.max(0, Math.round(numOr(s, 0))) : 0;
  } else if (field === 'splitSigma') {
    st.latentUpscalerSplitSigma = String(val || '').trim();
  } else if (field === 'denoise') {
    st.latentUpscalerDenoise = Math.max(0.05, Math.min(1.0, numOr(val, 0.45)));
  } else if (field === 'scaleSel') {
    if (val === 'custom') {
      if (!st.latentUpscalerSize) st.latentUpscalerSize = getActiveCanvasSize(kind) || '1920x1088';
      const szEl = document.getElementById(px + 'LuSize');
      if (szEl) szEl.value = st.latentUpscalerSize;
    } else {
      st.latentUpscalerSize = '';
      st.latentUpscalerScale = Number(val) || 2;
    }
  } else if (field === 'size') {
    st.latentUpscalerSize = String(val || '').trim();
  } else if (field === 'steps') {
    const s = Number(val);
    st.latentUpscalerSteps = [1, 2].includes(s) ? s : 0;
    const stEl = document.getElementById(px + 'LuSteps');
    if (stEl && document.activeElement !== stEl) stEl.value = String(st.latentUpscalerSteps);
  }
  const lm = st.latentUpscalerMode || 'split';
  document.getElementById(px + 'LuSplitRow')?.classList?.toggle('hidden', lm !== 'split');
  document.getElementById(px + 'LuRefineRow')?.classList?.toggle('hidden', lm !== 'refine');
  const scaleSelEl = document.getElementById(px + 'LuScaleSel');
  document.getElementById(px + 'LuSizeRow')?.classList?.toggle('hidden', scaleSelEl?.value !== 'custom' && !st.latentUpscalerSize);
  _refreshRefineStepsHint(kind);
  _refreshChainedUpscaleUi(kind);
  invokeAction('schedulePreview');
}

export function _refreshRefineStepsHint(kind, luMeta = null) {
  if (kind !== 'video' && kind !== 'swap') return;
  const st = state[kind] || {};
  const px = kind === 'video' ? 'pv' : 'ps';
  const el = document.getElementById(px + 'LuRefineStepsHint');
  if (!el) return;
  const dn = Math.max(0.05, Math.min(1.0, numOr(st.latentUpscalerDenoise, 0.45)));
  let baseSteps = 0;
  let stage2Steps = 0;
  if (luMeta && Number(luMeta.refine_stage2_steps) > 0) {
    baseSteps = Number(luMeta.refine_base_steps) || 8;
    stage2Steps = Number(luMeta.refine_stage2_steps);
  } else {
    const rawSteps = Number(document.getElementById(px + 'Steps')?.value || 0);
    const loraLow = String(st.lora || 'auto').toLowerCase();
    const defSteps = (loraLow === 'none') ? 20 : 8;
    baseSteps = rawSteps > 0 ? rawSteps : defSteps;
    stage2Steps = Math.max(Math.min(baseSteps, 4), Math.ceil(baseSteps * dn));
  }
  el.textContent = `预计二段高分精修约 ${stage2Steps} 步（总 ${baseSteps} 步 × denoise ${dn.toFixed(2)}，至少 4 步）`;
}

export function syncControlField(kind, field, val) {
  const st = state[kind];
  if (!st) return;
  if (field === 'controlnet') st.controlnet = String(val || 'off');
  else if (field === 'strength') st.controlStrength = Math.max(0.1, Math.min(2.0, numOr(val, 1.0)));
  else if (field === 'start') st.controlStart = Math.max(0, Math.min(1, numOr(val, 0)));
  else if (field === 'end') st.controlEnd = Math.max(0, Math.min(1, numOr(val, 1)));
  renderControlUi(kind);
  invokeAction('schedulePreview');
}

export function clearControlMedia(kind) {
  const st = state[kind];
  if (!st) return;
  st.controlMedia = '';
  st.controlName = '';
  renderControlUi(kind);
  invokeAction('schedulePreview');
}

export function renderControlUi(kind) {
  const st = state[kind];
  if (!st) return;
  const px = kind === 'video' ? 'pv' : 'ps';
  const sel = document.getElementById(px + 'Controlnet');
  if (sel && document.activeElement !== sel && [...(sel.options || [])].some(o => o.value === (st.controlnet || 'off'))) {
    sel.value = st.controlnet || 'off';
  }
  const on = (st.controlnet && st.controlnet !== 'off') || !!st.controlMedia;
  document.getElementById(px + 'CnOpts')?.classList?.toggle('hidden', !on);
  const btn = document.getElementById(px + 'CtrlMediaBtn');
  if (btn) btn.textContent = st.controlName || '选择引导视频或图片';
  document.getElementById(px + 'CtrlClrBtn')?.classList?.toggle('hidden', !st.controlMedia);
  const badge = document.getElementById(px + 'CnBadge');
  if (badge) badge.textContent = on ? `${st.controlStrength ?? 1.0}` : '关闭';
}

export function addDialItem(kind, item = null) {
  if (!state[kind]) return;
  if (!Array.isArray(state[kind].dials)) state[kind].dials = [];
  const avail = appStatus?.models?.available_dials || [];
  state[kind].dials.push({
    file: String(item?.file || avail[0]?.filename || ''),
    strength: item?.strength != null ? numOr(item.strength, 1.0) : 1.0,
    hold: !!item?.hold
  });
  renderDialList(kind);
  invokeAction('schedulePreview');
}

export function updateDialItem(kind, idx, field, val) {
  const list = state[kind]?.dials || [];
  if (!list[idx]) return;
  if (field === 'file') list[idx].file = String(val || '');
  else if (field === 'strength') list[idx].strength = Math.max(-5, Math.min(5, numOr(val, 1.0)));
  else if (field === 'hold') list[idx].hold = !!val;
  renderDialList(kind);
  invokeAction('schedulePreview');
}

export function removeDialItem(kind, idx) {
  if (!state[kind]?.dials) return;
  state[kind].dials.splice(idx, 1);
  renderDialList(kind);
  invokeAction('schedulePreview');
}

export function _serializeDials(kind) {
  return (state[kind]?.dials || [])
    .filter(d => d && String(d.file || '').trim())
    .map(d => ({
      file: String(d.file).trim(),
      strength: Number.isFinite(Number(d.strength)) ? Number(d.strength) : 1.0,
      hold: !!d.hold
    }));
}

export function renderDialList(kind) {
  const px = kind === 'video' ? 'pv' : (kind === 'swap' ? 'ps' : 'pi');
  const box = document.getElementById(px + 'DialsList');
  const cntEl = document.getElementById(px + 'DialCnt');
  const list = state[kind]?.dials || [];
  if (cntEl) cntEl.textContent = list.length ? `${list.length} 项` : '关闭';
  if (!box) return;
  const dials = appStatus?.models?.available_dials || [];
  if (!list.length) {
    box.innerHTML = '';
    return;
  }
  box.innerHTML = list.map((item, idx) => {
    const curFile = String(item?.file || '');
    const curKnown = dials.some(d => d.filename === curFile);
    const optsHtml = `<option value="">选择 Dial...</option>`
      + (curFile && !curKnown ? `<option value="${esc(curFile)}" selected data-i18n-skip>${esc(curFile)}</option>` : '')
      + dials.map(d => `<option value="${esc(d.filename)}"${d.filename === curFile ? ' selected' : ''} data-i18n-skip>${esc(d.filename)}</option>`).join('');
    const stVal = item?.strength != null ? item.strength : 1.0;
    return `
      <div class="flex-control-row" style="display:flex;gap:5px;align-items:center;min-width:0;max-width:100%;">
        <select class="flex-fill-sel" style="flex:1 1 0%;min-width:0;" onchange="updateDialItem('${kind}',${idx},'file',this.value)">${optsHtml}</select>
        <input type="number" class="mono" value="${esc(stVal)}" step="0.1" min="-5" max="5" style="width:58px;flex-shrink:0;" title="Dial 方向强度" oninput="updateDialItem('${kind}',${idx},'strength',this.value)" />
        <label style="display:flex;align-items:center;gap:3px;font-size:11.5px;white-space:nowrap;cursor:pointer;flex-shrink:0;" title="开启 :hold 正交锁定当前特征方向"><input type="checkbox"${item?.hold ? ' checked' : ''} onchange="updateDialItem('${kind}',${idx},'hold',this.checked)" /> <span data-i18n-skip>:hold</span></label>
        <button type="button" class="btn btn-sm" style="flex-shrink:0;" onclick="removeDialItem('${kind}',${idx})" title="移除此 Dial">×</button>
      </div>`;
  }).join('');
}

export function syncSparkReblockReuse(kind, val) {
  const st = state[kind];
  if (!st) return;
  st.sparkReblockReuse = (val === 'off') ? 'off' : 'on';
  const el = document.getElementById((kind === 'video' ? 'pv' : 'ps') + 'SparkReblockReuse');
  if (el && document.activeElement !== el) el.value = st.sparkReblockReuse;
  invokeAction('schedulePreview');
}

export function toggleChainedUpscale(kind, enabled) {
  const st = state[kind];
  if (!st) return;
  if (enabled) {
    if (kind === 'video' || kind === 'swap') st.upscaleMode = 'pixel';
    const next = (st.upscaler && st.upscaler !== 'off') ? st.upscaler : (st.lastUpscaler || 'relayvsr');
    syncChainedUpscale(kind, 'upscaler', next);
  } else {
    if ((kind === 'video' || kind === 'swap') && st.upscaleMode === 'pixel') st.upscaleMode = 'off';
    syncChainedUpscale(kind, 'upscaler', 'off');
  }
}

export function syncChainedUpscale(kind, field, val) {
  const st = state[kind];
  if (!st) return;
  if (field === 'upscaler') {
    const v = String(val || 'off');
    if (v !== 'off') {
      st.lastUpscaler = v;
      if (kind === 'video' || kind === 'swap') st.upscaleMode = 'pixel';
    } else if ((kind === 'video' || kind === 'swap') && st.upscaleMode === 'pixel') {
      st.upscaleMode = 'off';
    }
    st.upscaler = v;
  } else if (field === 'scale') st.upscalerScale = Number(val) || 2;
  else if (field === 'quant') st.upscalerQuant = String(val || 'int8');
  else if (field === 'detail') st.upscalerDetail = Math.max(0, Math.min(1, numOr(val, 1.0)));
  else if (field === 'interval') st.upscalerInterval = Math.max(1, Math.min(120, Math.round(numOr(val, 15))));
  else if (field === 'colorFix') st.upscalerColorFix = String(val || 'lab');
  else if (field === 'tile') st.upscalerTile = Math.max(0, Math.round(Number(val) || 0));

  const mapIds = {
    swap: { upscaler: ['bSwapUpscaler', 'psUpscaler'], scale: ['psUpScale'], quant: ['psUpQuant'], detail: ['psUpDetail'], interval: ['psUpInterval'], colorFix: ['psUpColorFix'], tile: ['psUpTile'] },
    video: { upscaler: ['bVidUpscaler', 'pvUpscaler'], scale: ['pvUpScale'], quant: ['pvUpQuant'], detail: ['pvUpDetail'], interval: ['pvUpInterval'], colorFix: ['pvUpColorFix'], tile: ['pvUpTile'] },
    image: { upscaler: ['bImgUpscaler', 'piUpscaler'], scale: ['piUpScale'], quant: ['piUpQuant'], detail: ['piUpDetail'], colorFix: ['piUpColorFix'], tile: ['piUpTile'] }
  }[kind];
  if (mapIds?.[field]) {
    const vMap = {
      upscaler: st.upscaler,
      scale: String(st.upscalerScale),
      quant: st.upscalerQuant,
      detail: String(st.upscalerDetail),
      interval: String(st.upscalerInterval),
      colorFix: st.upscalerColorFix,
      tile: String(st.upscalerTile)
    };
    mapIds[field].forEach(id => {
      const el = document.getElementById(id);
      if (el && document.activeElement !== el) el.value = vMap[field];
    });
  }
  _refreshChainedUpscaleUi(kind);
  invokeAction('schedulePreview');
}

export function onWinModeChange(prefix) {
  const m = document.getElementById(prefix + 'WinMode').value;
  document.getElementById(prefix + 'WinManualRow').classList.toggle('hidden', m !== 'manual');
  if (prefix === 'pv' && m !== 'auto') state.video.proCustomized = true;
  invokeAction('enforceManualFoolproofing');
  invokeAction('updateBeginnerSyncBanner');
  invokeAction('schedulePreview');
}

export function refreshOom() {
  invokeAction('schedulePreview');
}

export function autoFixOom() {
  const vp = lastPreviewPlan?.vram_plan;
  if (vp?.commit_tight) {
    openModal('settingsModal');
    toast('可在设置中开启 text=int4 减压');
    return;
  }
  if (task === 'video') {
    if (mode === 'pro' && document.getElementById('pvWinMode')?.value === 'off' && !document.getElementById('pvDwd')?.value) {
      document.getElementById('pvWinMode').value = 'auto';
      document.getElementById('pvWinManualRow').classList.add('hidden');
      toast('已切回「自动滑窗」，防止长视频爆显存');
    } else {
      invokeAction('syncVidField', 'mp', '0.5');
      toast('已调整为 0.5 MP 安全档位');
    }
  } else if (task === 'swap') {
    if (mode === 'pro' && document.getElementById('psWinMode')?.value === 'off') {
      document.getElementById('psWinMode').value = 'auto';
      document.getElementById('psWinManualRow').classList.add('hidden');
      toast('换人已切回「自动滑窗」');
    } else {
      invokeAction('syncSwapField', 'mp', '0.5');
      toast('已调整为 0.5 MP 安全档位');
    }
  } else {
    openModal('settingsModal');
    toast('可在设置中开启 text=int4 减压或调低显存安全线');
  }
  invokeAction('schedulePreview', true);
}

export function autoRecipeLabel() {
  const plan = store?.lastPreviewPlan || globalThis.lastPreviewPlan;
  const eff = plan?.effective || {};
  const loraLow = String(eff.lora || state.video?.lora || '').toLowerCase();
  const ckptLow = String(eff.checkpoint || '').toLowerCase();
  const famLow = String(eff.lora_family || '').toLowerCase();
  const roleLow = String(eff.ckpt_role || '').toLowerCase();
  const stepDesc = (eff.step_desc && eff.step_desc !== '自动步') ? eff.step_desc : '';
  const suffix = stepDesc ? ` · ${stepDesc}` : '';

  let tag = '省心防爆';
  if (loraLow.includes('fl2v_turbo_8step') || famLow === 'lightx2v' || loraLow.includes('lightx2v')) {
    tag = 'LightX2V 极速8步';
  } else if (loraLow.includes('ref2v_turbo_4step') || loraLow.includes('4step')) {
    tag = 'Ref2V Turbo 4步';
  } else if (loraLow.includes('ref2v_turbo_8step') || loraLow.includes('ref2v_turbo')) {
    tag = 'Ref2V Turbo 8步';
  } else if (loraLow.includes('anyflow') || famLow === 'anyflow2') {
    tag = 'AnyFlow 流畅';
  } else if (loraLow.includes('pika') || famLow.startsWith('pika')) {
    tag = 'Pika 极速';
  } else if (roleLow === 'ref2va' || ckptLow.includes('ref2v') || ckptLow.includes('singularity') || ckptLow.includes('omniref') || ckptLow.includes('fasth3')) {
    tag = 'Ref2V 多参底座';
  } else if (eff.checkpoint && eff.checkpoint !== 'auto') {
    tag = '原生底座直出';
  }
  return `自动推荐（${tag}${suffix}）`;
}

export function updateAutoRecipeLabel() {
  const sel = document.getElementById('bVidRecipe');
  if (!sel) return;
  const opts = Array.from(sel.options || sel.querySelectorAll?.('option') || []);
  const first = opts.find(o => o.value === '') || opts[0];
  if (first && first.value === '') first.textContent = autoRecipeLabel();
}

registerActions({
  renderTopHardware,
  inferLoraFamilyJs,
  inferCkptPrecisionJs,
  inferVideoTargetRoleJs,
  buildGroupedLoraHtml,
  populateModelSelectors,
  renderExtraLoras,
  addExtraLora,
  updateExtraLora,
  removeExtraLora,
  _serializeExtraLoras,
  populateRefmodSelects,
  refreshCompatibilitySelects,
  syncStepCacheKnobVisibility,
  updateImgEngineBadge,
  autoRecipeLabel,
  updateAutoRecipeLabel,
  mountStage,
  renderProRail,
  stepCardsOf,
  syncRailActive,
  syncRailFromDom,
  expandStep,
  resetSteps,
  setCardSummary,
  updateStepSummaries,
  setMode,
  getSwapCtaLabel,
  setTask,
  syncBatchField,
  syncBatchUiFromState,
  _calcPipelineSizeInfo,
  _calcUpscaledSizeLabel,
  _resolveBoundLatentUpscaler,
  _refreshChainedUpscaleUi,
  setLatentUpscaleEnabled,
  setChainedUpscaleMode,
  syncLatentUpscale,
  _refreshRefineStepsHint,
  syncControlField,
  clearControlMedia,
  renderControlUi,
  addDialItem,
  updateDialItem,
  removeDialItem,
  _serializeDials,
  renderDialList,
  syncSparkReblockReuse,
  toggleChainedUpscale,
  syncChainedUpscale,
  onWinModeChange,
  refreshOom,
  autoFixOom,
  enhanceSearchSelect,
  initSearchableLoraSelects,
  syncSearchSelect,
  syncAllSearchSelects,
});
