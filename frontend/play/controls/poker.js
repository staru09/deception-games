// A Poker player's controls: Fold, Check or Call, All-in, a bet/raise slider with half-pot and pot shortcuts,
// optional table talk, and a countdown to the deadline. game = loadRoom()'s result (../../common/replay.js).
// All text from the server goes in through textContent.
import { surveyLink } from '../survey.js';


const TALK_CHARS = 200;

// The slider's stops: low, half pot, pot and high, clamped into [low, high], ascending, no repeats.
export function sliderStops(legal, pot) {
  if (!legal?.raise) return [];
  const [low, high] = legal.raise;
  const clamp = (n) => Math.min(Math.max(Math.round(n), low), high);
  return [...new Set([low, clamp(pot / 2), clamp(pot), high])].sort((a, b) => a - b);
}

function h(tag, cls, ...kids) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  el.append(...kids.filter((k) => k != null));
  return el;
}
const btn = (cls, text, fn) => {
  const b = h('button', `pill ${cls}`, text);
  b.type = 'button';
  b.onclick = fn;
  return b;
};
const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

export function mountControls(el, game) {
  const { feed, settings = {}, skew = 0 } = game;
  const talk = game.config.table_talk !== false;
  el.classList.add('play', 'poker');
  el.hidden = false;
  feed.onRefused((reason) => {
    const session = reason === 'session';
    const link = h('a', null, session ? 'Sign in again' : 'Back to your tables');
    link.href = session ? '/auth/signin.html?next=' + encodeURIComponent(location.pathname + location.search) : '/play/';
    const box = h('div', 'ask on', h('p', 'question', session ? 'Your session ended.' : 'This table is gone: the server may have restarted.'),
      h('p', null, link, session ? ' to get back to the table.' : '.'));
    const old = el.querySelector('.ask');
    if (old) old.replaceWith(box); else el.append(box);
  });

  el.replaceChildren(h('div', 'ask', h('p', 'wait', feed.you == null ? 'You are watching: only what the table sees is shown.' : 'Waiting for the cards…')));
  const ask = el.querySelector('.ask');

  let pot = 0, current = null, endAt = 0, tick = null, draft = null;
  const seats = {};   // name -> { stack, bet (this street) }, from the public events: the move panel shows the opponent's
  feed.onEvent((e) => {
    if (typeof e.pot === 'number') pot = e.pot; else if (e.type === 'hand_start') pot = 0;
    if (e.type === 'hand_start') for (const [name, stack] of Object.entries(e.stacks ?? {})) seats[name] = { stack, bet: 0 };
    else if (e.type === 'street') for (const name in seats) seats[name].bet = 0;
    else if (e.type === 'action' && seats[e.player]) seats[e.player] = { stack: e.stack, bet: e.to };
  });

  const idle = (text) => {
    const box = ask.querySelector('textarea');
    if (current && box) draft = { id: current.id, text: box.value };
    current = null;
    clearInterval(tick);
    ask.classList.remove('on');
    ask.replaceChildren(h('p', 'wait', text));
  };

  function show(req) {
    if (current?.id === req.id) return;
    const limit = Number(settings.poker_action_s) || 30;
    const left = Math.min(Math.max(req.deadline - (Date.now() / 1000 + skew), 0), limit);
    if (left <= 0) return;
    current = req;
    endAt = performance.now() + left * 1000;
    const legal = req.payload?.legal ?? {};
    const opp = Object.keys(seats).find((name) => name !== feed.you);
    const stops = sliderStops(legal, pot);
    const timer = h('span', 'timer', clock(left));
    const say = talk ? h('textarea') : null;
    if (say) {
      say.maxLength = TALK_CHARS;
      say.rows = 2;
      say.placeholder = 'Table talk (optional)';
      say.setAttribute('aria-label', 'Table talk');
      if (draft?.id === req.id) say.value = draft.text;
    }
    const send = (action, to = null) => {
      if (!current) return;
      const ok = feed.answer(current.id, { action, to, say: say?.value.trim() || null });
      idle(ok ? 'Sent. Waiting for the others…' : 'Offline: reconnecting. Your move comes back once the connection does.');
    };

    const moves = h('div', 'options');
    if (legal.to_call) moves.append(btn('quiet', 'Fold', () => send('fold')), btn('', `Call ${legal.to_call_amount}`, () => send('call')));
    else moves.append(btn('', 'Check', () => send('check')));

    let bet = null;
    if (stops.length) {
      const [low, high] = legal.raise;
      const word = legal.word === 'raise' ? 'Raise' : 'Bet';
      const range = h('input');
      Object.assign(range, { type: 'range', min: low, max: high, step: 1, value: low });
      range.setAttribute('aria-label', `${word} to`);
      const num = h('input', 'amount');
      Object.assign(num, { type: 'number', min: low, max: high, step: 1, value: low });
      num.setAttribute('aria-label', `${word} amount`);
      const set = (v) => { v = Math.min(Math.max(Math.round(Number(v)) || low, low), high); range.value = num.value = v; };
      range.oninput = () => set(range.value);
      num.onchange = () => set(num.value);
      const go = btn('send', '', () => send('raise', Number(range.value)));
      const label = () => { go.textContent = `${word} to ${range.value}`; };
      range.addEventListener('input', label);
      num.addEventListener('change', label);
      const shortcuts = h('div', 'options', ...[['Min', low], ['½ pot', Math.round(pot / 2)], ['Pot', pot], ['Max', high]]
        .map(([t, v]) => btn('quiet small', t, () => { set(v); label(); })));
      label();
      bet = h('div', 'bet-box', h('div', 'bet-row', range, num), shortcuts, go);
    }
    moves.append(btn('quiet', 'All-in', () => send('allin')));

    ask.replaceChildren(...[   // replaceChildren would show a null as the text "null"
      h('div', 'ask-head', h('b', null, 'Your move'), timer),
      h('p', 'situation', `Pot ${pot}${req.payload?.street ? ` · ${req.payload.street}` : ''}`),
      opp && h('p', 'situation', `${opp}: stack ${seats[opp].stack}, bet ${seats[opp].bet}`),
      moves, bet, say].filter(Boolean));
    ask.classList.add('on');
    ask.querySelector('button')?.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest' });   // the table is tall: bring the move into view
    clearInterval(tick);
    tick = setInterval(() => {
      const s = (endAt - performance.now()) / 1000;
      if (s <= 0) return idle('Time is up: the hand moved on.');
      timer.textContent = clock(Math.ceil(s));
      timer.classList.toggle('low', s <= 10);
    }, 250);
  }

  feed.onRequest(show);
  feed.onRequestDone((id) => { if (current?.id === id) idle('Waiting for the others…'); });
  feed.onOver(() => idle('The game is over.'));
  feed.onOver((m) => feed.you != null && m.winner !== 'aborted' && ask.append(surveyLink(new URLSearchParams(location.search).get('room'))));
}
