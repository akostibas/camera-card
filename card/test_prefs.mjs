// Checks which clips a person's feed settings hide: `node card/test_prefs.mjs`. Costs nothing.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('camera-card.js', import.meta.url), 'utf8');
const helpers = src.slice(src.indexOf('// ---- feed settings'), src.indexOf('class CameraCard'));
const { groupsFor, feedOf, hushOf, hushes, eventChips, withHush, shown, kindsOf, viewsFor, viewOf, offers, EVN, named, boxOf, moments, whyLines, detIndex, near } = new Function(`${helpers}; return { groupsFor, feedOf, hushOf, hushes, eventChips, withHush, shown, kindsOf, viewsFor, viewOf, offers, EVN, named, boxOf, moments, whyLines, detIndex, near };`)();

const clip = (cam, tags, sched = false) => ({ cam, tags, sched });
// The integration's views: the doorbell (5) seen as its step and the street; the yard (1) as one view
const server = [{ key: 'doorbell', ch: 5, name: 'Front door', kinds: ['animal', 'doorbell', 'motion'] },
  { key: 'street', ch: 5, name: 'Street', kinds: ['person', 'vehicle'] },
  { key: 'yard', ch: 1, name: 'Yard', kinds: ['person', 'vehicle', 'animal', 'doorbell', 'motion'] },
  { key: 'gone', ch: 9, name: 'Gone', kinds: ['person'] }];
const vs = viewsFor(server, [0, 1, 5], (ch) => `Cam ${ch}`);
assert.deepEqual(vs.map((v) => [v.key, v.push]), [['cam0', false], ['yard', true], ['doorbell', true], ['street', true]]);
assert.equal(vs[0].name, 'Cam 0'); // a camera with no view in the alert settings: one view, which can't alert
assert.equal(viewOf(vs, 5, 'vehicle').key, 'street');
assert.equal(viewOf(vs, 5, 'sched').key, 'doorbell'); // what no view lists: the camera's first

// Nothing saved: one group with every view, showing what the card always showed (plain scheduled tucked away).
let gs = groupsFor(null, vs);
assert.deepEqual(gs.map((g) => g.views), [['cam0', 'yard', 'doorbell', 'street']]);
assert.deepEqual(gs[0].push, []); // nothing pushes to a phone until its owner asks
assert.deepEqual([gs[0].level, gs[0].ring], ['normal', 'critical']);
// How loud (#59): saved before there was a choice, alerts are ordinary and rings get through anything
const vol = (g) => { const [x] = groupsFor({ groups: [{ name: 'A', views: [], feed: [], ...g }] }, vs); return [x.level, x.ring]; };
assert.deepEqual([vol({}), vol({ level: 'urgent', ring: 'quiet' })], [['normal', 'critical'], ['urgent', 'quiet']]);
let fd = feedOf(gs);
assert.ok(shown(clip(5, ['vehicle']), fd, vs));
assert.ok(shown(clip(5, []), fd, vs)); // motion only
assert.ok(!shown(clip(5, [], true), fd, vs)); // plain scheduled
assert.ok(shown(clip(5, ['vehicle'], true), fd, vs)); // scheduled, but a car was tagged: counts as a car

// The street in a group without cars, the bell in another: a passing car goes, a ring stays.
const prefs = { groups: [{ name: 'Yard', views: ['yard', 'gone'], feed: ['person', 'animal'] },
  { name: 'Street', views: ['street'], feed: ['person'] }, { name: 'Door', views: ['doorbell'], feed: ['doorbell'] }] };
gs = groupsFor(prefs, vs);
assert.deepEqual(gs.map((g) => g.views), [['yard'], ['street'], ['doorbell']]); // 'gone' is gone; cam0 stays out
fd = feedOf(gs);
assert.ok(!shown(clip(5, ['vehicle']), fd, vs));
assert.ok(shown(clip(5, ['person', 'vehicle']), fd, vs));
assert.ok(shown(clip(5, ['doorbell']), fd, vs));
assert.ok(!shown(clip(5, []), fd, vs)); // motion: the door view's, which doesn't want it
assert.ok(!shown(clip(0, []), fd, vs)); // a view in no group: nothing shows
assert.ok(shown(clip(7, ['vehicle']), fd, vs)); // a camera no view knows yet: shown rather than lost
assert.deepEqual(kindsOf(clip(1, [], true)), ['sched']);
assert.deepEqual(prefs.groups[0].views, ['yard', 'gone']); // the saved settings aren't changed by reading them

