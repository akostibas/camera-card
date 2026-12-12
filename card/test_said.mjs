// Checks how a clip's alert sentences are joined: `node card/test_said.mjs`. Costs nothing.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = readFileSync(new URL('camera-card.js', import.meta.url), 'utf8');
const line = src.split('\n').find((l) => l.startsWith('const unsaid = '));
const unsaid = new Function(`${line}; return unsaid;`)();

assert.equal(unsaid(['A woman is walking through the yard. There is a cat.', 'There is a cat.']),
  'A woman is walking through the yard. There is a cat.');
assert.equal(unsaid(['A man is taking out the trash.', 'Person detected.']), 'A man is taking out the trash. Person detected.');
assert.equal(unsaid(['1 person: walking by.']), '1 person: walking by.');
assert.equal(unsaid([]), '');
