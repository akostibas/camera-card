// Checks the card opens without waiting for older recordings (#74), and that an alert's link opens live view while
// it's fresh and its recording later (#26), with its row in the list before there is one (#77), and that a filter matching
// nothing says how far back it has looked (#83): `node card/test_open.mjs`. Needs Chrome; costs nothing.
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

// Runs in the page. T.older holds each request for older recordings until T.release(). Yesterday, a person then a car
// are seen in each recording. With ?bugs, three cameras can spot bugs and only what's past a week is held. The Porch's is around its alert, and listed only for those who ask for a fresh list.
function setUp() {
  const DAY = 864e5, day = (n) => new Date(Date.now() - n * DAY).toISOString().slice(0, 10), names = ['Gate', 'Yard', 'Porch', 'Shed', 'Attic', 'Barn'];
  if (location.search.includes('quick')) { const real = setInterval; window.setInterval = (f, ms) => real(f, ms / 20); } // its 30 s refresh, every 1.5 s
  const T = window.T = { asked: [], recorded: false, sent: [], query: location.search, older: [], alone: [], plays: [], release: null, fail: null }, held = new Promise((ok, no) => { T.release = ok; T.fail = () => no(new Error('timed out')); }), bugs = location.search.includes('bugs');
  const states = {}, entities = {}, devices = {};
  names.forEach((name, i) => { const e = `camera.${name.toLowerCase()}_fluent`; states[e] = { attributes: {} }; entities[e] = { platform: 'reolink', device_id: `d${i}` }; devices[`d${i}`] = { name }; });
  const clip = (ch, d) => ({ ch, start: `${d}T00:10:00Z`, end: `${d}T00:10:30Z`, tags: ['person'], id: `x|e|${ch}|sub|f${ch}${d}|1|2` });
  const px = Uint8Array.from(atob('R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=='), (c) => c.charCodeAt(0));
  const hass = {
    states, entities, devices, user: {}, config: { time_zone: 'UTC' },
    async callApi(method, path) {
      if (path === 'reolink/prefs') return bugs ? { views: [0, 1, 4].map((ch) => ({ key: `v${ch}`, ch, name: names[ch], kinds: ['animal'], events: [{ id: `v${ch}.bug`, name: 'Bugs', from: 'animal', silence: true, emoji: '🐛' }] })) } : {};
      if (path.startsWith('reolink/play')) { T.plays.push(decodeURIComponent(path.split('id=')[1])); return new Promise(() => {}); }
      const q = new URL(path, location.href).searchParams, from = q.get('from'), to = q.get('to') || from, one = q.get('channels'), days = [];
      for (let n = 0; n <= 40; n++) if (day(n) >= from && day(n) <= to) days.push(day(n));
      if (one) T.alone.push(one); else if (from < day(0)) { T.older.push(days.length); if (!bugs || days.length > 7) await held; }
      const recordings = days.flatMap((d) => names.map((_, ch) => clip(ch, d))).filter((c) => !one || c.ch === +one);
      const late = +new URLSearchParams(T.query).get('at') * 1000, s = (ms) => new Date(late + ms).toISOString();
      if (one === '2' && q.has('fresh') && s(0).slice(0, 10) === from) recordings.push({ ...clip(2, from), start: s(-8e3), end: s(2e4), id: 'x|e|2|sub|late|1|2' });
      const t = Date.parse(`${day(1)}T00:10:00Z`) / 1000, seen = days.includes(day(1)) ? names.flatMap((_, ch) => [{ ch, kind: 'person', start: t + 3, end: t + 8 }, { ch, kind: 'vehicle', start: t + 20, end: t + 25 }]) : [];
      if (T.recorded && from === day(0)) for (const a of T.sent) recordings.push({ ...clip(a.ch, from), start: new Date(a.t * 1000 - 8e3).toISOString(), end: new Date(a.t * 1000 + 2e4).toISOString(), id: `x|e|${a.ch}|sub|sent|1|2`, notes: a.notes });
      return { cameras: names.map((name, ch) => ({ ch, name, oldest: day(30) })), recordings, detections: seen.filter((x) => !one || x.ch === +one), alerts: days.includes(day(0)) ? T.sent : [] };
    },
    fetchWithAuth: async (url) => T.asked.push(url) && new Response(new Blob([px], { type: 'image/gif' })),
  };
  T.alert = (ch, t) => { T.sent.push({ ch, t, view: 'v', picture: `v-${Math.floor(t)}.jpg`, notes: [{ t, text: 'A man is at the door.', why: { view: 'v', kind: 'person', to: ['Me'], alert: 'sent' } }] }); };
  for (const [ch, t] of JSON.parse(new URLSearchParams(location.search).get('sent') || '[]')) T.alert(ch, t);
  const el = document.createElement('camera-card');
  el.setConfig({}); document.body.append(el); el.hass = hass;
  const r = el.shadowRoot;
  T.link = (query) => { history.pushState(null, '', `/${query}`); dispatchEvent(new Event('location-changed')); };
  T.tap = (s) => r.querySelector(s).click();
  T.look = () => ({
    kinds: [...r.querySelectorAll('#kinds .chip')].map((x) => [x.title || x.textContent, x.getAttribute('aria-pressed')]), end: r.querySelector('#more').textContent, today: r.querySelector('#feed section[data-day="0"] .tt')?.innerText || '',
    first: r.querySelector('#feed .row')?.innerText || '', glass: r.querySelectorAll('#feed .sw b svg').length, asked: T.asked, all: [...r.querySelectorAll('#feed .row')].map((x) => x.innerText),
    alone: T.alone, plays: T.plays, query: location.search, title: r.querySelector('#vcam').textContent, from: r.querySelector('#tel').textContent, said: r.querySelector('#toast.show')?.textContent || '',
    on: [...r.querySelectorAll('#feed .row.on')].map((x) => x.dataset.play),
    older: T.older, pictures: [...r.querySelectorAll('#grid img')].filter((i) => i.naturalWidth).length,
    live: r.querySelector('#single').hidden ? '' : r.querySelector('#vcam').textContent,
    days: [...r.querySelectorAll('#feed section')].map((s) => +s.dataset.day), rows: [...new Set([...r.querySelectorAll('#feed .row')].map((x) => x.dataset.play?.split(':')[0]))],
  });
}

