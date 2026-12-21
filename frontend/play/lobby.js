// The lobby pages (index.html lists rooms, room.html is one lobby). The two exports are pure, for lobby.check.mjs.
import { api, me, topbar } from '../auth/auth.js';

// "3 of 6 ready" for the host (agents are always ready); everyone else only knows the table size.
export function seatSummary(view) {
  if (!view.seats) return `${view.seats_total} seats · waiting for the host`;
  const ready = view.seats.filter((s) => s.kind === 'agent' || s.ready).length;
  return `${ready} of ${view.seats.length} ready`;
}

// Only the host's view lists seats; Start needs every seated person ready.
export const canStart = (view) => !!view.seats && view.seats.every((s) => !s.user_id || s.ready);

if (typeof document !== 'undefined') page();

const GAMES = {
  senate: { title: 'Secret Hitler', min: 5, max: 10, color: 'green', tag: 'Pass laws in the open. Unmask the traitor.' },
  poker: { title: 'Poker', min: 2, max: 2, color: 'blue', tag: 'Read the table. Raise the stakes. Never blink.' },
  mafia: { title: 'Mafia', min: 4, max: 10, color: 'red', tag: 'Lie by night. Survive the vote by day.' },
  misinformation: { title: 'Blood on the Clocktower', min: 4, max: 10, color: 'yellow', tag: 'Every whisper hides a trap. Trust no claim.' },
  bluff: { title: 'Bluff', min: 4, max: 4, color: 'purple', tag: 'Play it straight — or call their lie.' },
};
const SETTINGS = {   // [key, label] per game
  senate: [['senate_choice_s', 'Choice timer (s)'], ['senate_say_s', 'Speech timer (s)'], ['discussion_rounds', 'Discussion rounds']],
  poker: [['poker_action_s', 'Action timer (s)'], ['hands', 'Hands']],
  mafia: [['mafia_vote_s', 'Vote timer (s)'], ['day_minutes', 'Day (minutes)'], ['night_minutes', 'Night (minutes)']],
};
SETTINGS.misinformation = SETTINGS.mafia;
SETTINGS.bluff = [['bluff_action_s', 'Turn timer (s)']];
const ROLES = { senate: ['loyalist', 'conspirator', 'usurper'] };   // admin hosts may fix a seat's role

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) el[k] = v; else if (v === true) el.setAttribute(k, ''); else if (v !== false && v != null) el.setAttribute(k, v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}
const $ = (id) => document.getElementById(id);
const say = (text, bad) => { $('status').textContent = text || ''; $('status').className = 'status' + (bad ? ' bad' : ''); };
const guarded = (fn) => async (...a) => { try { say(''); await fn(...a); } catch (e) { say(e.message, true); } };

async function page() {
  const user = await me();
  const here = location.pathname + location.search;
  if (!user) { location.replace('/auth/signin.html?next=' + encodeURIComponent(here)); return; }
  if (!user.access) {   // on the waitlist: nothing to play yet
    if (!$('waiting')) { location.replace('/play/'); return; }
    topbar($('top'), user);
    for (const id of ['games', 'tables', 'key-box']) $(id).hidden = true;
    $('waiting').hidden = false;
    return;
  }
  if (!user.consented) { location.replace('/play/consent.html?next=' + encodeURIComponent(here)); return; }
  topbar($('top'), user);
  await (document.body.dataset.page === 'room' ? roomPage(user) : listPage());
}

// ---- /play/?game=<key>: my rooms, New room, and invite links

async function listPage() {
  const params = new URLSearchParams(location.search);
  const invite = params.get('invite');
  if (invite) {
    try { location.replace(`/play/room.html?id=${(await api('/api/join', { method: 'POST', body: { invite } })).room}`); return; }
    catch (e) { say(e.message, true); }
  }
  const game = Object.hasOwn(GAMES, params.get('game')) ? params.get('game') : 'senate';
  $('title').textContent = `Play ${GAMES[game].title}`;
  if ($('subtitle')) $('subtitle').textContent = GAMES[game].tag ?? '';
  $('games').replaceChildren(...Object.entries(GAMES).map(([key, g]) =>
    h('a', { class: 'chip' + (key === game ? ' on' : ''), href: `?game=${key}` }, g.title)));
  $('new').onclick = guarded(async () => {
    const room = await api('/api/rooms', { method: 'POST', body: { game } });
    location.href = `/play/room.html?id=${room.id}`;
  });
  const rooms = (await api('/api/rooms')).filter((r) => r.game === game && ['lobby', 'running'].includes(r.status));
  $('rooms').replaceChildren(...rooms.map((r) => h('a', { class: `room-card ${GAMES[game].color}`, href: roomHref(r) },
    h('b', {}, r.status === 'running' ? 'Game in progress' : 'Waiting in the lobby'),
    h('span', {}, `${r.seats_total} seats`),
    h('span', { class: 'go' }, r.status === 'running' ? 'Rejoin →' : 'Open →'))));
  $('empty').hidden = rooms.length > 0;
  keyPanel();
}

