// node frontend/play/lobby.check.mjs
import assert from 'node:assert/strict';
import { seatSummary, canStart, timeLeft } from './lobby.js';
import { safeNext } from '../auth/auth.js';

const agent = n => ({ seat_no: n, kind: 'agent', model: 'mock', user_id: null });
const person = n => ({ seat_no: n, kind: 'person', user_id: 'u' + n, user_name: 'P' + n });
const open = n => ({ seat_no: n, kind: 'person', user_id: null });
const host = (min, ...seats) => ({ seats_total: seats.length, min_players: min, seats });

// Start now: the game's minimum of players; empty seats don't count and no AI fills them
assert.equal(canStart(host(4, person(0), person(1), person(2), open(3), open(4), open(5))), false);
assert.equal(canStart(host(4, person(0), person(1), person(2), person(3), open(4), open(5))), true);
assert.equal(canStart(host(2, person(0), agent(1))), true);          // an admin's agent seat counts
assert.equal(canStart({ seats_total: 6, min_players: 4 }), false);   // not the host

// the joined count, when the server gives it; else only the table size
assert.equal(seatSummary({ seats_total: 6, joined: 3 }), '3 of 6 joined');
assert.equal(seatSummary({ seats_total: 6 }), '6 seats');

// the countdown
assert.equal(timeLeft(1000, 880), '2:00');
assert.equal(timeLeft(1000, 999.2), '0:01');
assert.equal(timeLeft(1000, 1000), null);
assert.equal(timeLeft(1000, 1005), null);

// safeNext: same-origin paths only
const O = 'https://arena.example';
for (const bad of ['//evil.com', '/\\evil.com', '/%09/evil.com', '/\t/evil.com', '/\n/evil.com', '/\r/evil.com', 'https://evil.com', 'javascript:alert(1)', '', null, undefined])
  assert.equal(safeNext(bad, O), '/', String(bad));
assert.equal(safeNext('/play/?game=senate', O), '/play/?game=senate');
console.log('lobby.check ok');
