const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

const stripEsmForVm = (src) => src
  .replace(/^[ \t]*import[ \t]+['"][^'"]+['"][ \t]*;?(?:[ \t]*\/\/[^\n]*)?[ \t]*$/gm, '')
  .replace(/^[ \t]*import[ \t]+(?:[^;'"()=\n]+|,\s*\{[^}]*\}|\{[^}]*\})*?\bfrom[ \t]+['"][^'"]+['"][ \t]*;?(?:[ \t]*\/\/[^\n]*)?[ \t]*$/gm, '')
  .replace(/^[ \t]*export[ \t]+\*[^;\n]*;?(?:[ \t]*\/\/[^\n]*)?[ \t]*$/gm, '')
  .replace(/^[ \t]*export[ \t]*\{[^}]*\}(?:[ \t]*from[ \t]+['"][^'"]+['"])?[ \t]*;?(?:[ \t]*\/\/[^\n]*)?[ \t]*$/gm, '')
  .replace(/^[ \t]*export[ \t]+async[ \t]+function\b/gm, 'async function')
  .replace(/^[ \t]*export[ \t]+function\b/gm, 'function')
  .replace(/^[ \t]*export[ \t]+const\b/gm, 'const')
  .replace(/^[ \t]*export[ \t]+let\b/gm, 'let')
  .replace(/^[ \t]*export[ \t]+var\b/gm, 'var')
  .replace(/^[ \t]*export[ \t]+class\b/gm, 'class')
  .replace(/^[ \t]*export[ \t]+default[ \t]+/gm, '');

function makeMockClassList() {
  const set = new Set();
  return {
    _set: set,
    add: (...cs) => cs.forEach((c) => set.add(c)),
    remove: (...cs) => cs.forEach((c) => set.delete(c)),
    contains: (c) => set.has(c),
    toggle: (c, force) => {
      const on = force === undefined ? !set.has(c) : !!force;
      if (on) set.add(c);
      else set.delete(c);
      return on;
    },
  };
}

class MockNode {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.nodeType = 1;
    this.id = '';
    this.className = '';
    this.classList = makeMockClassList();
    this.attrs = {};
    this.dataset = {};
    this.style = {};
    this.children = [];
    this.options = [];
    this.selectedOptions = [];
    this.parentNode = null;
    this.listeners = {};
    this.value = '';
    this.checked = false;
    this.disabled = false;
    this.textContent = '';
    this._innerHTML = '';
    this.src = '';
    this.href = '';
    this.open = false;
    this.paused = true;
    this.currentTime = 0;
    this.readyState = 1;
  }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(v) {
    this._innerHTML = String(v ?? '');
    if (!this._innerHTML) this.children = [];
  }
  getAttribute(k) {
    if (k === 'src' && this.src) return this.src;
    if (k === 'data-fallback-src' && this.dataset.fallbackSrc) return this.dataset.fallbackSrc;
    return this.attrs[k] ?? null;
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === 'id') this.id = String(v);
    if (k.startsWith('data-')) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
  }
  hasAttribute(k) {
    if (k === 'src') return !!this.src || Object.prototype.hasOwnProperty.call(this.attrs, 'src');
    return Object.prototype.hasOwnProperty.call(this.attrs, k);
  }
  removeAttribute(k) {
    delete this.attrs[k];
    if (k === 'src') this.src = '';
  }
  appendChild(child) {
    child.parentNode = this;
    this.children.push(child);
    if (child.tagName === 'OPTION') {
      this.options.push(child);
      if (child.selected || !this.value) this.value = child.value;
    }
    return child;
  }
  insertBefore(newNode, refNode) {
    newNode.parentNode = this;
    const idx = this.children.indexOf(refNode);
    if (idx >= 0) this.children.splice(idx, 0, newNode);
    else this.children.push(newNode);
    return newNode;
  }
  addEventListener(name, fn) {
    (this.listeners[name] = this.listeners[name] || []).push(fn);
  }
  dispatchEvent(ev) {
    for (const fn of this.listeners[ev.type] || []) fn.call(this, ev);
  }
  focus() { this._ownerDoc && (this._ownerDoc.activeElement = this); }
  scrollIntoView() {}
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
  load() { this._loaded = true; }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (sel.split(',').some((s) => {
        const t = s.trim();
        if (t.startsWith('#')) return cur.id === t.slice(1);
        if (t.startsWith('.')) return cur.className.split(/\s+/).includes(t.slice(1)) || cur.classList.contains(t.slice(1));
        return false;
      })) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.children || []) {
        if (sel.split(',').some((s) => {
          const t = s.trim();
          if (t.startsWith('#')) return c.id === t.slice(1);
          if (t.startsWith('.')) return c.className.split(/\s+/).includes(t.slice(1)) || c.classList.contains(t.slice(1));
          return c.tagName === t.toUpperCase();
        })) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
}

