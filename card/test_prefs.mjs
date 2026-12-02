// Checks which clips a person's feed settings hide: `node card/test_prefs.mjs`. Costs nothing.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('camera-card.js', import.meta.url), 'utf8');
const helpers = src.slice(src.indexOf('// ---- feed settings'), src.indexOf('class CameraCard'));
const { groupsFor, feedOf, shown, kindsOf } = new Function(`${helpers}; return { groupsFor, feedOf, shown, kindsOf };`)();

const clip = (cam, tags, sched = false) => ({ cam, tags, sched });

// Nothing saved: one group with every camera, showing what the card always showed (plain scheduled tucked away).
let gs = groupsFor(null, [0, 1, 5]);
assert.deepEqual(gs.map((g) => g.cams), [[0, 1, 5]]);
assert.deepEqual(gs[0].push, []); // nothing pushes to a phone until its owner asks
let fd = feedOf(gs);
assert.ok(shown(clip(5, ['vehicle']), fd));
assert.ok(shown(clip(5, []), fd)); // motion only
assert.ok(!shown(clip(5, [], true), fd)); // plain scheduled
assert.ok(shown(clip(5, ['vehicle'], true), fd)); // scheduled, but a car was tagged: counts as a car

// The doorbell in its own group without cars: a passing car goes, a person with traffic in view stays.
const prefs = { groups: [{ name: 'Yard', cams: [1, 9], feed: ['person', 'animal'] }, { name: 'Street', cams: [5], feed: ['person', 'doorbell'] }] };
gs = groupsFor(prefs, [0, 1, 5]);
assert.deepEqual(gs.map((g) => g.cams), [[1, 0], [5]]); // camera 9 is gone; new camera 0 joins the first group
fd = feedOf(gs);
assert.ok(!shown(clip(5, ['vehicle']), fd));
assert.ok(!shown(clip(5, ['vehicle'], true), fd));
assert.ok(shown(clip(5, ['person', 'vehicle']), fd));
assert.ok(shown(clip(5, ['doorbell']), fd));
assert.ok(!shown(clip(0, []), fd)); // motion only, in a group that doesn't want it
assert.ok(shown(clip(7, ['vehicle']), fd)); // a camera no group knows yet: shown rather than lost
assert.deepEqual(kindsOf(clip(1, [], true)), ['sched']);
assert.deepEqual(prefs.groups[0].cams, [1, 9]); // the saved settings aren't changed by reading them

console.log('feed settings: ok');
