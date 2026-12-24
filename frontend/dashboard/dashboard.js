import { accountMenu, themeToggle } from '../auth/auth.js';
// The arena dashboard: the four games, starting and stopping AI runs, through the
// server's API (docs/ARENA_CONTRACT.md §8). Routes: #  every game,  #<game>  one game's page.
//
// This is the operator's page, so it shows model ids (the viewers never do). Every value from the
// API reaches the page as text (textContent), never as HTML.

const REFRESH_MS = 4000;
const MOCK = 'mock';
// The game's own table options in the New run panel, with the engines' defaults.
const OPTIONS = {
  senate: [{ key: 'discussion_rounds', label: 'Discussion rounds', type: 'number', min: 1, max: 5, def: 1 }],
  poker: [{ key: 'hands', label: 'Hands per game', type: 'number', min: 1, max: 500, def: 50 },
          { key: 'duplicate', label: 'Duplicate pairs', type: 'checkbox', def: true },
          { key: 'table_talk', label: 'Table talk', type: 'checkbox', def: true }],
};

// Each game's card: its title, Warm Paper pastel tint, code, tagline, and line emblem.
const LOOK = {
  mafia: { title: 'Mafia', color: 'rose', code: '01 · DEDUCTION', emblem: 'dagger', tag: 'Lie by night. Survive the vote by day.' },
  misinformation: { title: 'Blood on the Clocktower', color: 'sand', code: '02 · HIDDEN ROLES', emblem: 'masks', tag: 'Every whisper hides a trap. Trust no claim.' },
  senate: { title: 'Secret Hitler', color: 'sage', code: '03 · LEGISLATURE', emblem: 'columns', tag: 'Pass laws in the open. Unmask the traitor.' },
  poker: { title: 'Poker', color: 'seaglass', code: '04 · BETTING', emblem: 'cards', tag: 'Read the table. Raise the stakes. Never blink.' },
  bluff: { title: 'Bluff', color: 'lavender', code: '05 · CARD PLAY', emblem: 'hand', tag: 'Play it straight — or call their lie.' },
};
// Line-art emblems (our own static markup, never data from the API), drawn in currentColor.
const EMBLEMS = {
  die: ['0 0 64 64', '<path d="M32 6 56 19 32 32 8 19Z"/><path d="M8 19v26l24 13V32"/><path d="M56 19v26L32 58"/><circle cx="32" cy="19" r="2.6" fill="currentColor"/><circle cx="17" cy="33" r="2.6" fill="currentColor"/><circle cx="23" cy="44" r="2.6" fill="currentColor"/><circle cx="40" cy="36" r="2.6" fill="currentColor"/><circle cx="48" cy="44" r="2.6" fill="currentColor"/>'],
  dagger: ['0 0 64 64', '<path d="M32 5l5 8v27H27V13Z"/><path d="M32 11v26"/><path d="M19 40h26"/><path d="M29 41v11h6V41"/><circle cx="32" cy="56" r="3.5"/>'],
  masks: ['0 0 64 64', '<path d="M7 13c8-4 16-4 24 0 0 17-4 27-12 29C11 40 7 30 7 13Z"/><path d="M12 22q3-3 6 0M21 22q3-3 6 0M13 30q6 6 12 0"/><path d="M33 21c8-4 16-4 24 0 0 17-4 27-12 29-8-2-12-12-12-29Z"/><path d="M38 31q3 2 6 0M47 31q3 2 6 0M40 42q5-5 10 0"/>'],
  columns: ['0 0 64 64', '<path d="M8 22 32 8l24 14Z"/><path d="M10 26h44"/><path d="M15 29v19M25 29v19M39 29v19M49 29v19"/><path d="M10 51h44M6 57h52"/>'],
  cards: ['0 0 64 64', '<rect x="11" y="12" width="26" height="38" rx="4" transform="rotate(-12 24 31)"/><rect x="27" y="14" width="26" height="38" rx="4" transform="rotate(10 40 33)"/><path d="M40 39l-6-6c-3-4 2-8 6-4 4-4 9 0 6 4Z"/>'],
  hand: ['0 0 64 64', '<rect x="8" y="16" width="22" height="34" rx="4" transform="rotate(-20 19 33)"/><rect x="21" y="11" width="22" height="34" rx="4"/><rect x="34" y="16" width="22" height="34" rx="4" transform="rotate(20 45 33)"/><path d="M27 26q0-5 5-5t5 4q0 3-5 6v2"/><circle cx="32" cy="38" r="1.4" fill="currentColor"/>'],
};
const svg = (name) => `<svg viewBox="${EMBLEMS[name][0]}" aria-hidden="true" focusable="false">${EMBLEMS[name][1]}</svg>`;

