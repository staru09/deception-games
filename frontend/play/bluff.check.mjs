// node frontend/play/bluff.check.mjs: the pure helpers of a person's Bluff controls.
import assert from 'node:assert/strict';
import { answerFor, buttonsFor, rankLabel, claimText } from './controls/bluff.js';

const hand = ['Ks', 'Kd', '2h', 'Td'];
const req = (o = {}) => ({ payload: { hand, rank: 'K', can_call: true, can_pass: true, can_play: true, max: 4, last: null, ...o } });

// answerFor: null for 0 or 5 cards, a card not held, or a missing rank when starting
assert.equal(answerFor([], req()), null);
assert.equal(answerFor(['Ks', 'Kd', '2h', 'Td', '3c'], req({ hand: [...hand, '3c'] })), null);
assert.equal(answerFor(['Qs'], req()), null);
assert.deepStrictEqual(answerFor(['Ks', 'Ks'], req()), { action: 'play', cards: ['Ks'] });   // duplicates dropped
assert.deepStrictEqual(answerFor(['Ks', '2h'], req()), { action: 'play', cards: ['Ks', '2h'] });
assert.equal(answerFor(['Ks'], req({ rank: null })), null);                                 // starting: rank needed
assert.deepStrictEqual(answerFor(['Ks'], req({ rank: null }), 'Q'), { action: 'play', cards: ['Ks'], rank: 'Q' });
assert.deepStrictEqual(answerFor(['Ks'], req(), 'Q'), { action: 'play', cards: ['Ks'] });   // rank only when starting
assert.equal(answerFor(['Ks'], req({ can_play: false })), null);

// buttonsFor follows the can_* flags
assert.deepStrictEqual(buttonsFor(req().payload), ['play', 'pass', 'call']);
assert.deepStrictEqual(buttonsFor(req({ can_play: false, can_call: false }).payload), ['pass']);
assert.deepStrictEqual(buttonsFor(req({ can_pass: false, can_call: false }).payload), ['play']);

assert.equal(rankLabel('T'), '10');
assert.equal(rankLabel('K'), 'K');
assert.equal(claimText({ player: 'Ava', count: 2, rank: 'K' }), 'Ava says 2 × King');
assert.equal(claimText({ player: 'Bo', count: 1, rank: 'T' }), 'Bo says 1 × 10');
assert.equal(claimText(null), '');
console.log('bluff.check ok');
