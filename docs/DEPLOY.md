# Running the arena in public

The server listens on 127.0.0.1 only. Caddy sits in front, serves HTTPS and forwards to it.
Below, `arena.example.org` stands for your host.

## 1. Supabase

1. Create a project at supabase.com.
2. Open the SQL editor and run `supabase/migrations/0001_arena.sql`.
3. Go to Authentication, Providers. Enable Google (step 2 gives you its client id and secret). Turn every other provider off, Email included: only a Google account can be an admin.
4. Go to Authentication, URL Configuration. Set the Site URL to `https://arena.example.org/auth/signin.html`. Add the redirect URL `https://arena.example.org/auth/signin.html**`: the `**` lets the `?next=` of an invite link through, so an invitee who signs in lands at the table.
5. From Project Settings, API Keys, note the project URL, the publishable key (`sb_publishable_…`, goes in `SUPABASE_ANON_KEY`) and the secret key (`sb_secret_…`, goes in `SUPABASE_SERVICE_KEY`). Legacy anon and service_role keys also work. `SUPABASE_JWT_SECRET` is only needed for a project that still signs with the legacy JWT secret.

The browser learns the project URL and anon key from `/api/config`. It uses them for sign-in only. The service key stays on the server.

## 2. Google Cloud

1. Open APIs and Services, Credentials. Create an OAuth client of type Web application.
2. Add the authorised redirect `https://<project>.supabase.co/auth/v1/callback`.
3. Paste the client id and secret into the Google provider in Supabase.

## 3. Environment

Copy `backend/.env.example` to `backend/.env` and fill in the values. Never commit it.

On a public server `ARENA_PUBLIC_ORIGIN` is required: without it the server accepts only loopback hosts, its cookie is not Secure and dev login may be on.

| Name | Meaning |
|---|---|
| `ARENA_PUBLIC_ORIGIN` | Required on a public server: `https://arena.example.org`. Sets the allowed Host and Origin, makes the cookie Secure, turns dev login off. |
| `ARENA_SESSION_SECRET` | Signs the session cookie. If unset, one is generated in `web_data/`. |
| `ARENA_ADMIN_EMAILS` | Comma-separated admin emails. |
| `ARENA_DEV_AUTH` | `1` enables dev login. Ignored when `ARENA_PUBLIC_ORIGIN` is set. |
| `ARENA_AGENT_PACE` | `0` turns off the human-like delay of agents. |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | Sent to the browser for sign-in. |
| `SUPABASE_SERVICE_KEY` | Server only. Writes the records. |
| `SUPABASE_JWT_SECRET` | Checks sign-in tokens. |
| `OPENROUTER_API_KEY`, `OPENROUTER_BASE_URL` | Model calls. |
| `TOGETHER_API_KEY` | Together models. |
| `DEEPGRAM_API_KEY`, `DEEPGRAM_SPEAK_URL` | Mafia voice. |
| `ARENA_WEB_DATA_DIR`, `ARENA_LAUNCHES_DIR` | Server state and launch files. |
| `LLMAFIA_GAMES_DIR`, `SENATE_GAMES_DIR`, `POKER_GAMES_DIR` | AI-only game folders. |
| `SENATE_MIXED_GAMES_DIR`, `POKER_MIXED_GAMES_DIR`, `MAFIA_MIXED_GAMES_DIR` | Folders for games with people. |

## 4. Caddy

1. Point the DNS record of `arena.example.org` at this machine. Open ports 80 and 443.
2. Install Caddy.
3. Put `deploy/Caddyfile.example` in `/etc/caddy/Caddyfile`, with your host.
4. Run `sudo systemctl reload caddy`. Caddy gets the certificate by itself.

Caddy sends `X-Forwarded-Proto`. The server trusts it only from a loopback peer.

## 5. systemd

1. Copy `deploy/arena.service.example` to `/etc/systemd/system/arena.service`. Fix the user and paths.
2. Run `sudo systemctl daemon-reload`.
3. Run `sudo systemctl enable --now arena`.
4. Read the log with `journalctl -u arena -f`.

The unit has `KillMode=process`: a stop or restart ends the server only. The server stops its rooms' games itself as it shuts down, and the AI-only runs started from the admin dashboard go on. If the server crashes instead, a room's Mafia launcher goes on alone until its own timeout, then ends its agents; the next start marks that game aborted.

## 6. Check it works

1. `curl -I https://arena.example.org/` returns 200.
2. `curl -s https://arena.example.org/api/config` shows your Supabase URL and `"dev_auth": false`.
3. Open `https://arena.example.org/auth/signin.html` and sign in with Google.
4. Sign in with an admin email. The admin page opens.
5. Create a room and start a game with `mock` seats.
6. Check that `curl -H 'Host: other.example' http://127.0.0.1:8000/` returns 403.
