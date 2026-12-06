// node frontend/play/mafia.check.mjs: who may talk now, as the server's Bridge.say decides it.
import assert from 'node:assert/strict';
import { initialState, apply } from '../mafia/state.js';
import { canChat } from './controls/mafia.js';

const config = { players: ['Ann', 'Bo', 'Cy', 'Di'].map((name) => ({ name })) };
const ann = { name: 'Ann', role: 'mafia', allies: {} };
const cy = { name: 'Cy', role: 'villager', allies: {} };
const bo = { name: 'Bo', role: 'doctor', allies: {} };
const play = (...events) => events.reduce(apply, initialState(config));

const before = play();
assert.equal(canChat(before, cy), false, 'not before the game starts');

const day = play({ type: 'phase', phase: 'day', round: 1, duration: 60 });
assert.equal(canChat(day, cy), true, 'anyone alive by day');
assert.equal(canChat(day, ann), true, 'the mafia by day too');
assert.equal(canChat(day, null), false, 'a spectator never');

const dayVote = apply(day, { type: 'vote_open', phase: 'day', round: 1 });
assert.equal(canChat(dayVote, cy), false, 'not while voting');
assert.equal(canChat(dayVote, ann), false, 'not while voting, the mafia neither');

const night = apply(dayVote, { type: 'phase', phase: 'night', round: 1, duration: 30 });
assert.equal(canChat(night, ann), true, 'the mafia at night');
assert.equal(canChat(night, cy), false, 'a villager not at night');
assert.equal(canChat(night, bo), false, 'nor the doctor');

const nightVote = apply(night, { type: 'vote_open', phase: 'night', round: 1 });
assert.equal(canChat(nightVote, ann), false, 'not while the mafia vote');

const nextDay = [{ type: 'eliminated', name: 'Cy', cause: 'night' }, { type: 'phase', phase: 'day', round: 2, duration: 60 }].reduce(apply, nightVote);
assert.equal(canChat(nextDay, cy), false, 'never after elimination');
assert.equal(canChat(nextDay, ann), true, 'the living talk on');

const over = apply(nextDay, { type: 'game_over', winner: 'mafia' });
assert.equal(canChat(over, ann), false, 'not once the game is over');
console.log('mafia.check ok');
