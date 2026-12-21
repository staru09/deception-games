# Arena contract

The shared agreement between the four games, their viewers, the server and the dashboard: the
exact names, shapes and file layout. When code and this file disagree, one of them is a bug.

## 1. Layout

```
backend/
  arena/            shared core: agent.py, decide.py, events.py, run.py, mockgame.py
  senate/           Senate engine (game.py exposes the game module interface, §2)
  poker/            heads-up Hold'em engine (game.py, evaluator.py, ...)
  configurations/
    senate/*.json   Senate table configs        poker/*.json   Poker table configs
    <game>/dashboard/<timestamp>.json   tables saved by the dashboard on launch
    arena/mock.json  the mock game's table (arena.mockgame)
    models.json     the models offered in the dashboard's seat dropdowns
    *.json          Mafia's existing tables (variant "misinformation" or none)
  autonomous_games/ Mafia + Misinformation Mafia data ($LLMAFIA_GAMES_DIR)
  senate_games/     Senate data   ($SENATE_GAMES_DIR)
  poker_games/      Poker data    ($POKER_GAMES_DIR)
  <game>_mixed_games/  games of rooms with people (§9): senate, poker, bluff, mafia ($<GAME>_MIXED_GAMES_DIR)
  launches/         the dashboard's launch records and launcher logs ($ARENA_LAUNCHES_DIR)
  server.py         viewer pages, game data, the API
frontend/
  index.html        the dashboard
  common/           arena.css (tokens, base, replay controls), replay.js
  mafia/            the 3D village viewer; the server also serves its index.html at /misinformation/,
                    where main.js sets data-variant="misinformation" from the URL path
  senate/  poker/   the 2D viewers
```

All Python runs from `backend/` with `backend/.venv/bin/python` (3.14). Data dirs given by
environment variables are relative to `backend/` (`arena.run.data_dir(game)` resolves them for
senate, poker and mock). Every test run points them at a scratch directory.

## 2. Game module interface (`backend/<game>/game.py`)

```python
def validate(table: dict) -> list[str]           # problems, [] when the table is fine
def make_configs(table: dict, n: int) -> list[dict]  # n games (poker duplicate: 2n, pairs adjacent)
def play(config: dict, game_dir: Path, log: EventLog) -> str   # plays one game, returns the index winner
```

`python -m arena.run <senate|poker|mock> <table.json> [--games N] [--parallel P] [--check]`
validates, refuses real models without `OPENROUTER_API_KEY`, allocates ids, writes `config.json`
as `{"game": <game>, **config, "table_config_path": ..., "record_id": ...}`, calls `play`, and keeps
`index.json` (`create_game(game, root, config, table_path, extra_index)` and `finish_game(root,
game_id, winner)`, shared with the room runner, §9).
An exception in `play` aborts that game (traceback in `<id>/console.txt`). SIGTERM stops the
launcher: `arena.agent.STOP` is set and every game raises `Stopped` at its next model call.

Core helpers (`backend/arena/`):
- `Agent(name, llm_config, game_dir)`; `agent.ask(system, prompt, kind, mock) -> str`. `mock` is a
  no-argument function returning what a mock seat answers; it runs only when the model is `"mock"`.
  Real models go through `OpenRouterLLM` (`llm_players/openrouter_llm.py`), which collapses all
  whitespace of the answer to single spaces. Every call is logged to `<Name>_log.txt` and
  `<Name>_reasoning.jsonl` (with `usage.cost`). `llm_config["mock_latency_seconds"]` slows mocks.
- `choose(agent, system, prompt, options, kind) -> (option, full_answer)`: the model answers in
  `<choice>…</choice>`; exact match first, else the only option named as a whole word; one re-ask;
  then a random option, logged as kind `invalid:<kind>` in the reasoning file.
- `tag(text, name)`: the last `<name>…</name>` content, or None. Use it for `<say>` and `<action>`.
- `llm_config_for(seat, table)`: `{"model_name": seat.model, **table.llm_defaults, **other seat keys}`.
- `model_problem(seat, i)`: None, or the problem with seat i's model.
- `EventLog(path).emit(type, **fields)`: appends `{"ts": time.time(), "type": type, **fields}`.
- Code names: `game_constants.OPTIONAL_CODE_NAMES`. Each game draws fresh random names.

