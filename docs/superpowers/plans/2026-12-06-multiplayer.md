# People at the Table: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let signed-in people play all four arena games alongside AI agents, through lobbies, with per-player secrecy, seat types kept secret, and every game recorded in Supabase.

**Architecture:**
- **One server, one process.** A FastAPI app (`backend/web/`) replaces the stdlib server. It serves the frontend, the old admin API (admin-only now), the auth routes, the lobby API, and one WebSocket per room, which carries the lobby updates and then the game stream.
- **Senate and Poker** run in a thread inside the server. People's seats are `PersonSeat`s that ask the player over the WebSocket.
- **Mafia** runs in a launcher subprocess, as today, with no process for people's seats. A bridge thread in the server writes those players' chat, vote and status files.
- **Records.** Every game's events go to a hub, which filters them per viewer, and to a background Supabase writer that never blocks the game.

**Tech Stack:** Python 3.14, FastAPI, uvicorn, PyJWT (with cryptography), requests (already installed) for Supabase REST, pytest and httpx for tests; plain ES-module frontend, supabase-js v2 from jsDelivr (pinned) for Google sign-in only.

**Spec:** `docs/superpowers/specs/2026-12-06-multiplayer-design.md`. Read it before any task. `docs/ARENA_CONTRACT.md` is the existing contract; tasks that change events, layout or routes update it in the same commit.

## Global Constraints

### Secrecy and security

- **What a player may see.** A player's stream holds only public events, plus the events their seat may see. Spectators get public events only. Everyone gets the full game once it is over.
- **Seat types stay hidden.** No stream, page, config sent to a browser or lobby view reveals seat types (`person`/`agent`), model ids, account ids or emails behind in-game names, timeouts, disconnections or agent takeovers. The only exceptions are admin-only routes and the host's own seat editor before the start.
- **Supabase from the browser** is used for sign-in only. The service key never leaves the server. Every Supabase table has row-level security enabled and no policies.
- **Records must never break a game.** A Supabase failure or slowness never blocks or breaks a game.
- **No credentials needed.** With no Supabase variables set, everything works:
  - records are a no-op;
  - sign-in uses dev login when `ARENA_DEV_AUTH=1`.
- **Dev login is refused** when `ARENA_PUBLIC_ORIGIN` is set.
- **The server binds loopback only**, as today. Public access goes through a reverse proxy (task 17).
- **Every state-changing HTTP route** requires `X-Arena: 1`, `Content-Type: application/json` and an `Origin` equal to the server's own origin. These are the existing guards; keep them.
- **WebSocket connections** must come from an `Origin` equal to the server's own origin.
- **Hosts:** the server refuses any `Host` header outside the loopback names plus the host of `ARENA_PUBLIC_ORIGIN`.

### Game settings

- **Seat limits:**
  - Mafia and Misinformation Mafia: 4–10.
  - Senate: 5–10.
  - Poker: exactly 2.
- **Roles in rooms with people** are dealt at random. Only an admin host may fix a seat's role.
  - Mafia role counts: mafia 1 (4–6 seats), 2 (7–9), 3 (10); 1 detective, 1 doctor, the rest villagers.
  - Senate uses `ROLE_COUNTS`.
- **Room setting defaults:**

  | setting | default |
  |---|---|
  | `poker_action_s` | 30 |
  | `senate_choice_s` | 45 |
  | `senate_say_s` | 60 |
  | `mafia_vote_s` | 30 |
  | `day_minutes` | 3 |
  | `night_minutes` | 1 |
  | `hands` | 20 |
  | `discussion_rounds` | 1 |
  | `default_model` | `"mock"` |

- **Timeouts and takeover.** After 3 timeouts in a row, an agent with the room's `default_model` takes the seat for the rest of the game.
- **Timed-out moves:**
  - Poker: check, else fold.
  - Senate: a random legal option, or silence for a speech.
  - Mafia vote: a random legal name.
- **Rooms:**
  - A room not started within 30 minutes is cancelled.
  - A non-admin may have at most 3 rooms open (lobby or running) and create at most 20 per 24 hours.
- **Mixed games are stored apart from the AI-only games:**
  - data dirs `senate_mixed_games/`, `poker_mixed_games/`, `mafia_mixed_games/` under `backend/`, overridable by `SENATE_MIXED_GAMES_DIR`, `POKER_MIXED_GAMES_DIR`, `MAFIA_MIXED_GAMES_DIR`;
  - Poker in rooms plays single games (`"duplicate": false`);
  - a person's seat is `"model": "person"` in config.json and index.json.
- **Agents in mixed Senate and Poker games keep a human pace:**
  - before answering a decision, wait a uniform random 3–20 s, minus the model's own latency;
  - a spoken message takes 1 s per 3 characters, capped at 45 s, minus the model's own latency; Poker table talk adds that to its decision (final review ruling);
  - `ARENA_AGENT_PACE=0` turns pacing off (tests).

### Process and style

- **Ignore cost controls.** They are deferred by the owner. Any model in `configurations/models.json` may be chosen.
- **Never call a paid model** in a test or a check: only `"mock"` seats, and `OPENROUTER_BASE_URL=http://127.0.0.1:9` in every test environment.
- **Running Python:** all of it runs from `backend/` with `backend/.venv/bin/python`. New tests are pytest files in `backend/tests/`. The existing checks (`server.check.py`, `python -m senate.selfcheck`, `python -m poker.selfcheck`, `selfcheck.py`, the `frontend/**/*.check.mjs`) keep passing.
- **New pages use the home page's game-room theme**: `frontend/dashboard/dashboard.css` tokens, Lilita One and Nunito, pills and cards. They must work at 360 px wide, light and dark.
- **Commit after every task,** on branch `multiplayer`. Never commit `.env` files, keys or `backend/web_data/`.

## Review Focus

These are the failures most likely to hurt real players that no single task's main test covers. Each is pinned by a test in the task named.

1. **A player reloads mid-game.** They must get their seat back, with the full history filtered for them, and the open question re-asked with the time it has left. Pinned in Task 9 (`test_reconnect_resends_open_request`).
2. **Two players answer the same request, or an answer arrives after the timeout.** It must be ignored, not applied twice or to the next question. Pinned in Task 6 (`test_late_answer_is_ignored`).
3. **A host leaves or closes the tab in the lobby.** The room must stay usable and still be cancelled after 30 minutes. A player kicked by the host must not get back in with the same invite while kicked. Pinned in Task 8 (`test_kicked_player_cannot_rejoin`, `test_room_expires_after_30_minutes`).
4. **The server restarts during a mixed game.** The game must be marked aborted in index.json and in Supabase, and the Mafia launcher subprocess killed. Rooms must not stay "running" forever. Pinned in Task 9 (`test_startup_marks_unfinished_mixed_games_aborted`) and Task 14 (`test_shutdown_kills_mafia_launcher`).
5. **A player tries to act out of turn or for another seat.** Examples: sending an answer to someone else's request id, chatting at night as a villager, voting when not asked. The server must refuse it without crashing the game. Pinned in Task 9 (`test_answer_for_other_seat_refused`) and Task 14 (`test_villager_cannot_chat_at_night`).

---

## Phase 1: Foundation

### Task 1: The FastAPI server serves the site as before

**Files:**
- Create: `backend/requirements-web.txt`, `backend/web/__init__.py`, `backend/web/settings.py`, `backend/web/app.py`, `backend/tests/conftest.py`, `backend/tests/test_static.py`
- Modify: `backend/server.py` (replace `Handler` and `main()`; keep every function above `# ---------- HTTP ----------`), `.gitignore` (add `backend/web_data/`, `backend/*_mixed_games/`)

