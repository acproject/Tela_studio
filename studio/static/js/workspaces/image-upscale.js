/* ============================================================================
 * Tela Studio Image Gen & Standalone Native Upscaler Workspaces
 * ========================================================================== */

import { state } from '../core/store-schema.js';
import {
  esc,
  numOr,
  toast,
  registerActions,
  invokeAction,
  getActiveCanvasSize,
  refreshResolutionLabels,
  _refreshCustomSizeUi,
  buildThumbUrl,
} from '../core/binding-actions.js';
import { callApiJson } from '../core/api-stream.js';
import {
  _refreshChainedUpscaleUi,
  refreshCompatibilitySelects,
  syncSearchSelect,
  updateImgEngineBadge,
  updateStepSummaries,
} from '../components/shared-panels.js';
import {
  _refChipOrdHtml,
  attachRefReorderHandlers,
  captureDraftPrompt,
  thumbAttrs,
} from '../components/media-prompt.js';

function _iuGetI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

/* ================= IMAGE GEN WORKSPACE ================= */

export function setImgSubmode(sub) {
  state.image.submode = sub === 'inpaint' ? 'inpaint' : 'standard';
  document.querySelectorAll('#bImgSubSeg .seg-item, #pImgSubSeg .seg-item').forEach(b => b.classList.toggle('active', b.dataset.val === state.image.submode));
  document.getElementById('bi-inp-box')?.classList.toggle('hidden', state.image.submode !== 'inpaint');
  document.getElementById('pi-inp-box')?.classList.toggle('hidden', state.image.submode !== 'inpaint');
  if (state.image.submode === 'inpaint' && state.image.lora === 'none') state.image.lora = 'auto';
  else if (state.image.submode === 'standard' && state.image.lora === 'auto') state.image.lora = 'none';
  updateImgEngineBadge();
  refreshCompatibilitySelects();
  invokeAction('schedulePreview');
}

export function syncImgField(field, val) {
  if (field === 'prompt') {
    const txt = String(val ?? '');
    state.image.prompt = txt;
    ['bImgPrompt', 'pImgPrompt'].forEach(id => {
      const el = document.getElementById(id);
      if (el && el.value !== txt) el.value = txt;
    });
  }
  if (field === 'aspect') {
    state.image.aspect = val;
    ['bImgAspect', 'pImgAspect'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== val) el.value = val; });
  }
  if (field === 'mp') {
    state.image.mp = val;
    ['bImgMp', 'pImgMp'].forEach(id => { const el = document.getElementById(id); if (el && el.value !== val) el.value = val; });
  }
  if (field === 'lora') {
    state.image.lora = val;
    const bL = document.getElementById('bImgLora'); if (bL) bL.value = val;
    const pL = document.getElementById('piLora'); if (pL) pL.value = val;
    syncSearchSelect('bImgLora');
    syncSearchSelect('piLora');
    document.getElementById('bImgLoraStr')?.classList?.toggle('hidden', val === 'none');
  }
  if (field === 'loraStr') {
    const raw = String(val ?? '').trim();
    if (raw === '' || raw.endsWith('.') || raw === '-') return;
    state.image.loraStr = numOr(raw, 0.8);
    const bEl = document.getElementById('bImgLoraStr');
    const pEl = document.getElementById('piLoraStr');
    if (bEl && document.activeElement !== bEl) bEl.value = val;
    if (pEl && document.activeElement !== pEl) pEl.value = val;
  }
  if (field === 'colorMatch') {
    const cm = val === 'reinhard' ? 'reinhard' : 'off';
    state.image.colorMatch = cm;
    const bCm = document.getElementById('bImgColorMatch');
    const pCm = document.getElementById('piColorMatch');
    if (bCm && bCm.value !== cm) bCm.value = cm;
    if (pCm && pCm.value !== cm) pCm.value = cm;
  }

  const isSource = state.image.aspect === 'source' || state.image.mp === 'source';
  const sz = getActiveCanvasSize('image');
  const bPill = document.getElementById('bImgSizePill');
  const pPill = document.getElementById('pImgSizePill');
  if (bPill) bPill.textContent = sz;
  if (pPill) {
    if (state.image.aspect === 'custom') pPill.textContent = `自定义 (${sz})`;
    else if (isSource) {
      const aLbl = state.image.aspect === 'source' ? '原图比例' : state.image.aspect;
      const mLbl = state.image.mp === 'source' ? '原图像素' : String(state.image.mp || '4mp').toUpperCase();
      pPill.textContent = `${aLbl} · ${mLbl} (${sz})`;
    } else {
      pPill.textContent = `${state.image.aspect} · ${String(state.image.mp || '4mp').toUpperCase()} (${sz})`;
    }
  }
  refreshResolutionLabels();
  _refreshCustomSizeUi('image');
  _refreshChainedUpscaleUi('image');
  invokeAction('schedulePreview');
}