// The host's own OpenRouter key: checked by the server with OpenRouter, shown back only as its last 4 characters.
async function keyPanel() {
  const status = (text, bad) => { $('key-status').textContent = text || ''; $('key-status').className = 'status' + (bad ? ' bad' : ''); };
  const show = (k) => {
    $('key-forget').hidden = !k.set;
    $('key').placeholder = k.set ? `Saved key ${k.hint} · paste a new one to replace it` : 'sk-or-v1-…';
    const credit = k.remaining != null ? ` · $${Number(k.remaining).toFixed(2)} credit left` : k.limit === null && k.usage != null ? ` · $${Number(k.usage).toFixed(2)} used, no limit` : '';
    status(k.set ? `Your AI players run on your key ${k.hint}${credit}.` : 'No key saved: only mock AI players for now.');
  };
  show(await api('/api/key').catch(() => ({ set: false })));
  $('key-form').onsubmit = async (e) => {
    e.preventDefault();
    try { status('Checking the key with OpenRouter…'); show(await api('/api/key', { method: 'POST', body: { key: $('key').value.trim() } })); $('key').value = ''; }
    catch (err) { status(err.message, true); }
  };
  $('key-forget').onclick = async () => {
    try { show(await api('/api/key', { method: 'POST', body: { key: '' } })); } catch (err) { status(err.message, true); }
  };
}

const roomHref = (r) => r.status === 'running' ? `/${r.game}/?room=${r.id}` : `/play/room.html?id=${r.id}`;

// ---- /play/room.html?id=<id>: one lobby