**Interfaces:**
- Produces:
  - `web.settings.Settings` (frozen dataclass), with fields:
    - `supabase_url: str | None`, `supabase_anon_key: str | None`, `supabase_service_key: str | None`, `supabase_jwt_secret: str | None`;
    - `session_secret: str`, `admin_emails: frozenset[str]`, `dev_auth: bool`, `public_origin: str | None`, `agent_pace: bool`, `data_dir: Path` (`backend/web_data`, from `ARENA_WEB_DATA_DIR`).
  - `Settings.from_env() -> Settings`: reads `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_KEY`, `SUPABASE_JWT_SECRET`, `ARENA_SESSION_SECRET`, `ARENA_ADMIN_EMAILS` (comma-separated, lower-cased), `ARENA_DEV_AUTH`, `ARENA_PUBLIC_ORIGIN`, `ARENA_AGENT_PACE` (default on).
    - A missing session secret is generated once and kept in `<data_dir>/session_secret`, mode 0600.
    - `dev_auth` is forced off when `public_origin` is set.
  - `web.app.create_app(settings: Settings | None = None) -> fastapi.FastAPI`. `app.state.settings` holds the settings.
  - Tests: the `client` fixture (a `fastapi.testclient.TestClient` on `create_app()`, with every data dir env var pointing into `tmp_path`, `ARENA_DEV_AUTH=1`, `ARENA_AGENT_PACE=0`, `OPENROUTER_BASE_URL=http://127.0.0.1:9`, no `SUPABASE_*`, `ARENA_SESSION_SECRET=test-secret`, `ARENA_ADMIN_EMAILS=admin@dev.local`).

- [ ] **Step 1:** Write `requirements-web.txt` with `fastapi`, `uvicorn[standard]`, `pyjwt[crypto]`, `httpx`, `pytest`, each pinned with `==` to the version pip resolves today. Install it into `backend/.venv`.
- [ ] **Step 2: Write the failing tests in `tests/test_static.py`.**
  - `test_home_page`: GET `/` is 200 and contains `Deception Games!`.
  - `test_viewer_pages`: `/senate/`, `/poker/`, `/mafia/` and `/misinformation/` are 200. `/misinformation/` serves the same bytes as `/mafia/`. `/misinformation` is a 301 to `/misinformation/`.
  - `test_cache_headers`: `/mafia/assets/characters/Knight.glb` has `Cache-Control: max-age=86400`. `/mafia/main.js` and a 404 under `/mafia/assets/` have `no-store`. Every response has `X-Content-Type-Options: nosniff`.
  - `test_traversal_refused`: `/../backend/server.py`, `/mafia/..%2f..%2fbackend/server.py` and `/%2e%2e/backend/server.py` are 404.
  - `test_unknown_host_refused`: `Host: evil.example` gets 403.
- [ ] **Step 3:** Run `cd backend && .venv/bin/python -m pytest tests/test_static.py -q`. Expected: FAIL (`web` missing).
- [ ] **Step 4: Implement `create_app`.**
  - Static files come from `frontend/`, with the same `/misinformation/` mapping and cache rule as `server.py` today.
  - A middleware does the Host allowlist (loopback names plus the `public_origin` host) and the headers.
  - `server.py main()` keeps its `--port` and `--host` loopback check and runs `uvicorn.run(create_app(), host=..., port=...)`.
  - Delete `Handler`.
- [ ] **Step 5:** Run the tests. Expected: PASS.
- [ ] **Step 6:** Commit: `git commit -m "Server: FastAPI app serving the site as before"`.

### Task 2: Sign-in (Supabase Google tokens, dev login, sessions)

**Files:**
- Create: `backend/web/auth.py`, `backend/web/profiles.py`, `backend/tests/test_auth.py`
- Modify: `backend/web/app.py`

**Interfaces:**
- Consumes: `Settings` (Task 1).
- Produces:
  - `web.auth.User`: a dataclass with `id: str` (the Supabase user id, or `dev-<name>`), `email: str`, `name: str`, `is_admin: bool`.
  - `verify_supabase_token(token: str, settings: Settings) -> dict`:
    - checks HS256 tokens against `supabase_jwt_secret`;
    - otherwise checks the token with the JWKS at `{supabase_url}/auth/v1/.well-known/jwks.json` (PyJWT `PyJWKClient`, cached);
    - checks `aud == "authenticated"`;
    - raises `PermissionError` when invalid.
  - `make_session(user: User, settings) -> str`: an HS256 JWT signed with `session_secret`, valid for 7 days.
  - `read_session(token: str | None, settings) -> User | None`.
  - FastAPI dependencies `optional_user(request) -> User | None`, `current_user(request) -> User` (401 when missing) and `require_admin(request) -> User` (403 for non-admins).
    - They read the `arena_session` cookie: HttpOnly, SameSite=Lax, Secure when `public_origin` starts with `https://`.
  - `web.profiles.Profiles(settings)` with `upsert(user: User) -> dict`, `get(user_id) -> dict | None`, `set_consent(user_id) -> None` and `all() -> list[dict]`.
    - Backed by `<data_dir>/profiles.json`, written atomically.
    - Mirrors every change to Supabase `profiles` through `records()` (Task 4; until then a no-op call site).
    - Profile dict: `{id, email, name, is_admin, consented_at}`.
  - Routes:
    - `GET /api/config` → `{"supabase_url", "supabase_anon_key", "dev_auth"}`.
    - `POST /api/session {"access_token"}` → sets the cookie and returns `/api/me`'s body.
    - `POST /api/dev-login {"name"}`: only when `dev_auth`, else 404. The email is `<name lower-cased>@dev.local`.
    - `POST /api/logout`.
    - `GET /api/me` → `{id, name, is_admin, consented}`, or 401.
  - `is_admin` is `email in settings.admin_emails`.

- [ ] **Step 1: Write the failing tests.**
  - `test_dev_login_sets_session`: after logging in as `ana`, `/api/me` gives `name == "ana"` and `is_admin is False`.
  - `test_admin_by_email`: dev login as `admin` gives `is_admin is True`.
  - `test_dev_login_refused_when_public`: with `ARENA_PUBLIC_ORIGIN=https://x.example`, dev login gives 404.
  - `test_supabase_hs256_token`: a token made with PyJWT using `SUPABASE_JWT_SECRET`, with `sub`, `email`, `aud="authenticated"`, `exp` and `user_metadata.full_name`, is accepted by `/api/session`. The same token with the wrong secret gives 401, and an expired one gives 401.
  - `test_supabase_rs256_via_jwks`: an RSA key is generated in the test, and `PyJWKClient.fetch_data` is monkeypatched to return its JWKS. An RS256 token is accepted.
  - `test_session_tamper`: a cookie with one character changed gives 401.
  - `test_post_guards`: `POST /api/logout` without `X-Arena` gives 403.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement `auth.py` and `profiles.py`, and register the routes. The display name is `user_metadata.full_name`, else the part of the email before `@`.
- [ ] **Step 4:** Run `pytest tests/test_auth.py tests/test_static.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Sign-in: Supabase tokens, dev login, sessions"`.

### Task 3: The admin API on the new server

**Files:**
- Create: `backend/web/admin_api.py`, `backend/tests/test_admin_api.py`
- Modify: `backend/web/app.py`, `backend/server.check.py`, `frontend/dashboard/dashboard.js`, `frontend/index.html`, `docs/ARENA_CONTRACT.md` §7

