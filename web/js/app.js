/* ==========================================================================
   Nava AI — front-end application (vanilla JS, no build step)
   ========================================================================== */
(() => {
  'use strict';

  /* ------------------------------- helpers ------------------------------- */
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const faInt = new Intl.NumberFormat('fa-IR');
  const faDec = new Intl.NumberFormat('fa-IR', { maximumFractionDigits: 1 });
  const faIntNum = (n) => faInt.format(Number(n) || 0);
  const faNum = (n) => faDec.format(Number(n) || 0);
  const faDigits = (v) => String(v ?? '').replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[+d]).replace(/\./g, '٫');

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  function icon(name, size = 16, cls = '') {
    return `<svg class="ic${cls ? ' ' + cls : ''}" width="${size}" height="${size}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  }
  function fmtClock(ts) {
    if (!ts) return '';
    try {
      return new Intl.DateTimeFormat('fa-IR', { hour: '2-digit', minute: '2-digit' }).format(new Date(ts * 1000));
    } catch (e) { return ''; }
  }
  function relTime(ts) {
    if (!ts) return '';
    const sec = Math.max(0, Date.now() / 1000 - ts);
    if (sec < 60) return 'الان';
    if (sec < 3600) return `${faIntNum(Math.floor(sec / 60))} دقیقه پیش`;
    if (sec < 86400) return `${faIntNum(Math.floor(sec / 3600))} ساعت پیش`;
    if (sec < 172800) return 'دیروز';
    if (sec < 7 * 86400) return `${faIntNum(Math.floor(sec / 86400))} روز پیش`;
    try {
      return new Intl.DateTimeFormat('fa-IR', { day: 'numeric', month: 'short' }).format(new Date(ts * 1000));
    } catch (e) { return ''; }
  }
  function normalizeFa(s) {
    return String(s || '')
      .replace(/[يى]/g, 'ی').replace(/ك/g, 'ک')
      .replace(/[\u200c\u200f\u200e]/g, ' ')
      .replace(/[۰-۹]/g, (d) => String('۰۱۲۳۴۵۶۷۸۹'.indexOf(d)))
      .replace(/[٠-٩]/g, (d) => String('٠١٢٣٤٥٦٧٨٩'.indexOf(d)))
      .toLowerCase().replace(/\s+/g, ' ').trim();
  }

  /* ------------------------------ markdown ------------------------------- */
  const MD_OPTS = { gfm: true, breaks: true };
  if (window.marked && marked.setOptions) marked.setOptions(MD_OPTS);

  function renderMarkdown(text) {
    let html;
    try { html = marked.parse(text || '', MD_OPTS); } catch (e) { html = `<p>${esc(text)}</p>`; }
    let clean;
    try { clean = DOMPurify.sanitize(html, { USE_PROFILES: { html: true } }); } catch (e) { clean = esc(text); }
    const tpl = document.createElement('div');
    tpl.innerHTML = clean;

    tpl.querySelectorAll('a[href]').forEach((a) => {
      const href = a.getAttribute('href') || '';
      if (/^https?:\/\//i.test(href)) { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
    });
    tpl.querySelectorAll('table').forEach((t) => {
      if (t.parentElement && t.parentElement.classList.contains('table-wrap')) return;
      const w = document.createElement('div');
      w.className = 'table-wrap';
      t.replaceWith(w);
      w.appendChild(t);
    });
    tpl.querySelectorAll('pre > code').forEach((code) => {
      const pre = code.parentElement;
      const cls = Array.from(code.classList).find((c) => c.startsWith('language-'));
      const lang = (cls ? cls.slice(9) : '').trim().toLowerCase();
      if (window.hljs && lang && hljs.getLanguage(lang)) {
        try { hljs.highlightElement(code); } catch (e) { /* keep plain */ }
      }
      const wrap = document.createElement('div');
      wrap.className = 'code-block';
      const head = document.createElement('div');
      head.className = 'code-head';
      head.innerHTML =
        `<span class="code-head-right"><span class="code-dots"><i></i><i></i><i></i></span>` +
        `<span class="code-lang">${esc(lang || 'code')}</span></span>` +
        `<button type="button" class="code-copy" title="کپی کد">${icon('copy', 12)}<span>کپی</span></button>`;
      pre.replaceWith(wrap);
      wrap.appendChild(head);
      wrap.appendChild(pre);
    });
    return tpl.innerHTML;
  }

  /* ------------------------------ app state ------------------------------ */
  const ACTIVE_KEY = 'nava-active-conv';
  const CLIENT_ID = (() => {
    try {
      let id = localStorage.getItem('nava-client-id') || '';
      if (!id) {
        id = 'c_' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
        localStorage.setItem('nava-client-id', id);
      }
      return id;
    } catch (e) {
      return 'c_' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
    }
  })();
  const HEARTBEAT_MS = 5000;
  const BOOT_POLL_MS = 650;

  const state = {
    settings: null,
    models: [],
    engine: { state: 'loading' },
    conversations: [],
    activeId: null,
    streaming: false,
    abortController: null,
    bootedOnce: false,
    shuttingDown: false,
    search: '',
    settingsDraft: null,
    confirmResolver: null,
    pollToken: 0,
    autoStick: true,
    loadingConv: 0,
    stopRequested: false,
    mode: 'chat',
    attachments: [],
    editTarget: null,
    uploading: 0,
    busy: false,
    artifactById: {},
    access: { is_local: true, can_chat: true, can_voice: true, can_image: true, can_music: true, can_video: true, can_files: true, status: 'local' },
    lan: { enabled: true, urls: [], devices: [], counts: {}, loaded: false },
    devicePollTimer: null,
    gatePollTimer: null,
    gateCode: '',
    pendingCount: null,
    cloud: false,
    limits: null,
  };

  const els = {};

  function collectEls() {
    const ids = [
      'app', 'sidebar', 'sidebarClose', 'sidebarScrim', 'menuBtn', 'newChatBtn', 'searchInput', 'searchClear',
      'convCount', 'convList', 'engineCard', 'engineName', 'engineDot', 'engineStateText', 'engineTps',
      'themeBtn', 'settingsBtn', 'quitBtn', 'chatTitle', 'chatMeta', 'thinkingToggle', 'modelPicker',
      'modelBtn', 'modelBtnName', 'modelBtnFamily', 'modelMenu', 'chatScroll', 'welcome', 'messages',
      'scrollDown', 'composer', 'input', 'stopBtn', 'sendBtn', 'voiceBtn', 'composerStatus', 'boot', 'bootTitle',
      'bootSub', 'bootBar', 'bootError', 'bootErrorText', 'bootRetry', 'settingsModal', 'themeSeg',
      'fontSizeRange', 'fontSizeVal', 'systemPrompt', 'tempRange', 'tempVal', 'maxTokensRange',
      'maxTokensVal', 'settingsModels', 'clearAllBtn', 'saveSettingsBtn', 'confirmModal', 'confirmIcon',
      'confirmTitle', 'confirmText', 'confirmOk', 'confirmCancel', 'toasts',
      'voiceLayer', 'voiceCloseBtn', 'voiceOrb', 'voiceStatus', 'voiceSub', 'voiceHeard', 'voiceCaption',
      'voiceNote', 'voiceStopBtn', 'voiceStopLabel', 'voiceEndBtn', 'lanUrls',
      'pendingBadge', 'lanToggle', 'deviceList', 'deviceCount', 'refreshDevicesBtn', 'lanUrlsHint',
      'netUrlsWrap', 'accessGate', 'gateTitle', 'gateText', 'gateBadge', 'gateDevice', 'gateWait',
      'gateWaitText', 'gateRetry', 'gateIconUse', 'modeBar', 'modeNote', 'attachBar', 'attachChips',
      'attachBtn', 'fileInput', 'brandSub', 'heroBadge', 'heroSub', 'heroFootA', 'heroFootB',
    ];
    ids.forEach((id) => { els[id] = document.getElementById(id); });
  }

  const isLocalClient = () => !!(state.access && state.access.is_local);
  const canUseChat = () => !!(state.access && state.access.can_chat);
  const canUseVoice = () => !!(state.access && state.access.can_chat && (state.access.is_local || state.access.can_voice));
  const canUseImage = () => !!(state.access && state.access.can_chat && (state.access.is_local || state.access.can_image));
  const canUseMusic = () => !!(state.access && state.access.can_chat && (state.access.is_local || state.access.can_music));
  const canUseVideo = () => !!(state.access && state.access.can_chat && (state.access.is_local || state.access.can_video));
  const canUseFiles = () => !!(state.access && state.access.can_chat && (state.access.is_local || state.access.can_files));

  const modelById = (id) => state.models.find((m) => m.id === id) || null;
  function currentModel() {
    return modelById(state.settings && state.settings.model) || modelById(state.engine && state.engine.model) || state.models[0] || { id: 'qwen08b', name: 'پارسا', family: 'Qwen3.5' };
  }
  const activeModelName = () => currentModel().name || 'پارسا';
  const engineReady = () => state.engine && state.engine.state === 'ready';

  /* ------------------------------ api / ui ------------------------------- */
  async function api(path, { method = 'GET', body, signal } = {}) {
    const opts = { method, headers: { Accept: 'application/json' }, signal, cache: 'no-store' };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (err) {
      if (err && err.name === 'AbortError') throw err;
      throw new Error('ارتباط با سرور پارسا برقرار نشد.');
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* not json */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || `خطای سرور (${faIntNum(res.status)})`);
      err.status = res.status;
      err.data = data;
      err.code = (data && data.code) || '';
      // Any access denial (master switch, pending approval, blocked, chat revoked) shows the gate.
      if (res.status === 403 && data && data.access) showAccessGate(data);
      throw err;
    }
    return data || {};
  }

  function toast(message, type = 'info', ms = 3400) {
    const el = document.createElement('div');
    el.className = 'toast' + (type === 'error' ? ' error' : type === 'success' ? ' success' : '');
    const ic = type === 'error' ? 'info' : type === 'success' ? 'check' : 'sparkles';
    el.innerHTML = `${icon(ic, 16)}<span>${esc(message)}</span>`;
    els.toasts.appendChild(el);
    while (els.toasts.children.length > 4) els.toasts.firstElementChild.remove();
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 280);
    }, ms);
  }

  function openModal(el) {
    el.classList.add('open');
    el.setAttribute('aria-hidden', 'false');
  }
  function closeModal(el) {
    el.classList.remove('open');
    el.setAttribute('aria-hidden', 'true');
  }
  const anyModalOpen = () => !!$('.modal-backdrop.open');

  function confirmDialog({ title, text, okLabel = 'تأیید', cancelLabel = 'انصراف', iconName = 'trash', danger = true }) {
    return new Promise((resolve) => {
      if (state.confirmResolver) { const prev = state.confirmResolver; state.confirmResolver = null; prev(false); }
      state.confirmResolver = resolve;
      els.confirmTitle.textContent = title;
      els.confirmText.textContent = text;
      els.confirmOk.textContent = okLabel;
      els.confirmCancel.textContent = cancelLabel;
      els.confirmIcon.innerHTML = icon(iconName, 26);
      els.confirmOk.className = danger ? 'btn-danger' : 'btn-primary';
      openModal(els.confirmModal);
      setTimeout(() => { try { els.confirmCancel.focus(); } catch (e) { /* ignore */ } }, 30);
    });
  }
  function settleConfirm(ok) {
    const resolve = state.confirmResolver;
    state.confirmResolver = null;
    closeModal(els.confirmModal);
    if (resolve) resolve(!!ok);
  }

  /* --------------------------- settings / theme -------------------------- */
  function applyTheme(theme) {
    const t = theme === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', t);
  }
  function applyFontSize(size) {
    const n = Math.max(12, Math.min(20, Number(size) || 15));
    document.documentElement.style.setProperty('--chat-font', `${n}px`);
  }
  function applySettingsToUI() {
    const s = state.settings || {};
    applyTheme(s.theme);
    applyFontSize(s.font_size);
    applyThinkingUI();
    refreshModelButton();
  }
  function applyThinkingUI() {
    const on = !!(state.settings && state.settings.thinking);
    els.thinkingToggle.setAttribute('aria-pressed', on ? 'true' : 'false');
  }

  async function saveSettingsPatch(patch) {
    const res = await api('/api/settings', { method: 'PUT', body: { settings: patch } });
    if (res.settings) state.settings = res.settings;
    if (res.engine) { state.engine = res.engine; updateEngineUI(res.engine); }
    return res;
  }

  /* ------------------------ network access / devices --------------------- */
  function updatePendingBadge(count) {
    if (state.cloud) return;
    const n = Math.max(0, Number(count) || 0);
    const prev = state.pendingCount;
    state.pendingCount = n;
    if (els.pendingBadge) {
      els.pendingBadge.textContent = faIntNum(n);
      els.pendingBadge.classList.toggle('hidden', !(isLocalClient() && n > 0));
    }
    if (els.settingsBtn) {
      els.settingsBtn.title = (isLocalClient() && n > 0)
        ? `تنظیمات — ${faIntNum(n)} دستگاه در انتظار تأیید`
        : 'تنظیمات';
    }
    if (isLocalClient() && prev !== null && n > prev && state.bootedOnce) {
      toast('دستگاه جدیدی در انتظار تأیید است — تنظیمات ← دستگاه‌های وای‌فای', 'info', 5200);
    }
  }

  function renderLanUrls(urls, enabled) {
    if (!els.lanUrls) return;
    const list = Array.isArray(urls) ? urls : [];
    els.lanUrls.classList.toggle('off', enabled === false);
    if (!list.length) {
      els.lanUrls.innerHTML = '<span class="muted">آدرس شبکه‌ای پیدا نشد؛ اتصال وای‌فای یا کابلی کامپیوتر را بررسی کن.</span>';
      return;
    }
    els.lanUrls.innerHTML = list.map((u) => `<code class="lan-url">${esc(u)}</code>`).join('');
  }

  function setToggle(el, on) {
    if (!el) return;
    el.setAttribute('aria-checked', on ? 'true' : 'false');
  }

  function renderLanSection() {
    if (state.cloud) return;
    const lan = state.lan || {};
    setToggle(els.lanToggle, !!lan.enabled);
    if (els.netUrlsWrap) els.netUrlsWrap.classList.toggle('off', !lan.enabled);
    renderLanUrls(lan.urls || [], !!lan.enabled);
    if (els.lanUrlsHint) {
      els.lanUrlsHint.textContent = lan.enabled
        ? 'این آدرس را روی گوشی یا لپ‌تاپِ متصل به همین وای‌فای باز کن. دستگاه جدید اول باید از فهرست پایین تأیید شود.'
        : 'دسترسی شبکه خاموش است؛ با روشن کردن کلید بالا، دستگاه‌های وای‌فای می‌توانند دوباره وصل شوند.';
    }
    renderDeviceList();
  }

  function applyDevicesSnapshot(res) {
    if (!res || state.cloud) return;
    state.lan.enabled = !!res.lan_enabled;
    if (res.lan_urls) state.lan.urls = res.lan_urls;
    state.lan.devices = res.devices || [];
    state.lan.counts = res.counts || {};
    state.lan.loaded = true;
    renderLanSection();
    if (isLocalClient() && res.counts) updatePendingBadge(res.counts.pending_online || 0);
  }

  function deviceIconName(kind) {
    if (kind === 'phone' || kind === 'tablet') return 'phone';
    if (kind === 'computer') return 'laptop';
    return 'cpu';
  }

  function deviceStatusBadge(d) {
    switch (d.status) {
      case 'pending': return ['در انتظار تأیید', 'pending'];
      case 'blocked': return ['مسدود', 'blocked'];
      case 'no_access': return ['دسترسی بسته', 'no_access'];
      default: return ['دسترسی دارد', 'allowed'];
    }
  }

  function deviceCardHtml(d) {
    const online = !!d.online;
    const [badgeText, badgeCls] = deviceStatusBadge(d);
    const meta = [];
    if (d.ip) meta.push(d.ip);
    if (d.name && d.auto_name && d.name !== d.auto_name) meta.push(d.auto_name);
    if (!online && d.last_seen) meta.push('آخرین اتصال: ' + relTime(d.last_seen));
    const iconBtn = (act, title, ic) =>
      `<button type="button" class="dev-icon-btn" data-act="${act}" title="${title}" aria-label="${title}">${icon(ic, 15)}</button>`;
    let controls = '';
    if (d.status === 'pending') {
      controls = `<div class="dev-actions-row">
        <button type="button" class="dev-btn primary" data-act="approve">${icon('check', 14)} اجازه دادن</button>
        <button type="button" class="dev-btn danger" data-act="block">${icon('ban', 14)} مسدود کردن</button>
      </div>`;
    } else if (d.status === 'blocked') {
      controls = `<div class="dev-actions-row">
        <button type="button" class="dev-btn primary" data-act="approve">${icon('check', 14)} اجازه دادن</button>
      </div>`;
    } else {
      const chatOn = !!d.chat_allowed && d.status === 'allowed';
      const capRow = (act, label, ic, flag) => {
        const on = chatOn && !!d[flag];
        return `<div class="dev-perm dev-perm-${act}${chatOn ? '' : ' is-disabled'}"${chatOn ? '' : ' title="اول «چت با هوش مصنوعی» را روشن کن"'}>
          <span class="dev-perm-label">${icon(ic, 15)} ${label}</span>
          <button type="button" class="toggle sm" role="switch" data-act="${act}" aria-checked="${on ? 'true' : 'false'}" aria-label="دسترسی ${label}" ${chatOn ? '' : 'disabled'}><span class="toggle-knob"></span></button>
        </div>`;
      };
      controls = `<div class="dev-perms">
        <div class="dev-perm dev-perm-chat">
          <span class="dev-perm-label">${icon('chat', 15)} چت با هوش مصنوعی</span>
          <button type="button" class="toggle sm" role="switch" data-act="chat" aria-checked="${chatOn ? 'true' : 'false'}" aria-label="دسترسی چت با هوش مصنوعی"><span class="toggle-knob"></span></button>
        </div>
        ${capRow('voice', 'گفتگوی صوتی', 'mic', 'voice_allowed')}
        ${capRow('image', 'ساخت عکس', 'image', 'image_allowed')}
        ${capRow('music', 'ساخت آهنگ', 'music', 'music_allowed')}
        ${capRow('video', 'ساخت فیلم', 'video', 'video_allowed')}
        ${capRow('files', 'پیوست فایل و زیپ', 'paperclip', 'files_allowed')}
      </div>`;
    }
    const tools = [
      d.status === 'allowed' ? iconBtn('block', 'مسدود کردن دسترسی', 'lock') : '',
      iconBtn('rename', 'تغییر نام دستگاه', 'edit'),
      iconBtn('delete', 'حذف دستگاه از فهرست', 'trash'),
    ].join('');
    return `<div class="dev-card ${badgeCls}${online ? ' online' : ''}" data-id="${esc(d.id)}">
      <div class="dev-icon">${icon(deviceIconName(d.kind), 19)}</div>
      <div class="dev-main">
        <div class="dev-top">
          <div class="dev-name-line">
            <span class="dev-name">${esc(d.name || 'دستگاه')}</span>
            <span class="dev-badge ${badgeCls}">${badgeText}</span>
            ${online ? '<span class="dev-online"><i></i>آنلاین</span>' : ''}
          </div>
          <div class="dev-tools">${tools}</div>
        </div>
        ${meta.length ? `<div class="dev-meta">${meta.map(esc).join(' · ')}</div>` : ''}
        ${controls}
      </div>
    </div>`;
  }

  function renderDeviceList() {
    if (!els.deviceList) return;
    const devices = state.lan.devices || [];
    const counts = state.lan.counts || {};
    if (els.deviceCount) {
      els.deviceCount.textContent = state.lan.loaded
        ? (devices.length ? `${faIntNum(counts.online || 0)} آنلاین از ${faIntNum(devices.length)} دستگاه` : 'خالی')
        : '';
    }
    if (!state.lan.loaded) return;
    if (!devices.length) {
      els.deviceList.innerHTML = `<div class="dev-empty">${icon('wifi', 26)}<div>هنوز دستگاه دیگری وصل نشده است.<br>آدرس بالا را روی گوشی یا لپ‌تاپ باز کن تا همین‌جا برای تأیید ظاهر شود.</div></div>`;
      return;
    }
    const groups = [
      { title: 'در انتظار تأیید', cls: 'pending', items: devices.filter((d) => d.status === 'pending') },
      { title: 'دستگاه‌های دارای دسترسی', cls: 'allowed', items: devices.filter((d) => d.status === 'allowed' || d.status === 'no_access') },
      { title: 'مسدودشده', cls: 'blocked', items: devices.filter((d) => d.status === 'blocked') },
    ];
    els.deviceList.innerHTML = groups.filter((g) => g.items.length).map((g) =>
      `<div class="dev-group-label ${g.cls}"><span>${g.title}</span><span class="dev-group-count">${faIntNum(g.items.length)}</span></div>` +
      g.items.map(deviceCardHtml).join('')
    ).join('');
  }

  async function refreshDevices({ silent = true } = {}) {
    if (state.cloud || !isLocalClient()) return;
    try {
      const res = await api('/api/devices');
      applyDevicesSnapshot(res);
    } catch (e) {
      if (!silent) toast(e.message, 'error');
    }
  }

  function startDevicePolling() {
    if (state.cloud || !isLocalClient()) return;
    stopDevicePolling();
    refreshDevices();
    state.devicePollTimer = setInterval(() => {
      if (!els.settingsModal.classList.contains('open')) { stopDevicePolling(); return; }
      refreshDevices();
    }, 2500);
  }

  function stopDevicePolling() {
    if (state.devicePollTimer) {
      clearInterval(state.devicePollTimer);
      state.devicePollTimer = null;
    }
  }

  const CAP_TOAST = {
    voice: ['گفتگوی صوتی', 'گفتگوی صوتی برای این دستگاه فعال شد.', 'گفتگوی صوتی این دستگاه خاموش شد.'],
    image: ['ساخت عکس', 'ساخت عکس برای این دستگاه فعال شد.', 'ساخت عکس برای این دستگاه خاموش شد.'],
    music: ['ساخت آهنگ', 'ساخت آهنگ برای این دستگاه فعال شد.', 'ساخت آهنگ برای این دستگاه خاموش شد.'],
    video: ['ساخت فیلم', 'ساخت فیلم برای این دستگاه فعال شد.', 'ساخت فیلم برای این دستگاه خاموش شد.'],
    files: ['پیوست فایل و زیپ', 'پیوست و خواندن فایل و زیپ برای این دستگاه فعال شد.', 'پیوست و خواندن فایل و زیپ برای این دستگاه خاموش شد.'],
  };

  async function deviceAction(id, action, extra = {}) {
    try {
      const res = await api(`/api/devices/${encodeURIComponent(id)}`, { method: 'PATCH', body: Object.assign({ action }, extra) });
      applyDevicesSnapshot(res);
      if (action === 'approve') toast('دسترسی دستگاه فعال شد؛ فعلاً فقط چت با هوش مصنوعی مجاز است.', 'success', 3800);
      else if (action === 'block') toast('دسترسی دستگاه مسدود شد.', 'info');
      else if (action === 'set_chat') toast(extra.value ? 'دسترسی چت برای این دستگاه روشن شد؛ بقیهٔ قابلیت‌ها را می‌توانی جدا روشن کنی.' : 'دسترسی چت این دستگاه بسته شد و بقیهٔ قابلیت‌ها هم خاموش شدند.', extra.value ? 'success' : 'info', 3800);
      else if (action === 'set_voice') toast(extra.value ? CAP_TOAST.voice[1] : CAP_TOAST.voice[2], extra.value ? 'success' : 'info');
      else if (action === 'set_image') toast(extra.value ? CAP_TOAST.image[1] : CAP_TOAST.image[2], extra.value ? 'success' : 'info');
      else if (action === 'set_music') toast(extra.value ? CAP_TOAST.music[1] : CAP_TOAST.music[2], extra.value ? 'success' : 'info');
      else if (action === 'set_video') toast(extra.value ? CAP_TOAST.video[1] : CAP_TOAST.video[2], extra.value ? 'success' : 'info');
      else if (action === 'set_files') toast(extra.value ? CAP_TOAST.files[1] : CAP_TOAST.files[2], extra.value ? 'success' : 'info');
      else if (action === 'rename') toast('نام دستگاه تغییر کرد.', 'success');
      return true;
    } catch (e) {
      toast(e.message, 'error');
      return false;
    }
  }

  /* ---------------------------- access gate ------------------------------ */
  const GATE_COPY = {
    lan_disabled: {
      icon: 'wifi', badge: 'دسترسی شبکه خاموش است',
      title: 'پارسا روی وای‌فای در دسترس نیست',
      text: 'دسترسی دستگاه‌های شبکه از طرف میزبان بسته شده است. برای استفاده از گوشی یا لپ‌تاپ، روی کامپیوتر میزبان تنظیمات ← دستگاه‌های وای‌فای را باز کن و کلید دسترسی را روشن کن.',
    },
    pending: {
      icon: 'shield', badge: 'در انتظار تأیید',
      title: 'این دستگاه هنوز اجازه ندارد',
      text: 'دستگاه تو شناسایی شد و در فهرست دستگاه‌های پارسا قرار گرفت. روی کامپیوتر میزبان، تنظیمات ← دستگاه‌های وای‌فای را باز کن و این دستگاه را «اجازه دادن» بزن. به محض تأیید، همین صفحه خودکار باز می‌شود.',
    },
    blocked: {
      icon: 'ban', badge: 'مسدود شده',
      title: 'دسترسی این دستگاه مسدود است',
      text: 'میزبان دسترسی این دستگاه به پارسا را مسدود کرده است. اگر فکر می‌کنی اشتباهی رخ داده، از کامپیوتر میزبان دوباره اجازه بده.',
    },
    chat_disabled: {
      icon: 'lock', badge: 'دسترسی بسته',
      title: 'دسترسی هوش مصنوعی برای این دستگاه بسته است',
      text: 'این دستگاه توسط میزبان تأیید شده، اما اجازهٔ استفاده از هوش مصنوعی برایش خاموش است. از کامپیوتر میزبان می‌توانی «چت با هوش مصنوعی» را برای این دستگاه روشن کنی.',
    },
    default: {
      icon: 'lock', badge: 'دسترسی محدود',
      title: 'این دستگاه اجازهٔ دسترسی ندارد',
      text: 'برای استفاده از پارسا روی این دستگاه، از کامپیوتر میزبان اجازه بگیر.',
    },
  };

  function renderAccessGate(data) {
    const code = (data && data.code) || 'access_denied';
    const copy = GATE_COPY[code] || GATE_COPY.default;
    const acc = (data && data.access) || {};
    const dev = [];
    if (acc.device_name) dev.push(acc.device_name);
    if (acc.device_ip) dev.push(acc.device_ip);
    els.accessGate.dataset.code = code;
    if (els.gateIconUse) els.gateIconUse.setAttribute('href', '#i-' + copy.icon);
    els.gateBadge.textContent = copy.badge;
    els.gateTitle.textContent = copy.title;
    els.gateText.textContent = copy.text;
    if (els.gateDevice) {
      els.gateDevice.textContent = dev.length ? `این دستگاه: ${dev.join(' · ')}` : '';
      els.gateDevice.classList.toggle('hidden', !dev.length);
    }
    if (els.gateWaitText) {
      els.gateWaitText.textContent = code === 'pending'
        ? 'این صفحه هر چند ثانیه وضعیت را بررسی می‌کند…'
        : 'اگر میزبان اجازه را فعال کند، این صفحه خودکار باز می‌شود…';
    }
    els.accessGate.classList.remove('hidden');
  }

  function scheduleGatePoll() {
    if (state.gatePollTimer) { clearTimeout(state.gatePollTimer); state.gatePollTimer = null; }
    const code = els.accessGate ? (els.accessGate.dataset.code || '') : '';
    state.gatePollTimer = setTimeout(pollAccessGate, code === 'pending' ? 2500 : 5000);
  }

  async function pollAccessGate() {
    state.gatePollTimer = null;
    if (!els.accessGate || els.accessGate.classList.contains('hidden')) return;
    try {
      const res = await fetch('/api/status', { cache: 'no-store' });
      if (res.ok) {
        els.accessGate.classList.add('hidden');
        location.reload();
        return;
      }
      let data = null;
      try { data = await res.json(); } catch (e) { /* ignore */ }
      if (data && data.access) renderAccessGate(data);
    } catch (e) { /* server restarting or network blip: keep waiting */ }
    scheduleGatePoll();
  }

  function showAccessGate(data) {
    renderAccessGate(data);
    stopDevicePolling();
    try { els.boot.classList.add('hidden'); } catch (e) { /* ignore */ }
    if (state.settingsDraft) { state.settingsDraft = null; try { closeModal(els.settingsModal); } catch (e) { /* ignore */ } }
    if (voice.active) { try { closeVoice(); } catch (e) { /* ignore */ } }
    scheduleGatePoll();
  }

  function applyAccess(access) {
    if (!access) return;
    const prev = state.access || {};
    const keys = ['is_local', 'can_chat', 'can_voice', 'can_image', 'can_music', 'can_video', 'can_files'];
    const changed = keys.some((k) => !!prev[k] !== !!access[k]);
    state.access = access;
    if (changed) applyAccessUI();
  }

  function applyAccessUI() {
    const local = isLocalClient();
    const voiceOk = canUseVoice();
    document.documentElement.classList.toggle('remote-client', !local);
    document.documentElement.classList.toggle('no-voice', !voiceOk);
    document.documentElement.classList.toggle('no-files', !canUseFiles());
    if (!local && els.pendingBadge) els.pendingBadge.classList.add('hidden');
    if (!voiceOk && voice.active) {
      try { closeVoice('گفتگوی صوتی برای این دستگاه مجاز نیست.'); } catch (e) { /* ignore */ }
    }
    if (!canUseFiles()) {
      state.attachments = [];
      if (state.editTarget && state.editTarget.type === 'upload') state.editTarget = null;
    }
    if (state.mode !== 'chat' && !modeAllowed(state.mode)) {
      state.mode = 'chat';
      state.editTarget = null;
      if (voice.active) { try { closeVoice(); } catch (e) { /* ignore */ } }
    }
    refreshComposerUI();
  }

  /* ------------------------------ cloud mode ----------------------------- */
  // The same UI is served by the Windows app (offline, local) and by the public Render site.
  // In cloud mode we hide local-only wording/controls and show honest web-edition notes.
  function applyCloudUI() {
    const cloud = !!state.cloud;
    document.documentElement.classList.toggle('cloud-mode', cloud);
    if (!cloud) return;
    const metaDesc = document.querySelector('meta[name="description"]');
    if (metaDesc) metaDesc.setAttribute('content', 'پارسا — دستیار هوشمند آنلاین و رایگان؛ بدون نصب، از هر دستگاهی');
    document.title = 'پارسا — دستیار هوشمند آنلاین';
    if (els.brandSub) els.brandSub.textContent = 'دستیار هوشمند آنلاین';
    if (els.heroBadge) els.heroBadge.innerHTML = '<span class="pulse-dot"></span> نسخهٔ وب · رایگان · بدون نصب';
    if (els.heroSub) {
      els.heroSub.textContent = 'نسخهٔ وبِ پارسا روی سرور اجرا می‌شود؛ از هر گوشی یا کامپیوتری، بدون نصب و بدون وابستگی به وای‌فای خاصی استفاده کن. مدل نسخهٔ وب سبک است، پس پاسخ‌ها کوتاه‌تر و ساده‌ترند و ممکن است با راه‌اندازی دوبارهٔ سرور، گفتگوها پاک شوند.';
    }
    if (els.heroFootA) els.heroFootA.innerHTML = '<svg class="ic" width="14" height="14"><use href="#i-shield"/></svg> گفتگوها مشترک‌اند؛ لینک را عمومی نکن';
    if (els.heroFootB) els.heroFootB.innerHTML = '<svg class="ic" width="14" height="14"><use href="#i-cpu"/></svg> مدل سبک وب · سرور رایگان';
    if (els.bootSub && bootVisible()) {
      els.bootSub.textContent = 'مدل سبک وب روی سرور بارگذاری می‌شود؛ ممکن است تا یک دقیقه طول بکشد…';
    }
  }

  /* --------------------------- engine status UI -------------------------- */
  function updateEngineUI(eng) {
    if (!eng) return;
    state.engine = Object.assign({}, state.engine, eng);
    const st = eng.state || 'stopped';
    const model = modelById(state.settings && state.settings.model) || currentModel();
    els.engineName.textContent = model.name || 'پارسا';
    els.engineDot.className = 'dot' + (st === 'ready' ? ' ok' : st === 'loading' ? ' load' : st === 'error' ? ' err' : '');
    const map = {
      ready: `آماده · ${model.family || ''}`.trim(),
      loading: 'در حال بارگذاری مدل…',
      error: 'خطا در بارگذاری مدل',
      stopped: 'متوقف',
    };
    els.engineStateText.textContent = map[st] || st;
    const tps = Number(eng.tps);
    els.engineTps.textContent = st === 'ready' && tps > 0 ? `${faNum(tps)} tok/s` : '';
    els.engineCard.title = st === 'ready' ? 'موتور مدل آماده است' : (eng.error || els.engineStateText.textContent);
  }

  function bootVisible() { return !els.boot.classList.contains('hidden'); }

  function showBoot({ title, sub = '', bar = true, error = null }) {
    els.boot.classList.remove('hidden');
    els.bootTitle.textContent = title;
    els.bootSub.textContent = sub;
    els.bootSub.classList.toggle('hidden', !sub);
    els.bootBar.classList.toggle('hidden', !bar);
    if (error) {
      els.bootError.classList.remove('hidden');
      els.bootErrorText.textContent = error;
    } else {
      els.bootError.classList.add('hidden');
      els.bootRetry.dataset.mode = 'retry';
      els.bootRetry.textContent = 'تلاش دوباره';
    }
  }
  function hideBoot() {
    if (state.shuttingDown) return;
    els.boot.classList.add('hidden');
  }
  function showBootError(message) {
    els.bootRetry.dataset.mode = 'retry';
    els.bootRetry.textContent = 'تلاش دوباره';
    showBoot({
      title: 'بارگذاری مدل ممکن نشد',
      sub: state.cloud
        ? 'پارسا نتوانست موتور مدل را روی سرور اجرا کند.'
        : 'پارسا نتوانست موتور مدل را روی سیستم اجرا کند.',
      bar: false,
      error: message || 'خطای ناشناخته',
    });
  }
  function reloadModelButton() { refreshModelButton(); }

  async function waitForEngine() {
    const token = ++state.pollToken;
    while (token === state.pollToken) {
      if (state.shuttingDown) return;
      try {
        const res = await api('/api/heartbeat', { method: 'POST' });
        if (token !== state.pollToken) return;
        if (res.engine) { state.engine = res.engine; updateEngineUI(res.engine); }
        if (state.engine.state === 'ready') { onEngineReady(token); return; }
        if (state.engine.state === 'error') { showBootError(state.engine.error || 'بارگذاری مدل ناموفق بود.'); return; }
      } catch (e) { /* server blip: keep polling */ }
      await sleep(BOOT_POLL_MS);
    }
  }

  function onEngineReady(token) {
    if (token !== undefined && token !== state.pollToken) return;
    if (state.shuttingDown) return;
    hideBoot();
    refreshModelButton();
    renderModelMenu();
    updateTopbar();
    if (!state.bootedOnce) {
      state.bootedOnce = true;
      setTimeout(() => { try { els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }, 380);
    }
  }

  async function refreshEngineStatus() {
    try {
      const res = await api('/api/heartbeat', { method: 'POST' });
      if (res.engine) updateEngineUI(res.engine);
      return res.engine;
    } catch (e) { return null; }
  }

  /* --------------------------- models / switching ------------------------ */
  function refreshModelButton() {
    const m = currentModel();
    els.modelBtnName.textContent = m.name || 'پارسا';
    els.modelBtnFamily.textContent = m.family || 'Qwen3.5';
  }

  function renderModelMenu() {
    const active = currentModel().id;
    els.modelMenu.innerHTML = `<div class="model-menu-title">انتخاب مدل هوش مصنوعی</div>` +
      state.models.map((m) => {
        const isActive = m.id === active;
        const accent = m.id === 'qwen2b' ? 'cyan' : '';
        const badgeCls = accent ? ' cyan' : '';
        const badge = m.available ? (m.badge || 'آماده') : 'دانلود نشده';
        return `<button type="button" class="model-item${isActive ? ' active' : ''}${m.available ? '' : ' disabled'}" role="option" aria-selected="${isActive}" data-id="${esc(m.id)}" data-accent="${accent}" title="${m.available ? 'انتخاب ' + esc(m.name) : 'فایل این مدل هنوز دانلود نشده است'}" ${m.available ? '' : 'disabled'}>
          <span class="m-orb">${icon('sparkles', 18)}</span>
          <span class="m-body">
            <span class="m-top"><span class="m-name">${esc(m.name)}</span><span class="m-badge${m.available ? badgeCls : ' cyan'}">${esc(badge)}</span></span>
            <span class="m-desc">${esc(m.desc || '')}</span>
            <span class="m-meta">${esc(m.size || '')} · ${esc(m.speed || '')}${m.family ? ' · ' + esc(m.family) : ''}</span>
          </span>
          <span class="m-check">${icon('check', 14)}</span>
        </button>`;
      }).join('');
  }

  function toggleModelMenu(force) {
    const open = force !== undefined ? force : !els.modelPicker.classList.contains('open');
    els.modelPicker.classList.toggle('open', open);
    els.modelBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  async function switchModel(id) {
    toggleModelMenu(false);
    const m = modelById(id);
    if (!m) return;
    if (state.streaming || state.busy) { toast('تا وقتی پاسخ یا خروجی در حال ساخت است نمی‌توان مدل را عوض کرد.', 'error'); return; }
    if (!m.available) { toast('این مدل هنوز روی سیستم دانلود نشده است.', 'error'); return; }
    if (id === currentModel().id && engineReady()) return;

    state.pollToken++;
    showBoot({
      title: 'در حال تعویض مدل…',
      sub: `بارگذاری «${m.name}» (${m.family}) روی سیستم؛ چند لحظه صبر کن…`,
      bar: true,
    });
    try {
      const res = await api('/api/models/switch', { method: 'POST', body: { model: id } });
      if (res.settings) state.settings = res.settings;
      if (res.engine) { state.engine = res.engine; updateEngineUI(res.engine); }
      refreshModelButton();
      renderModelMenu();
      updateTopbar();
      const token = ++state.pollToken;
      if (state.engine.state === 'ready') { onEngineReady(token); toast(`مدل «${m.name}» فعال شد.`, 'success'); return; }
      await waitForEngine();
      if (state.engine.state === 'ready') toast(`مدل «${m.name}» فعال شد.`, 'success');
    } catch (e) {
      // Stay on the previous model; tell the user why switching failed.
      els.bootRetry.dataset.mode = 'dismiss';
      els.bootRetry.textContent = 'باشه';
      showBoot({
        title: 'تعویض مدل ممکن نشد',
        sub: 'مدل قبلی همچنان فعال است.',
        bar: false,
        error: e.message || 'خطای ناشناخته',
      });
      await refreshEngineStatus();
      refreshModelButton();
      renderModelMenu();
    }
  }

  /* ---------------------------- conversations ---------------------------- */
  async function loadConversations() {
    try {
      const res = await api('/api/conversations');
      state.conversations = res.conversations || [];
      renderConvList();
    } catch (e) { /* keep previous list */ }
  }

  function convPreview(c) {
    if (c.preview) return c.preview;
    return c.message_count > 0 ? 'بدون متن' : 'هنوز پیامی ندارد';
  }

  function renderConvList() {
    const q = normalizeFa(state.search);
    const list = state.conversations.filter((c) => {
      if (!q) return true;
      return normalizeFa(c.title).includes(q) || normalizeFa(c.preview || '').includes(q);
    });
    els.convCount.textContent = faIntNum(state.conversations.length);
    if (!state.conversations.length) {
      els.convList.innerHTML = `<div class="conv-empty">${icon('chat', 26)}<div>هنوز گفتگویی نداری.<br>اولین پیامت را بنویس تا شروع کنیم!</div></div>`;
      return;
    }
    if (!list.length) {
      els.convList.innerHTML = `<div class="conv-empty">${icon('search', 24)}<div>گفتگویی با «${esc(state.search.trim())}» پیدا نشد.</div></div>`;
      return;
    }
    els.convList.innerHTML = list.map((c) => {
      const active = c.id === state.activeId;
      return `<div class="conv-item${active ? ' active' : ''}" data-id="${esc(c.id)}" role="listitem" tabindex="0" title="${esc(c.title)}">
        <div class="conv-icon">${icon('chat', 16)}</div>
        <div class="conv-main">
          <div class="conv-title">${esc(c.title)}</div>
          <div class="conv-preview">${esc(convPreview(c))}</div>
        </div>
        <div class="conv-side">
          <span class="conv-time">${esc(relTime(c.updated_at))}</span>
          <div class="conv-actions">
            <button type="button" class="conv-act" data-act="rename" title="تغییر نام" aria-label="تغییر نام">${icon('edit', 14)}</button>
            <button type="button" class="conv-act del" data-act="delete" title="حذف گفتگو" aria-label="حذف گفتگو">${icon('trash', 14)}</button>
          </div>
        </div>
      </div>`;
    }).join('');
  }

  function startRename(item) {
    const id = item.dataset.id;
    const conv = state.conversations.find((c) => c.id === id);
    if (!conv) return;
    const titleEl = item.querySelector('.conv-title');
    if (!titleEl) return;
    const input = document.createElement('input');
    input.className = 'rename-input';
    input.type = 'text';
    input.maxLength = 80;
    input.value = conv.title;
    input.setAttribute('aria-label', 'نام جدید گفتگو');
    titleEl.replaceWith(input);
    input.focus();
    input.select();
    let finished = false;
    const finish = async (commit) => {
      if (finished) return;
      finished = true;
      const value = input.value.trim();
      if (!commit || !value || value === conv.title) { renderConvList(); return; }
      try {
        const res = await api(`/api/conversations/${encodeURIComponent(id)}`, { method: 'PATCH', body: { title: value } });
        conv.title = (res.conversation && res.conversation.title) || value;
        if (id === state.activeId) updateTopbar();
        toast('نام گفتگو تغییر کرد.', 'success');
      } catch (e) {
        toast(e.message, 'error');
      }
      renderConvList();
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); finish(true); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); }
    });
    input.addEventListener('blur', () => finish(true));
    input.addEventListener('click', (e) => e.stopPropagation());
    input.addEventListener('dblclick', (e) => e.stopPropagation());
  }

  async function deleteConversation(id) {
    const conv = state.conversations.find((c) => c.id === id);
    if (!conv) return;
    const ok = await confirmDialog({
      title: 'حذف گفتگو؟',
      text: `گفتگوی «${conv.title}» برای همیشه حذف می‌شود و قابل بازگشت نیست.`,
      okLabel: 'حذف گفتگو',
      iconName: 'trash',
    });
    if (!ok) return;
    if ((state.streaming || state.busy) && id === state.activeId) {
      toast('اول صبر کن تا پاسخ یا خروجیِ در حال ساخت تمام شود.', 'error');
      return;
    }
    try {
      await api(`/api/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' });
      state.conversations = state.conversations.filter((c) => c.id !== id);
      if (id === state.activeId) resetToNewChat();
      renderConvList();
      toast('گفتگو حذف شد.', 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  function updateTopbar() {
    const conv = state.conversations.find((c) => c.id === state.activeId);
    const count = els.messages ? els.messages.querySelectorAll('.msg').length : 0;
    if (conv) {
      els.chatTitle.textContent = conv.title;
      els.chatMeta.textContent = `${faIntNum(count)} پیام · ${activeModelName()}`;
    } else {
      els.chatTitle.textContent = 'پارسا';
      els.chatMeta.textContent = state.cloud ? 'دستیار هوشمند آنلاین' : 'دستیار هوشمند آفلاین';
    }
    const homeTitle = state.cloud ? 'پارسا — دستیار هوشمند آنلاین' : 'پارسا — دستیار هوشمند آفلاین';
    document.title = conv ? `${conv.title} — پارسا` : homeTitle;
  }

  function closeSidebarMobile() {
    els.sidebar.classList.remove('open');
    els.sidebarScrim.classList.remove('show');
  }
  function openSidebarMobile() {
    els.sidebar.classList.add('open');
    els.sidebarScrim.classList.add('show');
  }

  function setActiveId(id) {
    state.activeId = id || null;
    try {
      if (id) localStorage.setItem(ACTIVE_KEY, id);
      else localStorage.removeItem(ACTIVE_KEY);
    } catch (e) { /* private mode */ }
  }

  function resetComposerPending() {
    state.attachments = [];
    state.editTarget = null;
    state.mode = 'chat';
    refreshComposerUI();
  }

  function resetToNewChat() {
    setActiveId(null);
    els.messages.innerHTML = '';
    els.messages._rawList = [];
    resetComposerPending();
    updateWelcome();
    updateTopbar();
    renderConvList();
    els.scrollDown.classList.remove('show');
    state.autoStick = true;
    closeSidebarMobile();
    try { els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ }
  }

  function newChat() {
    if (state.streaming || state.busy) { toast('تا وقتی پاسخ یا خروجی در حال ساخت است نمی‌توان گفتگوی جدیدی شروع کرد.', 'error'); return; }
    if (!state.activeId && els.messages.children.length === 0) { closeSidebarMobile(); els.input.focus(); return; }
    resetToNewChat();
    toast('گفتگوی جدید آماده است.', 'info', 1800);
  }

  function renderAllMessages(messages) {
    els.messages.innerHTML = '';
    const frag = document.createDocumentFragment();
    messages.forEach((m) => {
      frag.appendChild(m.role === 'user' ? buildUserMessage(m) : buildAssistantMessage(m));
    });
    els.messages.appendChild(frag);
    updateWelcome();
    markRegenerateButtons();
  }

  async function openConversation(id, { silent = false, keepFocus = false } = {}) {
    if (state.streaming || state.busy) {
      if (!silent) toast('تا وقتی پاسخ یا خروجی در حال ساخت است نمی‌توان گفتگو را عوض کرد.', 'error');
      return false;
    }
    const token = ++state.loadingConv;
    let res;
    try {
      res = await api(`/api/conversations/${encodeURIComponent(id)}`);
    } catch (e) {
      if (token !== state.loadingConv) return false;
      if (!silent) {
        toast(e.status === 404 ? 'این گفتگو دیگر وجود ندارد.' : e.message, 'error');
        if (e.status === 404) { state.conversations = state.conversations.filter((c) => c.id !== id); if (state.activeId === id) resetToNewChat(); else renderConvList(); }
      }
      return false;
    }
    if (token !== state.loadingConv) return false;
    const conv = res.conversation;
    if (!conv) return false;
    // keep sidebar list in sync (title may have changed)
    const existing = state.conversations.find((c) => c.id === id);
    if (existing) { existing.title = conv.title; existing.updated_at = conv.updated_at; }
    setActiveId(id);
    renderAllMessages(conv.messages || []);
    updateTopbar();
    renderConvList();
    closeSidebarMobile();
    state.autoStick = true;
    scrollToBottom(true);
    els.scrollDown.classList.remove('show');
    if (!keepFocus && !silent) { try { els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }
    return true;
  }

  /* --------------------------- message builders -------------------------- */
  const ATT_ICON = { image: 'image', pdf: 'file', document: 'file', sheet: 'plan', slides: 'plan', zip: 'file', text: 'file', other: 'file' };
  function attIconName(kind) { return ATT_ICON[kind] || 'file'; }
  function faSize(n) {
    const b = Number(n) || 0;
    if (b <= 0) return '';
    if (b < 1024) return `${faIntNum(b)} بایت`;
    if (b < 1024 * 1024) return `${faNum(b / 1024)} کیلوبایت`;
    return `${faNum(b / (1024 * 1024))} مگابایت`;
  }

  function attachmentChipsHtml(list) {
    return (list || []).map((a) => {
      const name = a.name || 'فایل';
      const summary = a.summary || '';
      const title = summary ? `${name} — ${summary}` : name;
      const isImg = a.kind === 'image' || a.is_image;
      const thumb = (isImg && a.id)
        ? `<span class="att-thumb"><img src="/api/uploads/${encodeURIComponent(a.id)}" alt="" loading="lazy"></span>`
        : `<span class="att-ic">${icon(attIconName(a.kind), 15)}</span>`;
      return `<span class="att-chip" title="${esc(title)}">${thumb}<span class="att-body"><span class="att-name">${esc(name)}</span>${summary ? `<span class="att-sub">${esc(summary)}</span>` : ''}</span></span>`;
    }).join('');
  }

  function buildUserMessage(msg) {
    const el = document.createElement('div');
    el.className = 'msg user';
    el.dataset.id = msg.id || '';
    el._raw = { role: 'user', content: msg.content || '' };
    const atts = Array.isArray(msg.attachments) ? msg.attachments : [];
    el.innerHTML =
      `<div class="msg-body">` +
      (atts.length ? `<div class="user-atts">${attachmentChipsHtml(atts)}</div>` : '') +
      `<div class="bubble" dir="auto"></div>` +
      `<div class="msg-actions"><button type="button" class="act-btn" data-act="copy" title="کپی متن">${icon('copy', 14)}<span>کپی</span></button></div>` +
      `</div>`;
    el.querySelector('.bubble').textContent = msg.content || '';
    return el;
  }

  function buildAssistantShell(msg = {}) {
    const el = document.createElement('div');
    el.className = 'msg assistant';
    el.dataset.id = msg.id || '';
    el._raw = { role: 'assistant', content: msg.content || '', reasoning: msg.reasoning || '' };
    el.innerHTML =
      `<div class="avatar orb-avatar">${icon('sparkles', 18)}</div>` +
      `<div class="msg-body assistant-card">` +
      `<div class="msg-head"><span class="author">پارسا</span><span class="msg-time"></span></div>` +
      `</div>`;
    const timeEl = el.querySelector('.msg-time');
    if (msg.created_at) { timeEl.textContent = fmtClock(msg.created_at); timeEl.dataset.ts = msg.created_at; }
    else { timeEl.textContent = fmtClock(Date.now() / 1000); }
    return el;
  }

  function showTyping(el, label = 'در حال فکر کردن…') {
    const card = el.querySelector('.assistant-card');
    let t = card.querySelector('.typing');
    if (!t) {
      t = document.createElement('div');
      t.className = 'typing';
      t.innerHTML = `<span></span><span></span><span></span><span class="typing-label"></span>`;
      card.appendChild(t);
    }
    t.querySelector('.typing-label').textContent = label;
  }
  function removeTyping(el) {
    const t = el.querySelector('.typing');
    if (t) t.remove();
  }

  function ensureMd(el) {
    const card = el.querySelector('.assistant-card');
    let md = card.querySelector('.md');
    if (!md) {
      md = document.createElement('div');
      md.className = 'md hidden';
      md.dir = 'auto';
      card.appendChild(md);
    }
    return md;
  }
  function setContent(el, text, streaming = false) {
    const md = ensureMd(el);
    if (!text) { md.classList.add('hidden'); md.innerHTML = ''; return; }
    md.classList.remove('hidden');
    md.innerHTML = renderMarkdown(text);
    if (streaming) el.classList.add('streaming'); else el.classList.remove('streaming');
  }

  function ensureReasoning(el) {
    const card = el.querySelector('.assistant-card');
    let d = card.querySelector('details.reasoning');
    if (d) return d;
    d = document.createElement('details');
    d.className = 'reasoning streaming';
    d.open = true;
    d.innerHTML =
      `<summary>${icon('brain', 15)}<span class="r-spinner"></span><span class="r-label">در حال اندیشیدن…</span>${icon('chevron', 15, 'r-chev')}</summary>` +
      `<div class="reasoning-body" dir="auto"></div>`;
    const anchor = card.querySelector('.typing') || card.querySelector('.md') || null;
    card.insertBefore(d, anchor);
    return d;
  }
  function appendReasoning(el, fullText) {
    const d = ensureReasoning(el);
    const body = d.querySelector('.reasoning-body');
    body.textContent = fullText;
    body.scrollTop = body.scrollHeight;
  }
  function settleReasoning(el, { streaming = false } = {}) {
    const d = el.querySelector('details.reasoning');
    if (!d) return;
    d.classList.toggle('streaming', streaming);
    d.open = streaming;
    const label = d.querySelector('.r-label');
    if (label) label.textContent = streaming ? 'در حال اندیشیدن…' : 'فرایند تفکر';
  }

  function statsHtml(stats) {
    if (!stats) return '';
    const parts = [];
    const tok = Number(stats.completion_tokens) || 0;
    if (tok > 0) parts.push(`${faIntNum(tok)} توکن`);
    const tps = Number(stats.tps) || 0;
    if (tps > 0) parts.push(`${faNum(tps)} توکن/ثانیه`);
    const ms = Number(stats.total_ms) || 0;
    if (ms > 0) parts.push(`${faNum(ms / 1000)} ثانیه`);
    if (stats.thinking) parts.push('تفکر عمیق');
    if (stats.stopped) parts.push('متوقف‌شده');
    return parts.map((p) => `<span>${esc(p)}</span>`).join('<span class="sep">•</span>');
  }
  function setStats(el, stats) {
    const card = el.querySelector('.assistant-card');
    let s = card.querySelector('.msg-stats');
    const html = statsHtml(stats);
    if (!html) { if (s) s.remove(); return; }
    if (!s) { s = document.createElement('div'); s.className = 'msg-stats'; card.appendChild(s); }
    s.innerHTML = html;
  }

  function addAssistantActions(el, { regen = true } = {}) {
    const card = el.querySelector('.assistant-card');
    if (card.querySelector('.msg-actions')) return;
    const actions = document.createElement('div');
    actions.className = 'msg-actions';
    const speak = 'speechSynthesis' in window
      ? `<button type="button" class="act-btn" data-act="speak" title="خواندن پاسخ با صدا">${icon('volume', 14)}<span>خواندن</span></button>` : '';
    actions.innerHTML =
      `<button type="button" class="act-btn" data-act="copy" title="کپی پاسخ">${icon('copy', 14)}<span>کپی</span></button>` +
      (regen ? `<button type="button" class="act-btn hidden" data-act="regen" title="تولید دوبارهٔ پاسخ">${icon('refresh', 14)}<span>تولید دوباره</span></button>` : '') +
      speak;
    card.appendChild(actions);
  }

  function markRegenerateButtons() {
    if (!els.messages) return;
    $$('.act-btn[data-act="regen"]', els.messages).forEach((b) => b.classList.add('hidden'));
    const all = $$('.msg', els.messages);
    const last = all[all.length - 1];
    if (!last || !last.classList.contains('assistant') || last.classList.contains('streaming') || last._noRegen) return;
    const btn = last.querySelector('.act-btn[data-act="regen"]');
    if (btn) btn.classList.remove('hidden');
  }

  /* ------------------------------ artifacts ------------------------------ */
  function artifactCardHtml(art) {
    const meta = (art && art.meta) || {};
    const kind = art.kind || 'image';
    const w = Number(meta.width) || 0;
    const h = Number(meta.height) || 0;
    const ratioStyle = (w && h) ? ` style="aspect-ratio:${w}/${h}"` : '';
    const title = art.title || art.prompt || '';
    const url = art.url || '';
    const dlName = art.download || '';
    const dl = `<a class="art-btn" href="${esc(url)}?download=1" download="${esc(dlName)}" title="دانلود ${esc(dlName)}">${icon('download', 14)}<span>دانلود</span></a>`;
    if (kind === 'music') {
      const parts = [];
      if (meta.genre_fa) parts.push(String(meta.genre_fa));
      if (meta.bpm) parts.push(`${faIntNum(meta.bpm)} ضربه در دقیقه`);
      if (meta.duration) parts.push(`${faNum(meta.duration)} ثانیه`);
      parts.push('ترکیب‌ساز محلی');
      return `<figure class="artifact-card art-music">
        <div class="art-head">
          <span class="art-tag">${icon('music', 13)}<span>آهنگ بی‌کلام · WAV</span></span>
          <span class="art-title" title="${esc(title)}">${esc(title)}</span>
        </div>
        <audio class="art-audio" controls preload="metadata" src="${esc(url)}"></audio>
        <figcaption class="art-foot">
          <span class="art-meta">${esc(parts.join(' · '))}</span>
          <div class="art-actions">${dl}</div>
        </figcaption>
      </figure>`;
    }
    if (kind === 'video') {
      const parts = [];
      if (meta.duration) parts.push(`${faNum(meta.duration)} ثانیه`);
      parts.push('انیمیشن برداری SVG');
      parts.push('روی همین سیستم ساخته شد');
      return `<figure class="artifact-card art-video">
        <div class="art-media video">
          <img src="${esc(url)}" alt="${esc(title)}"${ratioStyle} loading="lazy">
        </div>
        <figcaption class="art-foot">
          <div class="art-row">
            <span class="art-tag">${icon('video', 13)}<span>کلیپ متحرک (SVG)</span></span>
            <div class="art-actions">${dl}</div>
          </div>
          <span class="art-meta">${esc(parts.join(' · '))}</span>
          <span class="art-title" title="${esc(title)}">${esc(title)}</span>
        </figcaption>
      </figure>`;
    }
    const kindLabel = meta.raster ? 'ویرایش عکس پیوست' : (meta.edited ? 'ویرایش تصویر برداری (SVG)' : 'تصویر برداری (SVG)');
    return `<figure class="artifact-card art-image">
      <button type="button" class="art-media" data-art-view="${esc(url)}" title="نمایش در اندازهٔ کامل" aria-label="نمایش عکس در اندازهٔ کامل">
        <img src="${esc(url)}" alt="${esc(title)}"${ratioStyle} loading="lazy">
      </button>
      <figcaption class="art-foot">
        <div class="art-row">
          <span class="art-tag">${icon('image', 13)}<span>${kindLabel}</span></span>
          <div class="art-actions">
            <button type="button" class="art-btn" data-art-edit="${esc(art.id || '')}" title="این عکس را ویرایش کن">${icon('wand', 14)}<span>ویرایش</span></button>
            ${dl}
          </div>
        </div>
        <span class="art-title" title="${esc(title)}">${esc(title)}</span>
      </figcaption>
    </figure>`;
  }

  function appendArtifacts(el, arts) {
    if (!Array.isArray(arts) || !arts.length) return;
    const card = el.querySelector('.assistant-card') || el;
    const list = document.createElement('div');
    list.className = 'artifacts';
    arts.forEach((art) => {
      if (art && art.id) state.artifactById[art.id] = art;
      const tpl = document.createElement('template');
      tpl.innerHTML = artifactCardHtml(art || {}).trim();
      if (tpl.content.firstElementChild) list.appendChild(tpl.content.firstElementChild);
    });
    const actions = card.querySelector('.msg-actions');
    const stats = card.querySelector('.msg-stats');
    if (actions) card.insertBefore(list, actions);
    else if (stats) card.insertBefore(list, stats);
    else card.appendChild(list);
  }

  function buildAssistantMessage(msg) {
    const el = buildAssistantShell(msg);
    if (msg.reasoning && String(msg.reasoning).trim()) {
      appendReasoning(el, msg.reasoning);
      settleReasoning(el, { streaming: false });
    }
    setContent(el, msg.content || '', false);
    const arts = Array.isArray(msg.artifacts) ? msg.artifacts : [];
    if (arts.length) {
      appendArtifacts(el, arts);
      el._noRegen = true;
    }
    addAssistantActions(el, { regen: !arts.length });
    setStats(el, msg.stats || null);
    el._raw = { role: 'assistant', content: msg.content || '', reasoning: msg.reasoning || '' };
    return el;
  }

  function updateWelcome() {
    const has = els.messages && els.messages.children.length > 0;
    els.welcome.classList.toggle('hidden', has);
  }

  /* ------------------------------ scrolling ------------------------------ */
  function distanceFromBottom() {
    const s = els.chatScroll;
    return s.scrollHeight - s.scrollTop - s.clientHeight;
  }
  function scrollToBottom(instant = false) {
    const s = els.chatScroll;
    state.autoStick = true;
    if (instant) {
      const prev = s.style.scrollBehavior;
      s.style.scrollBehavior = 'auto';
      s.scrollTop = s.scrollHeight;
      s.style.scrollBehavior = prev;
    } else {
      s.scrollTop = s.scrollHeight;
    }
    els.scrollDown.classList.remove('show');
  }
  function stickIfNeeded() {
    if (state.autoStick) { els.chatScroll.scrollTop = els.chatScroll.scrollHeight; }
  }
  function onChatScroll() {
    const d = distanceFromBottom();
    state.autoStick = d < 140;
    els.scrollDown.classList.toggle('show', d > 220);
  }

  /* ------------------------------ composer ------------------------------- */
  const MODE_META = {
    chat: {
      label: 'گفتگو', hint: 'گفتگوی متنی با پارسا',
      placeholder: 'پیامت را بنویس…', note: '',
    },
    image: {
      label: 'عکس', hint: 'ساخت و ویرایش عکس',
      placeholder: 'چه عکسی بسازم؟ مثلاً: غروب آفتاب روی دریاچه با کوه‌های برفی',
      note: 'تصویرسازی برداری (SVG) روی همین سیستم — نقاشی گرافیکی، نه عکس واقع‌گرایانه. برای ویرایش، عکس پیوست کن یا از دکمهٔ «ویرایش» روی عکس‌های پارسا استفاده کن.',
    },
    music: {
      label: 'آهنگ', hint: 'ساخت آهنگ بی‌کلام',
      placeholder: 'چه آهنگی بسازم؟ مثلاً: سنتی آرام با نی و تار، ۳۰ ثانیه',
      note: 'آهنگ بی‌کلام با ترکیب‌ساز محلی (WAV، ۸ تا ۶۰ ثانیه) — با نوشتن سبک، ساز، حال‌وهوا، تمپو و مدت در متن، خروجی را جهت بده.',
    },
    video: {
      label: 'فیلم', hint: 'ساخت کلیپ متحرک',
      placeholder: 'چه کلیپی بسازم؟ مثلاً: بارش برف در جنگل کاج، ۱۰ ثانیه',
      note: 'کلیپ متحرک SVG (۴ تا ۲۰ ثانیه) از صحنه‌های طبیعت و فضا — انیمیشن برداری روی همین سیستم، نه ویدیوی هوش مصنوعی واقعی.',
    },
  };
  const MAX_UPLOAD_BYTES = 12 * 1024 * 1024;

  function modeAllowed(mode) {
    if (mode === 'chat') return canUseChat();
    if (mode === 'image') return canUseImage();
    if (mode === 'music') return canUseMusic();
    if (mode === 'video') return canUseVideo();
    return false;
  }
  function modeDeniedMessage(mode) {
    if (mode === 'image') return 'ساخت عکس برای این دستگاه از طرف میزبان مجاز نیست.';
    if (mode === 'music') return 'ساخت آهنگ برای این دستگاه از طرف میزبان مجاز نیست.';
    if (mode === 'video') return 'ساخت فیلم برای این دستگاه از طرف میزبان مجاز نیست.';
    return 'این حالت برای این دستگاه مجاز نیست.';
  }

  function renderAttachBar() {
    if (!els.attachBar || !els.attachChips) return;
    const mode = state.mode || 'chat';
    let html = '';
    if (mode === 'chat') {
      html = (state.attachments || []).map((a) => {
        const isImg = a.kind === 'image' || a.is_image;
        const thumb = (isImg && a.id)
          ? `<span class="att-thumb"><img src="/api/uploads/${encodeURIComponent(a.id)}" alt="" loading="lazy"></span>`
          : `<span class="att-ic">${icon(attIconName(a.kind), 15)}</span>`;
        const sub = [a.summary, faSize(a.size)].filter(Boolean).join(' · ');
        return `<span class="att-chip editable" title="${esc(a.name || '')}${a.summary ? ' — ' + esc(a.summary) : ''}">` +
          thumb +
          `<span class="att-body"><span class="att-name">${esc(a.name || 'فایل')}</span>${sub ? `<span class="att-sub">${esc(sub)}</span>` : ''}</span>` +
          `<button type="button" class="att-remove" data-remove-attach="${esc(a.id || '')}" title="حذف پیوست" aria-label="حذف پیوست">${icon('close', 12)}</button>` +
          `</span>`;
      }).join('');
    } else if (mode === 'image' && state.editTarget) {
      const t = state.editTarget;
      const sub = t.type === 'artifact' ? 'ویرایش عکس ساخته‌شده' : 'ویرایش عکس پیوست‌شده';
      html = `<span class="att-chip edit-target" title="${esc(t.name || '')} — ${sub}">` +
        `<span class="att-thumb"><img src="${esc(t.url || '')}" alt="" loading="lazy"></span>` +
        `<span class="att-body"><span class="att-name">${esc(t.name || 'عکس')}</span><span class="att-sub">${icon('wand', 11)} ${sub}</span></span>` +
        `<button type="button" class="att-remove" data-clear-edit="1" title="حذف عکس مرجع" aria-label="حذف عکس مرجع">${icon('close', 12)}</button>` +
        `</span>`;
    }
    if (state.uploading > 0 && (mode === 'chat' || mode === 'image')) {
      html += `<span class="att-chip uploading"><span class="mini-spin"></span><span class="att-body"><span class="att-name">در حال دریافت فایل…</span></span></span>`;
    }
    els.attachChips.innerHTML = html;
    els.attachBar.classList.toggle('hidden', !html);
  }

  function refreshComposerUI() {
    if (!els.sendBtn) return;
    const mode = MODE_META[state.mode] ? state.mode : 'chat';
    const streaming = !!state.streaming;
    const creative = !!state.busy;
    const busy = streaming || creative;
    const uploading = state.uploading > 0;
    els.stopBtn.classList.toggle('hidden', !streaming);
    els.sendBtn.classList.toggle('hidden', streaming);
    els.sendBtn.disabled = busy || uploading;
    els.sendBtn.classList.toggle('busy', creative);
    els.sendBtn.classList.toggle('idle', !els.input.value.trim() || busy || uploading);
    const attachOk = (mode === 'chat' || mode === 'image') && canUseFiles();
    if (els.attachBtn) {
      els.attachBtn.classList.toggle('hidden', !attachOk);
      els.attachBtn.disabled = busy || uploading;
      els.attachBtn.title = mode === 'image' ? 'پیوست عکس برای ویرایش' : 'پیوست فایل، زیپ یا عکس';
    }
    const voiceOk = mode === 'chat' && canUseVoice();
    els.voiceBtn.classList.toggle('hidden', busy || !voiceOk);
    els.voiceBtn.title = !canUseVoice()
      ? 'گفتگوی صوتی برای این دستگاه مجاز نیست'
      : (mode === 'chat' ? 'لایو صوتی — گفتگوی زندهٔ صوتی با پارسا' : 'لایو صوتی فقط در حالت گفتگو در دسترس است');
    if (els.modeBar) {
      $$('.mode-chip', els.modeBar).forEach((b) => {
        const m = b.dataset.mode;
        const allowed = modeAllowed(m);
        b.classList.toggle('active', m === mode);
        b.setAttribute('aria-selected', m === mode ? 'true' : 'false');
        b.classList.toggle('is-locked', !allowed);
        b.setAttribute('aria-disabled', allowed ? 'false' : 'true');
        b.disabled = busy;
        b.title = allowed ? (MODE_META[m] ? MODE_META[m].hint : '') : `«${MODE_META[m] ? MODE_META[m].label : m}» برای این دستگاه از طرف میزبان مجاز نیست`;
      });
    }
    if (els.modeNote) {
      const note = (MODE_META[mode] && MODE_META[mode].note) || '';
      els.modeNote.textContent = note;
      els.modeNote.classList.toggle('hidden', !note);
    }
    if (els.input) els.input.placeholder = (MODE_META[mode] && MODE_META[mode].placeholder) || MODE_META.chat.placeholder;
    renderAttachBar();
  }

  function setMode(mode) {
    if (!MODE_META[mode]) mode = 'chat';
    if (state.streaming || state.busy) return false;
    if (!modeAllowed(mode)) { toast(modeDeniedMessage(mode), 'error', 4200); return false; }
    const prev = state.mode || 'chat';
    if (prev === 'image' && mode !== 'image') state.editTarget = null;
    if (mode === 'image' && prev !== 'image' && !state.editTarget) {
      // An image already attached in chat becomes the edit source; the others stay for chat.
      for (let i = state.attachments.length - 1; i >= 0; i--) {
        const a = state.attachments[i];
        if (a && (a.kind === 'image' || a.is_image)) {
          state.attachments.splice(i, 1);
          state.editTarget = { type: 'upload', id: a.id, uploadId: a.id, name: a.name || 'عکس', url: a.url || ('/api/uploads/' + a.id) };
          toast('عکس پیوست‌شده برای ویرایش انتخاب شد؛ حالا بنویس چه تغییری بدهی.', 'info', 3400);
          break;
        }
      }
    }
    state.mode = mode;
    if (mode !== 'chat' && voice.active) { try { closeVoice(); } catch (e) { /* ignore */ } }
    refreshComposerUI();
    return true;
  }

  function startEditArtifact(art) {
    if (!art || !art.id) return;
    if (!canUseImage()) { toast('ساخت و ویرایش عکس برای این دستگاه از طرف میزبان مجاز نیست.', 'error', 4200); return; }
    if (state.streaming || state.busy) return;
    state.editTarget = { type: 'artifact', id: art.id, name: art.title || 'عکس', url: art.url || ('/api/media/' + art.id) };
    if (!setMode('image')) { state.editTarget = null; refreshComposerUI(); return; }
    toast('این عکس برای ویرایش انتخاب شد؛ پایین بنویس چه تغییری بدهی (مثلاً: شبانه، نئون، برعکس، برش دایره‌ای).', 'info', 4200);
    try { els.input.focus({ preventScroll: false }); } catch (e) { /* ignore */ }
  }

  function openFilePicker() {
    if (!els.fileInput) return;
    if (state.streaming || state.busy || state.uploading > 0) return;
    if (!canUseFiles()) { toast('پیوست فایل برای این دستگاه از طرف میزبان مجاز نیست.', 'error', 4200); return; }
    if (state.mode === 'image') {
      els.fileInput.accept = 'image/png,image/jpeg,image/webp,image/gif,image/bmp';
      els.fileInput.multiple = false;
    } else {
      els.fileInput.accept = '';
      els.fileInput.multiple = true;
    }
    els.fileInput.value = '';
    try { els.fileInput.click(); } catch (e) { /* ignore */ }
  }

  async function uploadOne(file, { asEdit = false } = {}) {
    if (!file) return null;
    if (!file.size) { toast(`فایل «${file.name || ''}» خالی است.`, 'error'); return null; }
    if (file.size > MAX_UPLOAD_BYTES) { toast(`حجم «${file.name || ''}» بیشتر از حد مجاز (۱۲ مگابایت) است.`, 'error', 4200); return null; }
    state.uploading++;
    setComposerStatus(`<span class="mini-spin"></span> در حال دریافت «${esc(file.name || 'فایل')}»…`);
    refreshComposerUI();
    try {
      const res = await fetch('/api/uploads?name=' + encodeURIComponent(file.name || 'file'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: file,
      });
      let data = null;
      try { data = await res.json(); } catch (e) { /* ignore */ }
      if (!res.ok) {
        const err = new Error((data && data.error) || `خطای سرور (${faIntNum(res.status)})`);
        err.status = res.status;
        err.code = (data && data.code) || '';
        err.data = data;
        if (data && data.access) showAccessGate(data);
        throw err;
      }
      const up = (data && data.upload) || null;
      if (!up || !up.id) throw new Error('پاسخ نامعتبر از سرور.');
      if (asEdit) {
        if (!up.is_image) {
          toast('فقط عکس (PNG، JPG، WebP، GIF یا BMP) می‌تواند برای ویرایش پیوست شود.', 'error', 4200);
          return null;
        }
        state.editTarget = { type: 'upload', id: up.id, uploadId: up.id, name: up.name || file.name || 'عکس', url: up.url || ('/api/uploads/' + up.id) };
        toast('عکس پیوست شد؛ حالا بنویس چه تغییری بدهی (مثلاً: سیاه‌وسفید، نئون، برش دایره‌ای).', 'info', 3600);
        try { els.input.focus(); } catch (e) { /* ignore */ }
      } else {
        if (state.attachments.length >= 8) { toast('حداکثر ۸ فایل را می‌توانی به یک پیام پیوست کنی.', 'error'); return null; }
        state.attachments.push(up);
      }
      return up;
    } catch (err) {
      toast((err && err.message) || 'پیوست فایل ممکن نشد.', 'error', 4400);
      return null;
    } finally {
      state.uploading = Math.max(0, state.uploading - 1);
      if (state.uploading === 0 && !state.streaming && !state.busy) setComposerStatus('');
      refreshComposerUI();
    }
  }

  async function handlePickedFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (state.streaming || state.busy) return;
    if (!canUseFiles()) { toast('پیوست فایل برای این دستگاه از طرف میزبان مجاز نیست.', 'error', 4200); return; }
    const mode = state.mode;
    if (mode === 'image') {
      if (files.length > 1) toast('در حالت عکس فقط یک عکس می‌توانی پیوست کنی؛ اولی انتخاب شد.', 'info', 2800);
      await uploadOne(files[0], { asEdit: true });
      return;
    }
    if (mode !== 'chat') return;
    const room = 8 - state.attachments.length;
    if (room <= 0) { toast('حداکثر ۸ فایل را می‌توانی به یک پیام پیوست کنی.', 'error'); return; }
    const list = files.slice(0, room);
    if (files.length > room) toast(`فقط ${faIntNum(room)} فایل اول پیوست شد؛ حداکثر ۸ پیوست در هر پیام.`, 'info', 3600);
    for (const f of list) await uploadOne(f, { asEdit: false });
  }

  function parseDurationSeconds(text, fallback, min, max) {
    const m = normalizeFa(text).match(/(\d{1,2})(?:[.,](\d))?\s*(?:ثانیه|sec\b|s\b)/);
    let v = fallback;
    if (m) {
      v = Number(m[1] + (m[2] ? '.' + m[2] : ''));
      if (!isFinite(v)) v = fallback;
    }
    return Math.max(min, Math.min(max, v));
  }

  function autoGrow() {
    const ta = els.input;
    ta.style.height = 'auto';
    const h = Math.min(ta.scrollHeight, 190);
    ta.style.height = `${h}px`;
    ta.style.overflowY = ta.scrollHeight > 190 ? 'auto' : 'hidden';
    els.sendBtn.classList.toggle('idle', !ta.value.trim() || state.streaming || state.busy || state.uploading > 0);
  }
  function setComposerStatus(html) {
    els.composerStatus.innerHTML = html || '';
  }
  function setBusy(busy) {
    state.streaming = busy;
    state.stopRequested = false;
    els.stopBtn.disabled = false;
    els.input.setAttribute('aria-busy', busy ? 'true' : 'false');
    if (!busy) setComposerStatus('');
    refreshComposerUI();
  }
  function setCreativeBusy(busy, label) {
    state.busy = !!busy;
    if (busy) setComposerStatus(`<span class="mini-spin"></span> ${esc(label || 'در حال ساخت…')}`);
    else setComposerStatus('');
    refreshComposerUI();
  }
  function restoreDraft(text, atts) {
    if (text && !els.input.value.trim()) { els.input.value = text; autoGrow(); }
    if (Array.isArray(atts) && atts.length) {
      const have = new Set(state.attachments.map((a) => a.id));
      const restore = atts.filter((a) => !have.has(a.id));
      if (restore.length) state.attachments = restore.concat(state.attachments).slice(0, 8);
    }
    refreshComposerUI();
  }

  function submitComposer() {
    if (state.streaming || state.busy) return;
    if (state.uploading > 0) { toast('صبر کن تا دریافت پیوست کامل شود.', 'info', 2400); return; }
    const mode = state.mode || 'chat';
    const text = els.input.value.trim();
    if (mode === 'chat') {
      if (!text && !state.attachments.length) { try { els.input.focus(); } catch (e) { /* ignore */ } return; }
      if (!engineReady()) { toast('مدل هنوز آماده نیست؛ چند لحظه صبر کن.', 'error'); return; }
      els.input.value = '';
      autoGrow();
      sendMessage(text);
      return;
    }
    if (!text) {
      toast(mode === 'image' ? 'اول توصیف عکس را بنویس.' : mode === 'music' ? 'اول توصیف آهنگ را بنویس.' : 'اول صحنهٔ کلیپ را توصیف کن.', 'info', 2400);
      try { els.input.focus(); } catch (e) { /* ignore */ }
      return;
    }
    if (!modeAllowed(mode)) { toast(modeDeniedMessage(mode), 'error', 4200); return; }
    els.input.value = '';
    autoGrow();
    runCreative(mode, text);
  }

  /* ------------------------------- chat send ----------------------------- */
  function clearSearchBox() {
    if (!state.search) return;
    els.searchInput.value = '';
    state.search = '';
    els.searchClear.classList.add('hidden');
    renderConvList();
  }

  function attachmentMeta(a) {
    return { id: a.id, name: a.name, kind: a.kind || 'other', summary: a.summary || '', size: Number(a.size) || 0 };
  }

  function upsertConvSummary(conv) {
    if (!conv || !conv.id) return;
    const i = state.conversations.findIndex((c) => c.id === conv.id);
    const prev = i >= 0 ? state.conversations[i] : null;
    const merged = Object.assign({}, prev || {}, conv);
    if (i >= 0) state.conversations.splice(i, 1);
    state.conversations.unshift(merged);
    renderConvList();
  }

  async function sendMessage(text, { withAttachments = true } = {}) {
    text = String(text || '').trim();
    if (state.streaming || state.busy) return;
    if (state.mode !== 'chat') setMode('chat');
    const atts = (withAttachments && state.mode === 'chat') ? state.attachments.slice() : [];
    if (!text && !atts.length) return;
    if (!engineReady()) { toast('مدل هنوز آماده نیست؛ چند لحظه صبر کن.', 'error'); return; }
    if (atts.length && !canUseFiles()) { toast('پیوست فایل برای این دستگاه از طرف میزبان مجاز نیست.', 'error', 4200); return; }

    clearSearchBox();
    if (atts.length) {
      state.attachments = [];
      refreshComposerUI();
    }

    const displayText = text || 'فایل‌های پیوست را بررسی و خلاصه کن.';
    els.welcome.classList.add('hidden');
    const userEl = buildUserMessage({
      id: '', role: 'user', content: displayText, created_at: Date.now() / 1000,
      attachments: atts.map(attachmentMeta),
    });
    els.messages.appendChild(userEl);

    const asst = buildAssistantShell({});
    showTyping(asst, 'در حال فکر کردن…');
    els.messages.appendChild(asst);

    updateTopbar();
    scrollToBottom(true);

    setBusy(true);
    setComposerStatus('<span class="mini-spin"></span> در حال آماده‌سازی پاسخ…');

    const payload = { content: text, thinking: !!(state.settings && state.settings.thinking), voice: !!voice.active };
    if (atts.length) payload.attachment_ids = atts.map((a) => a.id);
    if (state.activeId) payload.conversation_id = state.activeId;
    await runChat(payload, { asst, userEl, text, wasNew: !state.activeId, atts });
  }

  /* ------------------------- creative generation ------------------------- */
  async function runCreative(kind, prompt) {
    if (state.streaming || state.busy) return false;
    const edit = kind === 'image' ? state.editTarget : null;
    const payload = { kind, prompt };
    if (state.activeId) payload.conversation_id = state.activeId;
    if (edit) {
      if (edit.type === 'artifact') payload.edit_of = edit.id;
      else if (edit.type === 'upload') payload.upload_id = edit.uploadId || edit.id;
    }
    if (kind === 'video') payload.options = { duration: parseDurationSeconds(prompt, 10, 4, 20) };

    clearSearchBox();
    const prevEdit = edit;
    if (kind === 'image' && state.editTarget) { state.editTarget = null; refreshComposerUI(); }

    const now = Date.now() / 1000;
    const userText = kind === 'image' ? (edit ? 'ویرایش عکس: ' + prompt : prompt)
      : kind === 'music' ? 'آهنگ بساز: ' + prompt : 'کلیپ بساز: ' + prompt;
    const lg = kind === 'image' ? (edit ? 'در حال ویرایش عکس…' : 'در حال ساختن عکس…')
      : kind === 'music' ? 'در حال آهنگ‌سازی… (ممکن است چند ثانیه طول بکشد)' : 'در حال ساخت کلیپ…';
    const optimisticAtts = (edit && edit.type === 'upload')
      ? [{ id: edit.id, name: edit.name || 'عکس', kind: 'image', summary: 'عکس مرجع برای ویرایش', size: 0 }] : [];

    els.welcome.classList.add('hidden');
    let userEl = buildUserMessage({ id: '', role: 'user', content: userText, attachments: optimisticAtts, created_at: now });
    els.messages.appendChild(userEl);
    const asst = buildAssistantShell({});
    showTyping(asst, lg);
    els.messages.appendChild(asst);
    updateTopbar();
    scrollToBottom(true);
    setCreativeBusy(true, lg);

    try {
      const res = await api('/api/create', { method: 'POST', body: payload });
      if (res.user_message) {
        const realUser = buildUserMessage(res.user_message);
        userEl.replaceWith(realUser);
        userEl = realUser;
      }
      if (res.conversation_id) setActiveId(res.conversation_id);
      const msg = res.message || {};
      if (msg.id) asst.dataset.id = msg.id;
      removeTyping(asst);
      setContent(asst, msg.content || '', false);
      asst._raw = { role: 'assistant', content: msg.content || '', reasoning: '' };
      const arts = (Array.isArray(msg.artifacts) && msg.artifacts.length) ? msg.artifacts : (res.artifact ? [res.artifact] : []);
      if (arts.length) appendArtifacts(asst, arts);
      asst._noRegen = true;
      addAssistantActions(asst, { regen: false });
      asst.classList.remove('streaming');
      markRegenerateButtons();
      const preview = String(msg.content || userText).replace(/\s+/g, ' ').trim().split(' ').slice(0, 16).join(' ').slice(0, 90);
      if (res.conversation) upsertConvSummary(Object.assign({}, res.conversation, { preview }));
      loadConversations().then(() => { updateTopbar(); });
      updateTopbar();
      stickIfNeeded();
      setCreativeBusy(false);
      toast(kind === 'image' ? (edit ? 'عکس ویرایش شد.' : 'عکس ساخته شد.')
        : kind === 'music' ? 'آهنگ ساخته شد؛ با دکمهٔ پخش گوش کن.'
        : 'کلیپ ساخته شد؛ در گفتگو پخش می‌شود.', 'success');
      return true;
    } catch (err) {
      try { asst.remove(); } catch (e) { /* ignore */ }
      try { userEl.remove(); } catch (e) { /* ignore */ }
      updateWelcome();
      updateTopbar();
      setCreativeBusy(false);
      if (kind === 'image' && prevEdit && !state.editTarget && canUseImage()) {
        state.editTarget = prevEdit;
        refreshComposerUI();
      }
      if (!els.input.value.trim()) { els.input.value = prompt; autoGrow(); }
      const data = (err && err.data) || null;
      if (!(data && data.access)) {
        if (data && data.code === 'cap_denied') {
          const cap = data.cap;
          if (state.access) state.access['can_' + cap] = false;
          if (state.mode !== 'chat' && !modeAllowed(state.mode)) { state.mode = 'chat'; state.editTarget = null; }
          refreshComposerUI();
        }
        toast((err && err.message) || 'ساخت خروجی ممکن نشد.', 'error', 5200);
      }
      try { els.input.focus(); } catch (e) { /* ignore */ }
      return false;
    }
  }

  async function regenerateLast() {
    if (state.streaming || state.busy) return;
    if (!engineReady()) { toast('مدل هنوز آماده نیست؛ چند لحظه صبر کن.', 'error'); return; }
    if (!state.activeId) return;
    const all = $$('.msg', els.messages);
    const last = all[all.length - 1];
    if (!last || !last.classList.contains('assistant')) {
      toast('پیامی برای تولید دوباره وجود ندارد.', 'error');
      return;
    }
    last.remove();
    const asst = buildAssistantShell({});
    showTyping(asst, 'در حال فکر کردن…');
    els.messages.appendChild(asst);
    updateTopbar();
    scrollToBottom(true);

    setBusy(true);
    setComposerStatus('<span class="mini-spin"></span> در حال آماده‌سازی پاسخ…');
    await runChat(
      { conversation_id: state.activeId, regenerate: true, thinking: !!(state.settings && state.settings.thinking) },
      { asst, userEl: null, text: '', wasNew: false },
    );
  }

  async function stopGeneration() {
    if (!state.streaming || state.stopRequested) return;
    state.stopRequested = true;
    els.stopBtn.disabled = true;
    setComposerStatus('<span class="mini-spin"></span> در حال توقف…');
    const ctrl = state.abortController;
    try {
      // Ask the server to stop at the next token; it saves the partial answer and closes the stream cleanly.
      const res = await api('/api/stop', { method: 'POST', body: { conversation_id: state.activeId } });
      if (!res || !res.stopping) {
        if (ctrl) { try { ctrl.abort(); } catch (e) { /* ignore */ } }
        return;
      }
    } catch (e) {
      if (ctrl) { try { ctrl.abort(); } catch (e2) { /* ignore */ } }
      return;
    }
    // Safety net: if the stream somehow doesn't finish, drop the connection (server saves the partial in its finally).
    setTimeout(() => {
      if (state.streaming && state.abortController === ctrl && ctrl) {
        try { ctrl.abort(); } catch (e) { /* ignore */ }
      }
    }, 6000);
  }

  /* --------------------------- streaming (SSE) --------------------------- */
  async function runChat(payload, ctx) {
    const asst = ctx.asst;
    let metaReceived = false;
    let doneHandled = false;
    let stoppedEmpty = false;
    let finishedStopped = false;
    let sseError = null;
    let sseCode = '';
    let contentText = '';
    let reasoningText = '';
    let finalText = '';
    let contentStarted = false;
    let renderTimer = null;
    let lastRenderAt = 0;
    const ctrl = new AbortController();
    state.abortController = ctrl;

    const scheduleContentRender = () => {
      if (renderTimer) return;
      const wait = Math.max(0, 70 - (Date.now() - lastRenderAt));
      renderTimer = setTimeout(() => {
        renderTimer = null;
        lastRenderAt = Date.now();
        setContent(asst, contentText, true);
        stickIfNeeded();
      }, wait);
    };

    const finishAssistant = (ev) => {
      if (renderTimer) { clearTimeout(renderTimer); renderTimer = null; }
      const msg = (ev && ev.message) || {};
      const finalContent = (msg.content !== undefined && msg.content !== null ? msg.content : contentText) || '';
      const finalReasoning = (msg.reasoning !== undefined && msg.reasoning !== null ? msg.reasoning : reasoningText) || '';
      finalText = finalContent;
      if (msg.id) asst.dataset.id = msg.id;
      if (finalReasoning.trim()) {
        const d = ensureReasoning(asst);
        d.querySelector('.reasoning-body').textContent = finalReasoning;
        settleReasoning(asst, { streaming: false });
      }
      removeTyping(asst);
      setContent(asst, finalContent, false);
      asst.classList.remove('streaming');
      asst._raw = { role: 'assistant', content: finalContent, reasoning: finalReasoning };
      addAssistantActions(asst);
      setStats(asst, (ev && ev.stats) || msg.stats || null);
      markRegenerateButtons();
    };

    const handleEvent = (ev) => {
      if (!ev || !ev.t) return;
      if (ev.t === 'meta') {
        metaReceived = true;
        if (ctx.userEl && ev.user_message) ctx.userEl.dataset.id = ev.user_message.id || '';
        if (ev.assistant_id) asst.dataset.id = ev.assistant_id;
        if (ev.conversation_id) {
          const isNewConv = state.activeId !== ev.conversation_id;
          setActiveId(ev.conversation_id);
          if (isNewConv) {
            loadConversations().then(() => { updateTopbar(); });
          }
        }
      } else if (ev.t === 'reasoning') {
        reasoningText += ev.d || '';
        if (!contentStarted) {
          removeTyping(asst);
          appendReasoning(asst, reasoningText);
          setComposerStatus('<span class="mini-spin"></span> در حال اندیشیدن…');
          stickIfNeeded();
        }
      } else if (ev.t === 'content') {
        if (!contentStarted) {
          contentStarted = true;
          removeTyping(asst);
          if (reasoningText) settleReasoning(asst, { streaming: false });
          setComposerStatus('<span class="mini-spin"></span> در حال نوشتن پاسخ…');
        }
        contentText += ev.d || '';
        scheduleContentRender();
      } else if (ev.t === 'done') {
        doneHandled = true;
        const st = ev.stats || (ev.message && ev.message.stats) || null;
        finishedStopped = !!(ev.stopped || (st && st.stopped));
        finishAssistant(ev);
      } else if (ev.t === 'stopped') {
        stoppedEmpty = true;
        doneHandled = true;
      } else if (ev.t === 'error') {
        sseError = ev.message || 'خطایی در تولید پاسخ رخ داد.';
      }
    };

    try {
      const res = await fetch('/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: ctrl.signal,
      });
      if (!res.ok) {
        let msg = `خطای سرور (${faIntNum(res.status)})`;
        let data = null;
        try {
          data = await res.json();
          if (data && data.error) msg = data.error;
        } catch (e) { /* ignore */ }
        if (data && data.access) showAccessGate(data);
        sseCode = (data && data.code) || '';
        if (res.status === 503) refreshEngineStatus();
        throw new Error(msg);
      }
      if (!res.body || !res.body.getReader) throw new Error('مرورگر تو از پاسخ زنده پشتیبانی نمی‌کند.');
      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      while (!sseError && !doneHandled) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf('\n\n')) !== -1) {
          const raw = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          for (const line of raw.split('\n')) {
            if (!line.startsWith('data:')) continue;
            const data = line.slice(5).trim();
            if (!data || data === '[DONE]') continue;
            let ev;
            try { ev = JSON.parse(data); } catch (e) { continue; }
            handleEvent(ev);
            if (sseError || doneHandled) break;
          }
          if (sseError || doneHandled) break;
        }
      }
      if (doneHandled || sseError) { try { reader.cancel(); } catch (e) { /* ignore */ } }
    } catch (err) {
      if (!(err && err.name === 'AbortError')) {
        sseError = sseError || (err && err.message) || 'خطا در ارتباط با سرور.';
      }
    }
    if (renderTimer) { clearTimeout(renderTimer); renderTimer = null; }
    state.abortController = null;

    /* --- success ------------------------------------------------------- */
    if (doneHandled && stoppedEmpty) {
      // Stopped before the model produced any text: nothing was saved for the assistant.
      removeTyping(asst);
      asst.classList.remove('streaming');
      try { asst.remove(); } catch (e) { /* ignore */ }
      setBusy(false);
      updateTopbar();
      if (state.activeId) { await openConversation(state.activeId, { silent: true, keepFocus: true }); loadConversations().then(() => { updateTopbar(); }); }
      toast('تولید پاسخ متوقف شد.', 'info', 2200);
      voiceOnChatSettled({ text: '', stopped: true });
      return;
    }
    if (doneHandled) {
      setBusy(false);
      updateTopbar();
      stickIfNeeded();
      loadConversations().then(() => { updateTopbar(); });
      if (finishedStopped) toast('تولید پاسخ متوقف شد؛ بخش تولیدشده ذخیره شد.', 'info', 2600);
      voiceOnChatSettled({ text: finalText, stopped: finishedStopped });
      return;
    }

    /* --- user pressed stop --------------------------------------------- */
    if (ctrl.signal.aborted) {
      removeTyping(asst);
      asst.classList.remove('streaming');
      setBusy(false);
      toast('تولید پاسخ متوقف شد.', 'info', 2200);
      await sleep(260);
      if (state.activeId) await syncAfterInterruption();
      else { await loadConversations(); updateTopbar(); }
      voiceOnChatSettled({ text: '', stopped: true });
      return;
    }

    /* --- error ---------------------------------------------------------- */
    const message = sseError || 'خطا در ارتباط با سرور.';
    setBusy(false);
    toast(message, 'error', 4400);
    if (sseCode === 'voice_denied') { if (voice.active) closeVoice(); }
    else voiceOnChatSettled({ text: '', error: message });

    if (metaReceived && state.activeId) {
      // A partial answer may have been saved on the server; reload the truth.
      await sleep(280);
      await syncAfterInterruption();
      return;
    }

    if (ctx.wasNew) {
      // Nothing was saved yet (or the request was rejected): roll back optimistic rows.
      try { asst.remove(); } catch (e) { /* ignore */ }
      if (ctx.userEl) ctx.userEl.remove();
      updateWelcome();
      updateTopbar();
      restoreDraft(ctx.text, ctx.atts);
      try { els.input.focus(); } catch (e) { /* ignore */ }
    } else {
      try { asst.remove(); } catch (e) { /* ignore */ }
      restoreDraft(ctx.text, ctx.atts);
      await sleep(200);
      if (state.activeId) await syncAfterInterruption();
      else { updateWelcome(); updateTopbar(); }
    }
  }

  async function syncAfterInterruption() {
    const id = state.activeId;
    if (!id) return;
    for (let i = 0; i < 30; i++) {
      const eng = await refreshEngineStatus();
      if (!eng || eng.active === 0) break;
      await sleep(200);
    }
    const ok = await openConversation(id, { silent: true, keepFocus: true });
    if (!ok) { await loadConversations(); updateTopbar(); return; }
    const count1 = els.messages.children.length;
    await sleep(170);
    const eng2 = await refreshEngineStatus();
    if (eng2 && eng2.active === 0) {
      try {
        const res = await api(`/api/conversations/${encodeURIComponent(id)}`);
        const conv = res && res.conversation;
        if (conv && (conv.messages || []).length !== count1 && state.activeId === id) {
          await openConversation(id, { silent: true, keepFocus: true });
        }
      } catch (e) { /* ignore */ }
    }
    loadConversations().then(() => { updateTopbar(); });
  }

  /* ------------------------- copy / speak / actions ---------------------- */
  async function copyToClipboard(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* fall through to legacy path */ }
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-1000px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (e) { return false; }
  }

  function flashCopyBtn(btn, cls, iconSize) {
    if (!btn || btn._flashing) return;
    btn._flashing = true;
    const orig = btn.innerHTML;
    btn.classList.add(cls);
    btn.innerHTML = `${icon('check', iconSize)}<span>کپی شد</span>`;
    setTimeout(() => {
      btn.innerHTML = orig;
      btn.classList.remove(cls);
      btn._flashing = false;
    }, 1500);
  }

  let speakingBtn = null;
  function resetSpeaking() {
    if (!speakingBtn) return;
    const b = speakingBtn;
    speakingBtn = null;
    b.classList.remove('speaking');
    const span = b.querySelector('span');
    if (span) span.textContent = 'خواندن';
  }
  function speakText(text, btn) {
    if (!('speechSynthesis' in window)) { toast('مرورگر تو از خواندن متن پشتیبانی نمی‌کند.', 'error'); return; }
    const synth = window.speechSynthesis;
    if (speakingBtn === btn && (synth.speaking || synth.pending)) {
      synth.cancel();
      resetSpeaking();
      return;
    }
    try { synth.cancel(); } catch (e) { /* ignore */ }
    resetSpeaking();
    const plain = String(text || '')
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/`([^`]*)`/g, '$1')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
      .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/[*_>#|~]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (!plain) return;
    const u = new SpeechSynthesisUtterance(plain);
    u.lang = 'fa-IR';
    u.rate = 1;
    try {
      const voices = synth.getVoices ? synth.getVoices() : [];
      const fa = voices.find((v) => /^fa/i.test(v.lang));
      if (fa) u.voice = fa;
    } catch (e) { /* ignore */ }
    speakingBtn = btn;
    btn.classList.add('speaking');
    const span = btn.querySelector('span');
    if (span) span.textContent = 'توقف صدا';
    u.onend = resetSpeaking;
    u.onerror = resetSpeaking;
    try { synth.speak(u); } catch (e) { resetSpeaking(); }
  }

  /* ------------------------------ live voice ----------------------------- */
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  const voice = {
    active: false,
    phase: 'idle',
    rec: null,
    desiredListen: false,
    session: 0,
    collected: '',
    lastReply: '',
    sendTimer: null,
    restartTimer: null,
    resumeTimer: null,
    ttsToken: 0,
    ttsQueue: [],
    ttsIndex: 0,
    ttsActive: false,
  };

  const synthAvailable = () => ('speechSynthesis' in window && typeof SpeechSynthesisUtterance !== 'undefined');
  const voiceSupported = () => !!SpeechRec;

  function clearVoiceTimers() {
    clearTimeout(voice.sendTimer); voice.sendTimer = null;
    clearTimeout(voice.restartTimer); voice.restartTimer = null;
    clearTimeout(voice.resumeTimer); voice.resumeTimer = null;
  }

  function setVoicePhase(phase, status, sub) {
    voice.phase = phase || 'idle';
    if (els.voiceLayer) els.voiceLayer.dataset.phase = voice.phase;
    if (status !== undefined && els.voiceStatus) els.voiceStatus.textContent = status;
    if (sub !== undefined && els.voiceSub) els.voiceSub.textContent = sub;
    const stopBtn = els.voiceStopBtn;
    if (!stopBtn) return;
    stopBtn.classList.remove('hidden');
    stopBtn.disabled = false;
    if (phase === 'thinking') els.voiceStopLabel.textContent = 'توقف پاسخ';
    else if (phase === 'speaking') els.voiceStopLabel.textContent = 'قطع صحبت';
    else stopBtn.classList.add('hidden');
  }
  function setVoiceCaption(text, interim = false) {
    if (!els.voiceCaption) return;
    els.voiceCaption.textContent = text || '';
    els.voiceCaption.classList.toggle('interim', !!interim && !!text);
  }
  function setVoiceHeard(text) {
    if (!els.voiceHeard) return;
    els.voiceHeard.textContent = text || '';
    els.voiceHeard.classList.toggle('hidden', !text);
  }
  function setVoiceNote(text) {
    if (!els.voiceNote) return;
    els.voiceNote.textContent = text || '';
    els.voiceNote.classList.toggle('hidden', !text);
  }

  function getPersianVoice() {
    if (!synthAvailable()) return null;
    let voices = [];
    try { voices = window.speechSynthesis.getVoices() || []; } catch (e) { voices = []; }
    if (!voices.length) return null;
    return voices.find((v) => /^fa([-_]|$)/i.test(v.lang || '')) ||
      voices.find((v) => /persian|farsi|dari|فارسی/i.test(v.name || '')) || null;
  }

  function voiceCleanText(md) {
    return String(md || '')
      .replace(/```[\s\S]*?```/g, ' کد را روی صفحه ببین. ')
      .replace(/`([^`]*)`/g, '$1')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
      .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/\*\*([^*]+)\*\*/g, '$1')
      .replace(/[*_>#|~]+/g, ' ')
      .replace(/^\s*[-+]\s+/gm, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function splitForSpeech(text) {
    const clean = voiceCleanText(text);
    if (!clean) return [];
    const parts = clean.split(/(?<=[.!?؟…؛:])\s+|\n+/);
    const chunks = [];
    let cur = '';
    for (const part of parts) {
      const p = part.trim();
      if (!p) continue;
      if (!cur) cur = p;
      else if ((cur + ' ' + p).length <= 210) cur += ' ' + p;
      else { chunks.push(cur); cur = p; }
    }
    if (cur) chunks.push(cur);
    const out = [];
    for (const c of chunks) {
      if (c.length <= 260) { out.push(c); continue; }
      let rest = c;
      while (rest.length > 260) { out.push(rest.slice(0, 260)); rest = rest.slice(260); }
      if (rest.trim()) out.push(rest.trim());
    }
    return out;
  }

  function cancelVoiceTts() {
    voice.ttsToken++;
    voice.ttsActive = false;
    voice.ttsQueue = [];
    voice.ttsIndex = 0;
    if (synthAvailable()) { try { window.speechSynthesis.cancel(); } catch (e) { /* ignore */ } }
    resetSpeaking();
  }

  function stopVoiceRecognition() {
    voice.desiredListen = false;
    clearTimeout(voice.restartTimer); voice.restartTimer = null;
    const rec = voice.rec;
    voice.rec = null;
    if (rec) {
      try { rec.onstart = null; rec.onresult = null; rec.onerror = null; rec.onend = null; } catch (e) { /* ignore */ }
      try { rec.abort(); } catch (e) { /* ignore */ }
    }
  }

  function scheduleRecognition(delay) {
    clearTimeout(voice.restartTimer);
    voice.restartTimer = setTimeout(() => {
      voice.restartTimer = null;
      if (!voice.active || !voice.desiredListen || voice.phase !== 'listening') return;
      if (state.streaming) { scheduleRecognition(500); return; }
      startRecognition();
    }, delay);
  }

  function startRecognition() {
    if (!voice.active || !voice.desiredListen || !SpeechRec) return;
    if (voice.rec) {
      const old = voice.rec;
      voice.rec = null;
      try { old.onstart = null; old.onresult = null; old.onerror = null; old.onend = null; } catch (e) { /* ignore */ }
      try { old.abort(); } catch (e) { /* ignore */ }
    }
    let rec;
    try { rec = new SpeechRec(); } catch (e) { voiceFail('ساخت تشخیص گفتار در این مرورگر ممکن نشد.'); return; }
    rec.lang = 'fa-IR';
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    voice.rec = rec;

    rec.onstart = () => {
      if (voice.rec !== rec || !voice.active) return;
      if (voice.phase === 'listening' || voice.phase === 'connecting') {
        setVoicePhase('listening', 'گوش می‌دهم…', 'هر وقت آماده بودی حرف بزن؛ پارسا گوش می‌دهد.');
      }
    };

    rec.onresult = (ev) => {
      if (voice.rec !== rec || !voice.active || voice.phase !== 'listening' || !voice.desiredListen) return;
      let interim = '';
      let finalText = '';
      for (let i = 0; i < ev.results.length; i++) {
        const r = ev.results[i];
        const t = ((r && r[0] && r[0].transcript) || '').trim();
        if (!t) continue;
        if (r.isFinal) finalText += (finalText ? ' ' : '') + t;
        else interim += (interim ? ' ' : '') + t;
      }
      if (finalText) {
        voice.collected = (voice.collected ? voice.collected + ' ' : '') + finalText;
        setVoiceCaption(voice.collected);
        // Got the utterance: stop recording, give a short pause for extra words, then send.
        voice.desiredListen = false;
        try { rec.stop(); } catch (e) { /* ignore */ }
        clearTimeout(voice.sendTimer);
        voice.sendTimer = setTimeout(finishListeningAndSend, 650);
        return;
      }
      if (interim) {
        setVoiceCaption(interim, true);
        const sub = els.voiceSub;
        if (sub) sub.textContent = 'دارم می‌شنوم… وقتی مکث کنی پیامت را می‌فرستم.';
      }
    };

    rec.onerror = (ev) => {
      if (voice.rec !== rec || !voice.active) return;
      const code = (ev && ev.error) || 'unknown';
      if (code === 'aborted') return;
      if (code === 'no-speech') {
        if (voice.desiredListen) scheduleRecognition(450);
        return;
      }
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        voiceFail('دسترسی میکروفون داده نشد. روی آیکون کنار نوار آدرس اجازهٔ میکروفون را بده و دوباره امتحان کن.');
      } else if (code === 'network') {
        voiceFail('سرویس تشخیص گفتار مرورگر در دسترس نیست. اتصال اینترنت یا تنظیمات گفتار مرورگر را بررسی کن.');
      } else if (code === 'audio-capture') {
        voiceFail('میکروفونی پیدا نشد. اتصال میکروفون را بررسی کن.');
      } else if (code === 'language-not-supported') {
        voiceFail('تشخیص گفتار فارسی در این مرورگر پشتیبانی نمی‌شود؛ از Chrome یا Edge استفاده کن.');
      } else {
        voiceFail('خطا در تشخیص گفتار (' + code + '). لایو صوتی بسته شد.');
      }
    };

    rec.onend = () => {
      if (voice.rec !== rec) return;
      voice.rec = null;
      if (voice.active && voice.desiredListen && voice.phase === 'listening') {
        if (els.voiceCaption && els.voiceCaption.classList.contains('interim')) setVoiceCaption(voice.lastReply || '');
        scheduleRecognition(320);
      }
    };

    try { rec.start(); }
    catch (e) { scheduleRecognition(400); }
  }

  function beginListening() {
    if (!voice.active) return;
    clearTimeout(voice.restartTimer); voice.restartTimer = null;
    clearTimeout(voice.resumeTimer); voice.resumeTimer = null;
    if (els.voiceCaption && els.voiceCaption.classList.contains('interim')) setVoiceCaption(voice.lastReply || '');
    voice.collected = '';
    voice.desiredListen = true;
    setVoicePhase('listening', 'گوش می‌دهم…', 'هر وقت آماده بودی حرف بزن؛ پارسا گوش می‌دهد.');
    startRecognition();
  }

  function finishListeningAndSend() {
    clearTimeout(voice.sendTimer); voice.sendTimer = null;
    if (!voice.active) return;
    const text = String(voice.collected || '').trim();
    if (!text) { beginListening(); return; }
    stopVoiceRecognition();
    clearTimeout(voice.restartTimer); voice.restartTimer = null;
    setVoiceNote('');
    setVoiceCaption('');
    setVoiceHeard('تو: ' + text);
    setVoicePhase('thinking', 'در حال فکر کردن…', 'پارسا دارد پاسخت را آماده می‌کند.');
    if (!engineReady()) { voiceResumeSoon('مدل هنوز آماده نیست؛ چند لحظه صبر کن.', 1400, 'مدل آماده نیست…'); return; }
    let sent = false;
    try {
      sendMessage(text, { withAttachments: false });
      sent = !!state.streaming;
    } catch (e) { sent = false; }
    if (!sent) voiceResumeSoon('ارسال پیام ممکن نشد؛ دوباره امتحان کن.', 1500, 'ارسال نشد…');
  }

  function voiceResumeSoon(note, delay, status) {
    if (!voice.active) return;
    setVoiceNote(note || '');
    setVoicePhase('connecting', status || 'چند لحظه صبر کن…', '');
    clearTimeout(voice.resumeTimer);
    voice.resumeTimer = setTimeout(() => {
      voice.resumeTimer = null;
      if (!voice.active) return;
      if (state.streaming) { voice.resumeTimer = setTimeout(() => { if (voice.active && !state.streaming) beginListening(); }, 600); return; }
      beginListening();
    }, delay);
  }

  function speakVoiceReply(text) {
    const chunks = splitForSpeech(text);
    const token = ++voice.ttsToken;
    voice.ttsQueue = chunks;
    voice.ttsIndex = 0;
    voice.ttsActive = false;
    if (!chunks.length) { beginListening(); return; }
    const faVoice = getPersianVoice();
    if (!synthAvailable() || !faVoice) {
      setVoiceNote('صدای فارسی روی سیستم پیدا نشد؛ پاسخ را روی صفحه بخوان (برای صدای فارسی، در ویندوز → تنظیمات → زمان و زبان → گفتار، زبان فارسی را اضافه کن).');
      if (els.voiceSub) els.voiceSub.textContent = 'پاسخ را روی صفحه می‌بینی؛ به‌زودی دوباره گوش می‌دهم…';
      clearTimeout(voice.resumeTimer);
      voice.resumeTimer = setTimeout(() => {
        voice.resumeTimer = null;
        if (voice.active && voice.phase === 'speaking') beginListening();
      }, Math.min(9000, 2600 + chunks.length * 45));
      return;
    }
    setVoiceNote('');
    const synth = window.speechSynthesis;
    try { synth.cancel(); } catch (e) { /* ignore */ }
    voice.ttsActive = true;
    const speakNext = () => {
      if (!voice.active || token !== voice.ttsToken || voice.phase !== 'speaking') return;
      if (voice.ttsIndex >= voice.ttsQueue.length) { voice.ttsActive = false; beginListening(); return; }
      const chunk = voice.ttsQueue[voice.ttsIndex++];
      const u = new SpeechSynthesisUtterance(chunk);
      u.lang = faVoice.lang || 'fa-IR';
      u.voice = faVoice;
      u.rate = 1.02;
      u.pitch = 1;
      u.onend = () => { if (token === voice.ttsToken) speakNext(); };
      u.onerror = (ev) => {
        if (token !== voice.ttsToken) return;
        if (ev && (ev.error === 'interrupted' || ev.error === 'canceled')) return;
        voice.ttsActive = false;
        setVoiceNote('پخش صدا با خطا روبه‌رو شد؛ پاسخ را روی صفحه می‌بینی.');
        if (voice.active && voice.phase === 'speaking') beginListening();
      };
      try { synth.speak(u); }
      catch (e) { voice.ttsActive = false; if (voice.active && voice.phase === 'speaking') beginListening(); }
    };
    speakNext();
  }

  function voiceOnChatSettled(info) {
    if (!voice.active) return;
    const data = info || {};
    if (data.error) { voiceResumeSoon('پاسخی دریافت نشد؛ دوباره گوش می‌دهم…', 1500, 'دوباره تلاش می‌کنم…'); return; }
    if (data.stopped) { voiceResumeSoon('تولید پاسخ متوقف شد؛ دوباره گوش می‌دهم…', 650, 'متوقف شد'); return; }
    const text = String(data.text || '').trim();
    if (!text) { voiceResumeSoon('پاسخی دریافت نشد؛ دوباره گوش می‌دهم…', 1300, 'دوباره تلاش می‌کنم…'); return; }
    setVoiceNote('');
    voice.lastReply = text;
    setVoiceCaption(text);
    setVoicePhase('speaking', 'در حال صحبت…', 'وسط صحبتش می‌توانی قطعش کنی و دوباره حرف بزنی.');
    speakVoiceReply(text);
  }

  function openVoice() {
    if (voice.active) return;
    if (state.streaming || state.busy) { toast('تا وقتی پاسخ یا خروجی در حال ساخت است نمی‌توان لایو صوتی را باز کرد.', 'error'); return; }
    if (state.mode !== 'chat') { toast('لایو صوتی فقط در حالت «گفتگو» در دسترس است.', 'info', 3200); return; }
    if (!engineReady()) { toast('مدل هنوز آماده نیست؛ چند لحظه صبر کن.', 'error'); return; }
    if (!canUseVoice()) {
      toast('گفتگوی صوتی برای این دستگاه از طرف میزبان مجاز نیست.', 'error', 5000);
      return;
    }
    if (!window.isSecureContext) {
      toast('مرورگرها میکروفون را فقط روی اتصال امن (یا روی خود کامپیوتر با آدرس 127.0.0.1) در اختیار برنامه می‌گذارند؛ روی گوشی و لپ‌تاپ از طریق وای‌فای، چت متنی در دسترس است.', 'error', 6500);
      return;
    }
    if (!voiceSupported()) {
      toast('مرورگر تو از تشخیص گفتار زنده پشتیبانی نمی‌کند؛ از Chrome یا Edge استفاده کن.', 'error', 5200);
      return;
    }
    if (synthAvailable()) { try { window.speechSynthesis.cancel(); } catch (e) { /* ignore */ } }
    resetSpeaking();
    clearVoiceTimers();
    stopVoiceRecognition();
    voice.ttsToken++;
    voice.ttsQueue = []; voice.ttsIndex = 0; voice.ttsActive = false;
    voice.active = true;
    voice.session++;
    voice.collected = '';
    voice.lastReply = '';
    els.voiceLayer.classList.remove('hidden');
    els.voiceLayer.setAttribute('aria-hidden', 'false');
    setVoiceHeard('');
    setVoiceCaption('');
    setVoiceNote('');
    if (synthAvailable()) { try { window.speechSynthesis.getVoices(); } catch (e) { /* ignore */ } }
    setVoicePhase('connecting', 'در حال اتصال به میکروفون…', 'اگر مرورگر اجازه خواست، میکروفون را «اجازه» بده.');
    setTimeout(() => {
      if (!voice.active) return;
      if (!voice.rec) beginListening();
    }, 80);
    // If mic permission never resolves, recognition reports an error; nothing else to do here.
    // Warm the voice list for browsers that load voices asynchronously.
  }

  function closeVoice(reason) {
    const wasActive = voice.active;
    voice.active = false;
    voice.session++;
    clearVoiceTimers();
    stopVoiceRecognition();
    voice.ttsToken++;
    voice.ttsActive = false; voice.ttsQueue = []; voice.ttsIndex = 0;
    if (synthAvailable()) { try { window.speechSynthesis.cancel(); } catch (e) { /* ignore */ } }
    resetSpeaking();
    setVoicePhase('idle');
    if (els.voiceLayer) {
      els.voiceLayer.classList.add('hidden');
      els.voiceLayer.setAttribute('aria-hidden', 'true');
    }
    if (wasActive && reason) toast(reason, 'info', 3200);
    if (wasActive) { try { els.input.focus({ preventScroll: true }); } catch (e) { /* ignore */ } }
  }

  function voiceFail(message) {
    if (!voice.active) { toast(message, 'error', 5600); return; }
    closeVoice();
    toast(message, 'error', 6200);
  }

  function voiceStopPrimary() {
    if (!voice.active) return;
    if (voice.phase === 'speaking') {
      cancelVoiceTts();
      clearTimeout(voice.resumeTimer); voice.resumeTimer = null;
      setVoiceNote('');
      beginListening();
    } else if (voice.phase === 'thinking') {
      if (state.streaming) stopGeneration();
    }
  }

  /* ---------------------------- settings modal --------------------------- */
  function openSettings() {
    if (!isLocalClient()) return;
    const s = state.settings || {};
    state.settingsDraft = {
      theme: s.theme === 'light' ? 'light' : 'dark',
      font_size: Number(s.font_size) || 15,
      temperature: Number(s.temperature) || 0.7,
      max_tokens: Number(s.max_tokens) || 1536,
      system_prompt: s.system_prompt || '',
    };
    syncSettingsUIFromDraft();
    renderSettingsModels();
    openModal(els.settingsModal);
    startDevicePolling();
  }

  function syncSettingsUIFromDraft() {
    const d = state.settingsDraft;
    if (!d) return;
    $$('button', els.themeSeg).forEach((b) => b.classList.toggle('active', b.dataset.theme === d.theme));
    els.fontSizeRange.value = String(d.font_size);
    els.fontSizeVal.textContent = faIntNum(d.font_size);
    els.tempRange.value = String(d.temperature);
    els.tempVal.textContent = faNum(d.temperature);
    els.maxTokensRange.value = String(d.max_tokens);
    els.maxTokensVal.textContent = faIntNum(d.max_tokens);
    els.systemPrompt.value = d.system_prompt;
  }

  function closeSettings(revert = true) {
    if (revert && state.settings) {
      applyTheme(state.settings.theme);
      applyFontSize(state.settings.font_size);
    }
    state.settingsDraft = null;
    stopDevicePolling();
    closeModal(els.settingsModal);
  }

  async function saveSettingsFromModal() {
    if (!state.settingsDraft) return;
    const draft = Object.assign({}, state.settingsDraft);
    els.saveSettingsBtn.disabled = true;
    try {
      await saveSettingsPatch(draft);
      state.settingsDraft = null;
      applySettingsToUI();
      closeModal(els.settingsModal);
      toast('تنظیمات ذخیره شد.', 'success');
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      els.saveSettingsBtn.disabled = false;
    }
  }

  function renderSettingsModels() {
    els.settingsModels.innerHTML = (state.models || []).map((m) => {
      const cyan = m.id === 'qwen2b' ? ' cyan' : '';
      const stateHtml = m.available
        ? '<span class="sm-state ready">آماده روی سیستم</span>'
        : '<span class="sm-state missing">دانلود نشده</span>';
      return `<div class="sm-item">
        <div class="sm-orb${cyan}">${icon('sparkles', 16)}</div>
        <div class="sm-body">
          <div class="sm-name">${esc(m.name)} <span class="sm-family">· ${esc(m.family || '')}</span></div>
          <div class="sm-desc">${esc(m.desc || '')}${m.size ? ' · ' + esc(m.size) : ''}${m.speed ? ' · ' + esc(m.speed) : ''}</div>
        </div>
        ${stateHtml}
      </div>`;
    }).join('');
  }

  async function clearAllConversations() {
    if (state.streaming) { toast('اول تولید پاسخ را متوقف کن.', 'error'); return; }
    if (state.busy) { toast('تا وقتی خروجی در حال ساخت است نمی‌توان گفتگوها را پاک کرد.', 'error'); return; }
    const ok = await confirmDialog({
      title: 'پاک کردن همهٔ گفتگوها؟',
      text: 'همهٔ گفتگوها و پیام‌های ذخیره‌شده برای همیشه حذف می‌شوند و قابل بازگشت نیستند.',
      okLabel: 'پاک کردن همه',
      iconName: 'trash',
    });
    if (!ok) return;
    try {
      await api('/api/conversations', { method: 'DELETE' });
      state.conversations = [];
      state.loadingConv++;
      resetToNewChat();
      toast('همهٔ گفتگوها پاک شدند.', 'success');
    } catch (e) {
      toast(e.message, 'error');
    }
  }

  /* ------------------------------ theme / quit --------------------------- */
  async function toggleTheme() {
    if (!state.settings) return;
    const prev = state.settings.theme === 'light' ? 'light' : 'dark';
    const next = prev === 'dark' ? 'light' : 'dark';
    applyTheme(next);
    try {
      await saveSettingsPatch({ theme: next });
    } catch (e) {
      applyTheme(prev);
      toast(e.message, 'error');
    }
  }

  async function quitApp() {
    if (state.cloud) return;
    if (state.busy) { toast('تا وقتی خروجی در حال ساخت است نمی‌توان خارج شد.', 'error'); return; }
    const ok = await confirmDialog({
      title: 'خروج کامل از پارسا؟',
      text: 'برنامه به‌طور کامل بسته می‌شود و حافظهٔ مدل آزاد می‌شود. گفتگوهایت ذخیره می‌مانند.',
      okLabel: 'خروج',
      cancelLabel: 'بمانم',
      iconName: 'power',
      danger: false,
    });
    if (!ok) return;
    state.shuttingDown = true;
    state.pollToken++;
    if (voice.active) closeVoice();
    if (state.streaming && state.abortController) { try { state.abortController.abort(); } catch (e) { /* ignore */ } }
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) { /* ignore */ }
    try { await fetch('/api/shutdown', { method: 'POST' }); } catch (e) { /* ignore */ }
    els.bootRetry.dataset.mode = 'reload';
    showBoot({
      title: 'پارسا خاموش شد',
      sub: 'حالا می‌توانی این پنجره را ببندی. برای اجرای دوباره روی میانبر «پارسا» در دسکتاپ کلیک کن.',
      bar: false,
    });
    els.bootError.classList.add('hidden');
    setTimeout(() => { try { window.close(); } catch (e) { /* ignore */ } }, 300);
  }

  /* ------------------------------ boot retry ----------------------------- */
  async function onBootRetry() {
    const mode = els.bootRetry.dataset.mode || 'retry';
    if (mode === 'dismiss') {
      els.bootRetry.dataset.mode = 'retry';
      hideBoot();
      return;
    }
    if (mode === 'reload') { location.reload(); return; }

    els.bootRetry.dataset.mode = 'retry';
    showBoot({
      title: state.bootedOnce ? 'در حال بارگذاری مدل…' : 'پارسا در حال بیدار شدن است',
      sub: 'مدل هوشمند روی سیستم تو بارگذاری می‌شود؛ چند لحظه صبر کن…',
      bar: true,
    });
    const model = (state.settings && state.settings.model) || 'qwen08b';
    try {
      const res = await api('/api/models/switch', { method: 'POST', body: { model } });
      if (res.settings) state.settings = res.settings;
      if (res.engine) { state.engine = res.engine; updateEngineUI(res.engine); }
      await waitForEngine();
    } catch (e) {
      if (!e.status) { location.reload(); return; }
      showBootError(e.message);
    }
  }

  /* -------------------------------- events ------------------------------- */
  function bindEvents() {
    /* composer */
    els.input.addEventListener('input', autoGrow);
    els.input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        submitComposer();
      }
    });
    els.composer.addEventListener('submit', (e) => { e.preventDefault(); submitComposer(); });
    els.stopBtn.addEventListener('click', stopGeneration);

    /* composer modes / attachments */
    els.modeBar.addEventListener('click', (e) => {
      const chip = e.target.closest('.mode-chip');
      if (!chip || chip.disabled) return;
      setMode(chip.dataset.mode || 'chat');
    });
    els.attachBtn.addEventListener('click', openFilePicker);
    els.fileInput.addEventListener('change', () => {
      const files = Array.from(els.fileInput.files || []);
      els.fileInput.value = '';
      handlePickedFiles(files);
    });
    els.attachChips.addEventListener('click', (e) => {
      const rm = e.target.closest('[data-remove-attach]');
      if (rm) {
        const id = rm.dataset.removeAttach || '';
        const i = state.attachments.findIndex((a) => a.id === id);
        if (i >= 0) { state.attachments.splice(i, 1); refreshComposerUI(); }
        return;
      }
      if (e.target.closest('[data-clear-edit]')) {
        state.editTarget = null;
        refreshComposerUI();
      }
    });

    /* live voice */
    els.voiceBtn.addEventListener('click', openVoice);
    els.voiceEndBtn.addEventListener('click', () => closeVoice());
    els.voiceCloseBtn.addEventListener('click', () => closeVoice());
    els.voiceStopBtn.addEventListener('click', voiceStopPrimary);
    els.voiceOrb.addEventListener('click', () => { if (voice.active && voice.phase === 'speaking') voiceStopPrimary(); });

    /* welcome suggestions */
    els.welcome.addEventListener('click', (e) => {
      const b = e.target.closest('.suggest');
      if (!b || state.streaming || state.busy) return;
      const prompt = b.dataset.prompt || '';
      if (!prompt) return;
      if (!engineReady()) { toast('مدل هنوز آماده نیست؛ چند لحظه صبر کن.', 'error'); return; }
      if (state.mode !== 'chat') setMode('chat');
      sendMessage(prompt, { withAttachments: false });
    });

    /* scrolling */
    els.chatScroll.addEventListener('scroll', onChatScroll, { passive: true });
    els.scrollDown.addEventListener('click', () => {
      state.autoStick = true;
      try { els.chatScroll.scrollTo({ top: els.chatScroll.scrollHeight, behavior: 'smooth' }); }
      catch (e) { els.chatScroll.scrollTop = els.chatScroll.scrollHeight; }
      els.scrollDown.classList.remove('show');
    });

    /* sidebar */
    els.newChatBtn.addEventListener('click', newChat);
    els.menuBtn.addEventListener('click', openSidebarMobile);
    els.sidebarClose.addEventListener('click', closeSidebarMobile);
    els.sidebarScrim.addEventListener('click', closeSidebarMobile);
    els.searchInput.addEventListener('input', () => {
      state.search = els.searchInput.value;
      els.searchClear.classList.toggle('hidden', !state.search);
      renderConvList();
    });
    els.searchClear.addEventListener('click', () => {
      els.searchInput.value = '';
      state.search = '';
      els.searchClear.classList.add('hidden');
      renderConvList();
      try { els.searchInput.focus(); } catch (e) { /* ignore */ }
    });
    els.convList.addEventListener('click', (e) => {
      const item = e.target.closest('.conv-item');
      if (!item) return;
      const id = item.dataset.id;
      const act = e.target.closest('.conv-act');
      if (act) {
        e.stopPropagation();
        if (act.dataset.act === 'rename') startRename(item);
        else if (act.dataset.act === 'delete') deleteConversation(id);
        return;
      }
      if (e.target.closest('.rename-input')) return;
      if (id === state.activeId) { closeSidebarMobile(); return; }
      openConversation(id);
    });
    els.convList.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const item = e.target.closest('.conv-item');
      if (!item || e.target.closest('.conv-act') || e.target.closest('input')) return;
      e.preventDefault();
      if (item.dataset.id !== state.activeId) openConversation(item.dataset.id);
    });

    /* theme / thinking / settings / quit */
    els.themeBtn.addEventListener('click', toggleTheme);
    els.thinkingToggle.addEventListener('click', async () => {
      if (state.streaming) return;
      const prev = !!(state.settings && state.settings.thinking);
      const next = !prev;
      if (!state.settings) state.settings = {};
      state.settings.thinking = next;
      applyThinkingUI();
      if (isLocalClient()) {
        try { await saveSettingsPatch({ thinking: next }); }
        catch (e) { state.settings.thinking = prev; applyThinkingUI(); toast(e.message, 'error'); }
      }
    });
    els.settingsBtn.addEventListener('click', openSettings);
    els.quitBtn.addEventListener('click', quitApp);

    /* settings modal */
    els.themeSeg.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-theme]');
      if (!b || !state.settingsDraft) return;
      state.settingsDraft.theme = b.dataset.theme;
      $$('button', els.themeSeg).forEach((x) => x.classList.toggle('active', x === b));
      applyTheme(b.dataset.theme);
    });
    els.fontSizeRange.addEventListener('input', () => {
      if (!state.settingsDraft) return;
      const v = Number(els.fontSizeRange.value) || 15;
      state.settingsDraft.font_size = v;
      els.fontSizeVal.textContent = faIntNum(v);
      applyFontSize(v);
    });
    els.tempRange.addEventListener('input', () => {
      if (!state.settingsDraft) return;
      const v = Math.round((parseFloat(els.tempRange.value) || 0) * 100) / 100;
      state.settingsDraft.temperature = v;
      els.tempVal.textContent = faNum(v);
    });
    els.maxTokensRange.addEventListener('input', () => {
      if (!state.settingsDraft) return;
      const v = parseInt(els.maxTokensRange.value, 10) || 1536;
      state.settingsDraft.max_tokens = v;
      els.maxTokensVal.textContent = faIntNum(v);
    });
    els.systemPrompt.addEventListener('input', () => {
      if (state.settingsDraft) state.settingsDraft.system_prompt = els.systemPrompt.value;
    });
    els.saveSettingsBtn.addEventListener('click', saveSettingsFromModal);
    els.clearAllBtn.addEventListener('click', clearAllConversations);
    $$('[data-close="settingsModal"]').forEach((b) => b.addEventListener('click', () => closeSettings(true)));
    els.settingsModal.addEventListener('mousedown', (e) => {
      if (e.target === els.settingsModal && !state.confirmResolver) closeSettings(true);
    });

    /* LAN device access (applied immediately; host PC only) */
    els.lanToggle.addEventListener('click', async () => {
      if (!isLocalClient() || els.lanToggle.disabled) return;
      const next = !state.lan.enabled;
      els.lanToggle.disabled = true;
      try {
        const res = await api('/api/devices/policy', { method: 'POST', body: { lan_enabled: next } });
        applyDevicesSnapshot(res);
        toast(next ? 'دسترسی دستگاه‌های وای‌فای روشن شد.' : 'دسترسی دستگاه‌های وای‌فای خاموش شد؛ فقط همین کامپیوتر دسترسی دارد.', next ? 'success' : 'info');
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        els.lanToggle.disabled = false;
      }
    });
    els.refreshDevicesBtn.addEventListener('click', () => refreshDevices({ silent: false }));
    els.deviceList.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-act]');
      if (!btn || btn.disabled) return;
      const card = btn.closest('.dev-card');
      const id = card && card.dataset.id;
      if (!id) return;
      const act = btn.dataset.act;
      if (act === 'rename') {
        const curEl = card.querySelector('.dev-name');
        const cur = curEl ? curEl.textContent : '';
        const name = window.prompt('نام دلخواه برای این دستگاه (خالی = نام خودکار):', cur);
        if (name === null) return;
        await deviceAction(id, 'rename', { name });
      } else if (['chat', 'voice', 'image', 'music', 'video', 'files'].includes(act)) {
        const value = btn.getAttribute('aria-checked') !== 'true';
        await deviceAction(id, 'set_' + act, { value });
      } else if (act === 'delete') {
        const nm = ((card.querySelector('.dev-name') || {}).textContent || 'این دستگاه').trim();
        const ok = await confirmDialog({
          title: 'حذف دستگاه؟',
          text: `«${nm}» از فهرست حذف می‌شود و اگر دوباره وصل شود باید از نو تأییدش کنی.`,
          okLabel: 'حذف دستگاه',
          iconName: 'trash',
        });
        if (!ok) return;
        try {
          const res = await api(`/api/devices/${encodeURIComponent(id)}`, { method: 'DELETE' });
          applyDevicesSnapshot(res);
          toast('دستگاه از فهرست حذف شد.', 'success');
        } catch (err) { toast(err.message, 'error'); }
      } else if (act === 'approve' || act === 'block') {
        await deviceAction(id, act);
      }
    });

    /* access gate retry */
    els.gateRetry.addEventListener('click', async () => {
      if (els.gateRetry.disabled) return;
      els.gateRetry.disabled = true;
      if (state.gatePollTimer) { clearTimeout(state.gatePollTimer); state.gatePollTimer = null; }
      try { await pollAccessGate(); } finally { els.gateRetry.disabled = false; }
    });

    /* confirm modal */
    els.confirmOk.addEventListener('click', () => settleConfirm(true));
    els.confirmCancel.addEventListener('click', () => settleConfirm(false));
    els.confirmModal.addEventListener('mousedown', (e) => {
      if (e.target === els.confirmModal) settleConfirm(false);
    });

    /* model picker */
    els.modelBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      toggleModelMenu();
    });
    els.modelMenu.addEventListener('click', (e) => {
      const item = e.target.closest('.model-item');
      if (!item || item.disabled) return;
      switchModel(item.dataset.id);
    });
    document.addEventListener('click', (e) => {
      if (els.modelPicker.classList.contains('open') && !e.target.closest('#modelPicker')) toggleModelMenu(false);
    });

    /* message actions (delegated) */
    els.messages.addEventListener('click', async (e) => {
      const codeBtn = e.target.closest('.code-copy');
      if (codeBtn) {
        const block = codeBtn.closest('.code-block');
        const code = block && block.querySelector('pre code');
        if (!code) return;
        const ok = await copyToClipboard(code.textContent || '');
        if (ok) flashCopyBtn(codeBtn, 'copied', 12);
        else toast('کپی کردن ممکن نشد.', 'error');
        return;
      }
      const artEditBtn = e.target.closest('[data-art-edit]');
      if (artEditBtn) {
        const art = state.artifactById[artEditBtn.dataset.artEdit || ''];
        if (!art) { toast('این عکس پیدا نشد؛ صفحه را یک بار دوباره باز کن.', 'error'); return; }
        startEditArtifact(art);
        return;
      }
      const artViewBtn = e.target.closest('[data-art-view]');
      if (artViewBtn) {
        const url = artViewBtn.dataset.artView || '';
        if (!url) return;
        let w = null;
        try { w = window.open(url, '_blank'); } catch (err) { w = null; }
        if (w) { try { w.opener = null; } catch (err) { /* ignore */ } }
        else toast('مرورگر اجازهٔ باز کردن پنجرهٔ جدید را نداد؛ از دکمهٔ دانلود استفاده کن.', 'info', 3200);
        return;
      }
      const actBtn = e.target.closest('.act-btn');
      if (!actBtn) return;
      const msgEl = actBtn.closest('.msg');
      if (!msgEl || !msgEl._raw) return;
      const act = actBtn.dataset.act;
      if (act === 'copy') {
        const ok = await copyToClipboard(msgEl._raw.content || '');
        if (ok) flashCopyBtn(actBtn, 'ok', 14);
        else toast('کپی کردن ممکن نشد.', 'error');
      } else if (act === 'regen') {
        if (state.streaming || state.busy) return;
        await regenerateLast();
      } else if (act === 'speak') {
        speakText(msgEl._raw.content || '', actBtn);
      }
    });

    /* global keys */
    document.addEventListener('keydown', (e) => {
      const key = e.key;
      if ((e.ctrlKey || e.metaKey) && !e.altKey && (key === 'k' || key === 'K')) {
        e.preventDefault();
        if (anyModalOpen() || voice.active) return;
        newChat();
        return;
      }
      if (key === 'Escape') {
        if (state.confirmResolver) { e.preventDefault(); settleConfirm(false); return; }
        if (voice.active) { e.preventDefault(); closeVoice(); return; }
        if (els.modelPicker.classList.contains('open')) { toggleModelMenu(false); return; }
        if (els.settingsModal.classList.contains('open')) { closeSettings(true); return; }
        if (els.sidebar.classList.contains('open')) closeSidebarMobile();
      }
    });

    /* boot overlay */
    els.bootRetry.addEventListener('click', onBootRetry);

    /* lifecycle heartbeats */
    window.addEventListener('pagehide', () => {
      if (state.shuttingDown) return;
      try {
        const payload = new Blob([JSON.stringify({ client_id: CLIENT_ID })], { type: 'application/json' });
        navigator.sendBeacon('/api/bye', payload);
      } catch (e) {
        try { navigator.sendBeacon('/api/bye'); } catch (e2) { /* ignore */ }
      }
    });
    window.addEventListener('pageshow', (e) => { if (e.persisted) heartbeat(); });
    const gateOpen = () => !!(els.accessGate && !els.accessGate.classList.contains('hidden'));
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState !== 'visible') return;
      if (gateOpen()) {
        if (state.gatePollTimer) { clearTimeout(state.gatePollTimer); state.gatePollTimer = null; }
        pollAccessGate();
      } else {
        heartbeat();
      }
    });
    setInterval(() => {
      if (document.visibilityState === 'visible') heartbeat();
    }, HEARTBEAT_MS);
  }

  async function heartbeat() {
    if (state.shuttingDown) return;
    if (els.accessGate && !els.accessGate.classList.contains('hidden')) return;
    try {
      const res = await api('/api/heartbeat', { method: 'POST', body: { client_id: CLIENT_ID } });
      if (res.engine) updateEngineUI(res.engine);
      if (res.access) applyAccess(res.access);
      if (!state.cloud && isLocalClient() && typeof res.pending_online === 'number') updatePendingBadge(res.pending_online);
    } catch (e) { /* server may be shutting down, or access was revoked (gate is shown by api) */ }
  }

  /* -------------------------------- bootstrap ---------------------------- */
  async function bootstrap() {
    try {
      const st = await api('/api/status');
      state.settings = st.settings || {};
      state.models = st.models || [];
      state.engine = st.engine || { state: 'loading' };
      state.cloud = !!st.cloud;
      state.limits = st.limits || null;
      if (state.limits && Array.isArray(state.limits.max_tokens) && els.maxTokensRange) {
        const maxTok = Number(state.limits.max_tokens[1]);
        if (maxTok > 0) els.maxTokensRange.max = String(maxTok);
      }
      state.lan.enabled = st.lan_enabled !== false;
      state.lan.urls = st.lan_urls || [];
      state.access = st.access || { is_local: true, can_chat: true, can_voice: true, can_image: true, can_music: true, can_video: true, can_files: true, status: 'local' };
      applyCloudUI();
      applyAccessUI();
      renderLanSection();
      if (!state.cloud && isLocalClient()) updatePendingBadge(typeof st.pending_online === 'number' ? st.pending_online : 0);
      applySettingsToUI();
      renderModelMenu();
      updateEngineUI(state.engine);
      await loadConversations();

      let lastId = null;
      try { lastId = localStorage.getItem(ACTIVE_KEY); } catch (e) { /* ignore */ }
      if (lastId && state.conversations.some((c) => c.id === lastId)) {
        const ok = await openConversation(lastId, { silent: true, keepFocus: true });
        if (!ok) { state.activeId = null; renderConvList(); updateTopbar(); }
      } else {
        if (lastId) { try { localStorage.removeItem(ACTIVE_KEY); } catch (e) { /* ignore */ } }
        state.activeId = null;
        renderConvList();
        updateTopbar();
      }

      if (state.engine.state === 'ready') {
        onEngineReady(state.pollToken);
      } else if (state.engine.state === 'error') {
        showBootError(state.engine.error || 'بارگذاری مدل ناموفق بود.');
        refreshEngineStatus().then((eng) => { if (eng && eng.state === 'ready') onEngineReady(state.pollToken); });
      } else {
        waitForEngine();
      }
    } catch (e) {
      // Access denials were already turned into the full-screen access gate by api().
      if (e && e.data && e.data.access) return;
      showBootError('ارتباط با سرور پارسا برقرار نشد. چند لحظه صبر کن و دوباره تلاش کن.');
      els.bootRetry.dataset.mode = 'reload';
    }
  }

  /* --------------------------------- start ------------------------------- */
  collectEls();
  bindEvents();
  autoGrow();
  bootstrap();
})();
