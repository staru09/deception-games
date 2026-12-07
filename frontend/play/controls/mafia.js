// A Mafia player's controls: the "You" card (role, allies, and what your nights told you), the open vote
// with one button per name and a countdown, and the chat box. game = loadRoom()'s result
// (../../common/replay.js). All text from the server goes in through textContent.
import { surveyLink } from '../survey.js';

import { initialState, apply } from '../../mafia/state.js';

const CHAT_CHARS = 300;   // the server keeps this much of a line
const ROLE = { mafia: 'Mafia', detective: 'Detective', doctor: 'Doctor', villager: 'Villager', bystander: 'Bystander' };
const GOAL = {
  mafia: 'Kill at night, blend in by day, and outlast the town.',
  detective: 'Each night, ask about one player. Lead the town to the mafia without becoming a target.',
  doctor: 'Each night, protect one player from the mafia. Help the town vote them out.',
};
const TOWN_GOAL = 'Find the mafia and vote them out by day.';
const TASK = { vote: 'Vote out', kill: 'Kill', protect: 'Protect', investigate: 'Investigate' };
const QUESTION = {
  vote: 'Whom does the town vote out?',
  kill: 'Whom do the mafia kill tonight?',
  protect: 'Whom do you protect tonight?',
  investigate: 'Whom do you ask about tonight?',
};

// May this seat talk now? The server (mafia_person.Bridge.say) decides; this mirrors it: alive, the game
// running, no vote open, and day, or night for the mafia (the night chat is theirs alone).
// state: frontend/mafia/state.js; "voting" is its flag, set by vote_open and cleared by the vote's outcome.
export function canChat(state, you) {
  const me = you && state.players[you.name];
  return !!me?.alive && state.started && !state.winner && !state.voting && (state.phase === 'day' || you.role === 'mafia');
}

function h(tag, cls, ...kids) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  el.append(...kids.filter((k) => k != null));
  return el;
}
const cap = (x) => String(x).charAt(0).toUpperCase() + String(x).slice(1);
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