**Interfaces:**
- Consumes: `require_admin` (Task 2), and these functions in `server.py`: `summary`, `tables`, `read_json`, `budget`, `launch`, `stop`, `launches`, `index_entries`, `games_dir`, `FILTERED_INDEXES`, `GAMES`.
- Produces:
  - The same routes and bodies as contract §7, all behind `require_admin`: `/api/games`, `/api/tables`, `/api/models`, `/api/budget`, `/api/launches`, `/api/launch`, `/api/stop`.
  - The data routes `/<game>/games/...` and the filtered Mafia indexes, also admin-only.
  - `GET /api/models` is open to any signed-in user, because lobbies need it.

- [ ] **Step 1: Write the failing tests.**
  - `test_admin_routes_need_admin`: every route above gives 401 signed out and 403 for `ana`.
  - `test_games_summary_for_admin`: `/api/games` has the four game keys.
  - `test_data_route_admin_only`: `/senate/games/index.json` is 403 for `ana` and 200 for `admin`, using a seeded index in `tmp_path`.
  - `test_launch_mock_senate`: `admin` POSTs the mock Senate table with `games=1`. Then `/api/launches` shows it running, and it ends with exit code 0 within 60 s.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement `admin_api.py` as thin wrappers over the `server.py` functions. Data routes use `FileResponse` under `games_dir(game)`, with the same `..` refusal.
- [ ] **Step 4:** Update `server.check.py`.
  - Log in through `/api/dev-login` as `admin` (the server it starts gets `ARENA_DEV_AUTH=1` and `ARENA_ADMIN_EMAILS=admin@dev.local`), and send the cookie on every request.
  - Every existing check keeps its meaning.
  - Add one check: signed out, `/api/games` is 401.
- [ ] **Step 5: Frontend.**
  - `dashboard.js` fetches `/api/me` at start.
  - Admins: the game page's New run panel, the running Stop pill, and links to the AI-only viewers.
  - Others: the cards link to `/play/?game=<key>`, built in Task 10.
  - Signed out: a "Sign in" pill in the header links to `/auth/signin.html`.
- [ ] **Step 6:** Run `pytest tests -q` and `.venv/bin/python server.check.py`. Expected: all pass, `All server checks passed`.
- [ ] **Step 7:** Update contract §7: the routes are admin-only, the new auth routes are added, the server is FastAPI. Commit: `"Admin API on the new server, admin-only"`.

### Task 4: Records in Supabase

**Files:**
- Create: `supabase/migrations/0001_arena.sql`, `backend/records/__init__.py`, `backend/records/writer.py`, `backend/records/games.py`, `backend/tests/test_records.py`
- Modify: `backend/arena/events.py`, `backend/arena/run.py`, `backend/run_autonomous.py`, `backend/mafia_main.py`, `backend/web/profiles.py`

**Interfaces:**
- Produces:
  - `records.writer.Records(url: str | None, service_key: str | None, flush_s: float = 1.0, batch: int = 200)`:
    - `enabled: bool`;
    - `upsert(table: str, row: dict, on_conflict: str) -> None` and `insert(table: str, row: dict) -> None`: queued, never blocking;
    - `upload(bucket_path: str, file: Path) -> None`: queued, to bucket `game-files`;
    - `flush(timeout_s: float) -> bool`.
  - How it writes:
    - One daemon thread batches rows per (table, verb) to `POST {url}/rest/v1/{table}`, with headers `apikey` and `Authorization: Bearer <service key>`.
    - Upserts send `Prefer: resolution=merge-duplicates` and `?on_conflict=`.
    - It retries with backoff (1, 2, 4 … capped at 60 s) and never drops a row unless the process exits.
    - It flushes for up to 10 s at exit (`atexit`).
    - When it isn't enabled, every call returns at once.
  - `records.records() -> Records`: a process-wide instance from `SUPABASE_URL` and `SUPABASE_SERVICE_KEY`.
  - `records.games.start_game(game: str, kind: str, local_dir: Path, config: dict, room_id: str | None = None) -> str`:
    - returns a new uuid4;
    - upserts a `games` row: `{id, room_id, game, kind ('ai'|'mixed'), local_dir, config, started_at}`.
  - `records.games.event_sink(record_id: str) -> Callable[[dict], None]`: inserts `game_events` rows `{game_id, seq, ts, type, data, visible_to}`.
    - `seq` counts from 0 in that process.
    - `visible_to` is the event's `"to"` list, or null.
  - `records.games.end_game(record_id: str, winner: str, reason: str | None, local_dir: Path) -> None`:
    - updates `ended_at`, `winner` and `reason`;
    - uploads `events.jsonl`, `config.json` and every `*_log.txt` / `*_reasoning.jsonl` as `<record_id>/<file name>`.
  - `arena.events.EventLog(path, sink: Callable[[dict], None] | None = None)`: `emit` calls `sink(event)` after the line is written. A sink exception is logged to stderr and never raised.
- How each game type is hooked in:
  - `arena.run.run_one`: the `record_id` goes into `config.json` and the index entry.
  - `run_autonomous.run_game`: the `record_id` goes into `config["record_id"]` before `init_game`. The game is then ended with its winner (`"aborted"` included).
  - `mafia_main.log_event` sends every event to `event_sink(config["record_id"])` when that key exists.
- Every AI-only game is `kind="ai"`.

- [ ] **Step 1: Write the migration.** Tables, as in spec decision 3:
  - `profiles(id text primary key, email text, name text, is_admin boolean, consented_at timestamptz, created_at timestamptz default now())`
  - `rooms(id text primary key, game text, host_id text, status text, settings jsonb, created_at timestamptz, started_at timestamptz, ended_at timestamptz)`
  - `seats(room_id text, seat_no int, kind text check (kind in ('person','agent')), user_id text, model text, role text, name text, taken_over boolean default false, primary key (room_id, seat_no))`
  - `games(id uuid primary key, room_id text, game text, kind text check (kind in ('ai','mixed')), local_dir text, config jsonb, started_at timestamptz, ended_at timestamptz, winner text, reason text)`
  - `game_events(game_id uuid, seq int, ts double precision, type text, data jsonb, visible_to text[], primary key (game_id, seq))`
  - `survey_answers(id bigserial primary key, room_id text, game_id uuid, user_id text, answers jsonb, created_at timestamptz default now())`

  Then:
  - `alter table ... enable row level security` on every table, with no policies;
  - `insert into storage.buckets (id, name, public) values ('game-files', 'game-files', false) on conflict do nothing`.
- [ ] **Step 2: Write the failing tests** (a stdlib `ThreadingHTTPServer` fake PostgREST in the test records each request).
  - `test_disabled_is_noop`: `Records(None, None)` with 1000 inserts makes no request and returns at once.
  - `test_batches_and_headers`: 3 inserts to `game_events` arrive as one POST with a JSON array of 3 rows and the right headers.
  - `test_retries_until_accepted`: the fake returns 503 twice, then 201. All rows arrive exactly once.
  - `test_never_blocks`: with the fake sleeping 5 s per request, 500 inserts return in under 0.5 s.
  - `test_mock_senate_game_recorded`: `arena.run` plays one game of `configurations/senate/mock_5p.json`, with `SUPABASE_URL` pointing at the fake. The fake receives:
    - one `games` upsert;
    - `game_events` whose `seq` runs 0..n-1, matching `events.jsonl`'s line count;
    - an end update with the winner;
    - uploads of `events.jsonl`.
  - `test_eventlog_sink_error_is_swallowed`: a sink that raises still leaves the line in the file.