export function renderImgRefList() {
  const len = state.image.refs.length;
  const html = state.image.refs.map((x, i) => `
    <div class="ref-chip" draggable="true" data-ref-group="imgRef" data-ref-idx="${i}" title="可拖动调整参考顺序">
      <div style="display:flex;align-items:center;gap:8px;min-width:0;">
        <span class="ref-drag-handle" data-i18n-skip>⋮⋮</span>
        <img ${thumbAttrs(x.url, x.name, x.thumbUrl)} /><span class="badge b-blue mono">&lt;Picture ${i + 1}&gt;</span>
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(x.name)}</span>
      </div>
      <div style="display:flex;align-items:center;gap:4px;flex-shrink:0;">
        <select style="width:auto;min-width:66px;padding:2px 4px;font-size:11px;" onchange="setRefItemMod('imgRef',${i},'sizeMode',this.value)"><option value="">Auto</option><option value="match"${x.sizeMode === 'match' ? ' selected' : ''} data-i18n-skip>:match</option><option value="max"${x.sizeMode === 'max' ? ' selected' : ''} data-i18n-skip>:max</option></select>
        <button type="button" class="btn btn-sm${x.promptOnly ? ' btn-blue' : ''}" style="padding:1px 6px;font-size:11px;" title="纯语义读入提示词（不编码潜空间）" onclick="event.stopPropagation();toggleRefPromptOnly('imgRef',${i})" data-i18n-skip>:prompt</button>
        ${_refChipOrdHtml('imgRef', i, len)}
        <button class="btn btn-sm" onclick="event.stopPropagation();state.image.refs.splice(${i},1);renderImgRefList();updateCli()">×</button>
      </div>
    </div>`).join('');
  document.getElementById('bImgRefList').innerHTML = html;
  document.getElementById('pImgRefList').innerHTML = html;
  attachRefReorderHandlers(['bImgRefList', 'pImgRefList'], 'imgRef');
  updateStepSummaries();
}

export function syncInpaintField(kind, field, val) {
  const st = state[kind];
  if (!st) return;
  if (field === 'denoise') st.denoise = Math.max(0.05, Math.min(1.0, Number(val) || 0.75));
  else if (field === 'maskGrow') st.maskGrow = Math.max(0, Math.min(128, Math.round(Number(val) || 0)));
  else if (field === 'maskFeather') st.maskFeather = Math.max(0, Math.min(128, Math.round(Number(val) || 0)));
  else if (field === 'maskInvert') st.maskInvert = !!val;
  else if (field === 'facefix') st.facefix = !!val;
  else if (field === 'diffDiffusion') st.diffDiffusion = val || 'auto';

  const px = kind === 'video' ? ['bv', 'pv'] : ['bi', 'pi'];
  px.forEach(p => {
    const syncNum = (s, v) => { const el = document.getElementById(p + s); if (el && document.activeElement !== el) el.value = String(v); };
    const syncChk = (s, v) => { const el = document.getElementById(p + s); if (el) el.checked = !!v; };
    syncNum('Denoise', st.denoise);
    syncNum('MaskGrow', st.maskGrow);
    syncNum('MaskFeather', st.maskFeather);
    syncChk('MaskInv', st.maskInvert);
    syncChk('Facefix', st.facefix);
    const ddEl = document.getElementById(p + 'DiffDiff');
    if (ddEl) ddEl.value = st.diffDiffusion || 'auto';
  });
  invokeAction('schedulePreview');
}

