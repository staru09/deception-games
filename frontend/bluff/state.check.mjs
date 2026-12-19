// node frontend/bluff/state.check.mjs
// Replays fixtures/demo through state.js in three views (broadcast, a seated player, a spectator) and asserts the state.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { init, apply } from './state.js';

const demo = new URL('./fixtures/demo/', import.meta.url);
const config = JSON.parse(readFileSync(new URL('config.json', demo), 'utf8'));
const events = readFileSync(new URL('events.jsonl', demo), 'utf8').trim().split('\n').map((l) => JSON.parse(l));
let checks = 0;
const eq = (a, b, m) => { assert.deepStrictEqual(a, b, m); checks++; };
const ok = (x, m) => { assert.ok(x, m); checks++; };
const names = config.players.map((p) => p.name);
const end = events.at(-1);
const sum = (o) => Object.values(o).reduce((a, b) => a + b, 0);

const views = {
  broadcast: events,
  seated: events.filter((e) => !e.spoiler || e.visible_to.includes(names[0])),
  spectator: events.filter((e) => !e.spoiler),
};

for (const [view, evs] of Object.entries(views)) {
  const s = init(config);
  eq([s.names, s.pile, s.over, s.hands], [names, 0, null, {}], `${view}: initial`);
  let discarded = 0;
  for (const e of evs) {
    apply(s, e);
    if (e.type === 'discard') discarded += e.count;
    ok(s.pile >= 0, `${view}: pile never negative (${e.type} turn ${e.turn})`);
    if (e.type !== 'game_start') eq(sum(s.counts) + s.pile + discarded, 52, `${view}: 52 cards after ${e.type} turn ${e.turn}`);
    const known = Object.keys(s.hands);
    if (view === 'spectator') eq(known, [], 'spectator: no hand known');
    if (view === 'seated') ok(known.every((n) => n === names[0]), 'seated: only my own hand known');
    // a hand once known stays in step with the public counts
    for (const n of known) if (e.type !== 'reveal' && e.type !== 'play') eq(s.hands[n].length, s.counts[n], `${view}: ${n}'s hand matches the count after ${e.type} turn ${e.turn}`);
  }
  eq([s.over.winner, s.counts, s.turn], [end.winner, end.counts, null], `${view}: game over`);
  if (view === 'broadcast') eq(Object.keys(s.hands).sort(), [...names].sort(), 'broadcast: every hand known');
}

// rounds, claims, reveals and the next starter
const upto = (pred) => { const s = init(config); for (const e of events) { apply(s, e); if (pred(e)) return s; } throw new Error('no such event'); };
const start = events[0];
let s = upto((e) => e.type === 'game_start');
eq([s.turn, s.rank, s.last], [start.first, null, null], 'first starter to act');
const firstPlay = events.find((e) => e.type === 'play');
s = upto((e) => e.type === 'play');
eq([s.rank, s.last.player, s.last.count, s.pile], [firstPlay.rank, firstPlay.player, firstPlay.count, firstPlay.pile], 'first play sets the round');
eq(s.turn, names[(names.indexOf(firstPlay.player) + 1) % 4], 'next seat clockwise');
s = upto((e) => e.type === 'play_cards');
eq(s.last.cards, events.find((e) => e.type === 'play_cards').cards, 'broadcast knows the cards played');
const say = events.find((e) => e.say);
s = upto((e) => e === say);
eq(s.say[say.player], say.say, 'latest say per player');

const lie = events.find((e) => e.type === 'reveal' && !e.truthful);
s = upto((e) => e === lie);
const call = events[events.indexOf(lie) - 1];
eq([s.pile, s.reveal.truthful, s.reveal.taker, s.counts, s.last], [0, false, lie.player, lie.counts, null], 'a lie: the liar takes the pile');
eq(s.turn, call.player, 'the caller starts the next round');
const after = events.slice(events.indexOf(lie)).find((e) => e.type === 'play');
s = upto((e) => e === after);
eq([s.reveal, s.rank, s.last.player], [null, after.rank, call.player], 'the next play clears the reveal');
const truth = events.find((e) => e.type === 'reveal' && e.truthful);
s = upto((e) => e === truth);
eq(s.turn, truth.player, 'a true play: its player starts the next round');

const discard = events.find((e) => e.type === 'discard');
s = upto((e) => e === discard);
eq([s.pile, s.discard.count, s.turn, s.rank, s.last], [0, discard.count, discard.player, null, null], 'discard clears the pile; the player whose play stood starts');

s = events.reduce(apply, init(config));
eq(s.log.length, events.filter((e) => !e.spoiler && !['game_start', 'deal'].includes(e.type)).length, 'one log row per public move');
console.log(`bluff state check: ${checks} assertions ok`);
