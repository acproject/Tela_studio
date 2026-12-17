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
  const i18nIdx = html.indexOf('<script src="/static/i18n.js?v=0.5.3">');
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
  const { ctx, doc, fetches, timers } = createFrontendEnv();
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
  const { ctx, doc, fetches, timers } = createFrontendEnv();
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

test('v0.5.3 anti-resale notice, non-dismissible integrity alarm, 403 intercept & v0.5.22 controls', async () => {
  const html = read('studio/static/index.html');
  assert.ok(html.includes('<title>Tela Studio v0.5.3</title>'));
  assert.ok(html.includes('id="topOfficialBadge"'));
  assert.ok(html.includes('id="officialNoticeModal"'));
  assert.ok(html.includes('id="integrityAlarmModal"'));
  assert.ok(html.includes('id="cfgPane-about"'));
  assert.ok(html.includes('id="aboutAuthorAvatar"'));
  assert.ok(html.includes('id="aboutSponsorQrWrap"'));
  assert.ok(html.includes('id="btnOfficialBiliCharge"'));
  assert.ok(html.includes('id="btnOfficialGhStar"'));
  assert.ok(html.includes('id="btnAboutBiliCharge"'));
  assert.ok(html.includes('id="btnAboutGhStar"'));
  assert.ok(!html.includes('notice-support-fold'));
  assert.ok(html.includes('支持 PanSir 持续开发：'));
  assert.ok(html.includes('1. 请 PanSir 喝咖啡'));
  assert.ok(html.includes('⚡ B站充电'));
  assert.ok(html.includes('2. 给 PanSir GitHub 点赞'));
  assert.ok(html.includes('⭐ 点亮 Star'));
  assert.ok(html.includes('✓ 校验通过'));
  assert.ok(html.includes('id="officialAuthorAvatar"'));
  assert.ok(html.includes('/static/assets/author_avatar.png?v=0.5.3'));
  assert.ok(html.includes('https://space.bilibili.com/89585027'));
  assert.ok(html.includes('https://xhslink.com/o/1JMscTuyXQg'));
  assert.ok(html.includes('https://github.com/panxxpan/Tela-H3-Studio'));
  assert.ok(html.includes('https://x.com/Shawllpan'));
  assert.ok(html.includes('id="officialSponsorQrWrap"'));
  assert.ok(html.includes('id="cfgPreviewMode"'));
  assert.ok(html.includes('<option value="w4a16">'));
  assert.ok(html.includes('<option value="fp16">'));
  assert.ok(html.includes('v0.5.22'));

  const env = createFrontendEnv();
  const { ctx, doc, fetches } = env;
  const sess = new Map();
  ctx.sessionStorage = {
    getItem: (k) => sess.get(k) ?? null,
    setItem: (k, v) => sess.set(k, String(v)),
  };

  // Build real option elements on #cfgTextQuant & #cfgPreviewMode to test capability gating & persistence
  const makeSelect = (id, vals, initial) => {
    const sel = doc.createElement('select');
    sel.id = id;
    vals.forEach((v) => {
      const opt = doc.createElement('option');
      opt.value = v;
      opt.textContent = v;
      if (v === initial) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.value = initial;
    Object.defineProperty(sel, 'selectedOptions', {
      get: () => sel.options.filter((o) => o.value === sel.value),
    });
    return sel;
  };
  const tqSel = makeSelect('cfgTextQuant', ['auto', 'w4a8', 'int4', 'w4a16', 'nvfp4a8', 'nvfp4', 'int8'], 'w4a16');
  const pmSel = makeSelect('cfgPreviewMode', ['auto', 'taeh3_12', 'taeh3_24', 'linear', 'off'], 'taeh3_24');
  const origGetById = doc.getElementById.bind(doc);
  doc.getElementById = (id) => {
    if (id === 'cfgTextQuant') return tqSel;
    if (id === 'cfgPreviewMode') return pmSel;
    return origGetById(id);
  };

  // 1. Startup official notice pops up once per boot_id and ack records boot_id
  ctx.appStatus = {
    version: '0.5.3',
    boot_id: 'boot-aaa',
    official_notice: { author: 'Shawll (panxxpan)', repo_url: 'https://github.com/panxxpan/Tela-H3-Studio' },
    integrity: { ok: true, stage: 'local', boot_id: 'boot-aaa', tampered_files: [] },
  };
  ctx.syncOfficialAndIntegrityUi(ctx.appStatus);
  assert.equal(doc.getElementById('officialNoticeModal').classList.contains('open'), true);
  assert.equal(doc.getElementById('officialIntegrityBadge').textContent, '✓ 校验通过');
  assert.equal(doc.getElementById('aboutIntegrityBadge').textContent, '✓ 校验通过');
  let chargeUrl = '';
  ctx.open = (u) => { chargeUrl = u; };
  ctx.openBilibiliChargeUrl();
  assert.equal(chargeUrl, 'https://space.bilibili.com/89585027');
  ctx.ackOfficialNoticeModal();
  assert.equal(doc.getElementById('officialNoticeModal').classList.contains('open'), false);
  assert.equal(sess.get('tela.official_ack_boot'), 'boot-aaa');

  // Calling again with same boot_id stays closed
  ctx.syncOfficialAndIntegrityUi(ctx.appStatus);
  assert.equal(doc.getElementById('officialNoticeModal').classList.contains('open'), false);

  // New boot_id pops up again
  ctx.appStatus.boot_id = 'boot-bbb';
  ctx.appStatus.integrity.boot_id = 'boot-bbb';
  ctx.syncOfficialAndIntegrityUi(ctx.appStatus);
  assert.equal(doc.getElementById('officialNoticeModal').classList.contains('open'), true);

  // 2. Tamper/offline lockout modal cannot be dismissed without force: true
  ctx.initModalHost();
  doc.querySelectorAll = (sel) => {
    if (sel === '.mask.open') {
      const m = doc.getElementById('integrityAlarmModal');
      return m.classList.contains('open') ? [m] : [];
    }
    return [];
  };
  ctx.syncOfficialAndIntegrityUi({
    version: '0.5.3',
    boot_id: 'boot-bbb',
    integrity: {
      ok: false,
      stage: 'remote_rejected',
      reason: 'tampered_confirmed_by_remote',
      tampered_files: ['studio/static/js/main.js'],
      alarm_message: '检测到篡改，请申请仅退款',
    },
  });
  assert.equal(ctx._integrityLocked, true);
  assert.equal(doc.getElementById('integrityAlarmModal').classList.contains('open'), true);
  assert.equal(doc.getElementById('officialNoticeModal').classList.contains('open'), false);
  assert.equal(doc.getElementById('topOfficialBadge').classList.contains('is-alarm'), true);
  assert.equal(doc.getElementById('integrityTamperedList').classList.contains('hidden'), false);
  assert.ok(doc.getElementById('integrityTamperedList').innerHTML.includes('studio/static/js/main.js'));
  assert.equal(doc.getElementById('aboutIntegrityBadge').textContent, '✗ 校验未通过');
  assert.ok(!doc.getElementById('integrityAlarmReason').textContent.includes('SHA-256'));
  assert.ok(!doc.getElementById('integrityAlarmReason').textContent.includes('RSA-2048'));

  ctx.closeModal('integrityAlarmModal');
  assert.equal(doc.getElementById('integrityAlarmModal').classList.contains('open'), true);
  for (const fn of (env.docListeners.keydown || [])) fn({ key: 'Escape' });
  assert.equal(doc.getElementById('integrityAlarmModal').classList.contains('open'), true);

  // 3. Reverify unlocks when /api/integrity/verify returns ok: true; and 403 triggers alarm
  ctx.fetch = async (url, opts = {}) => {
    fetches.push({ url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null });
    if (url === '/api/integrity/verify') {
      return { ok: true, json: async () => ({ ok: true, stage: 'remote_verified', boot_id: 'boot-bbb', tampered_files: [] }) };
    }
    if (url === '/api/status') {
      return { ok: true, json: async () => ({ version: '0.5.3', boot_id: 'boot-bbb', integrity: { ok: true, stage: 'local', boot_id: 'boot-bbb', tampered_files: [] }, config: {}, env: { doctor: {} }, models: {} }) };
    }
    if (url === '/api/generate/video') {
      return {
        ok: false,
        status: 403,
        json: async () => ({
          detail: {
            code: 'integrity_failed',
            message: '正版完整性校验未通过，请申请仅退款',
            integrity: { ok: false, stage: 'remote_unreachable', reason: 'local_failed_and_offline', tampered_files: ['run_tela.py'] },
          },
        }),
      };
    }
    return { ok: true, json: async () => ({ ok: true }) };
  };

  await ctx.reverifyStudioIntegrity();
  const verifyCall = fetches.find((f) => f.url === '/api/integrity/verify');
  assert.equal(verifyCall?.body?.force_remote, false);
  assert.equal(ctx._integrityLocked, false);
  assert.equal(doc.getElementById('integrityAlarmModal').classList.contains('open'), false);
  assert.equal(doc.getElementById('topOfficialBadge').classList.contains('is-alarm'), false);

  await assert.rejects(() => ctx.apiJson('/api/generate/video', { method: 'POST', body: '{}' }), /仅退款/);
  assert.equal(ctx._integrityLocked, true);
  assert.equal(doc.getElementById('integrityAlarmModal').classList.contains('open'), true);
  ctx.closeModal('integrityAlarmModal', { force: true });

  // 4. Zero-404 sponsor QR sync (hidden with zero Image requests when empty; unhides both wraps when set)
  const qrWrap = doc.getElementById('officialSponsorQrWrap');
  const aboutQrWrap = doc.getElementById('aboutSponsorQrWrap');
  let imgProbes = 0;
  ctx.Image = class FakeImg {
    constructor() { imgProbes += 1; }
    set src(u) { this._src = u; }
  };
  ctx.appStatus = { version: '0.5.3', official_notice: { author: 'Shawll (panxxpan)' }, sponsor_qr_url: '' };
  ctx._probeOfficialSponsorQr({ sponsor_qr_url: '' });
  assert.equal(imgProbes, 0);
  assert.equal(qrWrap.classList.contains('hidden'), true);
  assert.equal(aboutQrWrap.classList.contains('hidden'), true);

  ctx._probeOfficialSponsorQr({ sponsor_qr_url: '/static/assets/sponsor_qr.webp?m=42' });
  assert.equal(imgProbes, 0);
  assert.equal(qrWrap.classList.contains('hidden'), false);
  assert.equal(aboutQrWrap.classList.contains('hidden'), false);
  assert.equal(doc.getElementById('officialSponsorQrImg').src, '/static/assets/sponsor_qr.webp?m=42');
  assert.equal(doc.getElementById('aboutSponsorQrImg').src, '/static/assets/sponsor_qr.webp?m=42');

  // 5. tela v0.5.22 settings gating, About tab switching & preview_mode persistence
  ctx.appStatus = {
    version: '0.5.3',
    sponsor_qr_url: '',
    update: { tela_compat: { best_version: '0.5.22' } },
    config: { text_quant: 'w4a16', preview_mode: 'taeh3_24', gpu_limit: 0 },
    env: { doctor: { tela_exists: true, gpu_cc: 89, tela_caps: { text_w4a16: true, preview_taeh3: true, text_nvfp4_ampere: true } } },
  };
  ctx.fillSettingsModal();
  assert.equal(doc.getElementById('aboutVerLine').textContent, 'Tela Studio v0.5.3 · Best Engine: tela v0.5.22');
  ctx.switchSettingsTab('about');
  assert.equal(doc.getElementById('cfgPane-about').classList.contains('hidden'), false);
  assert.equal(doc.getElementById('cfgPane-models').classList.contains('hidden'), true);
  assert.equal(tqSel.value, 'w4a16');
  assert.equal(pmSel.value, 'taeh3_24');
  assert.equal(tqSel.options.find((o) => o.value === 'w4a16').disabled, false);
  assert.equal(pmSel.options.find((o) => o.value === 'taeh3_12').disabled, false);

  await ctx.saveSettings();
  const savedSet = fetches.find((f) => f.url === '/api/settings');
  assert.equal(savedSet.body.text_quant, 'w4a16');
  assert.equal(savedSet.body.preview_mode, 'taeh3_24');

  // On < 0.5.22 (tela_exists: true, caps false), w4a16 and taeh3_* are disabled and reset to auto
  ctx.appStatus.env.doctor.tela_exists = true;
  ctx.appStatus.env.doctor.tela_caps = { text_w4a16: false, preview_taeh3: false, text_nvfp4_ampere: true };
  ctx.refreshSettingsGpuAndVram();
  assert.equal(tqSel.options.find((o) => o.value === 'w4a16').disabled, true);
  assert.equal(tqSel.value, 'auto');
  assert.equal(pmSel.options.find((o) => o.value === 'taeh3_12').disabled, true);
  assert.equal(pmSel.options.find((o) => o.value === 'taeh3_24').disabled, true);
  assert.equal(pmSel.value, 'auto');
});

test('v0.5.3 UI: @ / ＠ autocomplete active-focus & shots, 1MP-16MP + source, dialogue highlight, PR57 recipe, upscale compare & models highlight', async () => {
  const { ctx, doc, fetches, timers } = createFrontendEnv();
  const cssModals = read('studio/static/css/modals-workspaces.css');
  const cssComp = read('studio/static/css/components.css');
  const html = read('studio/static/index.html');

  // CSS z-index layering + overflow rules + dark theme dialogue colors
  assert.match(cssModals, /\.ref-pop\s*\{[^}]*z-index:\s*115/);
  assert.match(cssModals, /\.lightbox\s*\{[^}]*z-index:\s*125/);
  assert.ok(cssComp.includes('.ss-wrap.ss-flex'));
  assert.ok(cssComp.includes('.extra-lora-row'));
  assert.ok(cssComp.includes('.prompt-highlight-wrap'));

  // 1. @ and full-width ＠ autocomplete works even while textarea IS activeElement, plus storyboard shots & submodes
  const taVid = doc.getElementById('bVidPrompt');
  taVid.tagName = 'TEXTAREA';
  taVid.setSelectionRange = (s, e) => { taVid.selectionStart = s; taVid.selectionEnd = e; };
  ctx.bindRefAutocomplete(taVid);
  ctx.state.video.submode = 'standard';
  ctx.state.video.singleUrl = '/outputs/ref_girl.png';
  ctx.state.video.singleName = 'ref_girl.png';
  taVid.focus();
  taVid.value = 'Look at ＠';
  taVid.selectionStart = taVid.value.length;
  taVid.dispatchEvent(new ctx.Event('input'));
  assert.equal(ctx.refPopState.items.length, 1);
  assert.equal(ctx.refPopState.items[0].tag, '<Picture 1>');
  ctx.pickRefItem(0);
  assert.equal(taVid.value, 'Look at <Picture 1> ');
  assert.equal(ctx.state.video.prompt, 'Look at <Picture 1> ');

  // Video submode extend/inpaint + Image inpaint + Storyboard shot candidates
  ctx.state.video.submode = 'extend';
  ctx.state.video.extendVidUrl = '/uploads/ext.mp4';
  assert.equal(ctx.getRefCandidatesForInput(taVid)[0]?.tag, '<Video 1>');
  ctx.state.image.submode = 'inpaint';
  ctx.state.image.inpImgUrl = '/uploads/bg.png';
  ctx.state.image.refs = [{ url: '/uploads/fg.png', name: 'fg.png' }];
  const imgCands = ctx.getRefCandidatesForInput(doc.getElementById('bImgPrompt'));
  assert.deepEqual(Array.from(imgCands, x => x.tag), ['<Picture 1>', '<Picture 2>']);

  ctx.state.video.shotsGlobalRefs = [{ url: '/uploads/world.png', name: 'world.png' }];
  ctx.state.video.shots = [{ prompt: '', firstUrl: '/uploads/s0_f.png', first_name: 's0_f.png', refs: [{ url: '/uploads/s0_r.png', name: 's0_r.png' }] }];
  const shotTa = doc.createElement('textarea');
  shotTa.dataset.shotIdx = '0';
  const shotCands = ctx.getRefCandidatesForInput(shotTa);
  assert.deepEqual(Array.from(shotCands, x => x.tag), ['<Picture 1>', '<Picture 2>', '<Picture 3>']);

  // Prompt Expand modal on storyboard shot resolves shot candidates
  ctx.store._promptExpandShotIdx = 0;
  const expTa = doc.getElementById('promptExpandTextarea');
  assert.equal(ctx.getRefCandidatesForInput(expTa).length, 3);
  ctx.store._promptExpandShotIdx = -1;

  // 2. 1MP–16MP tiers + source aspect/mp + refreshResolutionLabels
  assert.equal(ctx.getImageSize('9:16', '1mp'), '736x1312');
  assert.equal(ctx.getImageSize('16:9', '12mp'), '4608x2592');
  assert.equal(ctx.getImageSize('1:1', '6mp'), '2464x2464');
  ctx.syncImgField('aspect', 'source');
  assert.equal(ctx.getActiveCanvasSize('image'), '跟随参考图比例/像素');
  assert.equal(doc.getElementById('bImgSizePill').textContent, '跟随参考图比例/像素');

  const bImgMp = doc.getElementById('bImgMp');
  const o2 = doc.createElement('option'); o2.value = '2mp'; o2.textContent = '2MP · 1080p轻量';
  const os = doc.createElement('option'); os.value = 'source'; os.textContent = '原图像素（跟随参考图）';
  bImgMp.appendChild(o2); bImgMp.appendChild(os);
  ctx.syncImgField('aspect', '16:9');
  assert.ok(o2.textContent.includes('1920×1088'));
  assert.equal(os.textContent, '原图像素（跟随参考图）');

  // 3. PR #54 Dialogue insert, hint & highlight
  ctx.insertDialogueTemplate('bVidPrompt');
  assert.ok(ctx.state.video.prompt.includes('(S1) says: <d>[Chinese]'));
  assert.equal(doc.getElementById('bVidDialogueHint').classList.contains('hidden'), false);
  const hlWrap = doc.getElementById('bVidPromptHighlightWrap');
  const hlInner = doc.createElement('div');
  hlInner.className = 'prompt-highlight-inner';
  hlWrap.appendChild(hlInner);
  ctx.refreshDialogueHighlights();
  assert.equal(hlWrap.classList.contains('is-dh-on'), true);
  assert.ok(hlInner.innerHTML.includes('dh-s1'));

  // 4. PR #55 Language passed to AI image prompt
  ctx.I18n.language = 'en';
  ctx.state.image.refs = [];
  await ctx.aiImagePrompt({ textContent: 'AI' });
  const polishReq = fetches.find(f => f.url === '/api/polish-prompt');
  assert.equal(polishReq.body.language, 'en');

  // 5. PR #57 autoRecipeLabel & resolved step_desc
  ctx.lastPreviewPlan = { effective: { lora: 'fl2v_turbo_8step_v1.safetensors', step_desc: '8步' } };
  assert.ok(ctx.autoRecipeLabel().includes('LightX2V 极速8步'));
  assert.ok(ctx.autoRecipeLabel().includes('8步'));

  // 6. PR #58 Upscale compare mode toggles cleanly for source_url vs fallback
  doc.getElementById('up-curt-box').classList.add('hidden');
  doc.getElementById('up-xray-box').classList.add('hidden');
  ctx.task = 'upscale';
  ctx.activeStageItem = { kind: 'upscale', name: 'out.png', url: '/outputs/out.png', source_url: '/outputs/orig.png', meta: { scale: 2 } };
  ctx.renderActiveStage();
  assert.equal(doc.getElementById('up-cmp-box').classList.contains('hidden'), false);
  assert.equal(doc.getElementById('imgUpSideOut').src, '/outputs/out.png');
  assert.equal(doc.getElementById('imgUpSideOrig').src, '/outputs/orig.png');
  ctx.setUpscaleStage('xray');
  assert.equal(doc.getElementById('imgUpXrayOut').src, '/outputs/out.png');
  ctx.activeStageItem = { kind: 'upscale', name: 'single.png', url: '/outputs/single.png', meta: { scale: 2 } };
  ctx.renderActiveStage();
  assert.equal(doc.getElementById('up-cmp-box').classList.contains('hidden'), true);
  assert.equal(doc.getElementById('imgUpOut').src, '/outputs/single.png');

  // Lightbox zoom/pan controls
  ctx.previewBySrc('/outputs/test.png', 'test.png');
  ctx.lbZoomBy(1.5);
  assert.equal(doc.getElementById('imgLightboxZoomLbl').textContent, '150%');
  ctx.lbResetZoom();
  assert.equal(doc.getElementById('imgLightboxZoomLbl').textContent, '1:1');

  // 7. PR #59 Image engine chips + openModelsHighlight
  ctx.appStatus = { models: { has_h3_image_dit: false, available_dit: [{ filename: 'ref2va_fp8.safetensors', role: 'ref2va' }], available_loras: [] } };
  ctx.updateImgEngineBadge();
  assert.ok(doc.getElementById('bImgEngineNote').innerHTML.includes('Ref2VA'));
  assert.ok(doc.getElementById('bImgEngineNote').innerHTML.includes("openModelsHighlight('image')"));
  ctx.openModelsHighlight('swap');
  assert.equal(ctx.store.mgrPkgs.has('swap'), true);
  assert.ok(html.includes('id="up-cmp-box"'));
  assert.ok(html.includes('id="imgLightboxStage"'));

  // 8. Blur on source textarea must not hide #refPop already opened for promptExpandTextarea
  const taSrc = doc.getElementById('pVidPrompt');
  const taExp = doc.getElementById('promptExpandTextarea');
  const refPop = doc.getElementById('refPop');
  ctx.state.video.submode = 'standard';
  ctx.state.video.singleUrl = '/static/assets/author_avatar.png';
  ctx.state.video.singleName = 'hero.png';
  ctx.store._promptExpandTarget = taSrc;
  ctx.store._promptExpandShotIdx = -1;
  ctx.bindRefAutocomplete(taSrc);
  ctx.bindRefAutocomplete(taExp);
  const tBefore = timers.length;
  taSrc.dispatchEvent(new ctx.Event('blur'));
  taExp.focus();
  taExp.value = '＠';
  taExp.selectionStart = 1;
  taExp.dispatchEvent(new ctx.Event('input'));
  assert.equal(refPop.classList.contains('show'), true);
  timers.slice(tBefore).filter(t => t.ms === 150).forEach(t => t.fn());
  assert.equal(refPop.classList.contains('show'), true);
  doc.activeElement = null;
  const tAfter = timers.length;
  taExp.dispatchEvent(new ctx.Event('blur'));
  timers.slice(tAfter).filter(t => t.ms === 150).forEach(t => t.fn());
  assert.equal(refPop.classList.contains('show'), false);
});