export function renderInpaintDrops(kind) {
  const st = state[kind];
  if (!st) return;
  const isVid = kind === 'video';
  const cIds = isVid ? ['bVidCanvasDrop', 'pVidCanvasDrop'] : ['bImgCanvasDrop', 'pImgCanvasDrop'];
  const mIds = isVid ? ['bVidMaskDrop', 'pVidMaskDrop'] : ['bImgMaskDrop', 'pImgMaskDrop'];
  const cThumb = st.canvasThumbUrl || buildThumbUrl(st.canvasUrl, '', 360);
  const mThumb = st.maskThumbUrl || buildThumbUrl(st.maskUrl, '', 360);
  const cHtml = st.canvasUrl
    ? `${isVid && st.canvasName.match(/\.(mp4|mov|mkv|webm)$/i) ? `<img class="drop-thumb" loading="lazy" src="${esc(cThumb)}" data-fallback-src="${esc(st.canvasUrl)}" onerror="onThumbImgError(this)" />` : `<img class="drop-thumb" ${thumbAttrs(st.canvasUrl, st.canvasName, cThumb)} />`}<span class="drop-replace" onclick="event.stopPropagation();pickFile('${isVid ? 'vidCanvas' : 'imgCanvas'}')">更换</span><div style="display:flex;gap:6px;width:100%;justify-content:space-between;align-items:center;"><span style="font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(st.canvasName)}</span><button type="button" class="btn btn-sm" onclick="event.stopPropagation();state['${kind}'].canvasPath='';state['${kind}'].canvasUrl='';state['${kind}'].canvasThumbUrl='';state['${kind}'].canvasName='';renderInpaintDrops('${kind}');schedulePreview()">清除</button></div>`
    : `<div style="font-weight:600;">${isVid ? '原视频底板 (--canvas)' : '待修改底图 (--canvas)'}</div><div class="sub">${isVid ? '自动保留原视频音轨' : 'PNG / JPG'}</div>`;
  const mHtml = st.maskUrl
    ? `${st.maskName.match(/\.(mp4|mov|mkv|webm)$/i) ? `<img class="drop-thumb" loading="lazy" src="${esc(mThumb)}" data-fallback-src="${esc(st.maskUrl)}" onerror="onThumbImgError(this)" />` : `<img class="drop-thumb" ${thumbAttrs(st.maskUrl, st.maskName, mThumb)} />`}<span class="drop-replace" onclick="event.stopPropagation();pickFile('${isVid ? 'vidMask' : 'imgMask'}')">更换</span><div style="display:flex;gap:6px;width:100%;justify-content:space-between;align-items:center;"><span style="font-size:11.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(st.maskName)}</span><button type="button" class="btn btn-sm" onclick="event.stopPropagation();state['${kind}'].maskPath='';state['${kind}'].maskUrl='';state['${kind}'].maskThumbUrl='';state['${kind}'].maskName='';renderInpaintDrops('${kind}');schedulePreview()">清除</button></div>`
    : `<div style="font-weight:600;">黑白遮罩 (--mask)</div><div class="sub">白=重绘 · 黑=保留</div>`;
  cIds.forEach(id => { const el = document.getElementById(id); if (el) { el.innerHTML = cHtml; el.classList.toggle('filled', !!st.canvasUrl); } });
  mIds.forEach(id => { const el = document.getElementById(id); if (el) { el.innerHTML = mHtml; el.classList.toggle('filled', !!st.maskUrl); } });
}

