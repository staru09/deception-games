// Draws the Bluff table, table talk and move log from the reducer's state.
// Names only (never model names). The table is rebuilt on each render: the state is tiny.
// South is the viewer when seated (ctx.you), else the first seat; then clockwise West, North, East.

const $ = (id) => document.getElementById(id);
const SUITS = { s: '♠', h: '♥', d: '♦', c: '♣' };
const SUIT_NAMES = { s: 'spades', h: 'hearts', d: 'diamonds', c: 'clubs' };
const RANK = (r) => (r === 'T' ? '10' : r);
const RANK_NAME = (r) => ({ A: 'Ace', K: 'King', Q: 'Queen', J: 'Jack', T: '10' }[r] ?? r);
const ORDER = '23456789TJQKA';
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const SIDES = ['s', 'w', 'n', 'e'];
const FAN = 8;   // card backs drawn for a hidden hand; the count says the rest

const card = (c, cls = '') => c
  ? `<span class="card ${'hd'.includes(c[1]) ? 'red' : ''} ${cls}" aria-label="${RANK(c[0])} of ${SUIT_NAMES[c[1]]}"><b>${RANK(c[0])}</b><i>${SUITS[c[1]]}</i></span>`
  : `<span class="card back ${cls}" aria-hidden="true"></span>`;
const sorted = (cards) => [...cards].sort((a, b) => ORDER.indexOf(a[0]) - ORDER.indexOf(b[0]) || a[1].localeCompare(b[1]));
const claim = (n, r) => `${n} × <b>${RANK_NAME(r)}</b>`;

function seat(s, name, side, you) {
  const known = s.hands[name], n = s.counts[name];
  const won = s.over?.winner === name;
  const cards = known
    ? sorted(known).map((c) => card(c, side === 's' ? '' : 'mini')).join('')
    : Array.from({ length: Math.min(n, FAN) }, () => card(null, 'mini')).join('');
  return `<div class="seat ${side} ${s.turn === name ? 'turn' : ''} ${won ? 'won' : ''}">
    <div class="who"><b>${esc(name)}</b>${name === you ? ' <small>(you)</small>' : ''}
      <span class="count" title="Cards in hand" aria-label="${n} cards">${n}</span></div>
    <div class="fan ${known ? 'open' : ''}" aria-label="${known ? `${esc(name)}'s hand` : `${n} cards face down`}">${cards}</div>
    ${s.say[name] ? `<div class="say">${esc(s.say[name])}</div>` : ''}
  </div>`;
}

function center(s, fresh) {
  const layers = Math.min(Math.ceil(s.pile / 2), 14);
  const pile = `<div class="pile" style="--h:${layers}" aria-label="Pile: ${s.pile} cards">${
    Array.from({ length: layers }, (_, i) => `<span class="card back" style="--i:${i}"></span>`).join('')}</div>
    <div class="pile-n">${s.pile ? `${s.pile} card${s.pile === 1 ? '' : 's'}` : 'No pile'}</div>`;
  let news = '';
  if (s.over) {
    news = `<div class="over">${s.over.winner === 'draw' ? 'A draw' : `${esc(s.over.winner)} wins`}
      <small>${s.over.reason === 'emptied_hand' ? 'emptied their hand' : `turn limit (${s.over.turns})`}</small></div>`;
  }
  if (s.reveal) {
    const r = s.reveal;
    news = `<div class="reveal ${r.truthful ? 'true' : 'lie'} ${fresh.has('reveal') ? 'fresh' : ''}">
      <div class="shown">${r.cards.map((c) => card(c, 'flip')).join('')}</div>
      <div class="verdict">${r.truthful ? 'True' : 'A lie'}: claimed ${claim(r.cards.length, r.rank)}</div>
      <div class="took">${esc(r.taker)} takes ${r.taken} card${r.taken === 1 ? '' : 's'}</div></div>` + news;
  } else if (s.discard) {
    news = `<div class="note">${esc(s.discard.player)}'s play stood: ${s.discard.count} cards set aside</div>` + news;
  } else if (s.last) {
    const l = s.last, lie = l.cards?.some((c) => c[0] !== l.rank);
    news = `<div class="claim"><b>${esc(l.player)}</b>: ${claim(l.count, l.rank)}</div>${
      l.cards ? `<div class="truth ${lie ? 'lie' : 'true'}" title="${lie ? 'A lie' : 'True'}">${l.cards.map((c) => card(c, 'mini')).join('')}</div>` : ''}` + news;
  }
  return `<div class="center">
    ${s.rank ? `<div class="rank">Round of <b>${RANK_NAME(s.rank)}</b></div>` : s.over ? '' : '<div class="rank muted-on-felt">New round</div>'}
    ${pile}${news}</div>`;
}

function entry(e) {
  const who = `<b>${esc(e.player)}</b>`;
  switch (e.kind) {
    case 'play': return `<div class="row ${e.new_round ? 'round' : ''}">${who} ${e.new_round ? 'opens with' : 'plays'} ${claim(e.count, e.rank)}</div>`;
    case 'pass': return `<div class="row note">${who} passes</div>`;
    case 'call': return `<div class="row">${who} calls bluff on <b>${esc(e.target)}</b></div>`;
    case 'reveal': return `<div class="row ${e.truthful ? 'up' : 'down'}">${e.cards.map((c) => card(c, 'mini')).join('')}
      ${e.truthful ? 'true' : 'a lie'}: <b>${esc(e.taker)}</b> takes ${e.taken}</div>`;
    case 'discard': return `<div class="row note">${e.count} cards set aside</div>`;
    case 'over': return `<div class="row result">${e.winner === 'draw' ? 'A draw' : `${esc(e.winner)} wins`}</div>`;
  }
  return '';
}
const talk = (e) => (e.say ? `<div class="row"><b>${esc(e.player)}</b> <span class="bubble">${esc(e.say)}</span></div>` : '');

// Appends the log rows not yet drawn; a seek (a new log array, or a shorter one) starts over.
const shown = new Map();
function append(el, list, fmt) {
  const was = shown.get(el);
  if (!was || was.list !== list || list.length < was.n) { el.innerHTML = ''; shown.set(el, { list, n: 0 }); }
  const st = shown.get(el);
  if (list.length > st.n) {
    const stick = el.scrollTop + el.clientHeight >= el.scrollHeight - 8;
    el.insertAdjacentHTML('beforeend', list.slice(st.n).map(fmt).join(''));
    st.n = list.length;
    if (stick) el.scrollTop = el.scrollHeight;
  }
}

export function render(s, ctx) {
  const you = s.names.includes(ctx.you) ? ctx.you : null;
  const k = s.names.indexOf(you ?? s.names[0]);
  const fresh = new Set(ctx.fired.map((e) => e.type));
  $('felt').setAttribute('role', 'group');
  $('felt').innerHTML = SIDES.map((side, i) => seat(s, s.names[(k + i) % 4], side, you)).join('') + center(s, fresh);
  append($('log'), s.log, entry);
  append($('talk'), s.log, talk);
  const turn = s.log.at(-1)?.turn ?? s.over?.turns;
  $('sub').textContent = `Game ${ctx.id}${turn ? ` · turn ${turn}` : ''}`;
}