// One view in two groups: the feed shows what either group shows.
gs = groupsFor({ groups: [{ name: 'Cars', views: ['street'], feed: ['vehicle'] }, { name: 'People', views: ['street', 'yard'], feed: ['person'] }] }, vs);
fd = feedOf(gs);
assert.ok(shown(clip(5, ['vehicle']), fd, vs) && shown(clip(5, ['person']), fd, vs));
assert.ok(!shown(clip(1, ['vehicle']), fd, vs));

// COMPAT: groups of cameras, saved before views: each takes its cameras' views, keeping its ticks
const old = { groups: [{ name: 'Yard', cams: [1, 9], feed: ['person'], push: ['person'] }, { name: 'Street', cams: [5], feed: ['doorbell'], push: ['doorbell'] }] };
gs = groupsFor(old, vs);
assert.deepEqual(gs.map((g) => [g.views, g.push]), [[['yard'], ['person']], [['doorbell', 'street'], ['doorbell']]]);

// A box's own events (#47): its rows, and the clips they marked belong to it, not to the camera's people
const box = viewsFor([...server, { key: 'mailbox', ch: 5, name: 'Mail', kinds: ['person'], box: [0, 0, 1, 1],
  events: [{ id: 'mailbox.near', name: 'Someone at the mailbox', ask: null }, { id: 'mailbox.opened', name: 'Mailbox opened', ask: 'Hand?' }] }], [5], () => '');
const mail = box.find((v) => v.key === 'mailbox');
assert.deepEqual(offers(mail), ['mailbox.near', 'mailbox.opened']);
assert.equal(EVN.get('mailbox.opened'), 'Mailbox opened');
assert.equal(viewOf(box, 5, 'person').key, 'street', "a person is still the street's");
assert.equal(viewOf(box, 5, 'mailbox.opened').key, 'mailbox');
fd = feedOf(groupsFor({ groups: [{ name: 'Mail', views: ['mailbox'], feed: ['mailbox.opened'] }, { name: 'Street', views: ['street', 'doorbell'], feed: [] }] }, box));
assert.ok(!shown({ ...clip(5, ['person']), events: [] }, fd, box), 'a passer-by: hidden');
assert.ok(shown({ ...clip(5, ['person']), events: ['mailbox.opened'] }, fd, box), 'the mailbox opened: shown under Mail');
assert.ok(!shown({ ...clip(5, ['person']), events: ['mailbox.near'] }, fd, box), "someone near it: not picked, so hidden");
// Shown for a box's event: named and worded as it, not as the camera's own view's sidewalk clip
const both = { ...clip(5, ['person']), events: ['mailbox.near', 'mailbox.opened'], said: ['1 person: walking by.'] };
const bx = boxOf(both, fd, box);
assert.equal(bx.view.key, 'mailbox');
assert.deepEqual(bx.events, ['mailbox.opened'], 'only the events this feed picks');
assert.equal(boxOf({ ...both, events: ['mailbox.near'] }, fd, box), null, "otherwise the camera's own view's");

// Filtering by a box's event (#44) names the clip as it, whether or not the feed picks it
assert.deepEqual(boxOf(both, fd, box, new Set(['mailbox.near'])).events, ['mailbox.near']);
assert.equal(boxOf(both, fd, box, new Set(['person'])), null, "filtering by people: the camera's own view's");

// A row per moment (#48): a 5-minute backyard recording with a bird at the feeder, then one at the bath
const S0 = 1_000_000;
const rec = { cam: 1, start: S0, end: S0 + 300e3, tags: ['animal', 'person'], key: '1:x', notes: [
  { t: S0 + 20e3, event: 'yard.feeder' }, { t: S0 + 21e3, text: 'A bird at the feeder.' }, { t: S0 + 200e3, event: 'yard.bath' }] };
const det = (ch, kind, a, b) => ({ ch, kind, start: S0 + a * 1e3, end: S0 + b * 1e3 });
const dets = [det(1, 'animal', 20, 25), det(1, 'animal', 50, 60), det(5, 'person', 100, 110),
  det(1, 'animal', 200, 230), det(1, 'animal', -400, -300)];