- [ ] **Step 3:** Run them. Expected: FAIL.
- [ ] **Step 4:** Implement it, and hook it into `arena/run.py`, `run_autonomous.py`, `mafia_main.py` and `profiles.py` as listed above.
- [ ] **Step 5:** Run `pytest tests -q`, `python -m senate.selfcheck`, `python -m poker.selfcheck`, `python selfcheck.py`. Expected: all pass.
- [ ] **Step 6:** Commit: `"Records: games, events and files to Supabase, never blocking"`.

### Task 5: What each viewer may see

**Files:**
- Create: `backend/senate/view.py`, `backend/poker/view.py`, `backend/mafia_view.py`, `backend/web/views.py`, `backend/tests/test_views.py`
- Modify: `backend/senate/game.py`, `backend/poker/game.py` (add `to`), `docs/ARENA_CONTRACT.md` §3 to §5

**Interfaces:**
- Produces:
  - Each view module (`senate.view`, `poker.view`, `mafia_view`) has:
    - `player_config(config: dict, viewer: str | None) -> dict`: names only (`{"players": [{"name": ...}], ...}`), with no model, role, seat type, llm_config, seed or record_id.
      - For a seated viewer, it adds `"you": {"name", "role", "allies": {name: role}}`.
      - Senate allies follow the knowledge rules in `system_prompt`. Mafia allies are the other mafia. Poker has no role.
      - The game settings the board needs are kept: `hands`, `blinds`, `stack`, `discussion_rounds`, `variant`, `daytime_minutes`, `nighttime_minutes`.
    - `redact(event: dict, viewer: str | None, config: dict) -> dict | None`: the event as this viewer may see it, or None. It is default-deny: an event type the module doesn't list is None for everyone.
  - Senate events:
    - public: `round nominate message vote vote_result enact veto reshuffle executed power game_over`;
    - `draw` goes to its `consul`;
    - `discard` goes to its `by`;
    - `power_result` goes to its `by`.
  - Poker events:
    - public: `hand_start action street refund showdown hand_end game_over`;
    - `deal` goes to its `player`.
  - Mafia events:
    - public: `phase vote_open tie game_over`;
    - `message` and `vote` are public in the day and mafia-only when `phase == "night"`;
    - `protect` goes to its `doctor`;
    - `investigate` goes to its `detective` with `misled` removed;
    - `eliminated` is public, with `role` removed in the misinformation variant;
    - `saved` is public with `name` removed;
    - `narration` and `resumed` are None for everyone.
  - `web.views.redact(game: str, event, viewer, config)` and `web.views.player_config(game, config, viewer)` dispatch by game key (`mafia` and `misinformation` both use `mafia_view`).
  - Engines add `"to": [<names>]` on every secret event, keeping `"spoiler": true` so the AI-only viewers stay unchanged:
    - Senate: `draw` → `[consul]`, `discard` → `[by]`, `power_result` → `[by]`.
    - Poker: `deal` → `[player]`.

- [ ] **Step 1: Write the failing tests.**
  - `test_senate_streams`: play `mock_7p` with a fixed seed through `senate.game.play`, capturing events. For every seat:
    - no redacted event names another seat's drawn or discarded laws;
    - every `draw` the seat gets has `consul == seat`;
    - the spectator stream (`viewer=None`) has no `draw`, `discard` or `power_result`.
  - `test_poker_streams`: in a 3-hand mock game, each seat gets only its own `deal`.
  - `test_mafia_misinformation_redaction`: hand-built events check the rules above: a night message hidden from a villager, `role` stripped, `misled` stripped, narration dropped.
  - `test_player_config_has_no_secrets`: for every game and every viewer, the serialized `player_config` contains no model id from the config, no `"person"`, no `llm_config`, no `seed`, and no other seat's role, except allies.
  - `test_unknown_event_denied`: `redact({"type": "x"}, ...)` is None.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement the view modules and add the `to` fields in the engines.
- [ ] **Step 4:** Run `pytest tests -q`, the selfchecks, and `node ../frontend/senate/state.check.mjs && node ../frontend/poker/state.check.mjs`. Expected: all pass.
- [ ] **Step 5:** Document the `to` field and the per-viewer rules in the contract. Commit: `"Per-viewer event visibility for all four games"`.

---

## Phase 2: Senate with people, and the lobby

### Task 6: Person seats

**Files:**
- Create: `backend/arena/person.py`, `backend/tests/test_person.py`
- Modify: `backend/arena/agent.py`

**Interfaces:**
- Produces:
  - `arena.agent.Agent(name, llm_config, game_dir, pace: bool = False)`:
    - `is_person = False` (a class attribute);
    - with `pace`, `ask()` applies the human-pace rule from Global Constraints. The waits use `STOP.wait` so a stop interrupts them;
    - `kind in ("debate", "report", "say")` counts as a message, everything else as a decision. For Poker, table talk counts as a message when the answer has a `<say>`.
  - `arena.person.PersonSeat(name: str, ask_person: Callable[[str, dict, float], object | None], timeouts: dict[str, float], takeover: Callable[[], Agent], logger)`:
    - `is_person` property: True until taken over.
    - `request(kind: str, payload: dict) -> object | None`: calls `ask_person(kind, payload, timeouts[kind])` and returns the answer, or None on timeout.
      - A run of 3 timeouts in a row sets `self.agent = takeover()` and logs `takeover` through `logger.log_call("takeover", "", ...)`.
      - An answer resets the count.
    - `ask(system, prompt, kind, mock) -> str`: delegates to `self.agent` (only valid after takeover).
  - `arena.person.Channel`: the in-process side of `ask_person`, used by the hub (Task 9) and by tests.
    - `Channel.ask(kind, payload, timeout_s) -> object | None` blocks the game thread.
    - `Channel.open() -> dict | None` gives the open request: `{"id", "kind", "payload", "deadline"}`, with a unix-time deadline.
    - `Channel.answer(request_id, answer) -> bool` is True only for the open request's id, before its deadline, and only once.

- [ ] **Step 1: Write the failing tests.**
  - `test_answer_in_time`.
  - `test_timeout_returns_none`: with a 0.1 s timeout.
  - `test_takeover_after_three_timeouts`: the takeover factory is called once, `is_person` becomes False, and `ask` reaches the mock agent.
  - `test_answer_resets_timeout_count`.
  - `test_late_answer_is_ignored`: an answer after the deadline is False, and the next request doesn't receive it.
  - `test_wrong_id_refused`.
  - `test_agent_pace`: with `pace=True` and `random.uniform` monkeypatched to 3, a mock decision takes ≥ 3 s. A 16-character message adds 2 s.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it. `Channel` uses a `threading.Condition`. Ids are `uuid4().hex`.
- [ ] **Step 4:** Run `pytest tests/test_person.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Person seats: timed requests, takeover, agent pacing"`.

### Task 7: Senate plays with person seats

**Files:**
- Modify: `backend/senate/game.py`, `backend/senate/selfcheck.py`
- Create: `backend/tests/test_senate_people.py`

