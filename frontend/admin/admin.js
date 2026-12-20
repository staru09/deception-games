// The admin page: every room (cancel it, stop its game, watch it) and every account. Admins only: the
// server answers 403 to anyone else, and this page asks for nothing until /api/me says admin.
// Every value from the API reaches the page as text, never as HTML.
import { api, me, topbar } from '../auth/auth.js';

const GAMES = { senate: ['Secret Hitler', 'green'], poker: ['Poker', 'blue'], bluff: ['Bluff', 'red'], mafia: ['Mafia', 'red'], misinformation: ['Blood on the Clocktower', 'yellow'] };
const REFRESH_MS = 5000;

const $ = (id) => document.getElementById(id);
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith('on')) el[k] = v; else if (v != null && v !== false) el.setAttribute(k, v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}
const say = (text, bad) => { $('status').textContent = text || ''; $('status').className = 'status' + (bad ? ' bad' : ''); };
const when = (t) => new Date(typeof t === 'number' ? t * 1000 : t).toLocaleString();   // rooms: seconds; accounts: ISO text

function roomCard(r) {
  const [title, color] = GAMES[r.game] ?? [r.game, 'blue'];
  const open = r.status === 'lobby' || r.status === 'running';
  const times = [`created ${when(r.created_at)}`, r.started_at && `started ${when(r.started_at)}`, r.ended_at && `ended ${when(r.ended_at)}`];
  return h('article', { class: `admin-room ${color}${open ? '' : ' ended'}` },
    h('div', { class: 'between' },
      h('b', {}, title), h('span', { class: `tag ${r.status}` }, r.status),
      h('div', { class: 'btns' },
        r.status === 'running' ? h('a', { class: 'pill white', href: `/${r.game}/?room=${encodeURIComponent(r.id)}&watch=1` }, 'Watch') : null,
        open ? h('button', { type: 'button', class: 'pill red', onclick: () => cancel(r) }, r.status === 'running' ? 'Stop game' : 'Cancel') : null)),
    h('span', { class: 'times' }, times.filter(Boolean).join(' · ')),
    h('div', { class: 'admin-seats' }, (r.seats ?? []).map((s) => h('span', { class: s.kind },
      `${s.seat_no + 1}. ${s.kind === 'person' ? (s.user_name ?? 'open seat') : `agent ${s.model}`}${s.role ? ` · ${s.role}` : ''}`))));
}

const userCard = (u) => h('div', { class: 'user-card' },
  h('div', { class: 'between' }, h('b', {}, u.name || '(no name)'), u.is_admin ? h('span', { class: 'tag' }, 'admin') : null),
  h('span', { class: 'muted small' }, u.email || ''),
  h('span', { class: 'small' }, u.consented_at ? `consented ${when(u.consented_at)}` : 'not consented yet'));

async function cancel(r) {
  if (!confirm(r.status === 'running' ? 'Stop this game? It is recorded as aborted.' : 'Cancel this room?')) return;
  try { await api(`/api/admin/rooms/${encodeURIComponent(r.id)}/cancel`, { method: 'POST', body: {} }); say(''); } catch (e) { say(e.message, true); }
  await refresh();
}

async function refresh() {
  try {
    const [rooms, users] = await Promise.all([api('/api/admin/rooms'), api('/api/admin/users')]);
    rooms.sort((a, b) => b.created_at - a.created_at);
    users.sort((a, b) => String(a.name).localeCompare(String(b.name)));
    $('rooms').replaceChildren(...rooms.map(roomCard));
    $('no-rooms').hidden = rooms.length > 0;
    $('users').replaceChildren(...users.map(userCard));
    $('rooms-box').hidden = $('users-box').hidden = false;
    $('updated').textContent = `updated ${new Date().toLocaleTimeString()}`;
  } catch (e) {
    say(e.message, true);
    if (e.status === 401 || e.status === 403) $('rooms-box').hidden = $('users-box').hidden = true;   // no longer an admin
  }
}

const user = await me();
if (!user) location.replace('/auth/signin.html?next=' + encodeURIComponent(location.pathname));
else {
  topbar($('top'), user);
  if (!user.is_admin) say('This page is for admins.', true);
  else {
    await refresh();
    setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
  }
}
