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

// The top bar: brand on the left, the account (or a sign-in pill) on the right. `user` comes from me().
export function topbar(el, user) {
  el.className = 'top';
  el.innerHTML = `<a class="brand" href="/"><span class="emblem">${DIE}</span>Deception Arena</a>`;
  const right = document.createElement(user ? 'button' : 'a');
  right.className = 'pill white';
  if (user) {
    right.type = 'button';
    right.textContent = `${user.name} · Sign out`;
    right.onclick = signOut;
  } else {
    right.href = '/auth/signin.html?next=' + encodeURIComponent(location.pathname + location.search);
    right.textContent = 'Sign in';
  }
  el.append(right);
}