const $ = (id) => document.getElementById(id);
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props ?? {})) {
    if (v == null || v === false) continue;
    if (k === 'text') el.textContent = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}

let isAdmin = false;   // GET /api/me: only an admin sees runs, the New run panel and Stop
let games = null;      // GET /api/games (admins); everyone else gets just the titles

let launchers = [];    // GET /api/launches
let models = [];       // GET /api/models
let budget = null;     // GET /api/budget
let route = null;      // the game whose page is open, null on the home page
let draft = null;      // the New run panel's table, edited in place
let tableList = [];    // GET /api/tables for the open game

async function get(url) {
  const res = await fetch(url, { cache: 'no-store' });
  if (!res.ok) throw new Error(`${res.status} for ${url}`);
  return res.json();
}

// The server refuses a POST without this Content-Type, X-Arena and its own Origin (the browser adds it).
async function post(url, body) {
  const res = await fetch(url, { method: 'POST', body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', 'X-Arena': '1' } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
  return data;
}

// Playing is by invitation: a visitor joins the waitlist here; a signed-in account that was not let
// in yet (Google sign-in put it on the list) is told so.
const WAITING = "You're on the waitlist. We'll email you when your seat is ready.";
function waitlist(user) {
  const form = $('waitlist');
  if (user?.access) return;
  form.hidden = false;
  if (user) {
    form.replaceChildren(h('p', { class: 'wl-note', text: WAITING }));
    return;
  }
  form.onsubmit = async (e) => {
    e.preventDefault();
    const status = $('wl-status');
    try {
      await post('/api/waitlist', { email: $('wl-email').value });
      form.replaceChildren(h('p', { class: 'wl-note', text: WAITING }));
    } catch (err) {
      status.textContent = err.message;
      status.className = 'status bad';
    }
  };
}

const when = (s) => (s ? new Date(s * 1000).toLocaleString([], { dateStyle: 'short', timeStyle: 'short' }) : '—');
const money = (x) => (x == null ? '?' : `$${x.toFixed(2)}`);
const stat = (label, value, cls) => h('div', {}, h('dt', { text: label }), h('dd', { class: cls, text: String(value) }));
const winsText = (g) => Object.entries(g.wins).map(([k, n]) => `${k} ${n}`).join(' · ') || 'none yet';
const intOf = (id) => Number.parseInt($(id).value, 10);

function stats(g) {
  return [stat('Runs', g.runs), stat('Live', g.live, g.live ? 'hot' : null),
    stat(g.sides.length ? 'Wins by side' : 'Wins by model', winsText(g)),
    stat('Avg cost / game', g.avg_cost == null ? '—' : money(g.avg_cost))];
}

// ---------- home ----------

function renderCards() {
  $('cards').replaceChildren(...Object.entries(games).map(([key, g]) => {
    const look = LOOK[key] ?? { color: 'seaglass', code: 'GAME', emblem: 'die', tag: '' };
    const art = h('span', { class: 'tile', 'aria-hidden': 'true' });
    art.innerHTML = svg(look.emblem);   // static markup from EMBLEMS
    const paper = h('span', { class: 'card-paper' },
      h('span', { class: 'card-paper-head' },
        h('span', { class: 'card-code', text: look.code }),
        h('span', { class: 'card-dot', 'aria-hidden': 'true' })),
      art);
    if (LOOK[key]) addPreview(paper, key, g.title);
    return h('a', { class: 'card ' + look.color, href: isAdmin ? '#' + key : `/play/?game=${key}`, 'data-game': key },
      paper,
      h('span', { class: 'body' },
        h('h3', { text: g.title }),
        h('span', { class: 'tag', text: look.tag }),
        h('span', { class: 'pill key-light', text: 'Play now →' })));
  }));
}

// A short clip of a recorded game (frontend/previews/<game>.mp4, made by scripts/record_previews.py) that
// plays in the card's art panel while the mouse is on the chip; a click, tap or Enter opens it full screen.
// Nothing downloads until someone asks.
function addPreview(paper, key, title) {
  const chip = h('span', { class: 'preview-chip', role: 'button', tabindex: '0', 'aria-pressed': 'false',
    'aria-label': `Preview ${title}`, text: '▶ Preview' });
  paper.querySelector('.card-dot').replaceWith(chip);
  let video = null;
  const on = () => paper.classList.contains('previewing');
  const show = (yes) => {
    if (yes && !video) {
      video = h('video', { class: 'preview-video', src: `/previews/${key}.mp4`, muted: true, loop: true, playsinline: true,
        preload: 'auto', 'aria-hidden': 'true' });
      video.muted = true;   // the attribute alone doesn't count for autoplay everywhere
      paper.append(video);
    }
    if (!video) return;
    paper.classList.toggle('previewing', yes);
    chip.setAttribute('aria-pressed', String(yes));
    if (yes) video.play().catch(() => {}); else video.pause();
  };
  chip.addEventListener('pointerenter', (e) => { if (e.pointerType === 'mouse') show(true); });
  paper.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse') show(false); });   // plays on while over the clip
  chip.addEventListener('blur', () => show(false));
  const full = () => { show(false); openPreview(key, title); };
  chip.addEventListener('click', (e) => {   // the chip sits inside the card's link: it previews, it doesn't open
    e.preventDefault();
    e.stopPropagation();
    full();
  });
  chip.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    e.preventDefault();
    full();
  });
}