export async function aiImagePrompt(btn) {
  const i18n = _iuGetI18n();
  const orig = i18n.sourceText(btn);
  btn.disabled = true; btn.textContent = '生成中...';
  try {
    const submode = state.image.submode || 'standard';
    const facefix = !!state.image.facefix;
    const aspect = state.image.aspect || '';
    const lang = i18n?.language || '';
    const res = state.image.refs.length > 0
      ? await callApiJson('/api/ai-write-prompt', {
          method: 'POST',
          body: JSON.stringify({ mode: 'image', images: state.image.refs.map(x => x.path), user_text: state.image.prompt, image_submode: submode, facefix, aspect, language: lang })
        })
      : await callApiJson('/api/polish-prompt', {
          method: 'POST',
          body: JSON.stringify({ mode: 'image', raw_text: state.image.prompt, image_submode: submode, facefix, aspect, language: lang })
        });
    syncImgField('prompt', res.prompt);
    captureDraftPrompt('image', res.prompt);
    toast('AI 摄影提示词已写入');
  } catch (err) { toast(err.message); }
  finally { btn.disabled = false; btn.textContent = orig; }
}

export function fillImgTemplate() {
  const sub = state.image.submode || 'standard';
  const refsN = Array.isArray(state.image.refs) ? Math.min(9, state.image.refs.length) : 0;
  if (sub === 'inpaint' && state.image.facefix) {
    syncImgField('prompt', 'Restore sharp natural facial features, clear eyes, and authentic skin pores inside the masked area, seamlessly matching the surrounding skin tone, directional lighting, and subtle film grain.');
    return;
  }
  if (sub === 'inpaint') {
    const msg = refsN > 0
      ? 'Seamlessly blend the clothing and surface details from <Picture 1> into the masked area, matching the surrounding perspective, ambient lighting, shadows, and natural film grain.'
      : 'Restore crisp, seamless visual details inside the masked area so the new surface matches surrounding perspective, directional lighting, color grading, and natural texture.';
    syncImgField('prompt', msg);
    return;
  }
  if (refsN >= 2) {
    const picTags = Array.from({ length: refsN }, (_, i) => `<Picture ${i + 1}>`).join(' and ');
    syncImgField('prompt', `Front three-quarter medium shot combining ${picTags} in one unified still photograph, preserving each subject's exact identity, garment fabrics, and proportions, lit by soft directional window light with shallow depth of field and crisp natural skin texture.`);
    return;
  }
  if (refsN === 1) {
    syncImgField('prompt', 'Front three-quarter medium close-up editorial portrait of the character from <Picture 1>, keeping exact facial structure, hairstyle, and outfit fabric weave, illuminated by soft natural side window light against an uncluttered neutral backdrop, captured on a 50mm lens f/1.8 with subtle fine film grain.');
    return;
  }
  syncImgField('prompt', 'Front three-quarter medium close-up studio editorial portrait, shot on 50mm lens f/1.8, soft natural window side lighting illuminating crisp woven wool fabric and authentic skin texture, calm uncluttered warm gray backdrop, subtle fine film grain.');
}

/* ================= STANDALONE NATIVE UPSCALER WORKSPACE ================= */

