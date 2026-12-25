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
  const i18nIdx = html.indexOf('<script src="/static/i18n.js?v=0.5.9">');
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

test('v0.5.4 anti-resale notice, non-dismissible integrity alarm, 403 intercept & v0.5.22 controls', async () => {
  const html = read('studio/static/index.html');
  assert.ok(html.includes('<title>Tela Studio v0.5.9</title>'));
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
  assert.ok(html.includes('/static/assets/author_avatar.png?v=0.5.9'));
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

test('v0.5.4 UI: PR #73 compact stage params, collapsible prompt, 19x19 star & i18n elapsed, v0.5.24 controls, #66/#71 & lazy canvas', async () => {
  const html = read('studio/static/index.html');
  const cssComp = read('studio/static/css/components.css');
  const cssModals = read('studio/static/css/modals-workspaces.css');
  const cssBase = read('studio/static/css/base-layout.css');
  const env = createFrontendEnv();
  const { ctx, doc, fetches } = env;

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
  const customEls = {
    pvCkpt: makeSelect('pvCkpt', ['auto', 'minimax-h3-fl2va-int8.safetensors', 'minimax-h3-ref2va-int8.safetensors'], 'auto'),
    psCkpt: makeSelect('psCkpt', ['auto', 'minimax-h3-ref2va-int8.safetensors'], 'auto'),
    pvStepCache: makeSelect('pvStepCache', ['off', 'tea', 'taylor', 'reuse', 'reuse+tea', 'liteca'], 'off'),
    pvSpectral: makeSelect('pvSpectral', ['off', 'on', 'speed'], 'off'),
    psSpectral: makeSelect('psSpectral', ['off', 'on', 'speed'], 'off'),
    pvLatentUpscaler: makeSelect('pvLatentUpscaler', ['off', 'auto', '3d_conv_v1', 'lms_v01'], 'off'),
    psLatentUpscaler: makeSelect('psLatentUpscaler', ['off', 'auto', '3d_conv_v1', 'lms_v01'], 'off'),
    bVidLatentUpscaler: makeSelect('bVidLatentUpscaler', ['off', '3d_conv_v1', 'lms_v01'], 'off'),
    bSwapLatentUpscaler: makeSelect('bSwapLatentUpscaler', ['off', '3d_conv_v1', 'lms_v01'], 'off'),
    pvLuSteps: makeSelect('pvLuSteps', ['0', '1', '2'], '0'),
    psLuSteps: makeSelect('psLuSteps', ['0', '1', '2'], '0'),
    psRefTokens: makeSelect('psRefTokens', ['full', 'codec', 'pcrg'], 'full'),
    cfgVideoCodec: makeSelect('cfgVideoCodec', ['libx264', 'auto', 'h264_nvenc'], 'libx264'),
    cfgVideoPreset: makeSelect('cfgVideoPreset', ['', 'p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7', 'fast', 'medium', 'slow'], ''),
    cfgVramCustomGb: Object.assign(doc.createElement('input'), { id: 'cfgVramCustomGb', value: '' }),
    cfgRamBudgetMode: makeSelect('cfgRamBudgetMode', ['auto', 'custom'], 'auto'),
    cfgRamCustomGb: Object.assign(doc.createElement('input'), { id: 'cfgRamCustomGb', value: '' }),
    cfgTextQuant: makeSelect('cfgTextQuant', ['auto', 'w4a8', 'int4', 'w4a16', 'nvfp4a8', 'nvfp4', 'int8'], 'auto'),
    cfgPreviewMode: makeSelect('cfgPreviewMode', ['auto', 'taeh3_12', 'taeh3_24', 'linear', 'off'], 'auto'),
    cfgGpuLimit: makeSelect('cfgGpuLimit', ['0', '90', '80', '70', '60'], '0'),
  };
  const origGetById = doc.getElementById.bind(doc);
  doc.getElementById = (id) => customEls[id] || origGetById(id);

  // In-memory localStorage for PR #73 collapsible prompt persistence
  const lsMap = new Map();
  ctx.localStorage = {
    getItem: (k) => lsMap.get(k) ?? null,
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  };

  // 1. PR #73 CSS & compact stage params + collapsible prompt + 19x19 star + i18n-safe star filter & elapsed
  assert.match(cssComp, /\.gal-star\s*\{[^}]*width:\s*19px;\s*height:\s*19px;/);
  assert.ok(cssComp.includes('.gal-card.starred'));
  assert.ok(cssComp.includes('.stage-params-grid.stage-params-models'));
  assert.ok(cssComp.includes('.stage-prompt-text.collapsed'));

  ctx.I18n.language = 'en';
  assert.equal(ctx._formatElapsedCompact(352), '5m 52s');
  assert.equal(ctx._formatElapsedCompact(3660), '1h 1m');
  assert.equal(ctx._formatElapsedCompact(18), '18s');
  assert.equal(ctx._formatElapsedCompact(4.2), '4.2s');
  ctx.I18n.language = 'zh-TW';
  assert.equal(ctx._formatElapsedCompact(3660), '1小時1分');
  assert.equal(ctx._formatElapsedCompact(352), '5分52秒');
  ctx.I18n.language = 'zh-CN';
  assert.equal(ctx._formatElapsedCompact(3660), '1小时1分');
  assert.equal(ctx._formatElapsedCompact(352), '5分52秒');

  ctx.task = 'video';
  ctx.galleryItems = [
    { kind: 'video', name: 's1.mp4', rel: 's1.mp4', url: '/outputs/videos/s1.mp4', starred: true, elapsed_sec: 352 },
    { kind: 'video', name: 's2.mp4', rel: 's2.mp4', url: '/outputs/videos/s2.mp4', starred: true, elapsed_sec: 18 },
    { kind: 'video', name: 's3.mp4', rel: 's3.mp4', url: '/outputs/videos/s3.mp4', starred: false, elapsed_sec: 4.2 },
  ];
  ctx.galStarredOnly = false;
  ctx.renderGallery();
  const starBtnHtml = doc.getElementById('galStarFilterBtn').innerHTML;
  assert.ok(starBtnHtml.includes('<span>仅看收藏</span><span data-i18n-skip> (2)</span>'));
  assert.ok(doc.getElementById('galRow').innerHTML.includes('gal-card active'.slice(0, 8)));
  assert.ok(doc.getElementById('galRow').innerHTML.includes('starred'));
  assert.ok(doc.getElementById('galRow').innerHTML.includes('<svg'));

  const longPrompt = 'A'.repeat(130);
  const longItem = {
    kind: 'video',
    elapsed_sec: 352,
    meta: {
      created_at: '2026-12-18T10:15:00',
      size: '1312x736',
      seed: 77,
      seconds: 5,
      frames: 120,
      checkpoint: 'minimax_h3_fl2va_int8.safetensors',
      lora: 'lightx2v_8step.safetensors',
      upscaler: 'off',
      latent_upscaler: 'none',
      params: {
        prompt: longPrompt,
        video_submode: 'fl2va',
        lora_strength: 0.9,
        text_encoder: 'qwen3vl_32b_int8.safetensors',
        sampler: 'euler',
        steps: 8,
        cfg: 1.0,
      },
    },
  };
  ctx.activeStageItem = longItem;
  ctx.I18n.language = 'en';
  ctx.renderStageParamsFold('video', longItem);
  const paramsHtml = doc.getElementById('stParamsBody-video').innerHTML;
  assert.ok(paramsHtml.includes('stage-prompt-text collapsed'));
  assert.ok(paramsHtml.includes('stage-params-models'));
  assert.ok(paramsHtml.includes('<wbr>'));
  assert.ok(paramsHtml.includes('· (0.9x)'));
  assert.ok(!paramsHtml.includes(' + '));
  assert.ok(paramsHtml.includes('5m 52s'));
  assert.ok(!paramsHtml.includes('潜空间二采'));
  assert.ok(!paramsHtml.includes('像素超分'));
  ctx.renderStageParamsFold('video', {
    ...longItem,
    meta: {
      ...longItem.meta,
      lora: 'auto',
      lora_strength: 0.9,
      params: {
        ...longItem.meta.params,
        lora: 'primary_lora.safetensors',
        lora_strength: null,
        lora2: 'style_refine_v2.safetensors',
        lora2_strength: 1,
        extra_loras: [
          { file: 'none', strength: 0.5 },
          { file: 'detail_boost.safetensors', strength: 0.6 },
        ],
      },
    },
  });
  const multiLoraPlain = doc.getElementById('stParamsBody-video').innerHTML.replace(/<wbr>/g, '');
  assert.ok(
    multiLoraPlain.includes('primary_lora.safetensors · (0.9x) + style_refine_v2.safetensors · (1.0x) + detail_boost.safetensors · (0.6x)'),
    multiLoraPlain
  );
  assert.ok(!multiLoraPlain.includes('none · (0.5x)'), multiLoraPlain);
  ctx.renderStageParamsFold('video', longItem);
  ctx.toggleStagePromptExpand('video');
  assert.equal(JSON.parse(lsMap.get('tela.ui.stagePromptExpanded')).video, true);
  assert.ok(doc.getElementById('stParamsBody-video').innerHTML.includes('stage-prompt-text expanded'));
  ctx.I18n.language = 'zh-CN';

  // 2. v0.5.24 controls: liteca, spectral, taomate_refvsr + luSteps, video_codec, unlimited VRAM, codec_gazer
  assert.ok(html.includes('<option value="liteca">'));
  assert.ok(html.includes('id="pvSpectral"'));
  assert.ok(html.includes('id="psSpectral"'));
  assert.ok(html.includes('id="pvLuSteps"'));
  assert.ok(html.includes('id="psLuSteps"'));
  assert.ok(html.includes('id="cfgVideoCodec"'));
  assert.ok(html.includes('id="cfgVideoPreset"'));
  assert.ok(html.includes('data-mode="unlimited"'));
  assert.match(cssModals, /\.vram-tier-grid\s*\{[^}]*repeat\(5,\s*minmax\(0,\s*1fr\)\)/);

  // Linux cross-platform copy & version bump
  assert.ok(html.includes('/home/user/Tela_Models'));
  assert.ok(html.includes('物理总显存 − 系统/桌面占用 − 安全缓冲'));
  assert.ok(html.includes('正在核对本机 Tela 引擎与最佳兼容版本...'));
  assert.ok(html.includes('id="updTelaBest" data-i18n-skip>v0.5.26</code>'));

  // Populate models with TaoMate-RefVSR and check gating on <0.5.24 vs 0.5.24
  ctx.appStatus = {
    version: '0.5.5',
    config: { vram_budget_mode: 'unlimited', video_codec: 'h264_nvenc', video_preset: 'p5' },
    env: {
      doctor: {
        tela_exists: true,
        codec_gazer: false,
        tela_caps: { spectral: false, spectral_speed: false, step_cache_liteca: false, video_codec_nvenc: false },
      },
    },
    models: {
      available_dit: [
        { filename: 'minimax-h3-fl2va-int8.safetensors', role: 'fl2va', precision: 'int8', size_gb: 12 },
        { filename: 'minimax-h3-ref2va-int8.safetensors', role: 'ref2va', precision: 'int8', size_gb: 12 },
      ],
      available_loras: [],
      available_latent_upscalers: [
        { filename: 'taomate_refvsr_upsampler.safetensors', variant: 'taomate_refvsr', precision: 'bf16', size_gb: 1.8 },
      ],
    },
  };
  ctx.populateModelSelectors();
  assert.ok(customEls.pvLatentUpscaler.innerHTML.includes('taomate_refvsr_upsampler.safetensors'));
  assert.ok(customEls.psLatentUpscaler.innerHTML.includes('taomate_refvsr_upsampler.safetensors'));
  assert.ok(customEls.bVidLatentUpscaler.innerHTML.includes('taomate_refvsr_upsampler.safetensors'));
  assert.ok(customEls.bSwapLatentUpscaler.innerHTML.includes('taomate_refvsr_upsampler.safetensors'));
  assert.equal(customEls.pvStepCache.options.find((o) => o.value === 'liteca').disabled, true);
  assert.equal(customEls.pvSpectral.options.find((o) => o.value === 'on').disabled, true);
  assert.equal(customEls.pvSpectral.options.find((o) => o.value === 'speed').disabled, true);
  assert.ok(doc.getElementById('psRefTokHint').textContent.includes('升级 tela v0.5.24+ 即可解锁'));

  // Conflict highlight mapping for spectral
  ctx.applyFieldHighlights([{ id: 'spectral_sampler_incompatible', severity: 'error' }]);
  assert.equal(customEls.pvSpectral.classList.contains('field-err'), true);
  assert.equal(customEls.psSpectral.classList.contains('field-err'), true);

  // Meta replay + resetVideoToAuto for spectral & luSteps
  ctx.applyMetaParamsToWorkspace('video', {
    spectral: 'on',
    latent_upscaler: '3d_conv_v1',
    latent_upscaler_steps: 2,
  });
  assert.equal(customEls.pvSpectral.value, 'on');
  assert.equal(customEls.pvLuSteps.value, '2');
  ctx.resetVideoToAuto();
  assert.equal(customEls.pvSpectral.value, 'off');

  // Threshold wrapper hides when liteca or off
  const threshWrap = doc.getElementById('pvStepCacheThreshWrap');
  customEls.pvStepCache.value = 'tea';
  ctx.syncStepCacheKnobVisibility();
  assert.equal(threshWrap.classList.contains('hidden'), false);
  customEls.pvStepCache.value = 'liteca';
  ctx.syncStepCacheKnobVisibility();
  assert.equal(threshWrap.classList.contains('hidden'), true);

  // Unlock all v0.5.24 caps + codec_gazer
  ctx.appStatus.env.doctor.codec_gazer = true;
  ctx.appStatus.env.doctor.tela_caps = { spectral: true, spectral_speed: true, step_cache_liteca: true, video_codec_nvenc: true };
  ctx.refreshCompatibilitySelects();
  assert.equal(customEls.pvStepCache.options.find((o) => o.value === 'liteca').disabled, false);
  assert.equal(customEls.pvSpectral.options.find((o) => o.value === 'on').disabled, false);
  assert.equal(customEls.pvSpectral.options.find((o) => o.value === 'speed').disabled, false);
  assert.equal(customEls.psRefTokens.options.find((o) => o.value === 'codec').disabled, false);
  assert.equal(doc.getElementById('psRefTokHint').textContent, '');

  // TaoMate luSteps visibility & payload emission
  ctx.syncLatentUpscale('video', 'latentUpscaler', '3d_conv_v1');
  assert.equal(doc.getElementById('pvLuStepsRow').classList.contains('hidden'), true);
  ctx.syncLatentUpscale('video', 'latentUpscaler', 'taomate_refvsr_upsampler.safetensors');
  assert.equal(doc.getElementById('pvLuStepsRow').classList.contains('hidden'), false);
  ctx.syncLatentUpscale('video', 'steps', '1');

  ctx.mode = 'pro';
  customEls.pvSpectral.value = 'speed';
  customEls.psSpectral.value = 'on';
  const vPayload = ctx.buildVideoPayload(true);
  assert.equal(vPayload.spectral, 'speed');
  assert.equal(vPayload.latent_upscaler_steps, 1);
  const sPayload = ctx.buildSwapPayload(true);
  assert.equal(sPayload.spectral, 'on');

  // Unlimited VRAM + video_codec settings save
  ctx.fillSettingsModal();
  assert.equal(ctx.store.cfgVramBudgetMode, 'unlimited');
  assert.equal(customEls.cfgVideoCodec.value, 'h264_nvenc');
  assert.equal(customEls.cfgVideoPreset.value, 'p5');
  await ctx.saveSettings();
  const savedV054 = [...fetches].reverse().find((f) => f.url === '/api/settings');
  assert.equal(savedV054.body.vram_budget_mode, 'unlimited');
  assert.equal(savedV054.body.video_codec, 'h264_nvenc');
  assert.equal(savedV054.body.video_preset, 'p5');

  // 3. Issue #66: multiref preserves explicit FL2VA checkpoint and emits first_frame & last_frame
  ctx.expertOverride = false;
  customEls.pvCkpt.value = 'minimax-h3-fl2va-int8.safetensors';
  ctx.setVidSubmode('multiref');
  assert.equal(customEls.pvCkpt.value, 'minimax-h3-fl2va-int8.safetensors');
  ctx.state.video.firstPath = '/uploads/start.png';
  ctx.state.video.lastPath = '/uploads/end.png';
  const mPayload = ctx.buildVideoPayload(true);
  assert.equal(mPayload.first_frame, '/uploads/start.png');
  assert.equal(mPayload.last_frame, '/uploads/end.png');

  // 4. Experimental Infinite Canvas: 4 centered tabs, lazy load, beta banner & preserved active tab
  const navMatch = html.match(/<nav class="task-tabs">([\s\S]*?)<\/nav>/);
  assert.ok(navMatch);
  assert.equal((navMatch[1].match(/class="task-tab\b/g) || []).length, 4);
  assert.ok(!html.includes('tela-canvas.css'));
  assert.ok(!html.includes('tela-canvas.js'));
  assert.ok(html.includes('id="btnOpenCanvas"'));
  assert.ok(cssBase.includes('.btn-canvas-exp'));
  assert.equal(typeof ctx.openExperimentalCanvas, 'function');

  const headNode = doc.createElement('head');
  const bodyNode = doc.createElement('body');
  doc.head = headNode;
  doc.body = bodyNode;
  const injectedEls = {};
  doc.getElementById = (id) => {
    if (id === 'telaCanvasCss' || id === 'telaCanvasJs') return injectedEls[id] || null;
    return injectedEls[id] || customEls[id] || origGetById(id);
  };
  const origHeadAppend = headNode.appendChild.bind(headNode);
  headNode.appendChild = (ch) => { if (ch.id) injectedEls[ch.id] = ch; return origHeadAppend(ch); };
  const origBodyAppend = bodyNode.appendChild.bind(bodyNode);
  bodyNode.appendChild = (ch) => {
    if (ch.id) injectedEls[ch.id] = ch;
    const res = origBodyAppend(ch);
    if (ch.id === 'telaCanvasJs') {
      ctx.openTelaCanvas = () => {
        origGetById('btnOpenCanvas').classList.add('active');
      };
      setTimeout(() => ch.dispatchEvent(new ctx.Event('load')), 0);
    }
    return res;
  };
  // Use real setTimeout for promise resolution inside openExperimentalCanvas
  ctx.setTimeout = setTimeout;
  await ctx.openExperimentalCanvas();
  assert.ok(injectedEls.telaCanvasCss?.href?.includes('/static/canvas/tela-canvas.css?v=0.5.5'));
  assert.ok(injectedEls.telaCanvasJs?.src?.includes('/static/canvas/tela-canvas.js?v=0.5.5'));
  assert.equal(origGetById('btnOpenCanvas').classList.contains('active'), true);

  // Verify tela-canvas.js preserves main .task-tab.active and renders beta banner
  const canvasSrc = read('studio/static/canvas/tela-canvas.js');
  assert.ok(canvasSrc.includes('实验性测试功能 (Beta)'));
  assert.ok(!canvasSrc.includes("b.classList.remove('active')"));

  const tabSwap = doc.createElement('button'); tabSwap.id = 'tab-swap'; tabSwap.classList.add('active');
  const tabVideo = doc.createElement('button'); tabVideo.id = 'tab-video';
  const btnOpenCanvas = origGetById('btnOpenCanvas');
  btnOpenCanvas.classList.remove('active');
  const canvasDomMap = new Map([['btnOpenCanvas', btnOpenCanvas]]);
  const makeCanvasNode = (tag) => {
    const n = new MockNode(tag);
    n.focus = () => {};
    n.select = () => {};
    n.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1200, height: 800 });
    n.querySelector = (s) => {
      if (s === '#tcProject') return canvasDomMap.get('tcProject') || (canvasDomMap.set('tcProject', makeCanvasNode('input')).get('tcProject'));
      if (s === '#tcStage') return canvasDomMap.get('tcStage') || (canvasDomMap.set('tcStage', makeCanvasNode('div')).get('tcStage'));
      if (s === '#tcWorld') return canvasDomMap.get('tcWorld') || (canvasDomMap.set('tcWorld', makeCanvasNode('div')).get('tcWorld'));
      if (s === '#tcEdges') return canvasDomMap.get('tcEdges') || (canvasDomMap.set('tcEdges', makeCanvasNode('svg')).get('tcEdges'));
      if (s === '#tcMarquee') return canvasDomMap.get('tcMarquee') || (canvasDomMap.set('tcMarquee', makeCanvasNode('div')).get('tcMarquee'));
      if (s === '#tcMenu') return canvasDomMap.get('tcMenu') || (canvasDomMap.set('tcMenu', makeCanvasNode('div')).get('tcMenu'));
      if (s === '#tcToasts') return canvasDomMap.get('tcToasts') || (canvasDomMap.set('tcToasts', makeCanvasNode('div')).get('tcToasts'));
      if (s === '#tcPlayer') return canvasDomMap.get('tcPlayer') || (canvasDomMap.set('tcPlayer', makeCanvasNode('div')).get('tcPlayer'));
      return makeCanvasNode('div');
    };
    n.querySelectorAll = () => [];
    return n;
  };
  const canvasBody = makeCanvasNode('body');
  const canvasDoc = {
    createElement: (t) => makeCanvasNode(t),
    createElementNS: (_ns, t) => makeCanvasNode(t),
    getElementById: (id) => canvasDomMap.get(id) || null,
    querySelector: (s) => (s === '.task-tab.active:not(#tab-canvas)' ? tabSwap : canvasBody.querySelector(s)),
    querySelectorAll: (s) => (s === '.task-tab' ? [tabSwap, tabVideo] : []),
    addEventListener: () => {},
    body: canvasBody,
  };
  const canvasWin = {
    location: { protocol: 'http:' },
    addEventListener: () => {},
    open: () => {},
    setTimeout: () => 1,
    clearTimeout: () => {},
    requestAnimationFrame: (fn) => fn(),
  };
  const cVm = {
    window: canvasWin,
    document: canvasDoc,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    requestAnimationFrame: (fn) => fn(),
    setTimeout: () => 1,
    clearTimeout: () => {},
    fetch: async () => ({ ok: true, json: async () => ({}) }),
    console, Math, Number, String, Array, Object, Set, Map, JSON, Promise, Date, RegExp, Error,
  };
  canvasWin.document = canvasDoc;
  vm.createContext(cVm);
  vm.runInContext(canvasSrc, cVm);
  cVm.window.openTelaCanvas();
  assert.equal(btnOpenCanvas.classList.contains('active'), true);
  assert.equal(tabSwap.classList.contains('active'), true);
  assert.ok(canvasBody.children[0].innerHTML.includes('tc-beta-banner'));
  cVm.window.closeTelaCanvas();
  assert.equal(btnOpenCanvas.classList.contains('active'), false);
  assert.equal(tabSwap.classList.contains('active'), true);
});

test('v0.5.5 UI: globalThis.__telaState, collapsible stage/gallery persistence, mountStage restore & searchable LoRA right-edge clamp', () => {
  const html = read('studio/static/index.html');
  const mainSrc = read('studio/static/js/main.js');
  assert.ok(mainSrc.includes('globalThis.__telaState = state;'));
  for (const tok of [
    'id="stagePreviewWrap"',
    'id="stageCollapsedBar"',
    'id="galBodyWrap"',
    'id="galCollapsedBar"',
    'id="galCollapseBtn"',
    'id="galCollapseBtnTxt"',
    'toggleStagePreviewCollapse',
    'toggleGalleryCollapse',
  ]) {
    assert.ok(html.includes(tok), `missing v0.5.5 collapse markup token: ${tok}`);
  }

  const env = createFrontendEnv();
  const { ctx, doc } = env;
  const lsMap = new Map();
  ctx.localStorage = {
    getItem: (k) => (lsMap.has(k) ? lsMap.get(k) : null),
    setItem: (k, v) => lsMap.set(k, String(v)),
    removeItem: (k) => lsMap.delete(k),
  };

  // 1. main.js exposes globalThis.__telaState = state
  assert.strictEqual(ctx.__telaState, ctx.state);

  // 2. toggleStagePreviewCollapse & toggleGalleryCollapse persist to localStorage and toggle DOM + pause stage videos
  const stageWrap = doc.getElementById('stagePreviewWrap');
  const stageBar = doc.getElementById('stageCollapsedBar');
  const galWrap = doc.getElementById('galBodyWrap');
  const galBar = doc.getElementById('galCollapsedBar');
  const galBtn = doc.getElementById('galCollapseBtn');
  const galBtnTxt = doc.getElementById('galCollapseBtnTxt');

  const vidMain = doc.getElementById('vidMainOut');
  const vidSwap = doc.getElementById('vidSwapOut');
  const vidUp = doc.getElementById('vidUpOut');
  vidMain.paused = false;
  vidSwap.paused = false;
  vidUp.paused = false;

  assert.equal(ctx.toggleStagePreviewCollapse(), true);
  assert.equal(lsMap.get('tela.ui.stagePreviewCollapsed'), '1');
  assert.equal(stageWrap.classList.contains('hidden'), true);
  assert.equal(stageBar.classList.contains('hidden'), false);
  assert.equal(vidMain.paused, true);
  assert.equal(vidSwap.paused, true);
  assert.equal(vidUp.paused, true);

  assert.equal(ctx.toggleStagePreviewCollapse(false), false);
  assert.equal(lsMap.get('tela.ui.stagePreviewCollapsed'), '0');
  assert.equal(stageWrap.classList.contains('hidden'), false);
  assert.equal(stageBar.classList.contains('hidden'), true);

  assert.equal(ctx.toggleGalleryCollapse(), true);
  assert.equal(lsMap.get('tela.ui.galleryCollapsed'), '1');
  assert.equal(galWrap.classList.contains('hidden'), true);
  assert.equal(galBar.classList.contains('hidden'), false);
  assert.equal(galBtnTxt.textContent, '展开历史');
  assert.equal(galBtn.getAttribute('aria-expanded'), 'false');

  assert.equal(ctx.toggleGalleryCollapse(false), false);
  assert.equal(lsMap.get('tela.ui.galleryCollapsed'), '0');
  assert.equal(galWrap.classList.contains('hidden'), false);
  assert.equal(galBar.classList.contains('hidden'), true);
  assert.equal(galBtnTxt.textContent, '收起历史');
  assert.equal(galBtn.getAttribute('aria-expanded'), 'true');

  // 3. mountStage() synchronously restores collapsed state from localStorage
  ctx.toggleStagePreviewCollapse(true);
  ctx.toggleGalleryCollapse(true);
  stageWrap.classList.remove('hidden');
  stageBar.classList.add('hidden');
  galWrap.classList.remove('hidden');
  galBar.classList.add('hidden');

  ctx.mode = 'beginner';
  ctx.task = 'video';
  doc.getElementById('tplStage').innerHTML = '<div id="st-swap"></div>';
  ctx.mountStage();
  assert.equal(stageWrap.classList.contains('hidden'), true);
  assert.equal(stageBar.classList.contains('hidden'), false);
  assert.equal(galWrap.classList.contains('hidden'), true);
  assert.equal(galBar.classList.contains('hidden'), false);
  assert.equal(galBtn.getAttribute('aria-expanded'), 'false');

  // 4. selectGalleryItem() auto-expands preview while leaving gallery collapse state intact
  ctx.selectGalleryItem({ kind: 'video', name: 'clip.mp4', rel: 'clip.mp4', url: '/outputs/videos/clip.mp4' });
  assert.equal(lsMap.get('tela.ui.stagePreviewCollapsed'), '0');
  assert.equal(stageWrap.classList.contains('hidden'), false);
  assert.equal(stageBar.classList.contains('hidden'), true);
  assert.equal(lsMap.get('tela.ui.galleryCollapsed'), '1');
  assert.equal(ctx.activeStageItem.name, 'clip.mp4');

  // 5. openMenu() in searchable LoRA selects clamps right-edge overflow with ss-align-right
  ctx.innerWidth = 1000;
  const loraHost = doc.createElement('div');
  const loraSel = doc.createElement('select');
  loraSel.id = 'pvLoraOverflowTest';
  ['none', 'long_lora_pack_rank32_v2.safetensors'].forEach((v, idx) => {
    const opt = doc.createElement('option');
    opt.value = v;
    opt.textContent = v;
    if (idx === 0) opt.selected = true;
    loraSel.appendChild(opt);
  });
  loraHost.appendChild(loraSel);
  ctx.enhanceSearchSelect(loraSel);

  const ssWrap = loraHost.querySelector('.ss-wrap');
  const ssBtn = ssWrap.querySelector('.ss-btn');
  const ssMenu = ssWrap.querySelector('.ss-menu');
  assert.ok(ssWrap && ssBtn && ssMenu);

  let mockRight = 600;
  ssMenu.getBoundingClientRect = () => ({ left: 200, right: mockRight, top: 80, bottom: 260 });

  // Fits within viewport -> no ss-align-right
  ssBtn.dispatchEvent(new ctx.Event('click'));
  assert.equal(ssWrap.classList.contains('open'), true);
  assert.equal(ssMenu.classList.contains('ss-align-right'), false);

  // Close, then overflow right edge (995 > 1000 - 12) -> ss-align-right added
  ssBtn.dispatchEvent(new ctx.Event('click'));
  assert.equal(ssWrap.classList.contains('open'), false);
  mockRight = 995;
  ssBtn.dispatchEvent(new ctx.Event('click'));
  assert.equal(ssWrap.classList.contains('open'), true);
  assert.equal(ssMenu.classList.contains('ss-align-right'), true);

  // Close, then fit again -> ss-align-right cleared cleanly
  ssBtn.dispatchEvent(new ctx.Event('click'));
  mockRight = 720;
  ssBtn.dispatchEvent(new ctx.Event('click'));
  assert.equal(ssWrap.classList.contains('open'), true);
  assert.equal(ssMenu.classList.contains('ss-align-right'), false);
});

test('UI audit: flex-shrink scroll hardening, CSS tokens, 30-LoRA ss-align-top flip & selective i18n-skip', () => {
  const cssBase = read('studio/static/css/base-layout.css');
  const cssComp = read('studio/static/css/components.css');
  const cssModals = read('studio/static/css/modals-workspaces.css');
  const cssCanvas = read('studio/static/canvas/tela-canvas.css');

  // 1. Missing design tokens defined in base-layout.css
  assert.match(cssBase, /--blue-bg:\s*var\(--blue-s\);/);
  assert.match(cssBase, /--mono:\s*"Cascadia Mono"/);

  // 2. Scrollable flex-column containers prevent child vertical crushing
  assert.match(cssComp, /\.ss-list\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssComp, /\.ss-opt\s*\{[^}]*flex-shrink:\s*0;[^}]*min-height:\s*32px;/);
  assert.match(cssComp, /\.ss-menu\.ss-align-top\s*\{[^}]*bottom:\s*calc\(100% \+ 4px\);/);
  assert.match(cssComp, /\.ph-body\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssComp, /\.stage-card\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssModals, /\.modal-b\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssModals, /\.td-body\s*>\s*\*,[^{]*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssModals, /\.ref-pop\s+\.ri\.off\s+\.nm\s*\{[^}]*white-space:\s*normal;/);
  assert.match(cssCanvas, /\.tc-node:not\(\[data-node-type="video"\]\)\s+\.tc-node-body\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssCanvas, /\.tc-node-top\s*>\s*\*\s*,\s*\.tc-node-scroll\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssCanvas, /\.tc-shot\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssCanvas, /\.tc-ref-item\s*\{[^}]*flex-shrink:\s*0;/);
  assert.match(cssCanvas, /\.tc-asset-grid\s*\{[^}]*min-height:\s*0;/);

  // 3. 30-LoRA searchable select: upward flip (ss-align-top), maxHeight clamp, selective data-i18n-skip & MutationObserver
  const env = createFrontendEnv();
  const { ctx, doc } = env;
  const observed = [];
  ctx.MutationObserver = class MockMutationObserver {
    constructor(cb) { this.cb = cb; }
    observe(target, opts) { observed.push({ target, opts, cb: this.cb }); }
    disconnect() {}
  };

  ctx.innerWidth = 1280;
  ctx.innerHeight = 700;
  const host = doc.createElement('div');
  const sel = doc.createElement('select');
  sel.id = 'pvLoraAudit30';

  const optAuto = doc.createElement('option');
  optAuto.value = 'auto';
  optAuto.textContent = '自动匹配推荐 LoRA';
  optAuto.selected = true;
  sel.appendChild(optAuto);

  const optNone = doc.createElement('option');
  optNone.value = 'none';
  optNone.textContent = '不使用 LoRA（原生去噪）';
  sel.appendChild(optNone);

  const grpGood = doc.createElement('optgroup');
  grpGood.label = '✓ 匹配当前底座';
  for (let i = 1; i <= 25; i++) {
    const o = doc.createElement('option');
    o.value = `lora_pack_sample_${String(i).padStart(2, '0')}_fp16.safetensors`;
    o.textContent = `${o.value} (1.20G)`;
    o.setAttribute('data-i18n-skip', '');
    grpGood.appendChild(o);
  }
  sel.appendChild(grpGood);

  const grpBad = doc.createElement('optgroup');
  grpBad.label = '⚠ 跨线 LoRA（非 FL2VA）';
  for (let i = 1; i <= 5; i++) {
    const o = doc.createElement('option');
    o.value = `other_branch_lora_${i}.safetensors`;
    o.textContent = `${o.value} (0.85G)`;
    o.disabled = true;
    o.setAttribute('data-i18n-skip', '');
    grpBad.appendChild(o);
  }
  sel.appendChild(grpBad);
  sel.value = 'auto';
  Object.defineProperty(sel, 'options', {
    get: () => [optAuto, optNone, ...grpGood.children, ...grpBad.children],
  });
  Object.defineProperty(sel, 'selectedOptions', {
    get: () => sel.options.filter(o => o.value === sel.value),
  });
  host.appendChild(sel);

  ctx.enhanceSearchSelect(sel);
  const wrap = host.querySelector('.ss-wrap');
  const btn = wrap.querySelector('.ss-btn');
  const btnTxt = wrap.querySelector('.ss-btn-txt');
  const menu = wrap.querySelector('.ss-menu');
  const list = wrap.querySelector('.ss-list');

  // Button text preserves data-i18n-skip so i18n translates underlying <option> and MutationObserver mirrors it
  assert.equal(btnTxt.hasAttribute('data-i18n-skip'), true);
  assert.equal(btnTxt.textContent, '自动匹配推荐 LoRA');

  // Near bottom of viewport -> flips upward (ss-align-top) and clamps list maxHeight if needed
  btn.getBoundingClientRect = () => ({ left: 260, right: 520, top: 610, bottom: 647 });
  menu.getBoundingClientRect = () => ({ left: 260, right: 780, top: 651, bottom: 1010 });
  btn.dispatchEvent(new ctx.Event('click'));
  assert.equal(wrap.classList.contains('open'), true);
  assert.equal(menu.classList.contains('ss-align-top'), true);

  // Verify 32 rendered options + 2 optgroup headers; mirrored DOM elements carry data-i18n-skip
  const opts = list.querySelectorAll('.ss-opt');
  const grps = list.querySelectorAll('.ss-grp');
  assert.equal(opts.length, 32);
  assert.equal(grps.length, 2);
  assert.equal(grps[0].hasAttribute('data-i18n-skip'), true);
  assert.equal(opts[0].hasAttribute('data-i18n-skip'), true);
  assert.equal(opts[2].hasAttribute('data-i18n-skip'), true);

  // Language switch updating <option> text or <optgroup label> propagates via MutationObserver
  const obsEntry = observed.find(x => x.target === sel);
  assert.ok(obsEntry && obsEntry.opts.characterData === true);
  assert.ok(obsEntry.opts.attributeFilter.includes('label'));
  optAuto.textContent = 'Auto-match recommended LoRA';
  grpGood.label = '✓ Matches current checkpoint';
  obsEntry.cb();
  assert.equal(btnTxt.textContent, 'Auto-match recommended LoRA');
  assert.equal(list.querySelectorAll('.ss-grp')[0].textContent, '✓ Matches current checkpoint');

  // 4. renderRefmodModalExisting truncates long names without pushing delete button off-row
  ctx.appStatus = { models: { available_refmods: [{ name: 'very_long_refmod_character_turnaround_v2', concept: 'character', size_mb: 12.4, from_fallback: false }] } };
  ctx.renderRefmodModalExisting();
  const rmHtml = doc.getElementById('rmExistingList').innerHTML;
  assert.ok(rmHtml.includes('text-overflow:ellipsis'));
  assert.ok(rmHtml.includes('flex-shrink:0'));
});

test('v0.5.6 UI: Storyboard global audio reference (<Audio 1>) & Infinite Canvas resumeRunningNodes recovery', async () => {
  const html = read('studio/static/index.html');
  assert.ok(html.includes("pickFile('shotsGlobalAudio')"));
  assert.ok(html.includes('v0.5.9'));
  assert.ok(html.includes('v0.5.26'));

  const env = createFrontendEnv();
  const { ctx, doc } = env;
  ctx.state.video.shotsRefs = [];
  ctx.applyUploadedFile('shotsGlobalRef', { path: 'uploads/hero.png', url: '/outputs/hero.png', orig_name: 'hero.png', media_type: 'image' });
  ctx.applyUploadedFile('shotsGlobalAudio', { path: 'uploads/voice.wav', url: '/outputs/voice.wav', orig_name: 'voice.wav', media_type: 'audio' });
  assert.equal(ctx.state.video.shotsRefs.length, 2);
  assert.equal(ctx.state.video.shotsRefs[1].media_type, 'audio');

  const listHtml = doc.getElementById('pShotsGlobalRefsList').innerHTML;
  assert.ok(listHtml.includes('&lt;Picture 1&gt;'), listHtml);
  assert.ok(listHtml.includes('&lt;Audio 1&gt;'), listHtml);
  assert.ok(listHtml.includes('voice.wav'), listHtml);

  // @ autocomplete inside a Storyboard shot card includes both <Picture 1> and <Audio 1>
  const shotTa = doc.createElement('textarea');
  shotTa.dataset.shotIdx = '0';
  ctx.state.video.shots = [{ prompt: 'Shot 1', seconds: 5 }];
  const cands = ctx.getRefCandidatesForInput(shotTa);
  assert.ok(cands.some(c => c.tag === '<Picture 1>' && c.kind === 'image'));
  assert.ok(cands.some(c => c.tag === '<Audio 1>' && c.kind === 'audio'));

  // File drop acceptance for shotsGlobalAudio & shotsGlobalRef
  assert.equal(ctx.acceptDroppedFile('shotsGlobalAudio', { name: 'voice.wav', type: 'audio/wav' }), '');
  assert.notEqual(ctx.acceptDroppedFile('shotsGlobalAudio', { name: 'hero.png', type: 'image/png' }), '');
  assert.equal(ctx.acceptDroppedFile('shotsGlobalRef', { name: 'voice.mp3', type: 'audio/mpeg' }), '');
  assert.equal(ctx.acceptDroppedFile('shotsGlobalRef', { name: 'hero.png', type: 'image/png' }), '');

  // Infinite Canvas resumeRunningNodes reconciles persisted running node on openCanvas()
  const canvasSrc = read('studio/static/canvas/tela-canvas.js');
  assert.ok(canvasSrc.includes('async function resumeRunningNodes()'));
  assert.ok(canvasSrc.includes('void resumeRunningNodes();'));
});

test('ref :match/:max/:prompt replay strips modifiers for preview URLs, media type, UI state & re-format', () => {
  const { ctx, doc } = createFrontendEnv();
  const winImg1 = 'D:\\Studio\\outputs\\uploads\\hero_a.png';
  const winImg2 = 'D:\\Studio\\outputs\\uploads\\hero_b.png';
  const winVid1 = 'D:\\Studio\\outputs\\uploads\\motion_ref.mp4';

  // Parser preserves Windows drive letters and strips chained modifiers in any order
  assert.deepEqual(
    { ...ctx._parseRefItemModifiers(`${winImg1}:match:prompt`) },
    { path: winImg1, sizeMode: 'match', promptOnly: true }
  );
  assert.deepEqual(
    { ...ctx._parseRefItemModifiers(`${winImg2}:prompt:max`) },
    { path: winImg2, sizeMode: 'max', promptOnly: true }
  );

  // Video multiref replay
  ctx.applyMetaParamsToWorkspace('video', {
    video_submode: 'multiref',
    ref_items: [`${winImg1}:match`, `${winImg2}:max:prompt`, `${winVid1}:prompt`],
  });
  assert.equal(ctx.state.video.multiItems.length, 3);
  const [m0, m1, m2] = ctx.state.video.multiItems;
  assert.equal(m0.path, winImg1);
  assert.equal(m0.name, 'hero_a.png');
  assert.equal(m0.url, '/outputs/uploads/hero_a.png');
  assert.ok(!m0.thumbUrl.includes('%3Amatch'), m0.thumbUrl);
  assert.equal(m0.media_type, 'image');
  assert.equal(m0.sizeMode, 'match');
  assert.equal(m0.promptOnly, false);

  assert.equal(m1.path, winImg2);
  assert.equal(m1.sizeMode, 'max');
  assert.equal(m1.promptOnly, true);
  assert.equal(m1.url, '/outputs/uploads/hero_b.png');

  assert.equal(m2.path, winVid1);
  assert.equal(m2.media_type, 'video');
  assert.equal(m2.sizeMode, '');
  assert.equal(m2.promptOnly, true);

  const multiHtml = doc.getElementById('pVidMultiList').innerHTML;
  assert.ok(multiHtml.includes('value="match" selected'), multiHtml);
  assert.ok(multiHtml.includes('value="max" selected'), multiHtml);
  assert.ok(!multiHtml.includes('%3Amatch') && !multiHtml.includes('%3Amax'), multiHtml);

  // Image refs replay
  ctx.applyMetaParamsToWorkspace('image', {
    ref_images: [`${winImg1}:match`, `${winImg2}:max:prompt`],
  });
  assert.equal(ctx.state.image.refs[0].path, winImg1);
  assert.equal(ctx.state.image.refs[0].url, '/outputs/uploads/hero_a.png');
  assert.equal(ctx.state.image.refs[0].sizeMode, 'match');
  assert.equal(ctx.state.image.refs[1].sizeMode, 'max');
  assert.equal(ctx.state.image.refs[1].promptOnly, true);

  // Swap extra refs replay
  ctx.applyMetaParamsToWorkspace('swap', {
    role_image: winImg1,
    guide_video: winVid1,
    extra_ref_images: [`${winImg2}:match`, `${winImg1}:max:prompt`],
    extra_ref_roles: ['bg', 'outfit'],
  });
  assert.equal(ctx.state.swap.extraRefs[0].path, winImg2);
  assert.equal(ctx.state.swap.extraRefs[0].url, '/outputs/uploads/hero_b.png');
  assert.equal(ctx.state.swap.extraRefs[0].sizeMode, 'match');
  assert.equal(ctx.state.swap.extraRefs[1].sizeMode, 'max');
  assert.equal(ctx.state.swap.extraRefs[1].promptOnly, true);

  // Re-formatting prevents duplicate suffixes and allows reverting to Auto
  assert.equal(ctx._formatRefWithModifiers({ path: `${winImg1}:match`, sizeMode: 'max', promptOnly: false }), `${winImg1}:max`);
  assert.equal(ctx._formatRefWithModifiers({ path: `${winImg1}:match:prompt`, sizeMode: '', promptOnly: false }), winImg1);
});

test('multi-image AI expansion strips modifiers, infers missing media_type, sends anchors/canvas & canvas syncs refs', async () => {
  const { ctx, doc, fetches } = createFrontendEnv();
  const btn = doc.createElement('button');
  btn.textContent = 'AI 扩写';

  const promptCalls = () => fetches.filter(f => f.url === '/api/ai-write-prompt' || f.url === '/api/polish-prompt');

  // 1. aiVideoPrompt multiref: missing media_type + modifiers + optional first/last anchors
  ctx.state.video.submode = 'multiref';
  ctx.state.video.prompt = 'Three subjects meet';
  ctx.state.video.seconds = 6;
  ctx.state.video.multiItems = [
    { path: 'D:\\out\\uploads\\hero_a.png:match' },
    { path: 'D:\\out\\uploads\\hero_b.png:max:prompt' },
    { path: 'D:\\out\\uploads\\motion.mp4' },
    { path: 'D:\\out\\uploads\\voice.wav' },
  ];
  ctx.state.video.firstPath = 'D:\\out\\uploads\\start.png:match';
  ctx.state.video.lastPath = 'D:\\out\\uploads\\end.png';
  await ctx.aiVideoPrompt(btn);
  const vidCall = promptCalls()[promptCalls().length - 1];
  assert.equal(vidCall.url, '/api/ai-write-prompt');
  assert.equal(vidCall.body.mode, 'video_multiref');
  assert.deepEqual([...vidCall.body.images], ['D:\\out\\uploads\\hero_a.png', 'D:\\out\\uploads\\hero_b.png']);
  assert.deepEqual([...vidCall.body.other_refs], ['<Video 1>', '<Audio 1>']);
  assert.equal(vidCall.body.first_frame_image, 'D:\\out\\uploads\\start.png');
  assert.equal(vidCall.body.last_frame_image, 'D:\\out\\uploads\\end.png');

  // 2. aiVideoPrompt inpaint skips video canvas, accepts image canvas
  ctx.state.video.submode = 'inpaint';
  ctx.state.video.firstPath = '';
  ctx.state.video.lastPath = '';
  ctx.state.video.canvasPath = 'D:\\out\\uploads\\source.mp4';
  await ctx.aiVideoPrompt(btn);
  assert.equal(promptCalls()[promptCalls().length - 1].url, '/api/polish-prompt');

  ctx.state.video.canvasPath = 'D:\\out\\uploads\\frame.png:prompt';
  await ctx.aiVideoPrompt(btn);
  assert.equal(promptCalls()[promptCalls().length - 1].url, '/api/ai-write-prompt');
  assert.deepEqual([...promptCalls()[promptCalls().length - 1].body.images], ['D:\\out\\uploads\\frame.png']);

  // 3. aiImagePrompt strips modifiers and passes canvas_image in inpaint mode; empty standard stays on /api/polish-prompt
  ctx.state.image.submode = 'standard';
  ctx.state.image.refs = [];
  ctx.state.image.canvasPath = '';
  ctx.state.image.prompt = 'minimal portrait';
  await ctx.aiImagePrompt(btn);
  assert.equal(promptCalls()[promptCalls().length - 1].url, '/api/polish-prompt');

  ctx.state.image.submode = 'inpaint';
  ctx.state.image.refs = [{ path: 'D:\\out\\uploads\\coat.png:max:prompt' }];
  ctx.state.image.canvasPath = 'D:\\out\\uploads\\base.png:match';
  await ctx.aiImagePrompt(btn);
  const imgCall = promptCalls()[promptCalls().length - 1];
  assert.equal(imgCall.url, '/api/ai-write-prompt');
  assert.deepEqual([...imgCall.body.images], ['D:\\out\\uploads\\coat.png']);
  assert.equal(imgCall.body.canvas_image, 'D:\\out\\uploads\\base.png');

  // 4. Infinite Canvas expandPrompt syncs refs, anchors, submode, canvas, aspect, facefix, seconds & resolvePrompt
  const canvasSrc = read('studio/static/canvas/tela-canvas.js');
  const expandFn = canvasSrc.slice(canvasSrc.indexOf('async function expandPrompt(n, btn)'), canvasSrc.indexOf('function insertDialogueTemplate(btn)'));
  assert.ok(expandFn.includes('const promptText = resolvePrompt(n);'));
  assert.ok(expandFn.includes('telaState.video.multiItems = refs;'));
  assert.ok(expandFn.includes('telaState.video.firstPath = first?.path'));
  assert.ok(expandFn.includes('telaState.video.lastPath = last?.path'));
  assert.ok(expandFn.includes('telaState.image.refs = refs;'));
  assert.ok(expandFn.includes('telaState.image.canvasPath = n.data.canvas?.path'));
  assert.ok(expandFn.includes('telaState.image.facefix = !!n.data.facefix;'));
  assert.ok(expandFn.includes('telaState.image.aspect = n.data.aspect'));
});

test('v0.5.8 UI: single-shot preserves sh.ref & global refs, Save As calls native endpoint, unsupported GPU banner, and image mask editor guard', async () => {
  const { ctx, doc, fetches } = createFrontendEnv();
  const prevFetch = ctx.fetch;

  // 1. renderSingleShot preserves per-shot sh.ref & global shotsRefs in single-shot 'shots' mode
  ctx.task = 'video';
  ctx.state.video.submode = 'shots';
  ctx.state.video.shotsMode = 'frames';
  ctx.state.video.shotsRefs = [{ path: 'D:\\refs\\global.png', name: 'global.png', url: '/outputs/uploads/global.png', media_type: 'image' }];
  ctx.state.video.shots = [
    { prompt: 'Shot 1 hero walk', seconds: 4, frames: 97, chain: false, first_frame: 'D:\\refs\\f0.png', ref: ['D:\\refs\\s1_a.png', 'D:\\refs\\s1_b.png'] },
  ];
  ctx.renderShotCards();
  assert.ok(doc.getElementById('pVidShotsList').innerHTML.includes('ref ×2'));
  await ctx.renderSingleShot(0);
  const genVidCall = fetches.filter(f => f.url === '/api/generate/video').pop();
  assert.ok(genVidCall, 'Expected /api/generate/video call');
  assert.equal(genVidCall.body.video_submode, 'shots');
  assert.equal(genVidCall.body.shots.length, 1);
  assert.deepEqual([...genVidCall.body.shots[0].ref], ['D:\\refs\\s1_a.png', 'D:\\refs\\s1_b.png']);
  assert.equal(genVidCall.body.shots[0].first_frame, 'D:\\refs\\f0.png');
  assert.equal(genVidCall.body.shots[0].frames, 97);
  assert.equal(genVidCall.body.shots[0].chain, false);
  assert.deepEqual([...genVidCall.body.ref_items], ['D:\\refs\\global.png']);

  // 2. saveAsActiveStage invokes /api/media/save-as and handles fallback_download cleanly
  ctx.activeStageItem = { kind: 'video', rel: 'demo.mp4', url: '/outputs/videos/demo.mp4', name: 'demo.mp4' };
  ctx.fetch = async (url, opts) => {
    const body = opts?.body ? JSON.parse(opts.body) : null;
    fetches.push({ url, body });
    if (url === '/api/media/save-as') {
      return { ok: true, json: async () => ({ ok: false, fallback_download: true, download_url: '/api/media/download?url=%2Foutputs%2Fvideos%2Fdemo.mp4', name: 'demo.mp4' }) };
    }
    return prevFetch(url, opts);
  };
  await ctx.saveAsActiveStage();
  const saveCall = fetches.filter(f => f.url === '/api/media/save-as').pop();
  assert.ok(saveCall);
  assert.equal(saveCall.body.kind, 'video');
  assert.equal(saveCall.body.rel, 'demo.mp4');
  ctx.fetch = prevFetch;

  // 3. renderTopHardware displays #hwUnsupportedBanner when cc_supported is false
  ctx.appStatus = {
    env: {
      doctor: { gpu_name: 'GeForce GTX 1080 Ti', gpu_cc: 61, cc_supported: false, vram_total_gb: 11 },
      gpus: [],
      cublas_ok: true,
      ffmpeg_ok: true,
      driver: { driver_ok: true },
    },
    models: {},
  };
  ctx.renderTopHardware();
  assert.ok(!doc.getElementById('hwUnsupportedBanner').classList.contains('hidden'));
  assert.ok(doc.getElementById('hwUnsupportedTxt').textContent.includes('GTX 1080 Ti'));
  assert.ok(doc.getElementById('hwUnsupportedTxt').textContent.includes('sm_61'));

  // 4. openImgMaskEditor guards missing canvas and opens modal when canvas exists
  ctx.state.image.canvasUrl = '';
  doc.getElementById('imgMaskEditorModal').classList.remove('open');
  ctx.openImgMaskEditor();
  assert.ok(!doc.getElementById('imgMaskEditorModal').classList.contains('open'));

  ctx.state.image.canvasUrl = '/outputs/uploads/base.png';
  ctx.Image = class { set src(v) { this._src = v; } };
  ctx.openImgMaskEditor();
  assert.ok(doc.getElementById('imgMaskEditorModal').classList.contains('open'));
});

test('v0.5.8 hotfix: main.js imports preset-workshop-io.js and universal importer opens & parses dual-pass v2 preset', async () => {
  const mainSrc = read('studio/static/js/main.js');
  assert.match(mainSrc, /import\s+['"]\.\/workspaces\/preset-workshop-io\.js['"]/, 'main.js must import preset-workshop-io.js so browser evaluates import/export/apply handlers');

  const { ctx, doc } = createFrontendEnv();
  const modal = doc.getElementById('pwImportModal');
  const ta = doc.getElementById('pwImportJsonText');
  const pv = doc.getElementById('pwImportPreviewBox');
  const btn = doc.getElementById('pwBtnCommitImport');
  modal.classList.add('hidden');
  ta.value = '{"stale":true}';
  pv.innerHTML = 'stale';
  btn.disabled = false;

  ctx.pwOpenUniversalImporter('video');
  assert.ok(!modal.classList.contains('hidden'), 'pwImportModal must open when pwOpenUniversalImporter runs');
  assert.equal(ta.value, '');
  assert.equal(pv.innerHTML, '');
  assert.equal(btn.disabled, true);

  ta.value = JSON.stringify({
    name: 'Test Dual-Pass Import',
    schema_version: 2,
    target_task: 'video',
    slots: {
      base: { target_task: 'video', submode: 'standard', mp: '0.98', aspect: '16:9', seconds: 5 },
      sampling: { preset: 'custom', sampler: 'er_sde', steps: 0, knots: '1.0,0.95,0.9,0.5,0.0', spark_mode: 'on' },
      dual_pass: { enabled: true, split_step: 2, pass2_sampler: 'lcm', pass2_spark_mode: 'off', pass2_lora: 'none', pass2_lora_strength: 1.0, pass2_extra_loras: [] },
    },
    params: {
      video_submode: 'standard',
      sampler: 'er_sde',
      knots: '1.0,0.95,0.9,0.5,0.0',
      dual_pass_enabled: true,
      dual_pass_split_step: 2,
      dual_pass_sampler: 'lcm',
    },
  });
  await ctx.pwParseImportTextarea();
  assert.equal(btn.disabled, false, 'commit button must enable after parsing valid v2 preset');
  assert.ok(pv.innerHTML.includes('Test Dual-Pass Import'));
  assert.ok(pv.innerHTML.includes('同分辨率双采'));
});