function createFrontendEnv() {
  const order = JSON.parse(read('studio/static/js/module_order.json'));
  const els = new Map();
  const docListeners = {};
  const doc = {
    activeElement: null,
    pictureInPictureElement: null,
    hidden: false,
    readyState: 'loading',
    createElement(tag) {
      const n = new MockNode(tag);
      n._ownerDoc = doc;
      return n;
    },
    getElementById(id) {
      if (!els.has(id)) {
        const n = new MockNode(id.includes('Lora') || id.includes('Delay') ? 'select' : 'div');
        n.id = id;
        n._ownerDoc = doc;
        els.set(id, n);
      }
      return els.get(id);
    },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    addEventListener(name, fn) { (docListeners[name] = docListeners[name] || []).push(fn); },
  };
  const win = {
    _studioBootStarted: false,
    addEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
  };
  const fetches = [];
  const timers = [];
  const ctx = vm.createContext({
    window: win,
    document: doc,
    globalThis: null,
    console,
    navigator: { clipboard: { writeText: async () => {} } },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    Event: class Event { constructor(type, opts = {}) { this.type = type; this.bubbles = !!opts.bubbles; } stopPropagation() {} preventDefault() {} },
    EventSource: class EventSource { constructor(u) { this.url = u; } close() {} },
    FormData: class FormData { constructor() { this.entries = []; } append(k, v) { this.entries.push([k, v]); } },
    confirm: () => true,
    setTimeout: (fn, ms) => { const id = timers.length + 1; timers.push({ id, fn, ms, cleared: false }); return id; },
    clearTimeout: (id) => { const t = timers.find((x) => x.id === id); if (t) t.cleared = true; },
    setInterval: () => 1,
    clearInterval: () => {},
    requestAnimationFrame: (fn) => fn(),
    I18n: { text: (s) => s, sourceText: (el) => el?.textContent || '', taskText: (s) => s, protect: (s) => s, ready: Promise.resolve() },
    fetch: async (url, opts = {}) => {
      fetches.push({ url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
      return { ok: true, json: async () => ({ ok: true, items: [], auto_shutdown: { enabled: false, delay_sec: 180, countdown_active: false, remaining_sec: 0 }, starred: true, prompt: 'AI swapped' }) };
    },
    URLSearchParams,
    encodeURIComponent,
    decodeURIComponent,
    Math, Number, String, Array, Object, Set, Map, WeakMap, JSON, Promise, Date, RegExp, Error, TypeError,
  });
  ctx.globalThis = ctx;
  ctx.window = ctx;

  for (const rel of order) {
    const norm = rel.startsWith('studio/static/') ? rel : `studio/static/${rel.replace(/^\/+/, '')}`;
    vm.runInContext(stripEsmForVm(read(norm)), ctx);
  }
  return { ctx, doc, els, fetches, timers, docListeners };
}

test('Deliverable 1: compat polyfills, 8s boot watchdog & resilient openModal', async () => {
  const html = read('studio/static/index.html');
  const compatIdx = html.indexOf('<script data-compat-init>');
  const i18nIdx = html.indexOf('<script src="/static/i18n.js?v=0.5.1">');
  assert.ok(compatIdx > 0 && compatIdx < i18nIdx, 'compat script must load before i18n.js');

  const compatCode = html.match(/<script data-compat-init>([\s\S]*?)<\/script>/)[1];
  const timers = [];
  const dot = { className: 'dot' };
  const gpu = { textContent: '' };
  const ObjFn = function (v) { return Object(v); };
  ObjFn.defineProperty = Object.defineProperty;
  ObjFn.prototype = Object.prototype;
  const StrFn = function (v) { return String(v); };
  StrFn.prototype = { replace: String.prototype.replace, split: String.prototype.split };
  const sandbox = {
    window: null,
    Object: ObjFn,
    Array: { prototype: {} },
    String: StrFn,
    TypeError, Number, Math,
    document: { getElementById: (id) => (id === 'topDot' ? dot : (id === 'topGpuTxt' ? gpu : null)) },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return 99; },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(compatCode, sandbox);

  assert.equal(typeof sandbox.Object.hasOwn, 'function');
  assert.equal(sandbox.Object.hasOwn({ a: 1 }, 'a'), true);
  assert.equal(sandbox.Object.hasOwn({ a: 1 }, 'b'), false);
  assert.equal(sandbox.Array.prototype.at.call([10, 20, 30], -1), 30);
  assert.equal(sandbox.String.prototype.replaceAll.call('a-b-a', 'a', 'c'), 'c-b-c');
  assert.equal(timers[0].ms, 8000);
  timers[0].fn();
  assert.equal(dot.className, 'dot err');
  assert.ok(gpu.textContent.includes('Ctrl+F5'));

  // No direct Object.hasOwn in i18n.js or system-modals.js
  assert.equal(/\bObject\.hasOwn\b/.test(read('studio/static/i18n.js')), false);
  assert.equal(/\bObject\.hasOwn\b/.test(read('studio/static/js/modals/system-modals.js')), false);

  // openModal catches render failures and always adds .open
  const { ctx, doc } = createFrontendEnv();
  ctx.appStatus = null;
  ctx.renderModelManager = () => { throw new Error('boom'); };
  ctx.fillSettingsModal = () => { throw new Error('boom'); };
  ctx.openModal('modelsModal');
  ctx.openModal('settingsModal');
  assert.equal(doc.getElementById('modelsModal').classList.contains('open'), true);
  assert.equal(doc.getElementById('settingsModal').classList.contains('open'), true);

  // bootStudioApp precedes await i18nReady with initActionDelegation & initModalHost and uses Promise.race
  const mainSrc = read('studio/static/js/main.js');
  assert.ok(mainSrc.indexOf('initActionDelegation()') < mainSrc.indexOf('i18nReady'));
  assert.ok(mainSrc.indexOf('initModalHost()') < mainSrc.indexOf('i18nReady'));
  assert.ok(mainSrc.includes('Promise.race('));
});

test('Deliverable 2: 0.1 MP draft preset across store-schema and index.html', () => {
  const { ctx } = createFrontendEnv();
  const keys = Object.keys(ctx.VIDEO_SIZES);
  assert.equal(keys[0], '0.1');
  assert.equal(ctx.getVideoSize('21:9', '0.1'), '512x224');
  assert.equal(ctx.getVideoSize('16:9', '0.1'), '448x256');
  const html = read('studio/static/index.html');
  for (const id of ['bSwapMp', 'pSwapMp', 'bVidMp', 'pVidMp']) {
    const m = html.match(new RegExp(`<select[^>]*id="${id}"[^>]*>([\\s\\S]*?)<\\/select>`));
    assert.ok(m, id);
    const firstOpt = m[1].match(/<option\s+value="([^"]+)"/);
    assert.equal(firstOpt[1], '0.1', `${id} first option should be 0.1`);
  }
});

test('Deliverable 3: searchable LoRA dropdowns and decimal typing preservation', () => {
  const { ctx, doc } = createFrontendEnv();
  const parent = doc.createElement('div');
  const sel = doc.createElement('select');
  sel.id = 'bVidLora';
  const grp = doc.createElement('optgroup');
  grp.label = 'H3 Style';
  const opt0 = doc.createElement('option'); opt0.value = 'none'; opt0.textContent = '不使用 LoRA';
  const opt1 = doc.createElement('option'); opt1.value = 'cyber_neon_v2.safetensors'; opt1.textContent = 'cyber_neon_v2.safetensors';
  const opt2 = doc.createElement('option'); opt2.value = 'anime_ink_disabled.safetensors'; opt2.textContent = 'anime_ink_disabled.safetensors'; opt2.disabled = true;
  sel.appendChild(opt0);
  grp.appendChild(opt1);
  grp.appendChild(opt2);
  sel.children.push(grp);
  sel.options.push(opt1, opt2);
  parent.appendChild(sel);

  ctx.enhanceSearchSelect(sel);
  const wrap = parent.children[0];
  assert.ok(wrap.classList.contains('ss-wrap') || wrap.className.includes('ss-wrap'));
  assert.equal(sel.classList.contains('ss-native-hidden'), true);
  const btn = wrap.querySelector('.ss-btn');
  const search = wrap.querySelector('.ss-search');
  assert.ok(btn.querySelector('.ss-btn-txt').hasAttribute('data-i18n-skip'));

  // Open menu and search multi-keyword
  btn.dispatchEvent(new ctx.Event('click'));
  assert.equal(wrap.classList.contains('open'), true);
  search.value = 'cyber v2';
  search.dispatchEvent(new ctx.Event('input'));
  const visibleOpts = wrap.querySelectorAll('.ss-opt');
  assert.equal(visibleOpts.length, 1);
  assert.equal(visibleOpts[0].dataset.val, 'cyber_neon_v2.safetensors');
  assert.equal(visibleOpts[0].hasAttribute('data-i18n-skip'), true);

  // Enter selects active option and closes
  search.dispatchEvent({ type: 'keydown', key: 'Enter', preventDefault() {} });
  assert.equal(sel.value, 'cyber_neon_v2.safetensors');
  assert.equal(wrap.classList.contains('open'), false);
  assert.equal(btn.querySelector('.ss-btn-txt').textContent, 'cyber_neon_v2.safetensors');

  // Decimal typing preservation ("0." must not reset focused input value)
  const bStr = doc.getElementById('bSwapLoraStr');
  bStr.value = '0.';
  doc.activeElement = bStr;
  ctx.syncSwapField('loraStr', '0.');
  assert.equal(bStr.value, '0.');
  const pStr = doc.getElementById('pvLoraStr');
  pStr.value = '0.';
  doc.activeElement = pStr;
  ctx.syncVidField('loraStr', '0.');
  assert.equal(pStr.value, '0.');
});

test('Deliverable 4: /api/thumb rendering, PiP-safe releaseStageVideos, mountStage & gallery card preservation', () => {
  const { ctx, doc } = createFrontendEnv();
  assert.equal(
    ctx.buildThumbUrl('/outputs/video/clip.mp4', 42, 360),
    '/api/thumb?src=%2Foutputs%2Fvideo%2Fclip.mp4&w=360&v=42',
  );
  const img = doc.createElement('img');
  img.src = '/api/thumb?src=x';
  img.setAttribute('data-fallback-src', '/outputs/video/x.png');
  ctx.onThumbImgError(img);
  assert.equal(img.src, '/outputs/video/x.png');

  // PiP protection on releaseVideoEl
  const v1 = doc.createElement('video'); v1.src = '/outputs/video/a.mp4';
  const v2 = doc.createElement('video'); v2.src = '/outputs/video/b.mp4';
  doc.pictureInPictureElement = v2;
  ctx.releaseVideoEl(v1);
  ctx.releaseVideoEl(v2);
  assert.equal(v1.src, '');
  assert.equal(v2.src, '/outputs/video/b.mp4');
  doc.pictureInPictureElement = null;

  // Gallery cards use <img loading="lazy"> and zero <video>
  ctx.task = 'video';
  ctx.galleryItems = [
    { kind: 'video', name: 'a.mp4', rel: 'a.mp4', url: '/outputs/video/a.mp4', thumb_url: '/api/thumb?src=%2Foutputs%2Fvideo%2Fa.mp4&w=360', starred: true, elapsed_text: '12.3s' },
    { kind: 'video', name: 'b.mp4', rel: 'b.mp4', url: '/outputs/video/b.mp4', starred: false },
  ];
  ctx.renderGallery();
  const galRowHtml = doc.getElementById('galRow').innerHTML;
  assert.equal(/<video\b/i.test(galRowHtml), false);
  assert.ok(galRowHtml.includes('/api/thumb?src=%2Foutputs%2Fvideo%2Fa.mp4'));
  assert.ok(galRowHtml.includes('12.3s'));

  // mountStage preserves existing stage DOM
  const host = doc.getElementById('begStageHost');
  host.innerHTML = 'PRESERVED';
  host.querySelector = (s) => (s === '#st-swap' ? {} : null);
  ctx.mode = 'beginner';
  ctx.mountStage();
  assert.equal(host.innerHTML, 'PRESERVED');
});

test('Deliverable 5: queue notify, auto-shutdown banner, gallery star filter & stage params fold', async () => {
  const { ctx, doc, fetches } = createFrontendEnv();
  ctx.appStatus = { config: { queue_notify_sound: true, queue_notify_desktop: false } };
  ctx.applyAutoShutdownSnapshot({ enabled: true, delay_sec: 180, countdown_active: true, remaining_sec: 45 });
  assert.equal(doc.getElementById('autoShutdownBanner').classList.contains('hidden'), false);
  assert.ok(doc.getElementById('autoShutdownBannerTxt').textContent.includes('45'));

  await ctx.cancelAutoShutdown();
  assert.ok(fetches.some((f) => f.url === '/api/queue/auto-shutdown/cancel' && f.body?.disable === true));
  assert.equal(doc.getElementById('autoShutdownBanner').classList.contains('hidden'), true);

  await ctx.toggleQueueNotifyPref('desktop', true);
  assert.ok(fetches.some((f) => f.url === '/api/settings' && f.body?.queue_notify_desktop === true));
  await ctx.testCompletionNotify();
  assert.ok(fetches.some((f) => f.url === '/api/notify/test' && f.body?.kind === 'both'));

  await ctx.toggleGalleryStarFilter();
  assert.equal(ctx.galStarredOnly, true);
  assert.ok(fetches.some((f) => f.url === '/api/gallery?starred_only=true'));

  await ctx.toggleGalleryStar('video', 'a.mp4', 'a.mp4', { stopPropagation() {} });
  assert.ok(fetches.some((f) => f.url === '/api/gallery/star' && f.body?.rel === 'a.mp4'));

  ctx.renderStageParamsFold('video', {
    kind: 'video',
    elapsed_text: '18.5s',
    meta: { size: '1312x736', seed: 42, seconds: 5, frames: 120, params: { prompt: 'cinematic cat', checkpoint: 'h3_fl2va.safetensors', steps: 15, cfg: 1.0 } },
  });
  assert.equal(doc.getElementById('stParamsFold-video').classList.contains('hidden'), false);
  assert.ok(doc.getElementById('stParamsBody-video').innerHTML.includes('cinematic cat'));
  assert.ok(doc.getElementById('stParamsBody-video').innerHTML.includes('copyStagePrompt'));
});

test('Deliverable 6: swap <Picture 2..7> roles, sceneNote, payload, AI watch/polish & meta replay', async () => {
  const { ctx, doc, fetches } = createFrontendEnv();
  ctx.task = 'swap';
  ctx.mode = 'beginner';
  ctx.state.swap.rolePath = '/uploads/role.png';
  ctx.state.swap.roleName = 'role.png';
  ctx.state.swap.vidPath = '/uploads/vid.mp4';
  ctx.state.swap.vidName = 'vid.mp4';
  ctx.state.swap.extraRefs = [
    { path: '/uploads/coat.png', url: '/uploads/coat.png', name: 'coat.png', role: 'outfit', customRole: '' },
    { path: '/uploads/sword.png', url: '/uploads/sword.png', name: 'sword.png', role: 'custom', customRole: 'glowing sword' },
  ];
  ctx.syncSwapField('sceneNote', 'low-angle neon rain');
  ctx.renderSwapExtras();

  assert.deepEqual(Array.from(ctx.resolveSwapExtraRoles()), ['outfit', 'glowing sword']);
  assert.ok(doc.getElementById('bSwapExtraList').innerHTML.includes('syncSwapExtraRole'));
  assert.ok(doc.getElementById('bSwapAiInputsSummary').innerHTML.includes('low-angle neon rain'));

  const payload = ctx.buildSwapPayload(true);
  assert.deepEqual(Array.from(payload.extra_ref_images), ['/uploads/coat.png', '/uploads/sword.png']);
  assert.deepEqual(Array.from(payload.extra_ref_roles), ['outfit', 'glowing sword']);
  assert.equal(payload.swap_scene_note, 'low-angle neon rain');

  await ctx.aiWatchSwapPrompt();
  const watchCall = fetches.find((f) => f.url === '/api/swap/watch-prompt');
  assert.deepEqual(watchCall.body.extra_ref_roles, ['outfit', 'glowing sword']);
  assert.equal(watchCall.body.swap_scene_note, 'low-angle neon rain');

  await ctx.aiPolishSwap({ disabled: false, textContent: 'AI' });
  const polishCall = fetches.find((f) => f.url === '/api/polish-prompt');
  assert.deepEqual(polishCall.body.extra_ref_roles, ['outfit', 'glowing sword']);
  assert.equal(polishCall.body.swap_scene_note, 'low-angle neon rain');

  // Round-trip parameter replay restores custom & preset roles + sceneNote
  ctx.applyMetaParamsToWorkspace('swap', {
    role_image: '/uploads/r2.png',
    guide_video: '/uploads/g2.mp4',
    extra_ref_images: ['/uploads/bg.png', '/uploads/badge.png'],
    extra_ref_roles: ['bg', 'clan crest'],
    swap_scene_note: 'golden hour mist',
  });
  assert.equal(ctx.state.swap.extraRefs[0].role, 'bg');
  assert.equal(ctx.state.swap.extraRefs[1].role, 'custom');
  assert.equal(ctx.state.swap.extraRefs[1].customRole, 'clan crest');
  assert.equal(ctx.state.swap.sceneNote, 'golden hour mist');
});
