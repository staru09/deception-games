// node frontend/play/lobby.check.mjs
import assert from 'node:assert/strict';
import { seatSummary, canStart } from './lobby.js';
import { safeNext } from '../auth/auth.js';

const agent = n => ({ seat_no: n, kind: 'agent', model: 'mock', user_id: null, ready: false });
const person = (n, ready) => ({ seat_no: n, kind: 'person', user_id: 'u' + n, user_name: 'P' + n, ready });
const host = (...seats) => ({ seats_total: seats.length, seats });

// host view: agents count as ready, so 3 agents + 2 ready people of 6
const waiting = host(person(0, true), person(1, true), person(2, false), agent(3), agent(4), agent(5));
assert.equal(seatSummary(waiting), '5 of 6 ready');
assert.equal(canStart(waiting), false);               // a seated person isn't ready
assert.equal(seatSummary(host(person(0, true), agent(1))), '2 of 2 ready');
assert.equal(canStart(host(person(0, true), agent(1))), true);
// an empty person seat has no one to wait for
assert.equal(canStart(host(person(0, true), { seat_no: 1, kind: 'person', user_id: null, ready: false })), true);
// an all-agent table is immediately ready to start
assert.equal(seatSummary(host(agent(0), agent(1), agent(2), agent(3))), '4 of 4 ready');
assert.equal(canStart(host(agent(0), agent(1), agent(2), agent(3))), true);

// non-host view: no seat details
const guest = { id: 'x', game: 'senate', status: 'lobby', seats_total: 6, you: { ready: false }, settings: {} };
assert.equal(seatSummary(guest), '6 seats · waiting for the host');
assert.equal(canStart(guest), false);

// safeNext: same-origin paths only
const O = 'https://arena.example';
for (const bad of ['//evil.com', '/\\evil.com', '/%09/evil.com', '/\t/evil.com', '/\n/evil.com', '/\r/evil.com', 'https://evil.com', 'javascript:alert(1)', '', null, undefined])
  assert.equal(safeNext(bad, O), '/', String(bad));
assert.equal(safeNext('/play/?game=senate', O), '/play/?game=senate');
console.log('lobby.check ok');
