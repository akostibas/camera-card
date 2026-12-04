// Checks which clips a person's feed settings hide: `node card/test_prefs.mjs`. Costs nothing.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('camera-card.js', import.meta.url), 'utf8');
const helpers = src.slice(src.indexOf('// ---- feed settings'), src.indexOf('class CameraCard'));
const { groupsFor, feedOf, shown, kindsOf, viewsFor, viewOf, offers, EVN, boxOf } = new Function(`${helpers}; return { groupsFor, feedOf, shown, kindsOf, viewsFor, viewOf, offers, EVN, boxOf };`)();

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

console.log('feed settings: ok');
