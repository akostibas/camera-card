// Checks the card opens without waiting for older recordings (#74): `node card/test_open.mjs`. Needs Chrome; costs nothing.
// Made-up cameras answer at once and older recordings are held back, so it checks order, not speed.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const CHROME = [process.env.CHROME, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/google-chrome', '/usr/bin/chromium'].find((p) => p && existsSync(p));
if (!CHROME) { console.error('test_open: no Chrome found; install it, or set CHROME=<path to Chrome or Chromium>'); process.exit(1); }
const card = readFileSync(process.argv[2] || new URL('camera-card.js', import.meta.url), 'utf8'); // another card.js can be given, to compare

// Runs in the page. T.older holds each request for older recordings until T.release().
function setUp() {
  const DAY = 864e5, day = (n) => new Date(Date.now() - n * DAY).toISOString().slice(0, 10), names = ['Gate', 'Yard', 'Porch', 'Shed', 'Attic', 'Barn'];
  const T = window.T = { older: [], release: null }, held = new Promise((ok) => { T.release = ok; });
  const states = {}, entities = {}, devices = {};
  names.forEach((name, i) => { const e = `camera.${name.toLowerCase()}_fluent`; states[e] = { attributes: {} }; entities[e] = { platform: 'reolink', device_id: `d${i}` }; devices[`d${i}`] = { name }; });
  const clip = (ch, d) => ({ ch, start: `${d}T00:10:00Z`, end: `${d}T00:10:30Z`, tags: ['person'], id: `x|e|${ch}|sub|f${ch}${d}|1|2` });
  const px = Uint8Array.from(atob('R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=='), (c) => c.charCodeAt(0));
  const hass = {
    states, entities, devices, user: {}, config: { time_zone: 'UTC' },
    async callApi(method, path) {
      if (path === 'reolink/prefs') return {};
      const q = new URL(path, location.href).searchParams, from = q.get('from'), to = q.get('to') || from, days = [];
      for (let n = 0; n <= 40; n++) if (day(n) >= from && day(n) <= to) days.push(day(n));
      if (from < day(0)) { T.older.push(days.length); await held; }
      return { cameras: names.map((name, ch) => ({ ch, name, oldest: day(30) })), recordings: days.flatMap((d) => names.map((_, ch) => clip(ch, d))), detections: [] };
    },
    fetchWithAuth: async () => new Response(new Blob([px], { type: 'image/gif' })),
  };
  const el = document.createElement('camera-card');
  el.setConfig({}); document.body.append(el); el.hass = hass;
  const r = el.shadowRoot;
  T.look = () => ({
    older: T.older, pictures: [...r.querySelectorAll('#grid img')].filter((i) => i.naturalWidth).length,
    live: r.querySelector('#single').hidden ? '' : r.querySelector('#vcam').textContent,
    days: [...r.querySelectorAll('#feed section')].map((s) => +s.dataset.day), rows: [...new Set([...r.querySelectorAll('#feed .row')].map((x) => x.dataset.play?.split(':')[0]))],
  });
}

const srv = http.createServer((q, r) => {
  const js = q.url === '/card.js';
  r.setHeader('content-type', js ? 'text/javascript' : 'text/html');
  r.end(js ? card : `<!doctype html><body style="margin:0;height:100vh"><script type="module">import '/card.js'; (${setUp})();</script>`);
});
await new Promise((ok) => srv.listen(0, '127.0.0.1', ok));
const dir = mkdtempSync(join(tmpdir(), 'card-test-'));
const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${dir}`, '--no-first-run', '--window-size=402,874', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
try {
  const port = await new Promise((ok, no) => {
    let out = '';
    chrome.stderr.on('data', (d) => { out += d; const m = out.match(/ws:\/\/[^:]+:(\d+)/); if (m) ok(m[1]); });
    chrome.on('exit', () => no(new Error(`Chrome didn't start: ${out.slice(-300)}`)));
  });
  const open = async (query) => {
    const tab = await (await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent(`http://127.0.0.1:${srv.address().port}/${query}`)}`, { method: 'PUT' })).json();
    const ws = new WebSocket(tab.webSocketDebuggerUrl), waiting = new Map();
    await new Promise((ok) => { ws.onopen = ok; });
    ws.onmessage = (m) => { const d = JSON.parse(m.data); waiting.get(d.id)?.(d.result); };
    let id = 0;
    const run = (expression) => new Promise((ok) => { waiting.set(++id, (r) => ok(r.result.value)); ws.send(JSON.stringify({ id, method: 'Runtime.evaluate', params: { expression, returnByValue: true } })); });
    // Looks until it's as wanted or 5 s pass, then returns the last look for the asserts to judge
    const until = async (want) => { let s; for (const end = Date.now() + 5000; Date.now() < end;) { s = await run('window.T?.look?.()'); if (s && want(s)) break; await new Promise((ok) => setTimeout(ok, 25)); } return s; };
    return { until, release: () => run('T.release()') };
  };

  const [grid, link] = await Promise.all([open(''), open('?live=camera.yard_fluent')]);
  await Promise.all([
    (async () => { // a quiet day: today's few clips don't fill the list, so it asks for older ones
      let s = await grid.until((x) => x.pictures === 6 && x.older.length);
      assert.equal(s.older.length, 1, 'the list asked for older recordings, which are still on their way');
      assert.equal(s.pictures, 6, 'every camera shows its picture before older recordings arrive');
      assert.deepEqual(s.days, [0], 'today is listed before older recordings arrive');
      assert.ok(s.older[0] <= 7, `opening asks for a week of older recordings at most, not ${s.older[0]} days`);
      await grid.release();
      s = await grid.until((x) => x.days.length > 1);
      assert.deepEqual(s.days.slice(0, 2), [0, 1], 'older days follow, each once');
    })(),
    (async () => { // an alert's link
      let s = await link.until((x) => x.live && x.older.length && x.days.length);
      assert.ok(s.older.length, 'the list asked for older recordings, which are still on their way');
      assert.equal(s.live, 'Yard', "an alert's live view opens before older recordings arrive");
      assert.deepEqual(s.days, [0], "and so are today's clips");
      await link.release();
      s = await link.until((x) => x.days.length > 1);
      assert.deepEqual([...new Set(s.days)], s.days, 'each day is listed once');
      assert.deepEqual(s.rows, ['1'], "the list is that camera's alone");
    })(),
  ]);
  console.log('opens without waiting: ok');
} finally {
  const gone = new Promise((ok) => { chrome.exitCode === null ? chrome.once('exit', ok) : ok(); });
  chrome.kill(); srv.close(); srv.closeAllConnections();
  await gone;
  rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
}
