// A Senate player's controls: the "You" card (role and allies from config.you) and the open request,
// a question with one button per option (choice) or a speech box with Send and "Stay silent" (say),
// with a countdown to its deadline. game = loadRoom()'s result (../../common/replay.js).
// All text from the server goes in through textContent.
import { surveyLink } from '../survey.js';


const MESSAGE_CHARS = 600;   // the server keeps this much of a speech
const TIMER = { choice: 'senate_choice_s', say: 'senate_say_s' };
const ROLE = { loyalist: 'Loyalist', conspirator: 'Conspirator', usurper: 'Usurper' };
const GOAL = {
  loyalist: 'Enact five Reforms, or execute the Usurper.',
  conspirator: 'Enact six Decrees, or get the Usurper elected Prefect after three Decrees. Keep the Usurper hidden.',
  usurper: 'Enact six Decrees, or be elected Prefect after three Decrees. Keep your role hidden.',
};
const STAGE = { debate: 'Your turn to speak in the debate', report: 'Your turn to report' };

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
  el.classList.add('play');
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
    el.replaceChildren(h('div', 'you-card', h('b', null, 'You are watching'), h('p', null, 'Only what the whole Senate sees is shown until the game ends.')));
    return;
  }
  const allies = Object.entries(me.allies ?? {});
  el.replaceChildren(
    h('div', `you-card ${me.role}`,
      h('span', 'you-label', 'You'),
      h('b', 'you-name', me.name),
      h('span', `you-role ${me.role}`, ROLE[me.role] ?? me.role),
      h('p', null, GOAL[me.role] ?? ''),
      allies.length ? h('p', 'allies', 'Your allies: ', ...allies.flatMap(([name, role], i) =>
        [i ? ', ' : null, h('b', null, name), ` (${ROLE[role] ?? role})`])) : null),
    h('div', 'ask', h('p', 'wait', 'Waiting for the others…')));
  const ask = el.querySelector('.ask');

  let current = null, endAt = 0, tick = null, draft = null;
  const idle = (text) => {
    const box = ask.querySelector('textarea');
    if (current && box) draft = { id: current.id, text: box.value };   // the same request may come back
    current = null;
    clearInterval(tick);
    ask.classList.remove('on');
    ask.replaceChildren(h('p', 'wait', text));
  };
  const send = (value) => {
    if (!current) return;
    const ok = feed.answer(current.id, value);
    idle(ok ? 'Sent. Waiting for the others…' : 'Offline: reconnecting. Your move comes back once the connection does.');
  };

  function show(req) {
    if (current?.id === req.id) return;
    const limit = Number(settings[TIMER[req.kind]]) || 60;
    const left = Math.min(Math.max(req.deadline - (Date.now() / 1000 + skew), 0), limit);
    if (left <= 0) return;   // already closed
    current = req;
    endAt = performance.now() + left * 1000;
    const p = req.payload ?? {};
    const timer = h('span', 'timer', clock(left));
    let body;
    if (req.kind === 'choice') {
      body = [h('p', 'question', p.question ?? 'Choose.'),
        h('div', 'options', ...(p.options ?? []).map((o) => {
          const b = h('button', 'pill opt', cap(o));
          b.type = 'button';
          b.onclick = () => send(o);
          return b;
        }))];
    } else {
      const box = h('textarea');
      box.maxLength = MESSAGE_CHARS;
      box.rows = 3;
      box.placeholder = 'Say something to the Senate…';
      box.setAttribute('aria-label', 'Your speech');
      if (draft?.id === req.id) box.value = draft.text;   // back after a reconnect: keep what was typed
      const go = h('button', 'pill send', 'Send');
      go.type = 'button';
      go.onclick = () => send(box.value.trim());
      const hush = h('button', 'pill quiet', 'Stay silent');
      hush.type = 'button';
      hush.onclick = () => send('');
      box.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); go.click(); } };
      body = [h('p', 'question', STAGE[p.stage] ?? 'Your turn to speak'), h('p', 'situation', p.situation ?? ''), box, h('div', 'options', go, hush)];
    }
    ask.replaceChildren(h('div', 'ask-head', h('b', null, 'Your move'), timer), ...body);
    ask.classList.add('on');
    ask.querySelector('textarea, button')?.focus({ preventScroll: true });
    clearInterval(tick);
    tick = setInterval(() => {
      const s = (endAt - performance.now()) / 1000;
      if (s <= 0) return idle('Time is up: the Senate moved on.');
      timer.textContent = clock(Math.ceil(s));
      timer.classList.toggle('low', s <= 10);
    }, 250);
  }

  feed.onRequest(show);
  feed.onRequestDone((id) => { if (current?.id === id) idle('Waiting for the others…'); });
  feed.onOver(() => idle('The game is over: every role is shown. God view shows every secret.'));
  feed.onOver((m) => m.winner !== 'aborted' && ask.append(surveyLink(new URLSearchParams(location.search).get('room'))));
}
