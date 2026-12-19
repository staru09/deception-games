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
const USER_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 20c1.5-4 5-6 8-6s6.5 2 8 6"/></svg>';

// The top bar: brand on the left, the account (or a sign-in button) on the right. `user` comes from me().
export function topbar(el, user) {
  el.className = 'top';
  el.innerHTML = `<a class="brand" href="/"><span class="emblem">${DIE}</span>Deception Arena</a>`;
  const nav = document.createElement('div');
  nav.className = 'top-nav';
  if (user) {
    if (user.is_admin && !location.pathname.startsWith('/admin')) {
      const adm = document.createElement('a');
      adm.className = 'nav-btn subtle';
      adm.href = '/admin/';
      adm.textContent = 'Admin';
      nav.append(adm);
    }
    const badge = document.createElement('a');
    badge.className = 'nav-user';
    badge.href = '/play/';
    const initial = (user.name || '?').trim().charAt(0).toUpperCase() || '?';
    const av = document.createElement('span');
    av.className = 'nav-avatar';
    av.setAttribute('aria-hidden', 'true');
    av.textContent = initial;
    const nm = document.createElement('span');
    nm.className = 'nav-user-name';
    nm.textContent = user.name;
    badge.append(av, nm);
    const out = document.createElement('button');
    out.type = 'button';
    out.className = 'nav-btn subtle';
    out.textContent = 'Sign out';
    out.onclick = signOut;
    nav.append(badge, out);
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