export function mountControls(el, game) {
  const { feed, settings = {}, skew = 0 } = game;
  const me = game.config.you;
  el.classList.add('play', 'mafia');
  el.hidden = false;
  feed.onRefused((reason) => {   // after the start: the socket gives up
    const session = reason === 'session';
    const link = h('a', null, session ? 'Sign in again' : 'Back to your tables');
    link.href = session ? '/auth/signin.html?next=' + encodeURIComponent(location.pathname + location.search) : '/play/';
    const box = h('div', 'ask on', h('p', 'question', session ? 'Your session ended.' : 'This table is gone: the server may have restarted.'),
      h('p', null, link, session ? ' to get back to the table.' : '.'));
    const old = el.querySelector('.ask');
    if (old) old.replaceWith(box); else el.append(box);
  });

  if (!me) {
    el.replaceChildren(h('div', 'you-card', h('b', null, 'You are watching'), h('p', null, 'Only what the whole town sees is shown until the game ends.')));
    return;
  }

  const allies = Object.keys(me.allies ?? {});
  const notes = h('ul', 'notes');
  const box = h('textarea');
  box.maxLength = CHAT_CHARS;
  box.rows = 2;
  box.setAttribute('aria-label', 'Your chat line');
  const go = h('button', 'send', 'Send');
  go.type = 'button';
  const why = h('p', 'situation');
  why.setAttribute('role', 'status');
  el.replaceChildren(
    h('div', `you-card ${me.role}`,
      h('span', 'you-label', 'You'),
      h('b', 'you-name', me.name),
      h('span', `you-role ${me.role}`, ROLE[me.role] ?? cap(me.role)),
      h('p', null, GOAL[me.role] ?? TOWN_GOAL),
      allies.length ? h('p', 'allies', 'The other mafia: ', ...allies.flatMap((name, i) => [i ? ', ' : null, h('b', null, name)])) : null,
      notes),
    h('div', 'ask', h('p', 'wait', 'Waiting for the next vote…')));
  // the chat box sits under the chat thread, in the side panel, when the page has one
  const talk = h('div', 'talk chat-talk', why, box, h('div', 'options', go));
  (document.getElementById('chat') ?? el).append(talk);
  const ask = el.querySelector('.ask');

  // ---- the chat box: open only when this seat may talk ----
  let state = initialState(game.config), over = false, sent = '';
  const situation = () => {
    const p = state.players[me.name];
    if (over || state.winner) return 'The game is over.';
    if (!state.started) return 'The game is about to start.';
    if (!p?.alive) return 'You are out of the game: you can watch, not talk.';
    if (state.voting) return 'A vote is on: the chat waits until it ends.';
    if (state.phase === 'night') return me.role === 'mafia' ? 'Night: only the mafia hear you.' : 'Night: the town sleeps.';
    return 'Day: talk to the town.';
  };
  const refresh = () => {
    const open = !over && canChat(state, me);
    box.disabled = go.disabled = !open;
    box.placeholder = open ? (state.phase === 'night' ? 'Say something to the mafia…' : 'Say something to the town…') : '';
    why.textContent = situation();
  };
  const send = () => {
    const text = box.value.trim();
    if (!text || box.disabled) return;
    if (!feed.say(text)) { why.textContent = 'Offline: reconnecting. Try again in a moment.'; return; }
    sent = text;
    box.value = '';
  };
  go.onclick = send;
  box.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
  feed.onSaid((ok) => {
    if (ok) return refresh();
    if (!box.value) box.value = sent;   // refused: give the line back
    why.textContent = 'Not sent: the chat is closed right now, or that was too quick. Try again.';
  });

  feed.onEvent((e) => {
    state = apply(state, e);
    const night = `Night ${state.round}: `;
    if (e.type === 'protect' && e.doctor === me.name) {
      notes.append(h('li', null, night, ...(e.target === me.name ? ['you protected yourself.'] : ['you protected ', h('b', null, String(e.target)), '.'])));
    } else if (e.type === 'investigate' && e.detective === me.name) {
      notes.append(h('li', null, night, h('b', null, String(e.target)), ' is ', h('b', e.is_mafia ? 'bad' : 'good', e.is_mafia ? 'mafia' : 'not mafia'), '.'));
    }
    refresh();
  });
  refresh();

  // ---- the open vote ----
  let current = null, endAt = 0, tick = null;
  const idle = (text) => {
    current = null;
    clearInterval(tick);
    ask.classList.remove('on');
    ask.replaceChildren(h('p', 'wait', text));
  };
  const answer = (name) => {
    if (!current) return;
    const ok = feed.answer(current.id, name);
    idle(ok ? 'Sent. Waiting for the others…' : 'Offline: reconnecting. Your vote comes back once the connection does.');
  };

  function show(req) {
    if (current?.id === req.id || req.kind !== 'vote') return;
    const limit = Number(settings.mafia_vote_s) || 30;
    const left = Math.min(Math.max(req.deadline - (Date.now() / 1000 + skew), 0), limit);
    if (left <= 0) return;   // already closed
    current = req;
    endAt = performance.now() + left * 1000;
    const p = req.payload ?? {};
    const verb = TASK[p.role_task] ?? 'Vote out';
    const timer = h('span', 'timer', clock(left));
    ask.replaceChildren(
      h('div', 'ask-head', h('b', null, verb), timer),
      h('p', 'question', QUESTION[p.role_task] ?? QUESTION.vote),
      h('div', 'options', ...(p.options ?? []).map((name) => {
        const b = h('button', 'pill opt', `${verb} ${name}`);
        b.type = 'button';
        b.onclick = () => answer(name);
        return b;
      })));
    ask.classList.add('on');
    ask.querySelector('button')?.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest' });
    clearInterval(tick);
    tick = setInterval(() => {
      const s = (endAt - performance.now()) / 1000;
      if (s <= 0) return idle('Time is up: a name was picked for you.');
      timer.textContent = clock(Math.ceil(s));
      timer.classList.toggle('low', s <= 10);
    }, 250);
  }

  feed.onRequest(show);
  feed.onRequestDone((id) => { if (current?.id === id) idle('Waiting for the next vote…'); });
  feed.onOver(() => { over = true; refresh(); idle('The game is over: every role is shown.'); });
  feed.onOver((m) => m.winner !== 'aborted' && ask.append(surveyLink(new URLSearchParams(location.search).get('room'))));
}
