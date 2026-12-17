/* ============================================================================
 * Tela Studio Official Attribution, Anti-Resale Notice & Integrity Alarm Modal
 * ========================================================================== */

import { store } from '../core/store-schema.js';
import { esc, toast, registerActions } from '../core/binding-actions.js';
import { callApiJson } from '../core/api-stream.js';
import { openModal, closeModal } from './system-modals.js';

export const OFFICIAL_REPO_URL = 'https://github.com/panxxpan/Tela-H3-Studio';
export const OFFICIAL_RELEASES_URL = 'https://github.com/panxxpan/Tela-H3-Studio/releases';
export const OFFICIAL_BILIBILI_URL = 'https://space.bilibili.com/89585027';
export const OFFICIAL_XHS_URL = 'https://xhslink.com/o/1JMscTuyXQg';
export const OFFICIAL_X_URL = 'https://x.com/Shawllpan';
export const OFFICIAL_BOOT_ACK_KEY = 'tela.official_ack_boot';
export const DEFAULT_AUTHOR_AVATAR_URL = '/static/assets/author_avatar.png?v=0.5.3';

function _getI18n() {
  return typeof I18n !== 'undefined' ? I18n : globalThis.I18n;
}

function _readSessionAckBootId() {
  try {
    if (typeof sessionStorage !== 'undefined' && typeof sessionStorage.getItem === 'function') {
      return sessionStorage.getItem(OFFICIAL_BOOT_ACK_KEY) || '';
    }
  } catch {}
  return '';
}

function _writeSessionAckBootId(bootId) {
  if (!bootId) return;
  try {
    if (typeof sessionStorage !== 'undefined' && typeof sessionStorage.setItem === 'function') {
      sessionStorage.setItem(OFFICIAL_BOOT_ACK_KEY, bootId);
    }
  } catch {}
}

export function _markOfficialNoticeAcked() {
  const st = store.appStatus || {};
  const bootId = String(st.boot_id || st.integrity?.boot_id || '').trim() || 'local';
  store._ackedBootId = bootId;
  _writeSessionAckBootId(bootId);
  return bootId;
}

export function _probeOfficialSponsorQr(statusOrNotice = null) {
  const st = store.appStatus || {};
  const qrUrl = String(
    statusOrNotice?.sponsor_qr_url
    || st?.sponsor_qr_url
    || st?.official_notice?.sponsor_qr_url
    || ''
  ).trim();
  [
    ['officialSponsorQrWrap', 'officialSponsorQrImg'],
    ['aboutSponsorQrWrap', 'aboutSponsorQrImg'],
  ].forEach(([wrapId, imgId]) => {
    const wrap = document.getElementById(wrapId);
    const img = document.getElementById(imgId);
    if (!wrap || !img) return;
    if (!qrUrl) {
      wrap.classList?.add('hidden');
      return;
    }
    img.onerror = () => { wrap.classList?.add('hidden'); };
    if (img.getAttribute?.('src') !== qrUrl && img.src !== qrUrl) {
      img.src = qrUrl;
    }
    wrap.classList?.remove('hidden');
  });
}

export function _resolveAuthorAvatarSrc(noticeObj = null) {
  const raw = String(noticeObj?.avatar_url || '').trim();
  if (!raw || raw === '/static/assets/author_avatar.png') return DEFAULT_AUTHOR_AVATAR_URL;
  return raw;
}

export function _syncOfficialLinksAndAvatar(noticeObj = null) {
  const notice = noticeObj || store.appStatus?.official_notice || {};
  const repoUrl = String(notice.repo_url || OFFICIAL_REPO_URL).trim() || OFFICIAL_REPO_URL;
  const biliUrl = String(notice.bilibili_url || OFFICIAL_BILIBILI_URL).trim() || OFFICIAL_BILIBILI_URL;
  const xhsUrl = String(notice.xiaohongshu_url || OFFICIAL_XHS_URL).trim() || OFFICIAL_XHS_URL;
  const xUrl = String(notice.x_url || OFFICIAL_X_URL).trim() || OFFICIAL_X_URL;
  const avatarSrc = _resolveAuthorAvatarSrc(notice);

  const linkMap = {
    officialRepoLink: repoUrl,
    officialGithubLink: repoUrl,
    alarmGithubLink: repoUrl,
    aboutGithubLink: repoUrl,
    officialBilibiliLink: biliUrl,
    alarmBilibiliLink: biliUrl,
    aboutBilibiliLink: biliUrl,
    officialXiaohongshuLink: xhsUrl,
    alarmXiaohongshuLink: xhsUrl,
    aboutXiaohongshuLink: xhsUrl,
    officialXLink: xUrl,
    alarmXLink: xUrl,
    aboutXLink: xUrl,
  };
  for (const [id, href] of Object.entries(linkMap)) {
    const el = document.getElementById(id);
    if (el) el.href = href;
  }
  const repoEl = document.getElementById('officialRepoLink');
  if (repoEl) repoEl.textContent = repoUrl;

  ['officialAuthorAvatar', 'alarmAuthorAvatar', 'aboutAuthorAvatar'].forEach(id => {
    const img = document.getElementById(id);
    if (img && img.getAttribute?.('src') !== avatarSrc) img.src = avatarSrc;
  });
}