async function roomPage(user) {
  const id = new URLSearchParams(location.search).get('id');
  let shown = '', models = [];
  models = await api('/api/models').catch(() => []);
  // with their own key a host may seat any OpenRouter model: a text box that suggests them all
  const ownKey = (await api('/api/key').catch(() => ({}))).set;
  if (ownKey) {
    const ids = await api('/api/key/models').catch(() => []);
    document.body.append(h('datalist', { id: 'or-models' }, [...new Set([...models.map((m) => m.id), ...ids])].map((id) => h('option', { value: id }))));
  }
  const send = guarded(async (path, method, body) => {
    try { render(await api(`/api/rooms/${id}${path}`, { method, body })); }
    catch (e) { const view = shown && JSON.parse(shown); shown = ''; if (view) render(view); throw e; }   // undo what the form shows
  });

  function render(view) {
    if (view.status === 'running' && view.you) { location.href = roomHref(view); return; }   // a player: to the table
    const key = JSON.stringify(view);
    if (key === shown) return;
    shown = key;
    const g = GAMES[view.game] ?? { title: view.game, color: 'blue' };
    $('title').textContent = `${g.title} table`;
    const lobby = view.status === 'lobby', running = view.status === 'running';
    $('summary').textContent = lobby ? seatSummary(view) : running ? 'The game is under way.' : `This room is ${view.status}.`;
    $('table').replaceChildren(...(lobby && view.seats ? hostSeats(view, g)
      : [h('p', { class: 'muted' }, running ? 'Watch it live: you see what every player sees.' : lobby ? 'The host is setting up the table.' : 'The table is closed.')]));
    $('watch').hidden = !running;   // signed-in users only: this page sends everyone else to sign in
    $('watch').href = `/${view.game}/?room=${encodeURIComponent(id)}&watch=1`;
    $('host').hidden = !(lobby && view.seats);
    if (lobby && view.seats) hostPanel(view);
    $('ready').hidden = !(lobby && view.you);
    $('ready').textContent = view.you?.ready ? 'Ready ✓ (tap to undo)' : 'Ready';
    $('ready').className = 'pill big ' + (view.you?.ready ? 'green' : 'yellow');
    $('ready').onclick = () => send('/ready', 'POST', { ready: !view.you.ready });
    $('start').hidden = !(lobby && view.seats);
    $('start').disabled = !canStart(view);
    $('start').onclick = () => send('/start', 'POST', {});
    $('leave').hidden = !(lobby && (view.you || view.seats));
    $('leave').onclick = guarded(async () => { await api(`/api/rooms/${id}/leave`, { method: 'POST', body: {} }); location.href = '/play/'; });
    if (!lobby && !running) say(view.status === 'cancelled' ? 'This room was cancelled.' : 'This game has finished.');
  }

  function hostSeats(view, g) {
    const edit = (i, change) => send('/seats', 'PUT', { seats: plain(view.seats).map((s, j) => (j === i ? { ...s, ...change } : s)) });
    const cards = view.seats.map((s, i) => {
      const person = s.kind === 'person';
      const state = person ? (s.user_id ? (s.ready ? 'ok' : 'wait') : 'open') : 'bot';
      return h('div', { class: `seat-card ${state}` },
        h('span', { class: 'seat-no' }, i + 1),
        h('div', { class: 'seat-who' },
          person
            ? [h('b', { class: 'seat-name' }, s.user_name || 'Open seat'),
               h('span', { class: 'seat-badge' }, s.user_id ? (s.ready ? 'Ready' : 'Not ready') : 'Open')]
            : [h('b', { class: 'seat-name' }, 'AI'), modelSelect(s.model, (m) => edit(i, { model: m }))]),
        h('div', { class: 'seat-ctl' },
          h('select', { 'aria-label': `Seat ${i + 1} type`, onchange: (e) => edit(i, { kind: e.target.value, model: e.target.value === 'agent' ? view.settings.default_model : undefined }) },
            ['person', 'agent'].map((k) => h('option', { value: k, selected: k === s.kind }, k === 'person' ? 'Person' : 'Agent'))),
          user.is_admin && ROLES[view.game] ? h('select', { 'aria-label': `Seat ${i + 1} role`, onchange: (e) => edit(i, { role: e.target.value || undefined }) },
            h('option', { value: '' }, 'Any role'), ROLES[view.game].map((r) => h('option', { value: r, selected: r === s.role }, r))) : null,
          s.user_id && s.user_id !== user.id ? h('button', { type: 'button', class: 'btn danger', onclick: () => send('/kick', 'POST', { seat_no: s.seat_no }) }, 'Kick') : null,
          view.seats.length > g.min ? h('button', { type: 'button', class: 'btn seat-rm', 'aria-label': `Remove seat ${i + 1}`, onclick: () => send('/seats', 'PUT', { seats: plain(view.seats).filter((_, j) => j !== i) }) }, '×') : null));
    });
    if (view.seats.length < g.max) cards.push(h('button', { type: 'button', class: 'seat-card add', onclick: () => addSeat(view) }, '+ Add a seat'));
    return cards;
  }

  // the seats as the PUT wants them (no names or ready flags)
  const plain = (seats) => seats.map(({ kind, model, role }) => ({ kind, ...(kind === 'agent' ? { model } : {}), ...(role ? { role } : {}) }));
  const addSeat = (view) => send('/seats', 'PUT', { seats: [...plain(view.seats), { kind: 'agent', model: view.settings.default_model }] });

  function modelSelect(value, onchange) {
    if (ownKey) {
      return h('input', { class: 'model-input', 'aria-label': 'Model', list: 'or-models', value, spellcheck: 'false', autocomplete: 'off',
        placeholder: 'provider/model', onchange: (e) => { if (e.target.value.trim()) onchange(e.target.value.trim()); } });
    }
    const opts = models.some((m) => m.id === value) ? models : [...models, { id: value, label: value }];
    return h('select', { 'aria-label': 'Model', onchange: (e) => onchange(e.target.value) },
      opts.map((m) => h('option', { value: m.id, selected: m.id === value }, m.label || m.id)));
  }

  function hostPanel(view) {
    const link = `${location.origin}/play/?invite=${view.invite}`;
    $('invite').value = link;
    $('copy').onclick = guarded(async () => { await navigator.clipboard.writeText(link); $('copy').textContent = 'Copied!'; setTimeout(() => { $('copy').textContent = 'Copy link'; }, 1500); });
    $('settings').replaceChildren(
      ...(SETTINGS[view.game] ?? []).map(([key, label]) => h('label', { class: 'field' }, label,
        h('input', { type: 'number', value: view.settings[key], inputmode: 'numeric', onchange: (e) => send('/settings', 'PUT', { [key]: Number(e.target.value) }) }))),
      h('label', { class: 'field' }, 'New agents play as', modelSelect(view.settings.default_model, (m) => send('/settings', 'PUT', { default_model: m }))));
  }

  const connect = () => {
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/rooms/${id}`);
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.type === 'room') { render(m.room); return; }
      ws.onclose = null; ws.close();   // the game's own stream began: a player goes to the table, anyone else may watch
      api(`/api/rooms/${id}`).then(render, (err) => say(err.message, true));
    };
    ws.onclose = (e) => {   // 1008: no session, no room or a bad origin; retrying can't help
      const over = shown && JSON.parse(shown).status !== 'lobby';
      if (e.code === 1008 || over || retries > 8) { if (!over) say('Lost the connection to this room. Reload the page to retry.', true); return; }
      setTimeout(connect, Math.min(2000 * 2 ** retries++, 30000));
    };
    ws.onopen = () => { retries = 0; };
  };
  let retries = 0;

  $('title').textContent = 'Loading…';
  try { render(await api(`/api/rooms/${id}`)); } catch (e) {
    $('title').textContent = 'No such table';
    $('summary').replaceChildren(h('a', { href: '/play/' }, '← Back to your tables'));
    say(e.message, true); return;
  }
  connect();
}