const ms = moments(rec, dets);
assert.deepEqual(ms.map((m) => (m.at - S0) / 1e3), [20, 200], 'within 45s of the last: the same moment; other cameras and recordings: not');
assert.deepEqual(ms[0].tags, ['animal']);
assert.deepEqual([ms[0].events, ms[0].said, ms[1].events], [['yard.feeder'], ['A bird at the feeder.'], ['yard.bath']]);
// An event the settings no longer have isn't shown by its id
assert.deepEqual(named({ tags: ['person'], events: ['mailbox.gone', 'mailbox.opened'] }), { tags: ['person'], events: ['mailbox.opened'] });
// A street: cars every few seconds chain into one moment, and a person at the mailbox is still their own
const st = moments({ ...rec, notes: [{ t: S0 + 160e3, event: 'mailbox.near' }] },
  [det(1, 'vehicle', 5, 15), det(1, 'vehicle', 40, 50), det(1, 'vehicle', 80, 90), det(1, 'person', 160, 170), det(1, 'vehicle', 120, 200)]);
assert.deepEqual(st.map((m) => [(m.at - S0) / 1e3, m.tags[0], m.events]), [[5, 'vehicle', []], [160, 'person', ['mailbox.near']]]);
assert.ok(ms.every((m) => m.split && m.start === S0 && m.end === rec.end), 'each plays the whole recording');
assert.notEqual(ms[0].key, ms[1].key);
const plain = moments(rec, []);
assert.deepEqual([plain.length, plain[0].at, plain[0].key, plain[0].split], [1, S0, '1:x', undefined], 'no detections kept: one row, as before');
assert.equal(moments(rec, [det(1, 'person', -5, 30)])[0].at, S0, 'already going when the recording began: from its start');

// A why goes to its own kind's moment, even when another kind's began later (#24)
const mixed = moments({ ...rec, notes: [{ t: S0 + 162e3, why: { view: 'street', kind: 'vehicle', alert: 'nobody', look: 'none' } },
  { t: S0 + 161e3, text: 'A man.', why: { view: 'street', kind: 'person', alert: 'nobody', look: 'caption' } }] },
[det(1, 'vehicle', 120, 200), det(1, 'person', 160, 170)]);
assert.deepEqual(mixed.map((m) => [m.tags[0], m.notes.map((n) => n.why.kind)]), [['vehicle', ['vehicle']], ['person', ['person']]]);

// Why (#24): per view, plain lines, each said once however many detections the moment holds
const gate = [{ key: 'gate', ch: 3, name: 'Gate & Shed', kinds: ['person'] }, ...box];
const quiet = { view: 'gate', kind: 'person', alert: 'hours', look: 'none' };
let why = whyLines([{ t: 1, why: quiet }, { t: 2, why: quiet }, { t: 3, text: 'A man.' }], [], gate);
assert.deepEqual(why.map((g) => [g.view, g.lines.length]), [['Gate & Shed', 2]]);
assert.match(why[0].lines[0], /no one gets person alerts from Gate & Shed at this day and time/);
assert.match(why[0].lines[1], /^Not described/);
why = whyLines([{ why: { view: 'gate', kind: 'person', alert: 'sent', to: ['Alexi'], look: 'cooldown' } },
  { why: { view: 'mailbox', kind: 'person', box: 'changed', asked: 'asked', checked: ['mailbox.opened'], to: [] } }], ['mailbox.near'], gate);
assert.deepEqual(why.map((g) => g.view), ['Gate & Shed', 'Mail']);
assert.equal(why[0].lines[0], 'Alerted Alexi');
assert.match(why[0].lines[1], /cooldown/);
assert.ok(why[1].lines.some((l) => l.startsWith('Saw: ')), why[1].lines);
assert.deepEqual(whyLines([{ t: 1, text: 'no why' }], [], gate), []);
why = whyLines([{ why: { ...quiet, look: 'no_footage' } }, { why: { ...quiet, look: 'caption' } }, { why: quiet }], [], gate);
assert.equal(why[0].lines.filter((l) => /described/i.test(l)).length, 1, 'one describing line');
assert.match(why[0].lines[1], /^Described by AI for the feed/);

