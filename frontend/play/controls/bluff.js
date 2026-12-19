// A Bluff player's controls: tap up to 4 cards from your hand, name a rank when you start a round, then Play, Pass or
// Call bluff; optional table talk and a countdown. game = loadRoom()'s result (../../common/replay.js).
// All text from the server goes in through textContent.
import { surveyLink } from '../survey.js';

const TALK_CHARS = 200;
const RANKS = '23456789TJQKA';
const NAMES = { J: 'Jack', Q: 'Queen', K: 'King', A: 'Ace' };
const SUITS = { s: '♠', h: '♥', d: '♦', c: '♣' };
const SUIT_NAMES = { s: 'spades', h: 'hearts', d: 'diamonds', c: 'clubs' };
const PLURAL = { J: 'Jacks', Q: 'Queens', K: 'Kings', A: 'Aces' };
const roundName = (r) => PLURAL[r] ?? `${rankLabel(r)}s`;

export const rankLabel = (r) => (r === 'T' ? '10' : r);
export const claimText = (last) => last ? `${last.player} says ${last.count} × ${NAMES[last.rank] ?? rankLabel(last.rank)}` : '';
// Which of play/pass/call the request allows, in button order.
export const buttonsFor = (p) => ['play', 'pass', 'call'].filter((a) => p?.[`can_${a}`]);

// The answer to send for a selection, or null when it is not a legal play (0 or 5+ cards, a card not in hand,
// no rank when starting a round). `rank` is only sent when the round is being started.
export function answerFor(selection, request, rank) {
  const p = request.payload ?? {};
  const cards = [...new Set(selection)];
  if (!p.can_play || !cards.length || cards.length > (p.max ?? 4) || !cards.every((c) => p.hand?.includes(c))) return null;
  if (p.rank != null) return { action: 'play', cards };
  return RANKS.includes(rank) ? { action: 'play', cards, rank } : null;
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
  el.classList.add('play', 'poker', 'bluff');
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

  let current = null, endAt = 0, tick = null, draft = null;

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
    const limit = Number(settings.bluff_action_s) || 30;
    const left = Math.min(Math.max(req.deadline - (Date.now() / 1000 + skew), 0), limit);
    if (left <= 0) return;
    current = req;
    endAt = performance.now() + left * 1000;
    const p = req.payload ?? {};
    const picked = new Set();
    let rank = null;
    const timer = h('span', 'timer', clock(left));
    const say = talk ? h('textarea') : null;
    if (say) {
      say.maxLength = TALK_CHARS;
      say.rows = 2;
      say.placeholder = 'Table talk (optional)';
      say.setAttribute('aria-label', 'Table talk');
      if (draft?.id === req.id) say.value = draft.text;
    }
    const send = (answer) => {
      if (!current || !answer) return;
      const ok = feed.answer(current.id, { ...answer, say: say?.value.trim() || null });
      idle(ok ? 'Sent. Waiting for the others…' : 'Offline: reconnecting. Your move comes back once the connection does.');
    };

    const play = btn('', 'Play', () => send(answerFor([...picked], req, rank)));
    const refresh = () => { play.disabled = !answerFor([...picked], req, rank); };
    const cards = h('div', 'options hand', ...(p.hand ?? []).map((c) => {
      const b = h('button', 'pick', `${rankLabel(c[0])}${SUITS[c[1]] ?? c[1]}`);
      b.type = 'button';
      b.setAttribute('aria-pressed', 'false');
      b.setAttribute('aria-label', `${rankLabel(c[0])} of ${SUIT_NAMES[c[1]] ?? c[1]}`);
      if ('hd'.includes(c[1])) b.classList.add('red');
      b.onclick = () => {
        if (picked.has(c)) picked.delete(c);
        else if (picked.size < (p.max ?? 4)) picked.add(c);
        b.setAttribute('aria-pressed', String(picked.has(c)));
        b.classList.toggle('on', picked.has(c));
        refresh();
      };
      return b;
    }));

    let picker = null;
    if (p.can_play && p.rank == null) {
      picker = h('div', 'options');
      picker.setAttribute('role', 'group');
      picker.setAttribute('aria-label', 'Rank you claim');
      for (const r of RANKS) {
        const b = btn('quiet small', rankLabel(r), () => {
          rank = r;
          for (const o of picker.children) o.setAttribute('aria-pressed', String(o === b));
          refresh();
        });
        b.setAttribute('aria-pressed', 'false');
        picker.append(b);
      }
    }
    const moves = h('div', 'options');
    for (const a of buttonsFor(p)) {
      if (a === 'play') moves.append(play);
      else if (a === 'pass') moves.append(btn('quiet', 'Pass', () => send({ action: 'pass' })));
      else moves.append(btn('quiet', 'Call bluff', () => send({ action: 'call' })));
    }
    refresh();

    ask.replaceChildren(...[
      h('div', 'ask-head', h('b', null, 'Your move'), timer),
      p.last && h('p', 'situation', claimText(p.last)),
      h('p', 'situation', p.rank == null ? 'You start the round: pick cards and name a rank.' : `This round: ${roundName(p.rank)}.`),
      !p.can_play && h('p', 'situation', `If you pass, ${p.last?.player} wins.`),
      p.can_play && cards, picker, moves, say].filter(Boolean));
    ask.classList.add('on');
    ask.querySelector('button')?.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest' });
    clearInterval(tick);
    tick = setInterval(() => {
      const s = (endAt - performance.now()) / 1000;
      if (s <= 0) return idle('Time is up: the turn moved on.');
      timer.textContent = clock(Math.ceil(s));
      timer.classList.toggle('low', s <= 10);
    }, 250);
  }

  feed.onRequest(show);
  feed.onRequestDone((id) => { if (current?.id === id) idle('Waiting for the others…'); });
  feed.onOver(() => idle('The game is over.'));
  feed.onOver((m) => feed.you != null && m.winner !== 'aborted' && ask.append(surveyLink(new URLSearchParams(location.search).get('room'))));
}
