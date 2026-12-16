/* Presentation-only localization. Never pass configuration or generation inputs here. */
(() => {
  'use strict';
  const storageKey = 'tela.ui.language';
  const languages = { 'zh-CN': '简体中文', 'zh-TW': '繁體中文', en: 'English' };
  const han = /[\u3400-\u9fff]+/g;
  const attributes = ['title', 'placeholder', 'aria-label', 'alt', 'label'];
  const excluded = 'script,style,[data-i18n-skip],#pCliOut,#hudPre';
  const records = new WeakMap();
  const missing = new Set();
  let language = /^zh-(?:tw|hant)(?:-|$)/i.test(globalThis.navigator?.language || '') ? 'zh-TW' : 'zh-CN';
  let dictionaries = {};
  let messagePatterns = {};
  let observer;
  const protectedValues = new Map();
  const protectedTokens = new Map();
  function protect(value) {
    value = String(value ?? '');
    if (protectedTokens.has(value)) return protectedTokens.get(value);
    const token = `\ue000${protectedValues.size}\ue001`;
    protectedValues.set(token, value);
    protectedTokens.set(value, token);
    return token;
  }
  function restore(value) {
    return value.replace(/\ue000\d+\ue001/g, token => protectedValues.get(token) ?? token);
  }
  try {
    const saved = localStorage.getItem(storageKey);
    if (Object.prototype.hasOwnProperty.call(languages, saved)) language = saved;
  } catch { /* Storage may be disabled; switching still works for this session. */ }

  function text(source) {
    if (typeof source !== 'string') return source;
    if (language === 'zh-CN') return restore(source);
    const dictionary = dictionaries[language] || {};
    const trimmed = source.trim();
    if (Object.prototype.hasOwnProperty.call(dictionary, trimmed)) return restore(source.replace(trimmed, dictionary[trimmed]));
    // File paths and filenames are data, even when they contain Chinese UI words.
    const saved = [];
    source = source.replace(/(?:[A-Za-z]:[\\/]|https?:\/\/)[^\s<>"'）)，。：；！？、】》]+|[^\s<>"'\\/]+\.(?:safetensors|gguf|json|png|jpg|jpeg|webp|mp4|mov|mkv|wav|mp3|flac|m4a|ogg)\b/gi,
      value => { saved.push(value); return `\ue002${saved.length - 1}\ue003`; });
    // Prefer complete contextual messages, including when surrounded by icons or punctuation.
    const pattern = messagePatterns[language];
    if (language === 'zh-TW') {
      // Keep Chinese punctuation and spacing, and restore protected values verbatim.
      const translated = pattern ? source.replace(pattern, key => dictionary[key] ?? key) : source;
      return restore(translated).replace(/\ue002(\d+)\ue003/g, (_, index) => saved[index]);
    }
    if (pattern) source = source.replace(pattern, message => dictionary[message]);
    // Technical terms, numbers and model identifiers stay intact between translated clauses.
    return restore(source.replace(han, phrase => {
      if (Object.prototype.hasOwnProperty.call(dictionary, phrase)) return ` ${dictionary[phrase]} `;
      missing.add(phrase);
      return phrase;
    }).replace(/，/g, ', ').replace(/。/g, '. ').replace(/：/g, ': ')
      .replace(/；/g, '; ').replace(/！/g, '!').replace(/？/g, '?')
      .replace(/[（「『]/g, '(').replace(/[）」』]/g, ')')
      .replace(/、/g, ', ').replace(/[^\S\r\n]+/g, ' ')
      .replace(/ +([,.;:!?)])/g, '$1').replace(/([(]) +/g, '$1')
      .replace(/^ | $/g, '')).replace(/\ue002(\d+)\ue003/g, (_, index) => saved[index]);
  }

  function update(node, key, read, write) {
    const current = read();
    let slots = records.get(node);
    if (!slots) { slots = {}; records.set(node, slots); }
    let entry = slots[key];
    if (!entry || current !== entry.rendered) entry = { source: current };
    entry.rendered = text(entry.source);
    slots[key] = entry;
    if (current !== entry.rendered) write(entry.rendered);
  }

  function visit(root) {
    if (root.nodeType === 3) {
      if (!root.parentElement?.closest(excluded + ',textarea')) {
        const key = root.parentElement?.getAttribute('data-i18n-key');
        if (key) root.nodeValue = dictionaries[language]?.[key] ?? root.nodeValue;
        else update(root, 'text', () => root.nodeValue, v => { root.nodeValue = v; });
      }
      return;
    }
    if (root.nodeType !== 1 || root.closest(excluded)) return;
    for (const attr of attributes) {
      if (root.hasAttribute(attr)) {
        update(root, attr, () => root.getAttribute(attr), v => root.setAttribute(attr, v));
      }
    }
    if (root.tagName !== 'TEXTAREA') for (const child of root.childNodes) visit(child);
    // Template contents are inert and must retain their Chinese source for later cloning.
  }

  function observe() {
    observer.observe(document.body, { subtree: true, childList: true, characterData: true,
      attributes: true, attributeFilter: attributes });
  }

  function refresh() {
    observer?.disconnect();
    visit(document.body);
    document.documentElement.lang = language;
    document.querySelectorAll('[data-language]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.language === language));
    });
    if (observer) observe();
  }

  function setLanguage(next) {
    if (!Object.prototype.hasOwnProperty.call(languages, next)) return;
    language = next;
    try { localStorage.setItem(storageKey, language); } catch { /* Session-only fallback. */ }
    refresh();
  }

  // Read source labels before temporarily replacing a button's label during asynchronous work.
  function sourceText(element) {
    return [...element.childNodes].map(node =>
      records.get(node)?.text?.source ?? node.textContent).join('');
  }
  function taskText(value) {
    return /\[(?:PROMPT UTF-8|CMD|ENV)\]/.test(value || '') ? protect(value) : value;
  }

  const ready = Promise.all(Object.keys(languages).map(async locale => {
    const response = await fetch(`/static/locales/${locale}.json`);
    if (!response.ok) throw new Error(`Could not load ${locale} translations`);
    dictionaries[locale] = await response.json();
    const messages = Object.keys(dictionaries[locale]).filter(key => /[\u3400-\u9fff]/.test(key) && /[^\u3400-\u9fff]/.test(key));
    messages.sort((a, b) => b.length - a.length);
    if (messages.length || locale === 'zh-TW') {
      const parts = messages.map(key => key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
      if (locale === 'zh-TW') parts.push('[\\u3400-\\u9fff]+');
      messagePatterns[locale] = new RegExp(parts.join('|'), 'g');
    }
  })).catch(error => {
    console.error(error);
    language = 'zh-CN';
  });

  window.I18n = { ready, text, protect, taskText, setLanguage, sourceText, refresh, missing,
    get language() { return language; } };
  document.addEventListener('DOMContentLoaded', async () => {
    await ready;
    observer = new MutationObserver(changes => {
      observer.disconnect();
      // Only inspect changed subtrees, not the whole application on every log update.
      const roots = new Set();
      for (const change of changes) {
        if (change.type === 'childList') change.addedNodes.forEach(node => roots.add(node));
        else roots.add(change.target);
      }
      roots.forEach(visit);
      observe();
    });
    refresh();
  });
})();
