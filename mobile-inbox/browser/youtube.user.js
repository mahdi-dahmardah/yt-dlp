// ==UserScript==
// @name         Send YouTube to yt-dlp
// @namespace    https://github.com/mahdi-dahmardah/yt-dlp
// @version      0.1.5
// @description  Send a YouTube video or playlist to your yt-dlp online queue.
// @match        https://www.youtube.com/*
// @match        https://m.youtube.com/*
// @noframes
// @run-at       document-idle
// @connect      vercel.app
// @grant        GM_addStyle
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @grant        GM_xmlhttpRequest
// @grant        window.onurlchange
// ==/UserScript==

(() => {
    'use strict';

    const settingsKey = 'mobileInbox';
    const attempts = new Map();
    let sendAfterSetup = null;
    const panel = document.createElement('div');
    panel.id = 'yt-dlp-mobile-inbox-action';
    panel.dir = 'rtl';
    panel.hidden = true;

    const videoAction = action();
    const playlistAction = action('ارسال کل پلی‌لیست');
    panel.append(videoAction.button, videoAction.status, playlistAction.button, playlistAction.status);

    const settingsHost = document.createElement('div');
    settingsHost.id = 'yt-dlp-mobile-inbox-settings';
    const settingsRoot = settingsHost.attachShadow({ mode: 'closed' });
    const dialog = document.createElement('dialog');
    dialog.dir = 'rtl';
    dialog.setAttribute('aria-labelledby', 'inbox-settings-title');
    const heading = document.createElement('h2');
    heading.id = 'inbox-settings-title';
    heading.textContent = 'تنظیم صف آنلاین';

    const form = document.createElement('form');
    form.method = 'dialog';
    form.noValidate = true;
    const address = settingsField('آدرس پروژهٔ ورسل', 'url');
    address.input.placeholder = 'https://example.vercel.app';
    const sendKey = settingsField('کلید ارسال', 'password');
    const error = document.createElement('div');
    error.setAttribute('role', 'alert');
    const actions = document.createElement('div');
    actions.className = 'actions';
    const save = document.createElement('button');
    save.type = 'submit';
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.textContent = 'لغو';
    actions.append(save, cancel);
    form.append(address.label, sendKey.label, error, actions);
    dialog.append(heading, form);

    const dialogStyles = document.createElement('style');
    dialogStyles.textContent = `
        dialog {
            box-sizing: border-box;
            width: min(410px, calc(100% - 24px));
            max-height: calc(100% - 24px);
            padding: 20px;
            border: 1px solid #c9d3e1;
            border-radius: 14px;
            background: #fff;
            color: #212936;
            font: 500 16px/1.5 system-ui, sans-serif;
        }
        dialog::backdrop { background: rgb(0 0 0 / 58%); }
        h2 { margin: 0 0 16px; font-size: 20px; }
        form, label { display: grid; gap: 6px; }
        form { gap: 14px; }
        input {
            box-sizing: border-box;
            min-width: 0;
            min-height: 44px;
            padding: 8px 10px;
            border: 1px solid #8390a3;
            border-radius: 7px;
            background: #fff;
            color: #212936;
            font: inherit;
            text-align: left;
        }
        [role='alert'] { margin: 0; color: #9e231d; }
        [role='alert']:empty { display: none; }
        .actions { display: flex; flex-wrap: wrap; gap: 8px; }
        button {
            min-height: 44px;
            padding: 6px 14px;
            border: 1px solid #8390a3;
            border-radius: 8px;
            background: #fff;
            color: #212936;
            font: inherit;
            cursor: pointer;
        }
        button[type='submit'] { background: #1856c5; border-color: #1856c5; color: #fff; }
    `;
    settingsRoot.append(dialogStyles, dialog);

    GM_addStyle(`
        #yt-dlp-mobile-inbox-action {
            position: fixed;
            inset-inline-end: 16px;
            bottom: max(16px, env(safe-area-inset-bottom));
            z-index: 2000;
            display: grid;
            justify-items: start;
            gap: 5px;
            max-width: min(300px, calc(100vw - 32px));
            font: 500 14px/1.5 system-ui, sans-serif;
        }
        #yt-dlp-mobile-inbox-action[hidden] { display: none; }
        #yt-dlp-mobile-inbox-action button {
            border: 1px solid #174fbc;
            border-radius: 999px;
            min-height: 44px;
            padding: 8px 17px;
            background: #1856c5;
            color: #fff;
            font: inherit;
            font-size: 15px;
            cursor: pointer;
        }
        #yt-dlp-mobile-inbox-action button:disabled { opacity: .85; cursor: default; }
        #yt-dlp-mobile-inbox-action [role='status']:not(:empty) {
            padding: 4px 8px;
            border-radius: 6px;
            background: #212936;
            color: #fff;
        }
    `);

    function action(text) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = text ?? 'ارسال به دانلودر';
        const status = document.createElement('div');
        status.setAttribute('role', 'status');
        return { button, status };
    }

    function videoUrl(page) {
        const id = page.pathname === '/watch'
            ? page.searchParams.get('v')
            : page.pathname.match(/^\/(?:shorts|live)\/([^/]+)\/?$/)?.[1];
        return /^[\w-]{11}$/.test(id ?? '') ? `https://www.youtube.com/watch?v=${id}` : null;
    }

    function playlistUrl(page) {
        if (!['/playlist', '/playlist/', '/watch'].includes(page.pathname)) return null;
        const id = page.searchParams.get('list');
        return /^[A-Za-z0-9_-]{2,128}$/.test(id ?? '') ? `https://www.youtube.com/playlist?list=${id}` : null;
    }

    function videoTitle(url) {
        const id = new URL(url).searchParams.get('v');
        const heading = document.querySelector(`ytd-watch-flexy[video-id="${id}"] h1 yt-formatted-string`);
        const metadataUrl = document.querySelector('meta[property="og:url"]')?.content;
        const metadataTitle = metadataUrl === url ? document.querySelector('meta[property="og:title"]')?.content : '';
        const title = heading?.textContent.trim() || metadataTitle?.trim()
            || document.title.replace(/\s+-\s+YouTube$/i, '').trim();
        return /^youtube(?: studio)?$/i.test(title) ? '' : title.slice(0, 512);
    }

    function settingsField(text, type) {
        const label = document.createElement('label');
        const input = document.createElement('input');
        input.type = type;
        input.dir = 'ltr';
        input.autocomplete = 'off';
        input.autocapitalize = 'none';
        input.spellcheck = false;
        label.append(text, input);
        return { label, input };
    }

    function showSettings(url = null) {
        if (dialog.open) return;
        const saved = GM_getValue(settingsKey, {});
        sendAfterSetup = url;
        address.input.value = saved.endpoint ? new URL(saved.endpoint).origin : '';
        sendKey.input.value = '';
        sendKey.input.placeholder = saved.token ? 'برای تغییر کلید، مقدار تازه را وارد کنید' : '';
        error.textContent = '';
        save.textContent = url ? 'ذخیره و ارسال' : 'ذخیره';
        dialog.showModal();
        (saved.endpoint ? sendKey.input : address.input).focus();
    }

    function render() {
        const page = new URL(location.href);
        const video = videoUrl(page);
        const playlist = playlistUrl(page);
        panel.hidden = !video && !playlist;
        videoAction.button.textContent = playlist ? 'ارسال این ویدئو' : 'ارسال به دانلودر';
        for (const [control, url] of [[videoAction, video], [playlistAction, playlist]]) {
            const attempt = attempts.get(url);
            control.button.hidden = !url;
            control.button.disabled = Boolean(attempt?.sending || attempt?.sent);
            control.status.textContent = attempt?.message ?? '';
        }
    }

    function post({ endpoint, token }, item) {
        return new Promise((resolve, reject) => {
            GM_xmlhttpRequest({
                method: 'POST',
                url: endpoint,
                headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
                data: JSON.stringify(item),
                responseType: 'json',
                anonymous: true,
                redirect: 'error',
                timeout: 10000,
                onload: resolve,
                onerror: reject,
                ontimeout: reject,
                onabort: reject,
            });
        });
    }

    async function send(url, settings) {
        const attempt = attempts.get(url) ?? { id: crypto.randomUUID() };
        if (attempt.sending || attempt.sent) return;

        attempts.set(url, attempt);
        attempt.sending = true;
        attempt.message = 'در حال ارسال…';
        render();

        try {
            const title = new URL(url).pathname === '/watch' ? videoTitle(url) : '';
            const { status: code, response } = await post(settings, { id: attempt.id, url, ...(title && { title }) });
            attempt.sent = (code === 200 || code === 201) && response?.item?.id === attempt.id;
            if (code === 409 && response?.duplicate === true) {
                attempt.sent = true;
                attempt.message = 'از قبل در صف است';
            } else if (attempt.sent) {
                attempt.message = 'در صف آنلاین ذخیره شد';
            } else if (code === 401) {
                attempt.message = 'کلید پذیرفته نشد. از منوی تمپرمانکی «تنظیم صف آنلاین» را باز کنید.';
            } else {
                attempt.message = 'ثبت لینک تأیید نشد. دوباره تلاش کنید.';
            }
        } catch {
            attempt.message = 'ارتباط برقرار نشد. دوباره تلاش کنید.';
        } finally {
            attempt.sending = false;
            render();
        }
    }

    form.addEventListener('submit', event => {
        event.preventDefault();
        if (!event.isTrusted) return;

        let site;
        try {
            site = new URL(address.input.value.trim());
        } catch {
            error.textContent = 'آدرس کامل پروژهٔ ورسل را با https وارد کنید.';
            address.input.focus();
            return;
        }
        if (site.protocol !== 'https:' || !site.hostname.endsWith('.vercel.app')
                || site.username || site.password || site.port) {
            error.textContent = 'آدرس عمومی پروژهٔ ورسل را با https و دامنهٔ vercel.app وارد کنید.';
            address.input.focus();
            return;
        }

        const saved = GM_getValue(settingsKey, {});
        const endpoint = new URL('/api/inbox', site).href;
        const token = sendKey.input.value.trim() || (endpoint === saved.endpoint ? saved.token : '');
        if (!token) {
            error.textContent = 'کلید ارسال را وارد کنید.';
            sendKey.input.focus();
            return;
        }

        const settings = { endpoint, token };
        GM_setValue(settingsKey, settings);
        if (endpoint !== saved.endpoint) attempts.clear();
        const url = sendAfterSetup;
        sendKey.input.value = '';
        dialog.close();
        const page = new URL(location.href);
        if (url && (videoUrl(page) === url || playlistUrl(page) === url)) send(url, settings);
        else render();
    });

    cancel.addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        sendKey.input.value = '';
        sendAfterSetup = null;
    });
    for (const [control, getUrl] of [[videoAction, videoUrl], [playlistAction, playlistUrl]]) {
        control.button.addEventListener('click', event => {
            if (!event.isTrusted) return;
            const url = getUrl(new URL(location.href));
            if (!url) return;

            const settings = GM_getValue(settingsKey, {});
            if (settings.endpoint && settings.token) send(url, settings);
            else showSettings(url);
        });
    }

    GM_registerMenuCommand('تنظیم صف آنلاین', () => showSettings());
    document.body.append(panel, settingsHost);
    document.addEventListener('yt-navigate-finish', render);
    window.addEventListener('urlchange', render);
    window.addEventListener('popstate', render);
    render();
})();