export function updateOfficialBadgeUi(integPayload = null) {
  const badge = document.getElementById('topOfficialBadge');
  if (!badge) return;
  const integ = integPayload || store.appStatus?.integrity || null;
  const failed = !!(integ && integ.ok === false);
  badge.classList?.toggle('is-alarm', failed);
  const textEl = badge.querySelector?.('#topOfficialBadgeText') || badge;
  const avatarEl = badge.querySelector?.('#topOfficialAvatar');
  if (avatarEl) {
    const avatarSrc = _resolveAuthorAvatarSrc(store.appStatus?.official_notice);
    if (avatarEl.getAttribute?.('src') !== avatarSrc) avatarEl.src = avatarSrc;
    avatarEl.classList?.toggle('hidden', failed);
  }
  if (failed) {
    textEl.textContent = '⚠ 完整性校验异常';
    badge.title = '正版完整性校验未通过 · 点击查看详情并联网核验';
  } else {
    textEl.textContent = '免费正版 · panxxpan';
    badge.title = '查看原作者正版免费声明与防倒卖退款说明';
  }
}

function _syncIntegrityBadgeEl(badgeEl, integ) {
  if (!badgeEl) return;
  if (integ && integ.ok === false) {
    badgeEl.className = 'badge b-red';
    badgeEl.textContent = '✗ 校验未通过';
  } else {
    badgeEl.className = 'badge b-green';
    badgeEl.textContent = '✓ 校验通过';
  }
}

function _renderOfficialNoticeContent() {
  const st = store.appStatus || {};
  const notice = st.official_notice || {};
  const integ = st.integrity || null;

  ['officialAuthorName', 'aboutAuthorName'].forEach(id => {
    const authorEl = document.getElementById(id);
    if (authorEl && notice.author) authorEl.textContent = notice.author;
  });

  _syncOfficialLinksAndAvatar(notice);
  _syncIntegrityBadgeEl(document.getElementById('officialIntegrityBadge'), integ);
  _syncIntegrityBadgeEl(document.getElementById('aboutIntegrityBadge'), integ);

  _probeOfficialSponsorQr(st);
}

export function openOfficialNoticeModal() {
  _renderOfficialNoticeContent();
  openModal('officialNoticeModal');
}

export function ackOfficialNoticeModal() {
  _markOfficialNoticeAcked();
  closeModal('officialNoticeModal');
}

export function openOfficialRepoUrl() {
  const url = String(store.appStatus?.official_notice?.repo_url || OFFICIAL_REPO_URL).trim() || OFFICIAL_REPO_URL;
  try { globalThis.open?.(url, '_blank', 'noopener,noreferrer'); } catch {}
}

export function openBilibiliChargeUrl() {
  const url = String(
    store.appStatus?.official_notice?.bilibili_charge_url
    || store.appStatus?.official_notice?.bilibili_url
    || OFFICIAL_BILIBILI_URL
  ).trim() || OFFICIAL_BILIBILI_URL;
  try { globalThis.open?.(url, '_blank', 'noopener,noreferrer'); } catch {}
}

export function openOfficialReleasesUrl() {
  const url = String(store.appStatus?.official_notice?.releases_url || OFFICIAL_RELEASES_URL).trim() || OFFICIAL_RELEASES_URL;
  try { globalThis.open?.(url, '_blank', 'noopener,noreferrer'); } catch {}
}