// Silenced kinds (bugs): one checkbox per group for every view's, and a sure bug drops out of the feed
const bugs = viewsFor([{ key: 'garage', ch: 0, name: 'Garage', kinds: ['animal'], events: [{ id: 'garage.rat', name: 'Rat', from: 'animal' },
  { id: 'garage.bug', name: 'Bugs', from: 'animal', silence: true, emoji: '🐛' }] },
{ key: 'crawl', ch: 2, name: 'Crawl', kinds: ['animal'], events: [{ id: 'crawl.bug', name: 'Bugs', from: 'animal', silence: true }] }], [0, 2]);
assert.deepEqual(offers(bugs[0]), ['animal', 'garage.rat'], 'bugs are silenced, never picked');
const bugGroup = { name: 'G', views: ['garage', 'crawl'], feed: ['animal'], push: [], silence: ['garage.bug'] };
assert.deepEqual(hushes(bugGroup, bugs), [{ name: 'Bugs', emoji: '🐛', ids: ['garage.bug', 'crawl.bug'], on: true }]);
assert.deepEqual(withHush(bugGroup, bugs).silence, ['garage.bug', 'crawl.bug'], 'a view added later is silenced too');
// Filter buttons (#82): one per kind however many views share it, and what people only silence comes last
assert.deepEqual(eventChips([...bugs, ...box]).map((c) => [c.name, c.ids, c.icon]), [['Rat', ['garage.rat'], 'garage.rat'],
  ['Someone at the mailbox', ['mailbox.near'], 'mailbox.near'], ['Mailbox opened', ['mailbox.opened'], 'mailbox.opened'], ['Bugs', ['garage.bug', 'crawl.bug'], 'garage.bug']]);
const bugClip = { cam: 0, tags: ['animal'], events: ['garage.bug'] }, ratClip = { cam: 0, tags: ['animal'], events: ['garage.rat'] };
let hg = groupsFor({ groups: [withHush(bugGroup, bugs)] }, bugs);
assert.ok(!shown(bugClip, feedOf(hg), bugs, hushOf(hg)) && shown(ratClip, feedOf(hg), bugs, hushOf(hg)));
hg = groupsFor({ groups: [withHush(bugGroup, bugs), { name: 'H', views: ['garage'], feed: ['animal'] }] }, bugs);
assert.ok(shown(bugClip, feedOf(hg), bugs, hushOf(hg)), 'another group with the garage still shows its bugs');
why = whyLines([{ why: { view: 'garage', kind: 'animal', alert: 'silenced', silenced: ['garage.bug'], look: 'described' } }], ['garage.bug'], bugs);
assert.match(why[0].lines[0], /^Not alerted: AI saw bugs, which everyone who gets these silences/);

// False alarms (#78): silenced in every group, saved before or not, until someone unticks it
assert.deepEqual(groupsFor({ groups: [bugGroup, { ...bugGroup, false_alarms: true }] }, bugs).map((g) => withHush(g, bugs).false_alarms), [undefined, true]);
assert.ok(!groupsFor(null, bugs)[0].false_alarms);
why = whyLines([{ why: { view: 'garage', kind: 'animal', alert: 'nothing', look: 'described' } }], [], bugs);
assert.match(why[0].lines[0], /^Not alerted: AI is sure nothing was there/);

// Looking up only the detections near a recording (#75) finds the same moments as checking them all.
let seed = 7;
const rnd = (n) => (seed = (seed * 48271) % 2147483647) % n;
const many = Array.from({ length: 1500 }, (_, i) => { const start = rnd(9e6); return { ch: rnd(3), kind: ['person', 'vehicle', 'animal'][rnd(3)], start, end: start + (i % 100 ? rnd(6e4) : 3e6) }; });
const idx = detIndex(many), inOrder = [...many].sort((a, b) => a.start - b.start);
let looked = 0;
for (let i = 0; i < 400; i++) {
  const start = rnd(9e6), e = { cam: rnd(4), start, end: start + rnd(3e5), tags: [], events: [], said: [], notes: [] }, some = near(idx, e);
  looked += some.length;
  assert.deepEqual(moments(e, some), moments(e, inOrder));
}
assert.ok(looked < 400 * many.length / 5, 'looks at a small part of them');
// ends and starts that only touch the recording don't count
assert.deepEqual(near(detIndex([{ ch: 1, start: 0, end: 10 }, { ch: 1, start: 20, end: 30 }]), { cam: 1, start: 10, end: 20 }), []);

console.log('feed settings: ok');