export function syncUpscaleField(field, val) {
  const u = state.upscale;
  if (field === 'upscaler') u.upscaler = String(val || 'relayvsr');
  else if (field === 'scale') u.scale = Number(val) || 2;
  else if (field === 'quant') u.quant = String(val || 'int8');
  else if (field === 'detail') u.detail = Math.max(0, Math.min(1, numOr(val, 1.0)));
  else if (field === 'interval') u.interval = Math.max(1, Math.round(numOr(val, 15)));
  else if (field === 'colorFix') u.colorFix = String(val || 'lab');
  else if (field === 'batchSize') u.batchSize = Math.max(0, Math.round(numOr(val, 0)));
  else if (field === 'overlap') u.overlap = Math.max(0, Math.round(numOr(val, 2)));
  else if (field === 'tile') u.tile = Math.max(0, Math.round(numOr(val, 0)));
  else if (field === 'tileOverlap') u.tileOverlap = Math.max(0, Math.round(numOr(val, 64)));
  else if (field === 'noise') u.noise = Math.max(0, Math.min(2, numOr(val, 1.0)));

  const upLow = String(u.upscaler || '').toLowerCase();
  const isRelay = !upLow.includes('seedvr2');
  const isRelayX4 = isRelay && (upLow.includes('relayvsr-x4') || upLow.includes('relayvsr_x4'));
  if (isRelay) u.scale = isRelayX4 ? 4 : 2;
  [['bUpEngine', 'puEngine', u.upscaler], ['bUpScale', 'puScale', String(u.scale)], ['bUpQuant', 'puQuant', u.quant]].forEach(([a, b, v]) => {
    const ea = document.getElementById(a), eb = document.getElementById(b);
    if (ea) ea.value = v;
    if (eb) eb.value = v;
  });
  ['bUpScale', 'puScale'].forEach(id => { const el = document.getElementById(id); if (el) el.disabled = isRelay; });
  [
    ['Detail', u.detail], ['Interval', u.interval], ['Batch', u.batchSize],
    ['Overlap', u.overlap], ['Tile', u.tile], ['TileOverlap', u.tileOverlap], ['Noise', u.noise],
  ].forEach(([sfx, v]) => {
    ['bUp' + sfx, 'pu' + sfx].forEach(id => {
      const el = document.getElementById(id);
      if (el && document.activeElement !== el) el.value = v;
    });
  });
  ['bUpColorFix', 'puColorFix'].forEach(id => { const el = document.getElementById(id); if (el) el.value = u.colorFix; });
  document.getElementById('bUpRelayRow')?.classList.toggle('hidden', !isRelay);
  document.getElementById('bUpSeedRow')?.classList.toggle('hidden', isRelay);
  document.getElementById('puRelayOptsRow')?.classList.toggle('hidden', !isRelay);
  document.getElementById('puSeedOptsRow')?.classList.toggle('hidden', isRelay);
  invokeAction('schedulePreview');
}

export function renderUpscaleDrops() {
  const u = state.upscale;
  const isVid = u.inputMediaType === 'video' || /\.(mp4|mov|mkv|webm|avi)$/i.test(u.inputName || '');
  const metaTxt = (u.inputMeta?.width && u.inputMeta?.height) ? `${u.inputMeta.width}×${u.inputMeta.height}` : '';
  const uThumb = u.inputThumbUrl || buildThumbUrl(u.inputUrl, '', 360);
  const html = u.inputUrl
    ? `${isVid ? `<img class="drop-thumb" loading="lazy" src="${esc(uThumb)}" data-fallback-src="${esc(u.inputUrl)}" onerror="onThumbImgError(this)" />` : `<img class="drop-thumb" ${thumbAttrs(u.inputUrl, u.inputName, uThumb)} />`}<span class="drop-replace" onclick="event.stopPropagation();pickFile('upscaleInput')">更换</span>${metaTxt ? `<span class="drop-meta-pill">${metaTxt}</span>` : ''}<div style="display:flex;align-items:center;gap:6px;width:100%;justify-content:space-between;"><span style="font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" data-i18n-skip>${esc(u.inputName)}</span><button type="button" class="btn btn-sm" onclick="event.stopPropagation();clearUpscaleInput()">清除</button></div>`
    : `<div style="font-size:13px;font-weight:600;">拖入 MP4 / MOV 视频或 PNG / JPG 图片</div><div class="sub">原生 RelayVSR / SeedVR2（自动保留原片 FPS 与音轨）</div>`;
  ['bUpDrop', 'pUpDrop'].forEach(id => {
    const el = document.getElementById(id);
    if (el) { el.innerHTML = html; el.classList.toggle('filled', !!u.inputUrl); }
  });
  updateStepSummaries();
}

export function clearUpscaleInput() {
  state.upscale.inputPath = '';
  state.upscale.inputUrl = '';
  state.upscale.inputName = '';
  state.upscale.inputMediaType = '';
  state.upscale.inputMeta = null;
  renderUpscaleDrops();
  invokeAction('schedulePreview');
}

registerActions({
  setImgSubmode,
  syncImgField,
  renderImgRefList,
  syncInpaintField,
  renderInpaintDrops,
  aiImagePrompt,
  fillImgTemplate,
  syncUpscaleField,
  renderUpscaleDrops,
  clearUpscaleInput,
});