export function showIntegrityAlarmModal(integPayload = null) {
  store._integrityLocked = true;
  const integ = (integPayload && typeof integPayload === 'object')
    ? integPayload
    : (store.appStatus?.integrity || {});
  updateOfficialBadgeUi(integ);
  _syncOfficialLinksAndAvatar(store.appStatus?.official_notice);

  const reasonEl = document.getElementById('integrityAlarmReason');
  if (reasonEl) {
    const stage = String(integ.stage || '');
    const reason = String(integ.reason || '');
    if (stage === 'remote_rejected' || reason === 'tampered_confirmed_by_remote') {
      reasonEl.textContent = '检测到核心文件被非法修改，校验未通过，已暂停所有生成与执行任务。';
    } else if (reason === 'untrusted_remote_manifest') {
      reasonEl.textContent = '本地校验异常，且远端清单校验失败，已暂停任务执行。';
    } else {
      reasonEl.textContent = '本地校验未通过，且当前处于断网/无法连接官方仓库状态，无法完成远端核验，已暂停任务执行。';
    }
  }

  const files = Array.isArray(integ.tampered_files) ? integ.tampered_files.filter(Boolean) : [];
  const wrapEl = document.getElementById('integrityTamperedWrap');
  const listEl = document.getElementById('integrityTamperedList');
  if (wrapEl) wrapEl.classList?.toggle('hidden', files.length === 0);
  if (listEl) {
    listEl.classList?.toggle('hidden', files.length === 0);
    listEl.innerHTML = files.map(f => `<div class="alarm-file-item">• ${esc(f)}</div>`).join('');
  }

  if (document.getElementById('officialNoticeModal')?.classList?.contains('open')) {
    closeModal('officialNoticeModal');
  }
  openModal('integrityAlarmModal');
}

export async function reverifyStudioIntegrity() {
  const btn = document.getElementById('btnReverifyIntegrity');
  const i18n = _getI18n();
  const origText = btn ? (typeof i18n?.sourceText === 'function' ? i18n.sourceText(btn) : btn.textContent) : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = '正在连接 GitHub 官方核对...';
  }
  try {
    const res = await callApiJson('/api/integrity/verify', {
      method: 'POST',
      body: JSON.stringify({ force_remote: false }),
    });
    if (store.appStatus && typeof store.appStatus === 'object') {
      store.appStatus.integrity = res;
    } else {
      store.appStatus = { integrity: res };
    }
    updateOfficialBadgeUi(res);
    if (res && res.ok === true) {
      store._integrityLocked = false;
      closeModal('integrityAlarmModal', { force: true });
      toast('官方正版校验已通过！');
      await globalThis.loadStatus?.();
    } else {
      store._integrityLocked = true;
      showIntegrityAlarmModal(res);
      toast(res?.alarm_message || '正版完整性校验仍未通过');
    }
  } catch (err) {
    toast(err?.message || '联网校验请求失败');
  } finally {
    if (btn) {
      btn.disabled = false;
      if (origText) btn.textContent = origText;
    }
  }
}

export function syncOfficialAndIntegrityUi(statusObj = null) {
  const st = statusObj || store.appStatus || {};
  const integ = st.integrity || null;
  const bootId = String(st.boot_id || integ?.boot_id || '').trim();
  updateOfficialBadgeUi(integ);
  _syncOfficialLinksAndAvatar(st.official_notice);
  _syncIntegrityBadgeEl(document.getElementById('aboutIntegrityBadge'), integ);
  _probeOfficialSponsorQr(st);

  if (integ && integ.ok === false) {
    store._integrityLocked = true;
    showIntegrityAlarmModal(integ);
    return;
  }

  store._integrityLocked = false;
  if (document.getElementById('integrityAlarmModal')?.classList?.contains('open')) {
    closeModal('integrityAlarmModal', { force: true });
  }
  if (document.getElementById('officialNoticeModal')?.classList?.contains('open')) {
    _renderOfficialNoticeContent();
  }

  if (bootId) {
    const sessionAck = _readSessionAckBootId();
    const acked = store._ackedBootId === bootId || sessionAck === bootId;
    if (!acked) {
      openOfficialNoticeModal();
    }
  }
}

registerActions({
  _markOfficialNoticeAcked,
  _probeOfficialSponsorQr,
  _resolveAuthorAvatarSrc,
  _syncOfficialLinksAndAvatar,
  updateOfficialBadgeUi,
  openOfficialNoticeModal,
  ackOfficialNoticeModal,
  openOfficialRepoUrl,
  openBilibiliChargeUrl,
  openOfficialReleasesUrl,
  showIntegrityAlarmModal,
  reverifyStudioIntegrity,
  syncOfficialAndIntegrityUi,
});
