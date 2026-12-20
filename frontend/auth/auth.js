// Sign-in helpers shared by the auth and play pages. Plain fetches; the server holds the session cookie.

export async function api(path, { method = 'GET', body } = {}) {
  const res = await fetch(path, {
    method,
    headers: method === 'GET' ? {} : { 'Content-Type': 'application/json', 'X-Arena': '1' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || data.detail || `Request failed (${res.status})`), { status: res.status });
  return data;
}

export const me = () => api('/api/me').catch(() => null);   // null when signed out

// Only a path on this site: never an absolute or protocol-relative URL (an open redirect).
export function safeNext(next, origin = 'http://x.invalid') {
  if (typeof next !== 'string' || !/^\/(?![/\\])/.test(next)) return '/';
  try { return new URL(next, origin).origin === origin && !/[\t\n\r]|%0[9ad]/i.test(next) ? next : '/'; } catch { return '/'; }   // the URL parser drops tabs and newlines
}

export function signInWithGoogle(config, next) {
  const back = encodeURIComponent(location.origin + '/auth/signin.html?next=' + encodeURIComponent(safeNext(next, location.origin)));
  location.href = `${config.supabase_url.replace(/\/$/, '')}/auth/v1/authorize?provider=google&redirect_to=${back}`;
}

// Back from Google (implicit flow): the access token is in the URL hash. True when we signed in.
export async function finishGoogle() {
  const token = new URLSearchParams(location.hash.slice(1)).get('access_token');
  if (!token) return false;
  history.replaceState(null, '', location.pathname + location.search);   // clear the hash
  await api('/api/session', { method: 'POST', body: { access_token: token } });
  return true;
}

export const devLogin = (name) => api('/api/dev-login', { method: 'POST', body: { name } });

export async function signOut() {
  await api('/api/logout', { method: 'POST', body: {} }).catch(() => {});
  location.href = '/';
}

const DIE = '<svg viewBox="0 0 64 64" aria-hidden="true"><path d="M32 6 56 19 32 32 8 19Z"/><path d="M8 19v26l24 13V32"/><path d="M56 19v26L32 58"/></svg>';
const USER_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 20c1.5-4 5-6 8-6s6.5 2 8 6"/></svg>';
const CHEV = '<svg class="nav-chev" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5.5 7.5 10 12l4.5-4.5"/></svg>';
const SUN_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>';
const MOON_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>';

const THEME_KEY = 'wp-theme';

export function getTheme() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === 'light' || saved === 'dark') return saved;
  } catch {}
  return 'light';
}

export function applyTheme(theme) {
  const next = theme === 'dark' ? 'dark' : 'light';
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = next;
    document.documentElement.style.colorScheme = next;
  }
  try { localStorage.setItem(THEME_KEY, next); } catch {}
  return next;
}

if (typeof document !== 'undefined') applyTheme(getTheme());

export function themeToggle() {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'theme-btn';
  const sync = () => {
    const dark = getTheme() === 'dark';
    btn.innerHTML = dark ? SUN_ICON : MOON_ICON;
    btn.setAttribute('aria-label', dark ? 'Switch to light mode' : 'Switch to dark mode');
    btn.title = dark ? 'Switch to Warm Paper (light)' : 'Switch to Warm Ink (dark)';
  };
  sync();
  btn.onclick = () => { applyTheme(getTheme() === 'dark' ? 'light' : 'dark'); sync(); };
  return btn;
}

// One single account button with a dropdown (Admin if admin, Sign out).
export function accountMenu(user) {
  const wrap = document.createElement('div');
  wrap.className = 'user-menu';

  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'nav-user';
  trigger.setAttribute('aria-haspopup', 'menu');
  trigger.setAttribute('aria-expanded', 'false');

  const initial = (user.name || '?').trim().charAt(0).toUpperCase() || '?';
  const av = document.createElement('span');
  av.className = 'nav-avatar';
  av.setAttribute('aria-hidden', 'true');
  av.textContent = initial;

  const nm = document.createElement('span');
  nm.className = 'nav-user-name';
  nm.textContent = user.name;

  trigger.append(av, nm);
  trigger.insertAdjacentHTML('beforeend', CHEV);

  const menu = document.createElement('div');
  menu.className = 'user-dropdown';
  menu.setAttribute('role', 'menu');
  menu.hidden = true;

  if (user.is_admin) {
    const adm = document.createElement('a');
    adm.className = 'user-item';
    adm.setAttribute('role', 'menuitem');
    adm.href = '/admin/';
    adm.textContent = 'Admin';
    menu.append(adm);

    const sep = document.createElement('hr');
    sep.className = 'user-sep';
    menu.append(sep);
  }

  const out = document.createElement('button');
  out.type = 'button';
  out.className = 'user-item danger';
  out.setAttribute('role', 'menuitem');
  out.textContent = 'Sign out';
  out.onclick = signOut;
  menu.append(out);

  const setOpen = (open) => {
    menu.hidden = !open;
    trigger.setAttribute('aria-expanded', String(open));
    wrap.classList.toggle('open', open);
  };
  trigger.onclick = (e) => { e.stopPropagation(); setOpen(menu.hidden); };
  document.addEventListener('click', (e) => { if (!menu.hidden && !wrap.contains(e.target)) setOpen(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !menu.hidden) { setOpen(false); trigger.focus(); } });

  wrap.append(trigger, menu);
  return wrap;
}

// The top bar: brand on the left, theme toggle + account menu (or sign-in) on the right. `user` comes from me().
export function topbar(el, user) {
  el.className = 'top';
  el.innerHTML = `<a class="brand" href="/"><span class="brand-dot" aria-hidden="true"></span>DECEPTION <em>ARENA</em></a>`;
  const nav = document.createElement('div');
  nav.className = 'top-nav';
  nav.append(themeToggle());
  if (user) {
    nav.append(accountMenu(user));
  } else if (location.pathname.startsWith('/auth/signin')) {
    const home = document.createElement('a');
    home.className = 'nav-btn subtle';
    home.href = '/';
    home.textContent = '← Home';
    nav.append(home);
  } else {
    const right = document.createElement('a');
    right.className = 'nav-btn';
    right.href = '/auth/signin.html?next=' + encodeURIComponent(location.pathname + location.search);
    right.innerHTML = `${USER_ICON}<span>Sign in</span>`;
    nav.append(right);
  }
  el.append(nav);
}
