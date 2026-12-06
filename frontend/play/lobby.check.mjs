// node frontend/play/lobby.check.mjs
import assert from 'node:assert/strict';
import { seatSummary, canStart } from './lobby.js';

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

// non-host view: no seat details
const guest = { id: 'x', game: 'senate', status: 'lobby', seats_total: 6, you: { ready: false }, settings: {} };
assert.equal(seatSummary(guest), '6 seats · waiting for the host');
assert.equal(canStart(guest), false);
console.log('lobby.check ok');