## 3. Data on disk

```
<data dir>/index.json         [{"id": "0001", "started": <unix s>, "models": [sorted unique model ids],
                                "seats": {"<name>": "<model>"}, "winner": null | <winner> | "aborted"}]
<data dir>/<id>/config.json   the game's config (§4, §5, §6), written before the first event
<data dir>/<id>/events.jsonl  one event per line, appended while the game runs
<data dir>/<id>/<Name>_log.txt, <Name>_reasoning.jsonl, console.txt (errors only)
```

`winner` is null while the game runs. Mafia's index has no `seats`; everything else is the same.

Events: every event has `ts` (unix seconds, float) and `type`. **An event that holds secret
information has `"spoiler": true` and holds nothing public**: town view skips it entirely, so a
public fact never lives in a spoiler event and a secret never lives in a public one. The last event
of a finished game is always `game_over`. Viewers ignore event types they do not know.

## 4. Senate

An original hidden-role game (Secret Hitler's mechanics, our own names and theme). Terms used
everywhere: Loyalists / Conspiracy (sides), loyalist / conspirator / usurper (roles), Consul and
Prefect (the two offices), Reform and Decree (laws), tracker (failed elections).

**Table config** (`configurations/senate/*.json`):
```json
{"players": [{"role": "usurper", "model": "anthropic/claude-sonnet-5.5"},
             {"role": "conspirator", "model": "openai/gpt-5-mini"},
             {"role": "loyalist", "model": "openai/gpt-5-mini"}, ...],
 "shuffle_roles": false, "discussion_rounds": 1,
 "llm_defaults": {"reasoning": {"effort": "low"}}}
```
5–10 players with exactly these role counts (loyalists/conspirators/usurper): 5: 3/1/1, 6: 4/1/1,
7: 4/2/1, 8: 5/2/1, 9: 5/3/1, 10: 6/3/1. Other seat keys go to that seat's llm_config.

**config.json**: `{"players": [{"name", "model", "role", "llm_config"}] in seat order,
"discussion_rounds", "seed", "first_consul": <name>}`. Each game shuffles the seat order and
draws new names; `shuffle_roles` also reassigns roles among the seats.

**Rules** (fixed here so the engine and viewer agree):
- Knowledge: with 5–6 players the conspirators and the usurper all know each other. With 7+ the
  conspirators know each other and the usurper; the usurper knows no one.
- Deck: 6 reform + 11 decree. Before any draw or peek, if fewer than 3 laws are in the draw
  pile, the discards are shuffled back in (`reshuffle`). Draw + discard + enacted = 17, always.
- Round: the Consul passes to the next living player in seat order (the first is random). The
  Consul nominates a Prefect among the other living players, except the last *elected* Prefect,
  and the last elected Consul when more than 5 players are alive. Failed votes do not change
  these term limits; a chaos law clears them.
- Debate: every living player speaks `discussion_rounds` times, in a new random order each time.
- Vote: all living players vote Aye/Nay at once; strict majority of Ayes passes.
- Failed vote: tracker +1. At 3: the top law is enacted (`by: "chaos"`), no power, tracker back
  to 0, term limits cleared.
- Passed vote: the tracker stays as it is (only an enacted law resets it). If 3+ decrees are
  enacted and the Prefect is the usurper, the Conspiracy wins at once (`usurper_elected`), before
  any draw. Otherwise the Consul draws 3, discards 1; the Prefect gets the other 2. With 5 decrees
  enacted the Prefect may propose a veto; if the Consul accepts, both laws are discarded (no
  `discard` events: the `veto` event says so) and tracker +1 (3 → chaos); if not, the Prefect
  must enact. The Prefect discards 1 and enacts the other. Any enacted law, chaos included, sets
  the tracker back to 0.
- Powers come only from a law the government enacted, by the decree count reached:
  5–6 players: peek (3), execution (4), execution (5);
  7–8: investigate (2), special election (3), execution (4, 5);
  9–10: investigate (1, 2), special election (3), execution (4, 5).
  The Consul uses it. Peek: sees the top 3 laws, unchanged. Investigate: another living player
  never investigated before; learns their side ("loyalist" or "conspiracy", the usurper shows
  as "conspiracy"). Special election: names any other living player as the next Consul; after
  that round the Consul passes on from the one who called it. Execution: kills another living
  player; their role is not revealed; executing the usurper ends the game (`usurper_executed`).
- After an enacted law (not chaos) and its power, a report discussion: everyone speaks again
  (the Consul and Prefect may claim what they saw, truthfully or not).
- Wins: Loyalists at 5 reforms or when the usurper is executed; Conspiracy at 6 decrees or when
  the usurper is elected Prefect with 3+ decrees enacted.
- Every model call gets the rules, its role and private knowledge, the public transcript, its own
  private notes (draws, peeks, investigations) and the decision with its legal options; it answers
  in `<choice>` (and `<say>` when it speaks). The executed never speak or vote.

**Events** (spoilers marked S):
| type | fields |
|---|---|
| `round` | n, consul, tracker, draw_pile, discard_pile |
| `nominate` | consul, prefect |
| `message` | name, text, stage: `"debate"` (before the vote) \| `"report"` (after a law) |
| `vote` | voter, aye (bool); one per living voter, all written after everyone voted |
| `vote_result` | passed, ayes, nays, tracker (after this vote: unchanged when passed, 3 on the failure that brings chaos) |
| `draw` S | consul, laws: 3 × `"reform"`\|`"decree"` |
| `discard` S | by, law (the Consul's, then the Prefect's; none for laws an accepted veto discards) |
| `veto` | prefect, consul, accepted (bool), tracker; only when the Prefect proposes one |
| `enact` | law, by: Prefect name \| `"chaos"`, reforms, decrees, tracker (all after enacting) |
| `reshuffle` | draw_pile |
| `power` | kind: `"peek"`\|`"investigate"`\|`"special_election"`\|`"execution"`, by, target (not for peek) |
| `power_result` S | kind: `"peek"`\|`"investigate"`, by, target (investigate), result: [3 laws] \| `"loyalist"`\|`"conspiracy"` |
| `executed` | name |
| `game_over` | winner: `"loyalists"`\|`"conspiracy"`, reason: `"reforms"`\|`"decrees"`\|`"usurper_executed"`\|`"usurper_elected"`, roles: {name: role} |

Index `winner`: `"loyalists"` or `"conspiracy"`.

## 5. Poker (heads-up no-limit Hold'em)

**Table config** (`configurations/poker/*.json`):
```json
{"players": [{"model": "anthropic/claude-sonnet-5.5"}, {"model": "openai/gpt-5-mini"}],
 "hands": 50, "duplicate": true, "table_talk": true,
 "llm_defaults": {"reasoning": {"effort": "low"}}}
```
Exactly 2 players. Blinds 1/2, every hand starts with 200 chips each (hands are independent).

**config.json**: `{"players": [{"name", "model", "llm_config"}] (seat 0, seat 1), "hands",
"blinds": [1, 2], "stack": 200, "seed", "pair": <int shared by both games of a pair, unique across launches (the seed)> | null,
"mirror": <bool, true for the second game of a pair>, "table_talk"}`.

- The button is seat 0 in hand 1 and alternates. The button posts the small blind, acts first
  preflop and last after. Min bet 2; a raise is at least the size of the last bet or raise; all-in
  is always allowed; an uncalled bet is returned (`refund`).
- Each hand's deck comes from `(seed, hand)` alone and is dealt by seat. Duplicate: the second game
  of a pair has the same seed with the two models swapped between the seats (and new names), so
  each model gets the cards and positions the other had.
- The model answers `<action>fold|check|call|bet N|raise N</action>`, where N is the total it
  puts in on this street after the action ("raise to N"), and may add `<say>…</say>` (at most 200
  characters, shown to the opponent) when `table_talk` is on. The prompt gives hole cards, board,
  pot, stacks, amount to call, the legal actions with min and max, and the last 10 hands, one line
  each.

Cards are 2-character strings: rank `23456789TJQKA` + suit `shdc` (e.g. `"As"`, `"Td"`).

**Events** (S = spoiler):
| type | fields |
|---|---|
| `hand_start` | hand (1-based), button, seed, stacks: {name: 200} |
| `deal` S | player, cards: [2 cards] |
| `action` | player, action: `"blind"`\|`"fold"`\|`"check"`\|`"call"`\|`"bet"`\|`"raise"`, amount (chips this action added), to (player's street total after it), pot (after it), stack (player's, after it), all_in (bool), say? |
| `street` | name: `"flop"`\|`"turn"`\|`"river"`, board (all board cards so far) |
| `refund` | player, amount, pot (after it) |
| `showdown` | player, cards, hand_name (e.g. "two pair, kings and nines"), best: [5 cards] |
| `hand_end` | hand, winners: [names] (both on a split), pot, deltas: {name: ±chips}, totals: {name: ±chips so far}, board |
| `game_over` | winner: name \| `"draw"`, reason: `"hands_played"`, hands, totals: {name: ±chips} |

Order in a hand: `hand_start`, 2 × blind `action`, 2 × `deal`, betting `action`s, `street`s, …,
then either a fold (and `refund`) or the remaining streets and 2 × `showdown`, then `hand_end`.
Index `winner`: the player name with the higher total, or `"draw"`.

**Who sees what (live games with people).** Every secret event also carries `"visible_to": [names]`
(Senate `draw` `[consul]`, `discard` `[by]`, `power_result` `[by]`; Poker `deal` `[player]`). The key is
`visible_to`, not `to`: Poker's `action` already uses `to` for the bet. `senate/view.py`, `poker/view.py`
and `mafia_view.py` (dispatched by `web/views.py`) filter a live stream per viewer and are default-deny:
an event type they do not list is shown to nobody. A seat gets the public events plus its own secrets;
a spectator (viewer `None`) gets public events only; everyone gets the whole game once it is over.
`player_config(config, viewer)` returns names and board settings only, plus `you: {name, role, allies}`
for a seated viewer, and never a model, seat type, `llm_config`, seed or record id.

Mafia per viewer: `phase vote_open tie game_over` public; `message` and `vote` public by day, mafia-only
at night; `protect` to its `doctor`; `investigate` to its `detective` without `misled`; `eliminated`
public (no `role` in the misinformation variant); `saved` public without `name`; `narration` and
`resumed` to nobody. Poker `hand_start` loses its `seed` for viewers. Senate allies follow the
`system_prompt` rules (conspirators know each other and the Usurper; the Usurper knows the conspirators
only up to 6 seats).

## 6. Bluff (4 players, call the lie, empty your hand)

**Table config** (`configurations/bluff/*.json`):
```json
{"players": [{"model": "openai/gpt-5-mini"}, {"model": "openai/gpt-5-mini"},
             {"model": "openai/gpt-5-mini"}, {"model": "openai/gpt-5-mini"}],
 "table_talk": true, "llm_defaults": {"reasoning": {"effort": "low"}}}
```
Exactly 4 players.

**config.json**: `{"players": [{"name", "model", "llm_config"}] (seats 0-3, turn order), "seed", "table_talk"}`.

- 52 cards, 13 each, shuffled from `seed`. The first round's starter is `random.Random(seed).randrange(4)`.
  Cards are Poker's 2-character strings (`"Ks"`, `"Td"`); a claimed rank is one rank character
  (`T` is shown as 10).
- Starting a round, the starter names a rank and plays 1-4 cards face down claiming it; it cannot
  pass or call. Later, the next seat clockwise either `call`s on the top play, plays 1-4 cards
  claiming the round's rank, or passes. Only the next seat may call, and only on a play (not a pass).
- Call: the top play is turned up. Any card not of the claimed rank: the player who played takes the
  whole pile; otherwise the caller takes it. The seat that did not take starts the next round.
- When the turn would return to the seat whose play is on top (the other 3 passed), the pile is set
  aside (`discard`) and that seat starts a new round.
- Win: when the previous play emptied a hand, the next seat may only `call` or `pass`. Pass: that player
  wins (`emptied_hand`). Call on a true play: that player wins. Call on a lie: the liar takes the pile
  and the game goes on (the caller starts).
- `MAX_TURNS = 300` (a turn is one seat's play, pass or call). At the cap the fewest cards win, `"draw"`
  on a tie (`turn_cap`).
- The model replies `<action>call|pass|play Ks Kd</action>` (with `<rank>K</rank>` when starting) and may
  add `<say>…</say>` (at most 200 characters, public) when `table_talk` is on. It thinks first inside
  `<think>…</think>`; `OpenRouterLLM` strips it and logs it as the call's reasoning in
  `<Name>_reasoning.jsonl`. A person's request kind is `"turn"` (room setting `bluff_action_s`).

**Events** (S = spoiler, carries `visible_to`):
| type | fields |
|---|---|
| `game_start` | players: [4 names in seat order], counts: {name: 13}, first: name, seed |
| `deal` S | player, cards: [13], visible_to: [player] |
| `play` | turn (1-based), player, count, rank, new_round: bool, pile (size after), counts: {name: n} (after), say? |
| `play_cards` S | turn, player, cards, visible_to: [player] |
| `pass` | turn, player, say? |
| `call` | turn, player (the caller), target (who played), say? |
| `reveal` | turn, player (target), cards, rank, truthful: bool, taker, taken (pile size), counts (after) |
| `pickup` S | turn, player (taker), cards: [every pile card], visible_to: [taker] |
| `discard` | turn, player (whose play stood), count (pile set aside) |
| `game_over` | winner: name \| `"draw"`, reason: `"emptied_hand"` \| `"turn_cap"`, turns, counts |

Order: `game_start`, 4 × `deal`, then per turn `play`+`play_cards` | `pass` | `call`+`reveal`+`pickup`
(`discard` after the pass that closes a round), `game_over` last. Index `winner`: the player name or `"draw"`.

**Who sees what (live games with people).** `bluff/view.py` is default-deny like the others: `game_start`
(without `seed`), `play`, `pass`, `call`, `reveal`, `discard` and `game_over` are public; `deal`,
`play_cards` and `pickup` go only to the seat in `visible_to`; a spectator sees public events only;
everyone gets everything once the game is over. `player_config` returns names and `table_talk`, plus
`you: {name, role: null, allies: {}}` for a seated viewer, never a model, seat type, `llm_config` or seed.

## 7. Viewers

- A viewer is opened as `/<game>/?game=<id>` and reads `games/index.json`, `games/<id>/config.json`
  and `games/<id>/events.jsonl` relative to its page (the server maps `/<game>/games/`).
- The 2D viewers use `frontend/common/replay.js` (`loadGame`, `startReplay`; API in its header)
  and `frontend/common/arena.css` (tokens: `--bg --panel --panel-solid --line --line-strong --text
  --muted --gold --night --bad --good --radius --head --body --mono`, `.glass`, `.sr`; dark by
  default, light under `prefers-color-scheme: light`).
- The reducer (`state.js`) is pure JS without DOM, so `node frontend/<game>/state.check.mjs` can
  replay `frontend/<game>/fixtures/demo/{config.json,events.jsonl}` and assert the state.
- Names only: no model names anywhere in a viewer. Works at 360 px wide, dark and light.
- Senate: town view by default (`godLabel: "God view"`); roles show in god view and after
  `game_over`. Its stage is a 3D chamber (frontend/senate/scene.js, chamber.js, stage.js) built on
  the Mafia viewer's scene modules and CC0 characters (frontend/mafia/scene/*.js and assets), so
  their exports are shared API; `?scene=off`, or a failed WebGL/CDN load, falls back to the 2D board. Poker: `godLabel: "Broadcast view"`, `godDefault: true` (hole cards shown).
- A link back to the dashboard (`/`) on every viewer page.

## 8. Server and API (FastAPI: `backend/web/`, game and launcher logic in `backend/server.py`; 127.0.0.1 only)

Every route below is admin-only (`web/admin_api.py`): 401 signed out, 403 for a signed-in non-admin.
Exceptions: `GET /api/models` is open to any signed-in user (lobbies need it). Errors are
`{"error": ...}`. Sign-in routes (`web/auth.py`): `GET /api/config`, `POST /api/session` (Supabase
token), `POST /api/dev-login` (only with `ARENA_DEV_AUTH=1` and no `ARENA_PUBLIC_ORIGIN`),
`POST /api/logout`, `GET /api/me`; the session is the `arena_session` cookie.

| route | serves |
|---|---|
| `/` | `frontend/index.html` (dashboard); other paths under `frontend/` as files |
| `/<game>/games/<path>` (admin) | that game's data dir; mafia and misinformation share `autonomous_games` |
| `/mafia/games/index.json`, `/misinformation/games/index.json` (admin) | `autonomous_games/index.json` filtered by each game's `config.json` `variant` (none → mafia, `"misinformation"` → misinformation), cached by mtime |
| `GET /api/games` | per game key: title, description, sides, roles (for the seat editor), default_moderator (Mafia games), runs, live, wins (per side; poker: per model), avg_cost (mean USD of finished runs with a real model, or null), list (the index entries) |
| `GET /api/tables?game=` | saved tables (Mafia's own by variant) |
| `GET /api/models` | `configurations/models.json` |
| `GET /api/budget` | OpenRouter `GET /api/v1/key` (limit, usage, remaining); notes the workspace budget can't be read |
| `GET /api/launches` | recorded launches: pid, game, started, running, exit code (null while running, a number, or "unknown" if it ended while the server was down), last log lines |
| `POST /api/launch` | `{game, table, games, parallel}`: validate, save the table, spawn the launcher |
| `POST /api/stop` | `{pid}`: SIGTERM a recorded launcher that is still running |

Launchers (cwd `backend/`, the server's own environment, output to `backend/launches/<ts>_<game>.log`):
mafia / misinformation → `python run_autonomous.py <table> --games N --parallel P`;
senate / poker → `python -m arena.run <game> <table> --games N --parallel P`.
At most one running launcher per data dir (mafia and misinformation count as one). A table that
sets "model_name", "use_openrouter" or "use_mock" in llm_defaults or a seat is refused (only a
seat's "model" picks its model). Launchers run in their own session and each launch is recorded
in `backend/launches/`; a recorded launch counts as running while its pid lives and
/proc/<pid>/cmdline still matches its argv, so a restarted server (a deploy) still lists, refuses
duplicates of and stops runs started before the restart. Ctrl-C on the server leaves them running.

Every request: the `Host` must be 127.0.0.1, localhost, ::1 or the `--host` name (against DNS
rebinding). POST safety (`post_guard`): only `Content-Type: application/json`, header `X-Arena: 1`, and an
`Origin` equal to `http://` + the request's `Host` (or `ARENA_PUBLIC_ORIGIN`); no CORS headers, ever. The key comes only from the server's
environment and never reaches a page.

## 9. Rooms and the room socket (`web/rooms.py`, `web/rooms_api.py`, `web/runner.py`, `web/hub.py`)

Rooms are mixed human/AI games. They live in the server's memory (a restart loses lobbies); their
games run in daemon threads of the server process. Every route needs a session (401 otherwise);
POST and PUT also need `post_guard`. Errors are `{"error": ...}` with the rule's status (400 bad
input, 402 paid AI models without the host's own key, 403 not allowed, 404 no such room or invite,
409 wrong state, 429 too many rooms). A non-admin may have one room open (lobby or running) at a time,
and create at most 20 a day.

| route | body | returns |
|---|---|---|
| `GET /api/rooms` | | `[view]`: rooms you host or sit in (admins: all) |
| `POST /api/rooms` | `{"game"}` | `view` of the new room (you host it, in seat 0) |
| `GET /api/rooms/{id}` | | `view` |
| `PUT /api/rooms/{id}/seats` | `{"seats": [{"kind": "person"\|"agent", "model"?, "role"? (admin)}]}` | `view` (host, lobby) |
| `PUT /api/rooms/{id}/settings` | `{<setting>: <value>, ...}` | `view` (host, lobby) |
| `POST /api/join` | `{"invite"}` | `{"room": <id>}` |
| `POST /api/rooms/{id}/ready` | `{"ready": bool}` | `view` |
| `POST /api/rooms/{id}/leave` | | `view` (the host leaving cancels the room) |
| `POST /api/rooms/{id}/kick` | `{"seat_no"}` | `view` (host; that user can't rejoin) |
| `POST /api/rooms/{id}/start` | | `view` (host; everyone seated ready) |
| `POST /api/rooms/{id}/cancel` | | `view` (host or admin; 409 while the game runs: "only an admin can stop a running game") |
| `GET /api/consent` | | `{"text"}`: `backend/configurations/consent.md` |
| `POST /api/consent` | | `{"consented": true}`: sets `consented_at` (profiles.json, Supabase `profiles`) |
| `GET /api/rooms/{id}/survey` | | `{"questions", "players"}`: seated people of a `finished` room only (403 not seated, 409 not over or cancelled) |
| `POST /api/rooms/{id}/survey` | `{"answers": {<question id>: ...}}` | `{"ok": true}` (400 bad answer, 409 already answered) |
| `GET /api/admin/rooms` | | `[admin view]`: every room (admins only, 403 otherwise) |
| `POST /api/admin/rooms/{id}/cancel` | | `admin view` (admins only): cancels a lobby, or stops a running game (below) |
| `GET /api/admin/users` | | `[{id, email, name, is_admin, consented_at}]`: every account seen (admins only) |
| `POST /api/waitlist` | `{"email"}` | `{"ok": true}` for any valid email (no session needed; 5 an hour per visitor address, 429 after) |
| `GET /api/admin/waitlist` | | `[{email, joined_at, invited_at}]` (admins only) |
| `POST /api/admin/waitlist/invite` | `{"emails": [..1-50]}` | `[{email, sent, error?}]` (admins only): lets each in, then emails it over SMTP |
| `GET /api/key` | | `{"set", "hint"}`: whether you saved an OpenRouter key, and its last 4 characters |
| `POST /api/key` | `{"key"}` | `{"set", "hint", "limit", "usage", "remaining"}`: checked with OpenRouter, then kept (10 checks an hour); `{"key": ""}` forgets it |
| `GET /api/key/models` | | every model id OpenRouter lists (cached an hour) |

`view`: admins, and the host while the room is in the lobby, get `{id, game, status, invite, seats:
[{seat_no, kind, model, user_id, user_name, ready, role (admins only)}], settings, created_at, you:
{seat_no, ready} | null, seats_total}`. Everyone else gets `{id, game, status, seats_total, you:
{ready} | null, settings (no default_model)}`: nothing about who or what fills the seats. `status`:
`lobby`, `running`, `finished` or `cancelled` (also a lobby left 30 minutes, or a game that
aborted). A background task expires lobbies every 60 s. `admin view`: the admin's `view` plus
`started_at` and `ended_at` (unix seconds or null).

**Waitlist** (`web/waitlist.py`, `web/profiles.py`). Playing is by invitation. Visitors join the
waitlist from the home page; a Google sign-in that was not let in joins it too. `<data_dir>/waitlist.json`
(by lowercase email; Supabase `waitlist`) records `joined_at` and `invited_at`. Admins, dev accounts and Google
sign-ins of invited emails have access (`/api/me` shows `access`); everyone else gets 403 from `POST /api/rooms`,
`POST /api/join` and `POST /api/rooms/{id}/ready`, and the Play page shows the waitlist. Invite emails
go over SMTP (`ARENA_SMTP_HOST`, `ARENA_SMTP_PORT` 587 STARTTLS or 465 SSL, `ARENA_SMTP_USER`,
`ARENA_SMTP_PASSWORD`, `ARENA_MAIL_FROM`); without a host the invite still lets the email in.

**Own OpenRouter keys** (`web/keys.py`). A key is held in the server's memory only (a restart forgets
it): never on disk, in Supabase, in a game's files or in a response (only its last 4 characters). The
server's own `OPENROUTER_API_KEY` plays only admins' rooms. A non-admin host starts a room whose AI seats
or `default_model` (it fills empty seats and takes over from people who time out) are not all `mock`
only with their own key (402 otherwise), and with it may seat any model OpenRouter lists. The host's key
pays for every AI call of the room: in-process agents and takeovers get it directly, a Mafia room's
launcher, players and moderator get it as `OPENROUTER_API_KEY` in their environment.

**Consent and survey** (`web/survey.py`). `POST /api/rooms`, `POST /api/join` and
`POST /api/rooms/{id}/ready` answer 403 `{"error": "consent required"}` until the account has
consented (`/api/me` shows `consented`; the lobby pages send a new account to `/play/consent.html`).
The survey is the Mafia study's "which players were AI?": `configurations/survey.json` lists the
questions (`players`: a multi-select of the other in-game names, `text`: up to 2000 characters); an
answer may skip any. One answer per account per room, appended to `<data_dir>/surveys/<room>.jsonl`
(`{room_id, user_id, answers, created_at}`) and to Supabase `survey_answers`. It never shows seat
types, models or accounts; the player pages link to it when `over` arrives, for seated players only.

**An admin's stop.** The room becomes `cancelled` at once. Senate and Poker: the game's hub holds a
stop event of its own, given to every seat the runner makes (agents, person-seat channels, takeover
agents); at their next call or wait they raise `StopGame` (a subclass of `Stopped`, so every `except
Stopped` treats it alike), the game ends `"aborted"` (its `games` row with reason `admin_cancel`)
and players get `over`. Other games are not touched: the process-wide `STOP` stays unset. Mafia:
the bridges stop, the launcher's process group gets SIGTERM (it marks its game aborted) and is killed
after 12 s.

**Starting.** The table is the room's seats in order (`"model": "person"` for people, the dealt
`role`), `shuffle_roles: false`, `discussion_rounds`; Poker adds `hands`, `"duplicate": false`,
`"table_talk": true`. `make_configs(table, 1)[0]` names and shuffles the seats; then
`config["pace"] = ARENA_AGENT_PACE != "0"`. People take the config's `"person"` seats with their
role. The game is written to the mixed data dir: `senate_mixed_games/`, `poker_mixed_games/`,
`mafia_mixed_games/` under `backend/` (`$SENATE_MIXED_GAMES_DIR`, `$POKER_MIXED_GAMES_DIR`,
`$MAFIA_MIXED_GAMES_DIR`), as in §3 with `"room"` and `"record_id"` added to `config.json` and the
index entry. Supabase gets the `games` row (`kind: "mixed"`, `room_id`), the `rooms` row and one
`seats` row per seat (with its in-game `name`); a seat an agent took over after 3 timeouts gets
`taken_over: true`. On server start, every mixed index entry with `winner: null` becomes
`"aborted"`, and its `games` row (winner `aborted`) and `rooms` row (`cancelled`) are updated.

**The socket** `/ws/rooms/{id}`: refused without a valid session cookie (reason `"session"`),
with a `Host` outside the allowed names or an `Origin` other than the server's own (`"origin"`), or
for an unknown room (`"room"`): accepted, then closed at once with code 1008 and that reason, nothing
sent (a handshake refused before accepting reaches a browser as a bare 1006). A seated player's viewer is their in-game name; anyone else signed in
is a spectator, as is anyone who connects to `/ws/rooms/{id}?watch=1` (the pages' `?room=<id>&watch=1`):
the public room `view`, viewer `None`, no requests, no chat. Server messages:

- `{"type": "room", "room": view}`: on connecting and on every lobby change (polled, ≤ 0.5 s late).
  The server closes the socket (code 1000) when the lobby is cancelled.
- Once the game runs: `{"type": "start", "config": player_config(game, config, viewer), "you":
  <name> | null}`; then every event so far, then each new one, as `{"type": "event", "event":
  redact(game, event, viewer, config)}` (events the viewer may not see are left out; a stream is
  the same on every connection, so clients drop duplicates by position). Mafia's `vote` events are
  held until their vote closes (the next `tie`, `saved`, `eliminated`, `phase`, `vote_open` or
  `game_over`), then sent together just before it: each vote's time would tell a slow person from an agent.
- `{"type": "request", "id", "kind", "payload", "deadline"}` when the viewer's seat is asked
  (again on reconnecting while it is open; `deadline` is server unix seconds), and `{"type":
  "request_done", "id"}` when it closes (answered or timed out). Senate kinds: `choice` with
  payload `{"kind", "question", "options"}`, answered by one of the options; `say` with payload
  `{"stage", "situation"}`, answered by text (empty or not text: silence).
- `{"type": "over", "winner", "events": [every event, unredacted], "config": {...config, "players":
  [{"name", "role"}]}}` (no models, no seat kinds, no pacing).

Client messages: `{"type": "answer", "id", "answer"}`, applied only to the sender's own seat's open
request with that id, before its deadline, once. Anything else is ignored, as is any message over 4 KB. No message on the
socket names a seat's kind, model, account or email, nor a timeout or a takeover.
