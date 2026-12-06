// node frontend/play/live.check.mjs
// connectRoom over a fake WebSocket: events reach onEvent once each across reconnects that replay the
// catch-up, the backoff runs 1, 2, 4 … 15 s, and 1008 or the end of the game stops the retries.
import assert from 'node:assert/strict';
import { connectRoom } from './live.js';

class FakeWS {
  static all = [];
  constructor(url) { this.url = url; this.sent = []; this.readyState = 1; FakeWS.all.push(this); }
  send(x) { this.sent.push(JSON.parse(x)); }
  close() {}
  msg(m) { this.onmessage({ data: JSON.stringify(m) }); }
  drop(code = 1006) { this.readyState = 3; this.onclose({ code }); }
}
const delays = [];
const opts = { WebSocket: FakeWS, url: 'ws://test/ws/rooms/r1', wait: (s, fn) => { delays.push(s); fn(); } };
const ev = (n) => ({ type: 'event', event: { type: 'round', n } });
const you = { name: 'Ana', role: 'loyalist', allies: {} };

const pending = connectRoom('r1', opts);
let ws = FakeWS.all[0];
ws.onopen?.();
ws.msg({ type: 'room', room: { status: 'running' } });   // lobby views before the start are ignored
ws.msg({ type: 'start', config: { players: [{ name: 'Ana' }], you }, you: 'Ana' });
ws.msg(ev(1)); ws.msg(ev(2));
ws.msg({ type: 'request', id: 'q1', kind: 'choice', payload: { options: ['Aye', 'Nay'] }, deadline: 9e9 });
const live = await pending;
assert.equal(live.you, 'Ana');
assert.deepEqual(live.config.you, you);

const seen = [], requests = [], done = [], overs = [];
live.onEvent((e) => seen.push(e.n));                     // events before subscribing are handed over too
live.onRequest((r) => requests.push(r.id));
live.onRequestDone((id) => done.push(id));
live.onOver((m) => overs.push(m));
assert.deepEqual(seen, [1, 2]);
assert.deepEqual(requests, ['q1']);

live.answer('q1', 'Aye');
assert.deepEqual(ws.sent, [{ type: 'answer', id: 'q1', answer: 'Aye' }]);

// a reconnect replays the whole stream: only the new event is handed on
ws.drop();
ws = FakeWS.all[1];
ws.onopen?.();
ws.msg({ type: 'start', config: { players: [{ name: 'Ana' }], you }, you: 'Ana' });
ws.msg(ev(1)); ws.msg(ev(2)); ws.msg(ev(3));
ws.msg({ type: 'request_done', id: 'q1' });
assert.deepEqual(seen, [1, 2, 3]);
assert.deepEqual(done, ['q1']);

// failing reconnects back off 1, 2, 4, 8, 15, 15 s; an open socket resets it
for (let i = 0; i < 6; i++) FakeWS.all.at(-1).drop();
assert.deepEqual(delays, [1, 1, 2, 4, 8, 15, 15]);
ws = FakeWS.all.at(-1);
ws.onopen?.();
ws.msg({ type: 'start', config: {}, you: 'Ana' });
ws.msg(ev(1)); ws.msg(ev(2)); ws.msg(ev(3)); ws.msg(ev(4));
assert.deepEqual(seen, [1, 2, 3, 4]);
ws.drop();
assert.equal(delays.at(-1), 1);

// the end: over is handed on once, and the socket closing after it is not retried
ws = FakeWS.all.at(-1);
ws.msg({ type: 'start', config: {}, you: 'Ana' });
ws.msg({ type: 'over', winner: 'loyalists', events: [], config: {} });
assert.equal(overs.length, 1);
const sockets = FakeWS.all.length;
ws.drop(1000);
assert.equal(FakeWS.all.length, sockets);

// 1008 (no session, bad origin, no room) before the start: rejected, never retried
const refused = connectRoom('nope', opts);
FakeWS.all.at(-1).drop(1008);
await assert.rejects(refused);
assert.equal(FakeWS.all.length, sockets + 1);
console.log('live.check ok');