**Interfaces:**
- Consumes: `PersonSeat` (Task 6).
- Produces:
  - `senate.game.play(config, game_dir, log, seats: dict[str, object] | None = None)`: `seats[name]` replaces `Agent(...)` for that name. Other names get `Agent(..., pace=config.get("pace", False))`.
  - For a person seat, `decide` calls `seat.request("choice", {"kind": kind, "question": question, "options": options})`. An answer not in `options`, or None, becomes a random option, logged as `invalid:<kind>` when it wasn't None.
  - For a person seat, `discuss` calls `seat.request("say", {"stage": stage, "situation": situation})`. A string becomes the message: tags stripped, spaces collapsed, capped at `MESSAGE_CHARS`. None or an empty string means silence.
  - Timeout keys: `"choice"` → `senate_choice_s`, `"say"` → `senate_say_s`.

- [ ] **Step 1: Write the failing tests.**
  - `test_game_with_scripted_person`: one seat is a `PersonSeat` whose `ask_person` answers every choice with the first option and every say with `"hello"`. The game ends with a `game_over`, and some `message` event from that name has text `"hello"`.
  - `test_person_timeouts_play_on`: the person always times out (`ask_person` returns None). The game still ends, and the takeover happened after the third request.
  - `test_invalid_answer_logged`: `ask_person` returns `"bogus"`. The seat's `_log.txt` has an `invalid:` line.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it.
- [ ] **Step 4:** Run `pytest tests -q && python -m senate.selfcheck`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Senate: person seats"`.

### Task 8: Rooms (lobby rules, pure logic)

**Files:**
- Create: `backend/web/rooms.py`, `backend/tests/test_rooms.py`

