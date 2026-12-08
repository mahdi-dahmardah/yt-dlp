// ==UserScript==
// @name         Send YouTube to yt-dlp
// @namespace    https://github.com/mahdi-dahmardah/yt-dlp
// @version      0.1.1
// @description  Send the current YouTube video to your yt-dlp online queue.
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
    let setupMessage = '';
    const panel = document.createElement('div');
    panel.id = 'yt-dlp-mobile-inbox-action';
    panel.dir = 'rtl';
    panel.hidden = true;

    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'ارسال به دانلودر';
    const status = document.createElement('div');
    status.setAttribute('role', 'status');
    panel.append(button, status);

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

    function videoUrl() {
        const page = new URL(location.href);
        const id = page.pathname === '/watch'
            ? page.searchParams.get('v')
            : page.pathname.match(/^\/(?:shorts|live)\/([^/]+)\/?$/)?.[1];
        return /^[\w-]{11}$/.test(id ?? '') ? `https://www.youtube.com/watch?v=${id}` : null;
    }

    function configureAddress() {
        const saved = GM_getValue(settingsKey, {});
        const address = window.prompt('آدرس پروژهٔ ورسل را وارد کنید', saved.endpoint ? new URL(saved.endpoint).origin : '');
        if (!address?.trim()) return;

        let site;
        try {
            site = new URL(address.trim());
        } catch {
            setupMessage = 'آدرس معتبر نیست. آدرس کامل را با https وارد کنید.';
            render();
            return;
        }
        if (site.protocol !== 'https:' || !site.hostname.endsWith('.vercel.app')
                || site.username || site.password || site.port) {
            setupMessage = 'آدرس عمومی پروژهٔ ورسل را با https و دامنهٔ vercel.app وارد کنید.';
            render();
            return;
        }

        const endpoint = new URL('/api/inbox', site).href;
        if (endpoint !== saved.endpoint) {
            GM_setValue(settingsKey, { endpoint });
            attempts.clear();
        }
        setupMessage = '';
        render();
    }

    function configureToken() {
        const saved = GM_getValue(settingsKey, {});
        if (!saved.endpoint) {
            setupMessage = 'ابتدا آدرس پروژهٔ ورسل را وارد کنید.';
            render();
            return null;
        }

        const token = window.prompt('کلید ارسال صف آنلاین (INBOX_SEND_TOKEN) را وارد کنید')?.trim();
        if (!token) return null;

        const settings = { endpoint: saved.endpoint, token };
        GM_setValue(settingsKey, settings);
        setupMessage = '';
        render();
        return settings;
    }

    function render() {
        const url = videoUrl();
        const attempt = attempts.get(url);
        const settings = GM_getValue(settingsKey, {});
        const needsToken = settings.endpoint && !settings.token;
        panel.hidden = !url;
        button.textContent = needsToken ? 'وارد کردن کلید ارسال' : 'ارسال به دانلودر';
        button.disabled = Boolean(attempt?.sending || attempt?.sent);
        status.textContent = setupMessage || attempt?.message
            || (needsToken ? 'آدرس ذخیره شد. برای ادامه، کلید ارسال را وارد کنید.' : '');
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

    button.addEventListener('click', async event => {
        if (!event.isTrusted) return;
        const url = videoUrl();
        if (!url) return;

        const attempt = attempts.get(url) ?? { id: crypto.randomUUID() };
        if (attempt.sending || attempt.sent) return;

        let settings = GM_getValue(settingsKey, {});
        if (!settings.endpoint) {
            configureAddress();
            return;
        }
        if (!settings.token) settings = configureToken();
        if (!settings) return;

        setupMessage = '';
        attempts.set(url, attempt);
        attempt.sending = true;
        attempt.message = 'در حال ارسال…';
        render();

        try {
            const { status: code, response } = await post(settings, { id: attempt.id, url });
            attempt.sent = (code === 200 || code === 201) && response?.item?.id === attempt.id;
            if (attempt.sent) {
                attempt.message = 'در صف آنلاین ذخیره شد';
            } else if (code === 401) {
                attempt.message = 'کلید پذیرفته نشد. از منوی تمپرمانکی «تغییر کلید ارسال» را بزنید.';
            } else {
                attempt.message = 'ثبت لینک تأیید نشد. دوباره تلاش کنید.';
            }
        } catch {
            attempt.message = 'ارتباط برقرار نشد. دوباره تلاش کنید.';
        } finally {
            attempt.sending = false;
            render();
        }
    });

    GM_registerMenuCommand('تغییر آدرس صف آنلاین', configureAddress);
    GM_registerMenuCommand('تغییر کلید ارسال', configureToken);
    document.body.append(panel);
    document.addEventListener('yt-navigate-finish', render);
    window.addEventListener('urlchange', render);
    window.addEventListener('popstate', render);
    render();
})();