const srv = http.createServer((q, r) => {
  const js = q.url === '/card.js';
  r.setHeader('content-type', `text/${js ? 'javascript' : 'html'}; charset=utf-8`);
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
    return { until, release: () => run('T.release()'), link: (q) => run(`T.link(${JSON.stringify(q)})`), run, front: () => new Promise((ok) => { waiting.set(++id, ok); ws.send(JSON.stringify({ id, method: 'Page.bringToFront' })); }) };
  };

  const now = Math.floor(Date.now() / 1000), midnight = now - now % 86400 - 86400; // yesterday's
  const alert = (cam, at) => `?live=camera.${cam}_fluent&at=${at}`;
  const sent = (ch, t) => `&sent=${encodeURIComponent(JSON.stringify([[ch, t]]))}`;
  const weekAgo = new Date(Date.now() - 7 * 864e5).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
  const tabs = []; // one at a time: Chrome refuses connections past 10 at once
  for (const query of ['', '?live=camera.yard_fluent', alert('yard', now - 60),
    alert('yard', midnight + 620), alert('porch', now - 600), alert('yard', midnight + 43200),
    `${alert('barn', now - 20)}${sent(5, now - 20)}&quick`, '?quick', `?x${sent(3, now - 900)}`, '?bugs', '?bugs']) tabs.push(await open(query));
  const [grid, link, fresh, late, unlisted, none, waits, already, never, rare, stuck] = tabs;
  await waits.front();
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
    (async () => { // an alert a minute old, then an older one tapped while the card is open
      let s = await fresh.until((x) => x.live && x.days.length);
      assert.equal(s.title, 'Yard', 'a fresh alert opens live view');
      assert.deepEqual([s.plays, s.query], [[], ''], 'and plays nothing; the link is used up');
      await fresh.link(alert('gate', midnight + 604));
      s = await fresh.until((x) => x.plays.length);
      assert.equal(s.title, 'Gate · Person', 'an older alert tapped later opens its recording, on its own camera');
    })(),
    (async () => { // yesterday's alert, about the second thing seen in its recording
      let s = await late.until((x) => x.plays.length);
      assert.equal(s.title, 'Yard · Vehicle', 'an alert opened late plays its recording, before older recordings arrive');
      assert.deepEqual([s.plays.length, s.from], [1, '0:18'], 'once, from just before the alert');
      assert.deepEqual(s.alone, ['1'], "asking for that camera's day alone");
      await late.release();
      s = await late.until((x) => x.on.length);
      assert.deepEqual(s.on, [`1:${(midnight + 620) * 1000}:vehicle`], 'and its row is marked in the list');
      assert.deepEqual(s.rows, ['1'], "which is that camera's alone");
    })(),
    (async () => { // Home Assistant's list of today can be half an hour old
      const s = await unlisted.until((x) => x.plays.length);
      assert.deepEqual(s.plays, ['x|e|2|sub|late|1|2'], "a recording that isn't listed yet is asked for");
      assert.equal(s.from, '0:06', 'and plays from just before the alert');
    })(),
    (async () => { // nothing was recorded
      const s = await none.until((x) => x.said);
      assert.match(s.said, /No recording/, 'an alert without a recording says so');
      assert.deepEqual([s.title, s.plays], ['Yard', []], 'and shows that camera live');
    })(),
    (async () => { // tapped as it arrives: its recording isn't listed yet
      let s = await waits.until((x) => x.live && x.asked.some((u) => u.includes('alert-picture')));
      assert.equal(s.live, 'Barn', 'a fresh alert opens live view');
      assert.match(s.first, /A man is at the door\.[^]*recording on its way/, "and is in the list, in the alert's words");
      assert.equal(s.glass, 1, 'with an hourglass');
      assert.ok(s.asked.includes(`/api/reolink/alert-picture/v-${now - 20}.jpg`), "and the alert's picture");
      await waits.run("T.tap('#feed .row')");
      s = await waits.until((x) => x.said);
      assert.deepEqual([s.said, s.title, s.plays], ["Its recording isn't ready yet", 'Barn', []], 'tapped too soon, it says so');
      await waits.run('T.recorded = true');
      s = await waits.until((x) => !x.glass);
      assert.ok(!s.all.join().includes('on its way') && s.all.filter((x) => x.includes('A man is at the door.')).length === 1, 'its recording takes its place');
      await waits.run("T.tap('#feed .row')");
      s = await waits.until((x) => x.plays.length);
      assert.deepEqual(s.plays, ['x|e|5|sub|sent|1|2'], 'and plays');
    })(),
    (async () => { // tapped with the dashboard already open, its list from before the alert
      let s = await already.until((x) => x.days.length);
      await new Promise((ok) => setTimeout(ok, 3100));
      const t = Math.floor(Date.now() / 1000) - 15;
      await already.run(`T.alert(1, ${t})`);
      await already.link(alert('yard', t));
      s = await already.until((x) => x.first.includes('on its way'));
      assert.match(s.first, /on its way/, 'the list is brought up to date with the alert');
    })(),
    (async () => { // a quarter of an hour on, still nothing
      const s = await never.until((x) => x.first.includes('no recording'));
      assert.match(s.first, /A man is at the door\.[^]*no recording/, 'an alert that never got a recording stays, and says so');
      assert.equal(s.glass, 0, 'without the hourglass');
    })(),
    (async () => { // a filter nothing matches searches back to the oldest recording
      let s = await rare.until((x) => x.days.length && x.kinds.length > 5);
      assert.deepEqual(s.kinds.slice(-2), [['Rang the doorbell', 'false'], ['Bugs', 'false']], 'three cameras that spot bugs share one button (#82)');
      await rare.run(`T.tap('#kinds [title="Bugs"]')`);
      s = await rare.until((x) => x.end.includes('back to'));
      assert.equal(s.end, `Nothing matching back to ${weekAgo}. Loading…`, 'it says how far back it has looked');
      assert.match(s.today, /Nothing matching yet/, "and doesn't say today had no activity");
      assert.deepEqual(s.kinds.at(-1), ['Bugs', 'true'], 'its button is pressed');
      await rare.release();
      s = await rare.until((x) => x.end.includes('everything'));
      assert.match(s.end, /^That's everything/, 'and says when it has seen it all');
      await rare.run(`T.tap('#kinds [title="Bugs"]')`);
      s = await rare.until((x) => x.rows.length);
      assert.deepEqual([s.kinds[0], s.kinds.at(-1)], [['All', 'true'], ['Bugs', 'false']], 'a second tap lets go of every camera');
    })(),
    (async () => { // ... and says so when it can't
      await stuck.until((x) => x.days.length && x.kinds.length > 5);
      await stuck.run(`T.tap('#kinds [title="Bugs"]')`);
      await stuck.until((x) => x.end.includes('back to'));
      await stuck.run('T.fail()');
      const s = await stuck.until((x) => x.end.includes("Couldn't"));
      assert.equal(s.end, `Nothing matching back to ${weekAgo}. Couldn't load older recordings (timed out). Retrying…`);
    })(),
  ]);
  console.log('opens without waiting, alerts at their moment and in the list, long searches say where they are: ok');
} finally {
  const gone = new Promise((ok) => { chrome.exitCode === null ? chrome.once('exit', ok) : ok(); });
  chrome.kill(); srv.close(); srv.closeAllConnections();
  await gone;
  rmSync(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
}