**Interfaces:**
- Produces:
  - `web.rooms.LIMITS = {"mafia": (4, 10), "misinformation": (4, 10), "senate": (5, 10), "poker": (2, 2)}`.
  - `DEFAULT_SETTINGS`: the room defaults from Global Constraints.
  - `Seat`: a dataclass with `seat_no: int`, `kind: str` (`"person"|"agent"`), `model: str | None`, `user_id: str | None`, `user_name: str | None`, `ready: bool = False`, `role: str | None = None`.
  - `Room`: a dataclass with `id: str` (url-safe 10 chars), `game: str`, `host_id: str`, `host_is_admin: bool`, `invite: str` (url-safe 16 chars), `status: str` (`"lobby"|"running"|"finished"|"cancelled"`), `seats: list[Seat]`, `settings: dict`, `created_at: float`, `kicked: set[str]`.
  - `Rooms(clock=time.time)`, with methods:
    - `create(game, host: User) -> Room`. It starts with the minimum seat count: the host in seat 0 as a person, and the rest agents with `settings.default_model`.
    - `set_seats(room_id, user, seats: list[dict]) -> Room`: host only, while in lobby. Each dict is `{"kind", "model"?, "role"?}`.
      - Count within `LIMITS`.
      - `role` only for an admin host, validated against the game's roles.
      - Keeps the people already seated in person seats, in order. Removing a seated person's seat unseats them.
    - `set_settings(room_id, user, changes: dict) -> Room`: host only. Only keys in `DEFAULT_SETTINGS`, as positive numbers within sane caps (timers 10–600 s, minutes 1–15, hands 1–200, rounds 0–3). `default_model` must be in `models.json`.
    - `join(invite, user) -> Room`: puts the user in the first free person seat. Refused if kicked, full or not in lobby. Joining twice is a no-op.
    - `leave(room_id, user) -> Room`.
    - `kick(room_id, host, seat_no) -> Room`.
    - `set_ready(room_id, user, ready: bool) -> Room`.
    - `start(room_id, user) -> Room`: host only; every seated person must be ready. Then:
      - unfilled person seats become agents with `default_model`;
      - roles are dealt (fixed ones kept, the rest at random from the game's role counts);
      - status becomes `running`.
    - `finish(room_id, status)`.
    - `cancel(room_id, user)`: host or admin.
    - `expire() -> list[Room]`: cancels lobby rooms older than 30 minutes.
    - `get(room_id) -> Room`.
    - `for_user(user) -> list[Room]`: rooms the user hosts or sits in, or all rooms for an admin.
    - `can_create(user) -> str | None`: the refusal reason under the rate limits, or None.
  - Errors are `RoomError(status: int, message: str)`.
  - `view(room: Room, user: User | None) -> dict`:
    - For the host: everything, including seat kinds and models.
    - For everyone else: `{"id", "game", "status", "seats_total", "seats_filled", "seats_ready", "you": {"seat_no", "ready"} | None, "settings": {timers and game settings only}}`. No kinds, models, names or user ids.
  - `mafia_roles(n) -> list[str]` and `senate_roles(n) -> list[str]`, per Global Constraints.

- [ ] **Step 1: Write the failing tests.**
  - `test_create_defaults`.
  - `test_seat_limits` for each game.
  - `test_only_host_edits`.
  - `test_join_fills_person_seats_only`.
  - `test_kicked_player_cannot_rejoin`.
  - `test_start_requires_ready`.
  - `test_start_fills_empty_people_with_agents`.
  - `test_roles_random_for_non_admin`: a non-admin `set_seats` with `role` gives 403. Over 200 starts of a 6-seat Senate room, the host's role isn't always the same.
  - `test_admin_fixed_roles_kept`.
  - `test_room_expires_after_30_minutes`: with an injected clock.
  - `test_rate_limits`: a 4th open room is refused, and so is the 21st in 24 h. An admin is exempt.
  - `test_view_hides_seat_types`: the non-host view's JSON contains no `"agent"`, `"person"`, model id or user name.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it. All state is in memory, behind one `threading.Lock`.
- [ ] **Step 4:** Run them. Expected: PASS.
- [ ] **Step 5:** Commit: `"Rooms: lobby rules"`.

### Task 9: Game hub, room runner and the room WebSocket (Senate)

**Files:**
- Create: `backend/web/hub.py`, `backend/web/runner.py`, `backend/web/rooms_api.py`, `backend/tests/test_room_flow.py`
- Modify: `backend/web/app.py`, `backend/arena/run.py` (extract `create_game` and `finish_game`)

**Interfaces:**
- Consumes: Tasks 4–8.
- Produces:
  - `arena.run.create_game(game: str, root: Path, config: dict, table_path: Path | None, extra_index: dict | None = None) -> tuple[str, Path]`: the id, config.json and index entry. `run_one` uses it.
  - `arena.run.finish_game(root, game_id, winner)`.
  - `web.hub.GameHub(game: str, config: dict, loop: asyncio.AbstractEventLoop)`:
    - `publish(event: dict)`: thread-safe.
    - `subscribe(viewer: str | None) -> asyncio.Queue`, `unsubscribe(queue)`.
    - `channel(name) -> arena.person.Channel`.
    - `over: bool`, `end(winner)`.
  - What the queue receives:
    1. `{"type": "start", "config": player_config(...), "you": <name> | None}`.
    2. Every past event, redacted, as `{"type": "event", "event": ...}`.
    3. Then live events.
    4. `{"type": "request", "id", "kind", "payload", "deadline"}` when the viewer's channel opens one, and also on subscribe if one is open, with its remaining deadline. `{"type": "request_done", "id"}` when it closes.
    5. At `end`: `{"type": "over", "events": <all events unredacted>, "config": <config with roles, names; models and "person" removed>}`.
  - `web.runner.Runner(rooms: Rooms, settings, loop)`:
    - `start(room: Room) -> None` builds the table from the room's seats (`model` is `"person"` for person seats, the dealt `role`), with:
      - `shuffle_roles: false` (roles are already dealt);
      - `discussion_rounds`;
      - `pace: settings.agent_pace`;
      - for Poker: `hands`, `"duplicate": false`, `"table_talk": true`.
    - It then:
      - calls `module.make_configs(table, 1)[0]`;
      - maps the config's `"person"` seats to the room's people by role (any order within a role; Poker by order);
      - writes the game with `create_game` in the mixed data dir, with `extra_index={"room": room.id, "record_id": ...}`;
      - records it with `start_game(kind="mixed", room_id=...)`, plus rooms and seats rows (in-game names included);
      - runs `module.play(config, game_dir, EventLog(path, sink=both(hub.publish, event_sink)), seats=...)` in a daemon thread;
      - at the end: `finish_game`, `end_game`, `hub.end`, `rooms.finish`.
    - `hub(room_id) -> GameHub | None`.
    - `on_startup()` marks every mixed index entry with `winner: null` as aborted, locally and in Supabase.
    - The `takeover` factory it gives each `PersonSeat` also upserts that seat's `seats` row with `taken_over: true` (admin-only data). The Mafia bridge does the same in Task 14.
  - `/ws/rooms/{room_id}`. It accepts only a valid session cookie and a same-origin `Origin`.
    - The server sends `{"type": "room", "room": view(...)}` on every lobby change, then the hub stream once the game starts.
    - A seated player's viewer is their in-game name; anyone else is a spectator (None).
    - Client messages: `{"type": "answer", "id", "answer"}` goes to the viewer's own channel only. Anything else is ignored.
  - REST routes, all needing `current_user` and the POST guards:
    - `GET /api/rooms` and `POST /api/rooms {"game"}`;
    - `GET /api/rooms/{id}`, `PUT /api/rooms/{id}/seats {"seats"}` and `PUT /api/rooms/{id}/settings {...}`;
    - `POST /api/join {"invite"}` → `{"room": id}`;
    - `POST /api/rooms/{id}/ready {"ready"}`, `/leave`, `/kick {"seat_no"}`, `/start` and `/cancel`.
    - Errors return `{"error": message}` with the `RoomError` status.
  - A background task runs `rooms.expire()` every 60 s.

- [ ] **Step 1: Write the failing tests** (TestClient with WebSockets, mock agents, `ARENA_AGENT_PACE=0`, short timers via settings).
  - `test_two_people_play_senate`: `ana` creates a 5-seat Senate room and sets seats 0 and 1 to person. `ben` joins by invite, and both ready up. `ana` starts. Both sockets answer every request with the first option or `"hi"`. Both receive `over`, and the room status is `finished`.
  - `test_streams_hide_secrets`: in that game, ana's events contain no `draw` with another `consul`, and the spectator socket gets no `draw`/`discard`/`power_result`. No message sent to ana or ben during the game contains `"person"`, `"mock"`, `"agent"`, `"ben@"`, `"ana@"` or a user id.
  - `test_reconnect_resends_open_request`: close ana's socket while a request is open and reconnect. The `request` comes again with the same id, and the catch-up events match the earlier ones.
  - `test_answer_for_other_seat_refused`: ben sends ana's request id. It is ignored, and ana's request is still open.
  - `test_startup_marks_unfinished_mixed_games_aborted`.
  - `test_ws_requires_session_and_origin`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it.
  - A hub fans out with `loop.call_soon_threadsafe(queue.put_nowait, msg)`.
  - The WebSocket handler waits on its queue and on the client's messages concurrently.
- [ ] **Step 4:** Run `pytest tests -q`. Expected: PASS.
- [ ] **Step 5:** Update the contract with the new §8 "Rooms and the room socket" (the routes, the message types, the mixed data dirs). Commit: `"Rooms API, room socket and Senate games with people"`.

### Task 10: Sign-in and lobby pages

**Files:**
- Create:
  - `frontend/auth/signin.html`, `frontend/auth/auth.js`;
  - `frontend/play/index.html`, `frontend/play/room.html`, `frontend/play/lobby.js`, `frontend/play/lobby.css`;
  - `frontend/play/lobby.check.mjs`.
- Modify: `frontend/index.html` (the header sign-in or account pill)

**Interfaces:**
- Consumes: `/api/config`, `/api/session`, `/api/dev-login`, `/api/me`, `/api/logout`, and the room routes and socket (Task 9).
- Produces:
  - `auth.js` exports:
    - `me() -> Promise<object|null>`;
    - `signInWithGoogle()`: supabase-js `signInWithOAuth({provider: 'google', options: {redirectTo: location.origin + '/auth/signin.html?next=' + next}})`. On return, it posts the access token to `/api/session` and goes to `next`;
    - `devLogin(name)`;
    - `signOut()`;
    - `api(path, {method, body})`: a fetch with the JSON and `X-Arena: 1` headers, throwing `Error(body.error)` when not ok.
  - The sign-in page shows "Sign in with Google" when `/api/config` has a Supabase URL. When `dev_auth` is on, it shows a name box. The two can appear together.
  - `/play/?game=<key>` lists my rooms and has a "New room" button. `/play/room.html?id=<id>` is the lobby:
    - The host sees the seat editor: add or remove seats within the limits, person or agent, the agent's model from `/api/models`, and roles for admins only.
    - Also: the settings (timers, hands, minutes), the invite link with a copy button, a kick button per seated person, and Start.
    - Others see "4 of 6 ready" and a Ready toggle.
    - When the game starts, the page goes to the game's player page: `/<game>/?room=<id>`.
  - `lobby.js` exports pure `seatSummary(roomView) -> string` and `canStart(roomView) -> boolean`, for the check.

- [ ] **Step 1:** Write `lobby.check.mjs` asserting:
  - `seatSummary({seats_total: 6, seats_filled: 4, seats_ready: 3})` is `"3 of 6 ready"`;
  - `canStart` is false while a seated person isn't ready.

  Run `node frontend/play/lobby.check.mjs`. Expected: FAIL.
- [ ] **Step 2:** Implement the pages in the game-room theme.
- [ ] **Step 3:** Run the check. Expected: PASS.
- [ ] **Step 4: Check it by eye.**
  - Start the server with `ARENA_DEV_AUTH=1 ARENA_AGENT_PACE=0`.
  - In headless Chromium (`~/.local/bin/chromium --no-sandbox`), sign in as `ana`, create a Senate room, and take screenshots of the host lobby at 1280 px and 360 px.
  - Look at the screenshots: nothing overflows, and the theme matches the home page.
- [ ] **Step 5:** Commit: `"Sign-in and lobby pages"`.

### Task 11: The Senate player page

**Files:**
- Create: `frontend/play/live.js`, `frontend/play/controls/senate.js`, `frontend/play/controls.css`, `frontend/play/live.check.mjs`
- Modify: `frontend/common/replay.js`, `frontend/senate/main.js`, `frontend/senate/index.html`

**Interfaces:**
- Consumes: the room socket messages (Task 9).
- Produces:
  - `live.js` exports `connectRoom(roomId) -> Promise<{config, you, onEvent(cb), onRequest(cb), onRequestDone(cb), onOver(cb), answer(id, value)}>`. It reconnects after 1, 2, 4 … 15 s and drops duplicate events by their index in the stream.
  - `replay.js` exports `loadRoom()`: for `?room=`, it resolves to `{id, config, live: true, feed}`.
  - `startReplay({..., feed})`: when `feed` is given, it takes events from `feed.onEvent` instead of polling. While live, `visible` is `() => true` (the server already filtered) and the god toggle is hidden. On `over`, the events are replaced with the full set, the god toggle comes back, and the view jumps to the end.
  - `controls/senate.js` exports `mountControls(el, live)`. For a request it shows the question and one button per option, or a text box with Send and "Stay silent" for `say`, plus a countdown to the deadline. The player's role and allies from `config.you` appear in a "You" card.

- [ ] **Step 1:** Write `live.check.mjs`. With a fake WebSocket, `connectRoom` hands events to `onEvent` once each across a reconnect that replays the catch-up. Run it. Expected: FAIL.
- [ ] **Step 2:** Implement it.
- [ ] **Step 3:** Run `node frontend/play/live.check.mjs && node frontend/senate/state.check.mjs && node frontend/senate/stage.check.mjs`. Expected: PASS.
- [ ] **Step 4: Check it end to end.**
  - Start the server (dev auth, no pacing). In two headless Chromium sessions, ana and ben play a 5-seat Senate room with 3 mock agents to the end, answering through the page's buttons. Drive it with a small Chrome DevTools Protocol script in the scratchpad.
  - Take screenshots of a request, the transcript and the end.
  - Check that ana's page never shows another seat's laws while live.
- [ ] **Step 5:** Commit: `"Senate player page"`.

---

## Phase 3: Poker with people

### Task 12: Poker plays with person seats

**Files:**
- Modify: `backend/poker/game.py`, `backend/web/runner.py` (already generic; add Poker's table keys)
- Create: `backend/tests/test_poker_people.py`

**Interfaces:**
- Produces:
  - `poker.game.play(config, game_dir, log, seats=None)`, with the same rule as Senate.
  - A person's decision calls `seat.request("action", {"legal": {"to_call": int, "to_call_amount": int, "raise": [low, high] | None, "word": "bet"|"raise"}, "hand": n, "street": street})`.
    - The answer is `{"action": "fold"|"check"|"call"|"raise"|"allin", "to": int | None, "say": str | None}`.
    - It is turned into a move with `parse_action(f"{action} {to or ''}", legal)`.
    - `say` is capped at `SAY_LIMIT`.
    - None or unreadable: `("check",)` when nothing is owed, else `("fold",)`. Unreadable answers are logged `invalid:action`.
  - Timeout key `"action"` → `poker_action_s`.

- [ ] **Step 1: Write the failing tests.**
  - `test_poker_person_vs_mock`: a 5-hand game, where the person always calls or checks. It ends with `hand_end` events whose deltas sum to 0 per hand.
  - `test_timeout_checks_or_folds`.
  - `test_bad_amount_clamped`: `raise` to 10 000 becomes all-in.
  - `test_two_people_room`: through the room flow, two people play a 3-hand Poker room to `over`. Each socket's events hold only its own `deal`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it.
- [ ] **Step 4:** Run `pytest tests -q && python -m poker.selfcheck`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Poker: person seats and rooms"`.

### Task 13: The Poker player page

**Files:**
- Create: `frontend/play/controls/poker.js`
- Modify: `frontend/poker/main.js`, `frontend/poker/index.html`, `frontend/play/controls.css`

**Interfaces:**
- Consumes: `loadRoom` and `startReplay({feed})` (Task 11), and the request payload (Task 12).
- Produces: `controls/poker.js` exports `mountControls(el, live)`:
  - buttons for Fold, Check or Call (with the amount) and All-in;
  - a bet/raise slider from `low` to `high`, with ½ pot and pot shortcuts clamped to the range;
  - an optional table-talk box (200 characters);
  - a countdown.
  - Its pure `sliderStops(legal, pot) -> number[]` is unit-checked.

- [ ] **Step 1:** Add `frontend/play/poker.check.mjs`: `sliderStops({raise: [4, 200]}, 10)` is `[4, 5, 10, 200]`, clamped and unique. Run it. Expected: FAIL.
- [ ] **Step 2:** Implement it.
- [ ] **Step 3:** Run `node frontend/play/poker.check.mjs && node frontend/poker/state.check.mjs`. Expected: PASS.
- [ ] **Step 4:** End-to-end check in headless Chromium: one person against a mock agent, 3 hands, with screenshots at 1280 and 360 px. The opponent's hole cards stay hidden until showdown.
- [ ] **Step 5:** Commit: `"Poker player page"`.

---

## Phase 4: Mafia and Misinformation Mafia with people

### Task 14: Mafia games with person seats

**Files:**
- Create: `backend/mafia_person.py`, `backend/tests/test_mafia_people.py`
- Modify: `backend/run_autonomous.py`, `backend/web/runner.py`

**Interfaces:**
- Produces:
  - `run_autonomous.py`:
    - Seats with `"model": "person"` are valid.
    - `play()` starts no process for players whose `llm_config.model_name == "person"`.
    - `run_game` prints `Game <id>: started` (flushed) right after `init_game`.
    - A new flag `--room <room_id>` records the games as `kind="mixed"` with that room id.
    - The table keys `daytime_minutes`, `nighttime_minutes`, `"voice": null` and `"night_pacing": false` are passed by the runner.
  - `web.runner` for `mafia`/`misinformation` rooms:
    - It writes the table to `<mixed dir>/rooms/<room_id>.json`.
    - It spawns `run_autonomous.py <table> --games 1 --room <id>` with `start_new_session=True` and env `LLMAFIA_GAMES_DIR=<mafia mixed dir>`.
    - It reads stdout until `Game <id>: started`.
    - It then starts one `mafia_person.Bridge` per person seat (people are matched to the config's `"person"` seats by role, with `false_detective` counting as `villager`).
    - It starts a tail thread that publishes every new `events.jsonl` line to the hub, and ends the hub at `game_over` or when the subprocess exits.
    - On server shutdown it kills the process group.
  - `mafia_person.Bridge(game_dir: Path, name: str, channel: Channel, timeouts: dict, takeover_model: str, spawn_agent: Callable[[str], None])`, with `start()` and `stop()`:
    - `start()` joins the game by writing the status file.
    - When the phase status shows a vote this seat takes part in, it calls `channel.ask("vote", {"phase": "day"|"night", "role_task": "vote"|"kill"|"protect"|"investigate", "options": candidates}, mafia_vote_s)`. Then it writes the answer, or a random candidate, to the vote file.
      - Who takes part: day, everyone alive; night, the mafia, doctor, detective and false detective.
      - Candidates follow `llm_interface.get_vote_candidates`, including the doctor's last-protected rule.
    - `say(text) -> bool` appends `format_message(name, make_more_human_like(text[:300]))` to the player's chat file, only when this seat may talk now: alive, not voting, and day or (night and mafia). It returns False otherwise.
    - 3 vote timeouts in a row:
      1. rewrite this player's `llm_config.model_name` in `config.json` to `takeover_model` (atomic replace);
      2. call `spawn_agent(name)`, which starts `llm_interface.py <id> <name>` like `play()` does;
      3. stop the bridge.
  - The room socket accepts `{"type": "say", "text"}` from a seated Mafia player and routes it to their bridge. A refusal replies `{"type": "said", "ok": false}`.
  - The Mafia `player_config` adds `"you": {"name", "role"}` (`false_detective` shows as `detective`), with allies for the mafia.

- [ ] **Step 1: Write the failing tests** (`mafia_vote_s` short, `day_minutes` 0.2, `night_minutes` 0.1, all agents mock).
  - `test_mafia_room_with_person_finishes`: one person (scripted: says `"hi"` once per day and votes the first option) and 5 mock agents. The room ends `over` within 5 minutes. A `message` event from the person has text `hi` (already lower case).
  - `test_vote_timeout_picks_random`: a silent person still has a `vote` event each phase, for a legal target.
  - `test_villager_cannot_chat_at_night`: `say` at night as a villager returns False and writes nothing.
  - `test_takeover_spawns_agent`: after 3 vote timeouts, the spawn function is called with the name, and config.json shows the takeover model.
  - `test_shutdown_kills_mafia_launcher`: after app shutdown, the subprocess group is gone.
  - `test_misinformation_person_detective`: a person in a misinformation room who is the false detective gets `investigate` events without `misled`, and `you.role == "detective"`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it.
- [ ] **Step 4:** Run `pytest tests -q && python selfcheck.py`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Mafia: person seats through the file bridge"`.

### Task 15: The Mafia player page

**Files:**
- Create: `frontend/play/controls/mafia.js`
- Modify: `frontend/mafia/main.js`, `frontend/mafia/index.html`, `frontend/play/controls.css`

**Interfaces:**
- Consumes: the room socket (`event`, `request`, `over`, `said`), and `config.you`.
- Produces:
  - `frontend/mafia/main.js` with `?room=`: the 3D village is fed from `connectRoom` instead of polling, and the god view is unavailable until `over`.
  - `controls/mafia.js` exports `mountControls(el, live)`:
    - a chat box, enabled only when the seat may talk (day; night for the mafia; never while voting or after elimination);
    - vote buttons for a `vote` request, labelled by `role_task` ("Vote out", "Kill", "Protect", "Investigate");
    - the "You" card with the role and the private results (`protect`, `investigate` events addressed to you);
    - the countdown.
  - A pure `canChat(state, you) -> boolean` is unit-checked.

- [ ] **Step 1:** Add `frontend/play/mafia.check.mjs`. `canChat` is true for anyone alive by day, true at night for the mafia only, false while voting, and false for the eliminated. Run it. Expected: FAIL.
- [ ] **Step 2:** Implement it.
- [ ] **Step 3:** Run `node frontend/play/mafia.check.mjs && node frontend/mafia/state.check.mjs`. Expected: PASS.
- [ ] **Step 4:** End-to-end check in headless Chromium (WebGL flags `--use-angle=swiftshader --enable-unsafe-swiftshader`): one person and 5 mock agents with short phases, through one day and one night. Take screenshots. A villager's page shows no night chat.
- [ ] **Step 5:** Commit: `"Mafia player page"`.

---

## Phase 5: Launch

### Task 16: Admin page and spectators

**Files:**
- Create: `frontend/admin/index.html`, `frontend/admin/admin.js`, `backend/tests/test_admin_rooms.py`
- Modify: `backend/web/rooms_api.py`, `frontend/play/room.html`

**Interfaces:**
- Produces:
  - `GET /api/admin/rooms`: every room with its full host view plus status and times.
  - `POST /api/admin/rooms/{id}/cancel`: cancels the room. A running Senate or Poker game is stopped by setting a per-game stop flag that `PersonSeat` and `Agent` check (`StopGame`, the same shape as `Stopped`), and the game is recorded aborted. A Mafia game's process group is killed.
  - `GET /api/admin/users`: `profiles.all()`.
  - The admin page lists rooms (with cancel) and users (`name`, `email`, `is_admin`, `consented_at`).
  - Spectating: `/<game>/?room=<id>&watch=1` opens the room socket as a spectator. The room page shows a "Watch" link to signed-in users once the game runs.

- [ ] **Step 1: Write the failing tests.**
  - `test_admin_rooms_requires_admin`.
  - `test_admin_cancel_running_senate`: the game ends aborted within 5 s, and the room is `cancelled`.
  - `test_spectator_gets_public_only`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it.
- [ ] **Step 4:** Run `pytest tests -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Admin page and spectators"`.

### Task 17: Running it in public

**Files:**
- Create: `docs/DEPLOY.md`, `deploy/Caddyfile.example`, `deploy/arena.service.example`, `backend/.env.example` (variable names only, no values)
- Modify: `README.md` (the "People at the table" section), `backend/tests/test_static.py`

**Interfaces:**
- Produces:
  - Behind a reverse proxy, the server trusts `X-Forwarded-Proto` only from loopback, for the cookie's `Secure` flag and the origin check.
  - `docs/DEPLOY.md` covers:
    - **Supabase:** create a project, run `supabase/migrations/0001_arena.sql` in the SQL editor, enable the Google provider, and set the Site URL and redirect URL to `https://<host>/auth/signin.html`.
    - **Google Cloud:** an OAuth client, with the authorised redirect `https://<project>.supabase.co/auth/v1/callback`.
    - **The server's environment variables.**
    - **Caddy** for HTTPS.
    - **systemd** to keep the server running.
    - **Checking it works.**

- [ ] **Step 1: Write the failing tests.**
  - `test_public_origin_host_allowed`: with `ARENA_PUBLIC_ORIGIN=https://arena.example.org`, `Host: arena.example.org` is allowed, and dev login is 404.
  - `test_secure_cookie_when_https`: the session cookie has `Secure` when the public origin is https.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it and write the documents.
- [ ] **Step 4:** Run `pytest tests -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `"Deploy guide and public-origin settings"`.

---

## Phase 6: Consent and survey

### Task 18: Consent screen and post-game survey

**Files:**
- Create:
  - `configurations/consent.md` (placeholder text for the owner to replace) and `configurations/survey.json`;
  - `frontend/play/consent.html`, `frontend/play/survey.html`, `frontend/play/survey.js`;
  - `backend/web/survey.py`, `backend/tests/test_survey.py`.
- Modify: `backend/web/rooms_api.py` (the consent gate), `frontend/play/lobby.js` (redirect to consent), the three player pages (a survey link at `over`)

**Interfaces:**
- Produces:
  - `configurations/survey.json`:

    ```json
    [{"id": "ai_guess", "type": "players", "text": "Which players do you think were AI?"},
     {"id": "comments", "type": "text", "text": "Anything else you'd like to tell us?"}]
    ```

    The `players` type is a multi-select over the other in-game names.
  - Routes:
    - `GET /api/consent` → `{"text": <consent.md>}`.
    - `POST /api/consent`: records `consented_at` locally and in Supabase.
    - `POST /api/rooms`, `POST /api/join` and `POST /api/rooms/{id}/ready` give 403 `{"error": "consent required"}` until the user has consented.
    - `GET /api/rooms/{id}/survey` → `{"questions", "players": [other in-game names]}`: only for a seated person, only once the game is over.
    - `POST /api/rooms/{id}/survey {"answers": {...}}`: validated against the questions. It is stored in `<data_dir>/surveys/<room_id>.jsonl` and in Supabase `survey_answers`. One answer per user per room (a second gives 409).
  - The seat types are still never shown, survey included.

- [ ] **Step 1: Write the failing tests.**
  - `test_consent_required_to_create_or_join`.
  - `test_survey_after_game_only`.
  - `test_survey_players_excludes_self`.
  - `test_survey_once`.
  - `test_survey_answer_validated`: an unknown question id or name gives 400.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement it, with the pages in the game-room theme.
- [ ] **Step 4:** Run `pytest tests -q`, then every existing check:
  - `python -m senate.selfcheck && python -m poker.selfcheck && python selfcheck.py && python server.check.py`;
  - `node` on each `frontend/**/*.check.mjs`.

  Expected: all pass.
- [ ] **Step 5:** Update the README and the contract for consent and survey. Commit: `"Consent screen and post-game survey"`.