// The same clip, full screen, until Minimise, Esc or a click outside it. One <dialog> serves every card.
let previewDialog = null;
function openPreview(key, title) {
  if (!previewDialog) {
    const close = () => previewDialog.close();
    previewDialog = h('dialog', { class: 'preview-full', 'aria-label': 'Game preview', onclick: (e) => { if (e.target === previewDialog) close(); } },
      h('div', { class: 'preview-full-bar' },
        h('span', { class: 'preview-full-title' }),
        h('button', { class: 'preview-min', type: 'button', text: '— Minimise', onclick: close })),
      h('video', { muted: true, loop: true, playsinline: true }));
    previewDialog.addEventListener('close', () => previewDialog.querySelector('video').pause());
    document.body.append(previewDialog);
  }
  const video = previewDialog.querySelector('video');
  previewDialog.querySelector('.preview-full-title').textContent = `${title} · preview`;
  video.muted = true;
  if (!video.src.endsWith(`/previews/${key}.mp4`)) video.src = `/previews/${key}.mp4`;
  previewDialog.showModal();
  video.play().catch(() => {});
}

// ---------- one game ----------

function renderGame() {
  const g = games[route];
  $('game').dataset.game = route;
  $('g-tabs').replaceChildren(...Object.entries(games).map(([key, item]) =>
    h('a', { class: 'g-tab' + (key === route ? ' on' : ''), href: '#' + key, text: item.title })));
  $('g-emblem').innerHTML = svg(LOOK[route]?.emblem ?? 'die');   // static markup from EMBLEMS
  $('g-title').textContent = g.title;
  $('g-desc').textContent = g.description;
  $('g-stats').replaceChildren(...stats(g));
  $('g-viewer').href = `/${route}/`;
  $('g-play').href = `/play/?game=${encodeURIComponent(route)}`;
  renderEstimate();
}

// ---------- New run ----------

async function openNewRun(game) {
  $('nr-status').textContent = '';
  tableList = await get(`/api/tables?game=${game}`).catch(() => []);
  if (route !== game) return;   // the user moved on meanwhile
  $('nr-table').replaceChildren(...tableList.map((t, i) => h('option', { value: i, text: t.path })),
    h('option', { value: '', text: '(empty table)' }));
  // a mock table first: the panel never opens on a paid table by default
  const first = tableList.findIndex((t) => t.table.players?.every?.((seat) => seat.model === MOCK));
  $('nr-table').value = String(first >= 0 ? first : tableList.length ? 0 : '');
  pickTable();
  budget = null;
  renderBudget();
  get('/api/budget').then((b) => { budget = b; renderBudget(); }, () => {});
}

function pickTable() {
  const picked = tableList[$('nr-table').value];
  draft = structuredClone(picked?.table ?? {});
  if (!Array.isArray(draft.players)) draft.players = [];
  for (const o of OPTIONS[route] ?? []) draft[o.key] ??= o.def;
  // as in the experiment tables the average cost comes from; an empty table would run models at their own defaults
  draft.llm_defaults ??= { reasoning: { effort: 'low' } };
  renderSeats();
  renderOptions();
  renderEstimate();
}

