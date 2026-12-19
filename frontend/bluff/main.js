// Bluff viewer entry: loads a game and starts the shared replay (../common/replay.js).
// URL parameters: game=<id>  at=<n>|end  speed=1|4|16  god=0|1   (god = broadcast view: every hand shown)
import { loadGame, loadRoom, startReplay } from '../common/replay.js';
import { mountControls } from '../play/controls/bluff.js';
import { init, apply } from './state.js';
import { render } from './ui.js';

const $ = (id) => document.getElementById(id);

function showEmpty(title, text) {
  $('empty-title').textContent = title;
  $('empty-text').textContent = text;
  $('empty').hidden = false;
}

const game = new URLSearchParams(location.search).has('room') ? await loadRoom() : await loadGame();
if (game.empty === 'signin' || game.empty === 'lobby') {
  // on its way to the sign-in page or the lobby
} else if (game.empty === 'none') showEmpty('No bluff games yet', 'Launch one from the dashboard; it appears here as soon as it starts.');
else if (game.empty && game.message) showEmpty('Table unavailable', game.message);
else if (game.empty) showEmpty('Game not found', `There is no bluff game "${game.id}" on this server.`);
else {
  document.title = `Game ${game.id} · Bluff`;
  $('sub').textContent = `Game ${game.id}`;
  $('app').hidden = false;
  if (game.feed) { $('app').classList.add('room'); mountControls($('play'), game); }
  startReplay({ game, controls: $('controls'), init, apply, render: (s, ctx) => render(s, { ...ctx, you: game.feed?.you ?? null }), godLabel: 'Broadcast view', godDefault: true, feed: game.feed });
}
