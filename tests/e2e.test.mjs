import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const CHROME = process.env.CHROME_PATH || '/usr/bin/google-chrome';

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
};

function serveDir(dir) {
  return new Promise(resolve => {
    const server = http.createServer((req, res) => {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      const filePath = path.join(dir, urlPath === '/' ? 'index.html' : urlPath);
      if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        res.writeHead(404);
        res.end('Not found');
        return;
      }
      res.writeHead(200, { 'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });
    server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port }));
  });
}

test('E2E: demo page renders cleanly on desktop & mobile with 0 errors and working interactions', { skip: !fs.existsSync(CHROME) }, async () => {
  const { server, port } = await serveDir(ROOT);
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ga-e2e-'));
  const chrome = spawn(CHROME, [
    '--headless=new',
    '--no-sandbox',
    '--disable-gpu',
    '--remote-debugging-port=0',
    '--window-size=1440,900',
    '--user-data-dir=' + profileDir,
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  try {
    const wsUrl = await new Promise((resolve, reject) => {
      let buf = '';
      const timer = setTimeout(() => reject(new Error('Chrome startup timeout')), 15000);
      chrome.stderr.on('data', chunk => {
        buf += chunk.toString();
        const m = buf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
        if (m) { clearTimeout(timer); resolve(m[1]); }
      });
    });

    const ws = new WebSocket(wsUrl);
    await new Promise(r => ws.addEventListener('open', r, { once: true }));
    let seq = 0;
    const pending = new Map();
    const consoleErrors = [];
    const pageErrors = [];
    const badResponses = [];

    ws.addEventListener('message', ev => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        pending.get(msg.id)(msg);
        pending.delete(msg.id);
        return;
      }
      if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') consoleErrors.push(msg.params);
      else if (msg.method === 'Runtime.exceptionThrown') pageErrors.push(msg.params);
      else if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') consoleErrors.push(msg.params.entry);
      else if (msg.method === 'Network.responseReceived' && msg.params.response.status >= 400) {
        badResponses.push({ url: msg.params.response.url, status: msg.params.response.status });
      }
    });

    const send = (method, params = {}, sessionId) => new Promise(resolve => {
      const id = ++seq;
      pending.set(id, resolve);
      ws.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }));
    });

    const { result: { targetInfos } } = await send('Target.getTargets');
    const pageTarget = targetInfos.find(t => t.type === 'page');
    const { result: { sessionId } } = await send('Target.attachToTarget', { targetId: pageTarget.targetId, flatten: true });

    await send('Page.enable', {}, sessionId);
    await send('Runtime.enable', {}, sessionId);
    await send('Network.enable', {}, sessionId);
    await send('Log.enable', {}, sessionId);
    await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }, sessionId);

    const evalJs = async (expression) => {
      const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true }, sessionId);
      if (res.result?.exceptionDetails) throw new Error(JSON.stringify(res.result.exceptionDetails));
      return res.result?.result?.value;
    };

    await send('Page.navigate', { url: 'http://127.0.0.1:' + port + '/' }, sessionId);
    await new Promise(r => setTimeout(r, 1200));

    const check = await evalJs(`({
      overflowX: document.documentElement.scrollWidth > window.innerWidth,
      termHasContent: document.querySelector('#term').textContent.length > 0,
      stepCount: document.querySelectorAll('.step').length,
      brokenAnchors: [...document.querySelectorAll('a[href^="#"]')]
        .map(a => a.getAttribute('href').slice(1))
        .filter(id => id && !document.getElementById(id))
    })`);
    assert.equal(check.overflowX, false);
    assert.equal(check.termHasContent, true);
    assert.equal(check.stepCount, 5);
    assert.deepEqual(check.brokenAnchors, []);

    // Step click interaction
    await evalJs(`document.querySelector('.step[data-step="4"]').click()`);
    const activeStep = await evalJs(`document.querySelector('.step.active')?.dataset.step`);
    assert.equal(activeStep, '4');

    // Skip link is the first tab stop and targets the main landmark.
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 }, sessionId);
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 }, sessionId);
    const skip = await evalJs(`(() => {
      const el = document.activeElement;
      const rect = el.getBoundingClientRect();
      return { cls: el.className, href: el.getAttribute('href'), top: rect.top, main: !!document.querySelector('main#top') };
    })()`);
    assert.equal(skip.cls, 'skip-link');
    assert.equal(skip.href, '#top');
    assert.ok(skip.top >= 0, 'skip link should be visible when focused');
    assert.equal(skip.main, true);

    // Steps are keyboard operable: focus, Enter/Space, arrows, aria-pressed.
    await evalJs(`document.querySelector('.step[data-step="1"]').focus()`);
    const press = async (key, code, vk) => {
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode: vk, text: key === ' ' ? ' ' : undefined }, sessionId);
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: vk }, sessionId);
    };
    await press('ArrowRight', 'ArrowRight', 39);
    const afterArrow = await evalJs(`({
      active: document.querySelector('.step.active')?.dataset.step,
      focused: document.activeElement?.dataset?.step,
      pressed: document.querySelector('.step[data-step="2"]').getAttribute('aria-pressed'),
      previous: document.querySelector('.step[data-step="1"]').getAttribute('aria-pressed')
    })`);
    assert.equal(afterArrow.active, '2');
    assert.equal(afterArrow.focused, '2');
    assert.equal(afterArrow.pressed, 'true');
    assert.equal(afterArrow.previous, 'false');

    await press('End', 'End', 35);
    assert.equal(await evalJs(`document.querySelector('.step.active')?.dataset.step`), '5');
    await press('Home', 'Home', 36);
    assert.equal(await evalJs(`document.activeElement?.dataset?.step`), '1');
    await press('ArrowLeft', 'ArrowLeft', 37);
    assert.equal(await evalJs(`document.querySelector('.step.active')?.dataset.step`), '5');

    await evalJs(`document.querySelector('.step[data-step="3"]').focus()`);
    await press('Enter', 'Enter', 13);
    assert.equal(await evalJs(`document.querySelector('.step.active')?.dataset.step`), '3');
    await evalJs(`document.querySelector('.step[data-step="4"]').focus()`);
    await press(' ', 'Space', 32);
    const spaced = await evalJs(`({
      active: document.querySelector('.step.active')?.dataset.step,
      role: document.querySelector('.step[data-step="4"]').getAttribute('role'),
      tabindex: document.querySelector('.step[data-step="4"]').getAttribute('tabindex')
    })`);
    assert.equal(spaced.active, '4');
    assert.equal(spaced.role, 'button');
    assert.equal(spaced.tabindex, '0');

    const focusStyle = await evalJs(`(() => {
      const btn = document.getElementById('copyBtn');
      btn.focus();
      const cs = getComputedStyle(btn);
      return { outline: cs.outlineStyle, width: cs.outlineWidth };
    })()`);
    assert.notEqual(focusStyle.outline, 'none');

    // Copy success writes the install snippet and keeps focus on the button.
    await send('Browser.grantPermissions', { origin: 'http://127.0.0.1:' + port, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] });
    await evalJs(`document.getElementById('copyBtn').focus()`);
    await evalJs(`document.getElementById('copyBtn').click()`);
    await new Promise(r => setTimeout(r, 250));
    const copied = await evalJs(`({
      label: document.getElementById('copyBtn').textContent,
      status: document.getElementById('copyStatus').textContent,
      focused: document.activeElement.id,
      live: document.getElementById('copyStatus').getAttribute('aria-live')
    })`);
    assert.equal(copied.label, '已复制');
    assert.equal(copied.status, '已复制');
    assert.equal(copied.focused, 'copyBtn');
    assert.equal(copied.live, 'polite');
    const clip = await evalJs(`navigator.clipboard.readText()`);
    assert.match(clip, /git clone https:\/\/github\.com\/zhoujinq\/growing-assistant-skill\.git/);

    // Copy failure is honest, selects the snippet, and restores the label.
    await evalJs(`(() => {
      navigator.clipboard.writeText = () => Promise.reject(new Error('denied'));
      document.execCommand = () => false;
    })()`);
    await evalJs(`document.getElementById('copyBtn').click()`);
    await new Promise(r => setTimeout(r, 200));
    const failed = await evalJs(`({
      label: document.getElementById('copyBtn').textContent,
      focused: document.activeElement.id,
      selected: String(getSelection())
    })`);
    assert.equal(failed.label, '复制失败，已选中文本');
    assert.equal(failed.focused, 'copyBtn');
    assert.match(failed.selected, /git clone/);
    await new Promise(r => setTimeout(r, 2000));
    assert.equal(await evalJs(`document.getElementById('copyBtn').textContent`), '复制');

    // Sticky header must not cover in-page anchors.
    await evalJs(`document.querySelector('a[href="#install"]').click()`);
    await new Promise(r => setTimeout(r, 900));
    const anchor = await evalJs(`({
      top: document.getElementById('install').getBoundingClientRect().top,
      header: document.querySelector('header').getBoundingClientRect().bottom
    })`);
    assert.ok(anchor.top + 1 >= anchor.header, `install section hidden under sticky header: ${anchor.top} < ${anchor.header}`);

    // Mobile 390px check
    await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true }, sessionId);
    await new Promise(r => setTimeout(r, 200));
    assert.equal(await evalJs('document.documentElement.scrollWidth > window.innerWidth'), false);
    const mobileNav = await evalJs(`(() => {
      const nav = document.querySelector('.nav-links');
      const links = [...nav.querySelectorAll('a')];
      return {
        display: getComputedStyle(nav).display,
        visible: links.every(a => a.getClientRects().length > 0),
        overflow: document.documentElement.scrollWidth > window.innerWidth
      };
    })()`);
    assert.notEqual(mobileNav.display, 'none');
    assert.equal(mobileNav.visible, true);
    assert.equal(mobileNav.overflow, false);

    // Mobile anchor clearance: wrapped sticky header must not cover anchored sections.
    for (const width of [390, 320]) {
      await send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 1, mobile: true }, sessionId);
      await new Promise(r => setTimeout(r, 200));
      for (const id of ['loop', 'install']) {
        await evalJs(`window.scrollTo(0, 0)`);
        await evalJs(`document.querySelector('.nav-links a[href="#${id}"]').click()`);
        await new Promise(r => setTimeout(r, 900));
        const pos = await evalJs(`({
          top: document.getElementById('${id}').getBoundingClientRect().top,
          header: document.querySelector('header').getBoundingClientRect().bottom,
          hash: location.hash,
          overflow: document.documentElement.scrollWidth > window.innerWidth
        })`);
        assert.equal(pos.hash, '#' + id);
        assert.ok(pos.top + 1 >= pos.header, `${width}px: #${id} hidden under sticky header: top ${pos.top} < header bottom ${pos.header}`);
        assert.equal(pos.overflow, false, `${width}px: horizontal overflow after jumping to #${id}`);
      }
    }

    assert.deepEqual(consoleErrors, []);
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(badResponses, []);
    ws.close();
  } finally {
    chrome.kill('SIGKILL');
    await new Promise(r => setTimeout(r, 150));
    fs.rmSync(profileDir, { recursive: true, force: true });
    server.close();
  }
});