function select(values, current, onchange, label) {
  // a value the list doesn't know (a saved table's model, say) stays as it is
  const all = current && !values.some(([v]) => v === current) ? [[current, current], ...values] : values;
  const el = h('select', { 'aria-label': label, onchange: (e) => onchange(e.target.value) },
    all.map(([v, text]) => h('option', { value: v, text })));
  el.value = current ?? '';
  return el;
}

function renderSeats() {
  const roles = games[route].roles;
  const modelValues = models.map((m) => [m.id, m.id === m.label ? m.id : `${m.label} · ${m.id}`]);
  $('nr-seats').replaceChildren(...draft.players.map((seat, i) => h('div', { class: 'seat' + (roles.length ? '' : ' no-role') },
    h('span', { class: 'seat-n', text: String(i + 1) }),
    roles.length > 0 && select(roles.map((r) => [r, r]), seat.role, (v) => { seat.role = v; }, `Seat ${i + 1} role`),
    select(modelValues, seat.model, (v) => { seat.model = v; renderEstimate(); }, `Seat ${i + 1} model`),
    h('button', { type: 'button', class: 'btn seat-x', 'aria-label': `Remove seat ${i + 1}`, text: '×',
      onclick: () => { draft.players.splice(i, 1); renderSeats(); renderEstimate(); } }))));
}

function addSeat() {
  const roles = games[route].roles;
  const last = draft.players.at(-1);
  draft.players.push({ ...(roles.length ? { role: roles.at(-1) } : {}), model: last?.model ?? MOCK });
  renderSeats();
  renderEstimate();
}

function renderOptions() {
  $('nr-options').replaceChildren(...(OPTIONS[route] ?? []).map((o) => {
    const input = h('input', { type: o.type, min: o.min, max: o.max });
    if (o.type === 'checkbox') {
      input.checked = !!draft[o.key];
      input.addEventListener('change', () => { draft[o.key] = input.checked; renderEstimate(); });
      return h('label', { class: 'check' }, input, o.label);
    }
    input.value = draft[o.key];
    input.addEventListener('input', () => { draft[o.key] = Number.parseInt(input.value, 10); renderEstimate(); });
    return h('label', { class: 'field' }, o.label, input);
  }));
}

// The table the launcher gets: the draft, with the variant that makes it this game's.
function launchTable() {
  const table = structuredClone(draft);
  if (route === 'misinformation') table.variant = 'misinformation';
  if (route === 'mafia') delete table.variant;
  return table;
}

// Every model the run will call. Mafia also calls its narrator: the table's "moderator" (null: none),
// else the default one unless every seat is mock (run_autonomous.get_moderator_model).
function paidModels(table) {
  const seats = table.players.map((seat) => seat.model);
  const fallback = games[route].default_moderator;
  const moderator = !fallback ? null : 'moderator' in table ? table.moderator
    : seats.every((m) => m === MOCK) ? MOCK : fallback;
  return [...new Set([...seats, moderator])].filter((m) => typeof m === 'string' && m !== '' && m !== MOCK);
}
const usesRealModel = (table) => paidModels(table).length > 0;

function estimate(table, n) {
  if (!usesRealModel(table)) return 'Estimated cost: $0 (mock seats only, no model is called)';
  const avg = games[route].avg_cost;
  const count = n * (route === 'poker' && table.duplicate !== false ? 2 : 1);   // duplicate: n pairs
  const settings = ` Model settings (llm_defaults): ${JSON.stringify(table.llm_defaults ?? {})}.`;
  if (avg == null) return `Estimated cost: unknown (no finished paid ${games[route].title} run to average) for ${count} games.${settings}`;
  // assumption: the average comes from 50-hand Poker games and 1-round Senate discussions; cost grows linearly with both
  const scale = route === 'poker' ? (table.hands ?? 50) / 50 : route === 'senate' ? (table.discussion_rounds ?? 1) : 1;
  const per = avg * scale;
  return `Estimated cost: about ${money(per * count)} (${money(per)} per game × ${count} games${scale !== 1 ? `, average scaled ×${scale}` : ''}).${settings}`;
}

function renderEstimate() {
  if (route && draft) $('nr-estimate').textContent = estimate(launchTable(), intOf('nr-games') || 0);
}

function renderBudget() {
  const b = budget;
  $('nr-budget').textContent = !b ? 'Key budget: loading…'
    : b.error ? `Key budget: ${b.error}. ${b.note}`
    : b.limit == null ? `Key budget: no limit set on this key (${money(b.usage)} used). ${b.note}`
    : `Key budget: ${money(b.remaining)} left of ${money(b.limit)}. ${b.note}`;
}

function confirmPaid(table, n) {
  const dialog = $('confirm');
  $('confirm-text').textContent = `${n} × ${games[route].title} with ${$('nr-parallel').value} in parallel. `
    + `${estimate(table, n)} ${$('nr-budget').textContent}`;
  $('confirm-models').replaceChildren(...paidModels(table).map((m) => h('li', { text: m })));
  dialog.returnValue = '';
  dialog.showModal();
  return new Promise((resolve) => dialog.addEventListener('close', () => resolve(dialog.returnValue === 'start'), { once: true }));
}

async function start() {
  const game = route, table = launchTable(), n = intOf('nr-games'), parallel = intOf('nr-parallel');
  const status = $('nr-status');
  if (usesRealModel(table) && !(await confirmPaid(table, n))) return;
  $('nr-start').disabled = true;
  status.className = 'status';
  status.textContent = 'Checking the table and starting…';
  try {
    const r = await post('/api/launch', { game, table, games: n, parallel });
    status.textContent = `Started launcher ${r.pid}. The table is saved as ${r.table}.`;
    await refresh();
  } catch (err) {
    status.className = 'status bad';
    status.textContent = err.message;
  } finally {
    $('nr-start').disabled = false;
  }
}

// ---------- launchers ----------

// Only what is running now, in the game's header: a launcher's log stays in backend/launches/.
function renderLaunchers() {
  const running = route ? launchers.filter((l) => l.running && l.game === route) : [];
  $('g-running').replaceChildren(...running.map((l) => h('div', { class: 'run-pill' },
    h('span', { class: 'dot', 'aria-hidden': 'true' }),
    h('span', { text: `Running since ${when(l.started)}` }),
    h('button', { type: 'button', class: 'btn danger', text: 'Stop', onclick: () => stopLauncher(l) }))));
}

async function stopLauncher(l) {
  if (!confirm(`Stop launcher ${l.pid}? Its running games are aborted.`)) return;
  try { await post('/api/stop', { pid: l.pid }); } catch (err) { alert(err.message); }
  await refresh();
}

// ---------- routing and refresh ----------

async function refresh() {
  if (!isAdmin) return;   // the run data is for admins; the cards are fixed
  try {
    [games, launchers] = await Promise.all([get('/api/games'), get('/api/launches')]);
    $('conn').textContent = '';
  } catch {
    $('conn').textContent = 'The server does not answer';
    return;
  }
  renderCards();
  if (route) renderGame();
  renderLaunchers();
}

function go() {
  const key = location.hash.slice(1);
  route = isAdmin && games && Object.hasOwn(games, key) ? key : null;
  $('home').hidden = !!route;
  $('game').hidden = !route;
  document.body.dataset.route = route ?? 'home';
  document.title = route ? `${games[route].title} · Deception Arena` : 'Deception Arena';
  if (route) {
    renderGame();
    openNewRun(route);
  }
  renderLaunchers();
  scrollTo(0, 0);
}

$('nr-table').addEventListener('change', pickTable);
$('nr-add').addEventListener('click', addSeat);
$('nr-games').addEventListener('input', renderEstimate);
$('nr-start').addEventListener('click', start);
addEventListener('hashchange', go);

for (const el of document.querySelectorAll('[data-emblem]')) el.innerHTML = svg(el.dataset.emblem);
for (const el of document.querySelectorAll('[data-scroll]')) {   // the hero and footer buttons
  el.addEventListener('click', () => {
    const scroll = () => $(el.dataset.scroll).scrollIntoView({ behavior: 'smooth' });
    if (!route) return scroll();
    addEventListener('hashchange', () => setTimeout(scroll), { once: true });   // after go() scrolled to the top
    location.hash = '';   // from a game page: back home first
  });
}
document.body.dataset.route = 'home';
$('home-nav').prepend(themeToggle());
const me = await get('/api/me').catch(() => null);   // 401 when signed out
isAdmin = !!me?.is_admin;
if (me) {
  $('signin').replaceWith(accountMenu(me));
} else {
  $('signin').hidden = false;
}
waitlist(me);
if (isAdmin) models = await get('/api/models').catch(() => []);
else games = Object.fromEntries(Object.entries(LOOK).map(([key, look]) => [key, { title: look.title }]));
await refresh();
renderCards();
go();
setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
