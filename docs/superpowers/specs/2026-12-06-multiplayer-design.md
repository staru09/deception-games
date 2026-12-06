# People at the table: accounts, lobbies and mixed games

Design, 2026-12-06. Status: for approval.

## Intent

The arena runs four deception games (Mafia, Misinformation Mafia, Senate, Poker) with AI agents in every seat. Next, **people play alongside the agents**:

- a person signs in with Google;
- they open a room for one of the four games and set every seat to "person" or "agent (model X)";
- the room waits in a lobby until the people seats are filled;
- the game starts, each person plays their seat from the browser, and the result is saved like any other game.

This is a research project: the records of mixed games feed the same analysis as the AI-only games.

## Goals

- Google sign-in through Supabase; every player has an account.
- A lobby per room: choose the game, add or remove seats within the game's limits, set each seat to person or agent, invite people by link, ready up, start.
- All four games playable with any mix of people and agents, from one person to all people.
- Each person sees only what their seat may know: their role, cards and private notes, and the public game.
- Every game, mixed or AI-only, is recorded in Supabase: who sat where (person or model), every event, and the result.
- The current AI-only experiments, viewers and analysis keep working.

## Non-goals (for now)

- **Cost and API controls** (who may start paid agent seats, budgets). Deferred by the owner; to be designed later.
- **Poker tables bigger than two seats.** Poker stays heads-up; a person can take either seat. Bigger tables (3 to 9 seats, side pots) are a possible later step.
- Matchmaking with strangers, rankings, chat outside games, mobile apps.

## Anti-goals: this fails if

- a player can see anything their seat must not know: another player's role or cards, the deck, a night action, an agent's reasoning, or the god view of a live game;
- a slow or failing Supabase write stalls or breaks a game in progress;
- the AI-only experiments stop working or their records change format without the analysis following.

## Constraints from the current code

- **Server:** `backend/server.py` is a minimal stdlib server, listening on localhost only, reached by SSH tunnel. It serves the game folders openly. Those folders hold every hidden role, card and prompt.
- **Senate and Poker** run in-process (one thread per game). Every decision goes through `Agent.ask()` / `choose()` in `backend/arena/`, so a seat can be swapped for a person.
- **Mafia and Misinformation Mafia** run as separate processes: a manager (`mafia_main.py`) and one process per agent (`llm_interface.py`). They talk through per-player files (`<Name>_chat.txt`, `<Name>_vote.txt`, `<Name>_status.txt`, chat-room files). The original research code had people playing through these same files, so a person's seat needs no process: the server reads and writes those files for them.
- **Events:** every game writes `events.jsonl`. Secret events carry `"spoiler": true`, which is either visible to everyone (god view) or no one. People need finer rules: "only this player".
- **The contract:** `docs/ARENA_CONTRACT.md` fixes events, data layout and API, and must be updated with every change below.

## Approaches considered

How live updates reach players, and where secrets are filtered:

- **A. The game server owns everything live; Supabase stores accounts and records.** *Chosen.* The game server runs games and lobbies, holds the hidden state, sends each player only what they may see over a live connection, and writes the records to Supabase. Secrecy is enforced in one trusted place.
- **B. Supabase carries the live updates** (database rows and Supabase live updates, with access rules per row). Less server code, but every secret depends on database access rules being exactly right for each event type, and Mafia chat would write heavily to the database. Rejected.
- **C. Lobby on Supabase live updates, games on our server.** Two live systems to build and keep in step. Rejected.

The owner chose A: "the game engine should handle this and update Supabase so records are saved".

## Decisions

### Owner's decisions

- **Database:** Supabase (Postgres).
- **Sign-in:** Google, through Supabase Auth.
- **Live updates:** the game server, as in approach A. The game server writes the records to Supabase.
- **Seats:** add or remove seats in every game, within each game's limits. Each seat is a person or an agent.
- **Poker stays heads-up** (2 seats).
- **Who is a person stays secret.** Players are not told which seats are people and which are agents, as in the original Mafia study, where players guessed the AI afterwards. The agents are not told that people are at the table either: their prompts stay as in the AI-only games, so their play stays comparable. (The owner said "keep it secret"; reading it as covering the agents too is the writer's call.) What this changes is in "Keeping seat types secret" below.
- **The consent screen and the post-game survey come later,** at the end of the build (step 6).
- **The other proposals were accepted as stated:**
  - replace the server;
  - close the open game folders;
  - an admin and player split;
  - invite link and ready-up;
  - an agent fills an empty seat;
  - turn timers;
  - per-player views with controls;
  - reconnecting;
  - record people and agents;
  - spectators, an admin page and limits on room creation;
  - end-to-end tests with scripted players;
  - the build order below.

### Proposed calls, for the owner to check

1. **The server is FastAPI with WebSockets**, served by uvicorn: one process that runs the lobbies and the games.
   - It keeps serving the existing frontend files.
   - The game folders are no longer served openly.
   - The current dashboard and its API move over and become admin-only.
2. **The browser talks to Supabase only to sign in.**
   - Everything else goes through the game server. The server checks the player's Supabase login token on every request and on every live connection.
   - The server writes to Supabase with the service key, which never reaches a browser.
   - Database access rules deny every table to browsers.
3. **Tables (Postgres):**
   - `profiles`: account id, display name, `is_admin`.
   - `rooms`: game, host, status (`lobby`, `running`, `finished`, `cancelled`), settings, invite code.
   - `seats`: room, seat number, `person` or `agent`, user id or model, role (when the table fixes roles), ready.
   - `games`: room, game type, config, started, ended, winner, reason.
   - `game_events`: game, sequence number, time, type, data, and which seats may see it.
   - The agents' prompt and reasoning files go to Supabase Storage when a game ends.
4. **Records never block a game.** Events go into a queue in memory. A background writer sends them to Supabase in batches and retries on failure.
   - The game keeps writing its local files as today, as the fallback and for the existing analysis.
   - Results are written when a game ends.
5. **Visibility per event.** Each secret event names who may see it, for example `"to": ["Rosa"]` for Rosa's hole cards or the Consul's draw.
   - A player gets public events plus events addressed to their seat.
   - Spectators of a live game see public events only.
   - Everyone sees the full game (god view) once it has ended.
   - This replaces the single `spoiler` flag and is added to the contract.
6. **People's seats in Senate and Poker.**
   - A `PersonSeat` takes the place of `Agent`. It sends the decision (the question and its legal options) to that player and waits for the answer.
   - The engines pass the legal options as structured data, not only as prompt text, so the page can show buttons and a bet slider.
7. **People's seats in Mafia.**
   - The server joins the game for the person by writing their status file.
   - It relays their chat lines and votes into their files.
   - It sends them the chat rooms they may read: day chat, plus night chat for the mafia, and announcements.
   - It shows them their private notes.
   - No process runs for a person's seat.
8. **Turn timers.** These defaults are settings per room:
   - Poker: 30 s per action.
   - Senate: 45 s per decision and 60 s to speak.
   - Mafia: the day and night lengths of the room (2 and 1 minutes today; perhaps longer with people).

   On timeout the seat makes a default move:
   - check, else fold;
   - Senate: a random legal choice;
   - say nothing.

   After 3 timeouts in a row, an agent (the room's default model) takes over the seat for the rest of the game, and that is recorded.
9. **Empty seats and leaving.**
   - **Unfilled seats at the start:** the host starts when ready. A people seat still empty at the start becomes an agent seat.
   - **Reconnecting:** a player who disconnects can reconnect to their seat and receives the events they missed.
   - **Dropped players:** while a player is away, their timer runs as usual.
10. **Lobby rules.**
    - The host sets up the seats; seat counts follow each game's limits:
      - Mafia and Misinformation Mafia: 4 or more.
      - Senate: 5 to 10, with roles from its table of role counts.
      - Poker: 2.
    - People join by invite link and mark themselves ready.
    - The host can remove a person from a seat before the start.
    - Rooms not started within 30 minutes are cancelled.
11. **Spectators:** signed-in users with the link may watch a live game in the public view.
12. **A server restart aborts the games running with people.** They are marked aborted in Supabase. AI-only runs started from the admin dashboard keep their current behaviour: they run in their own launcher processes and survive a restart.
13. **Frontend:**
    - Plain ES modules, as today. supabase-js is loaded from a CDN at a pinned version, for sign-in only.
    - New pages: sign-in, the room list and lobby, and a player page per game.
    - Each player page is the existing viewer as the board, plus a panel of the controls for that game:
      - Mafia: chat box and vote.
      - Senate: nominate, vote, discard, enact, veto, powers, speak.
      - Poker: fold, check or call, bet with a slider, table talk.
    - The bright game-room theme of the home page carries over to these new pages.
14. **Roles in rooms with people are always dealt at random.** A host who set the roles would know every other player's role. Only an admin may fix roles, for a planned experiment.
15. **Mixed games are kept apart from the AI-only data.**
    - Each game has its own data folders (for example `senate_mixed_games/`) and its `games` rows are marked mixed.
    - A person's seat records `"model": "person"` and the account id.
    - The current analysis keeps counting AI-only games only. Separate folders also keep games running inside the server from sharing an `index.json` with a launcher process.
16. **Poker with a person is single games, not duplicate pairs:** a person who has seen the cards can't play the mirrored game fairly. The default is 20 hands, a room setting.
17. **Supabase gets every new game,** whether started from the website, the admin dashboard or the command line. The records writer is part of the event log, so launcher processes write through it too. The games already on disk stay as files; loading them can be a small script later.
18. **Mafia's waits get timeouts.** The Mafia manager waits for every vote and night action with no time limit. A person's missed vote or night action becomes a random legal pick, as in Senate.
19. **Hosting:** development runs on localhost. Supabase and Google allow localhost sign-in for testing. A public address with HTTPS is needed only for launch (step 5).

### Keeping seat types secret

These follow from the owner's decision. The details of each are the writer's calls.

- **The lobby:**
  - The host sees the seat setup they made.
  - Everyone else sees only how many seats are filled and ready ("4 of 6 ready"), not who has joined or which seats are agents.
  - At the start, seats are shuffled and every player gets a random in-game name, as today. Even the host can't tell which in-game name is a person.
- **Nothing reveals a seat type:**
  - **Events:** no event or message mentions seat types, connections, disconnections, timeouts or agent takeovers.
  - **Timeouts:** a timed-out person's default move looks like any other move.
- **Agents act at a human pace in mixed games:**
  - before each move, an agent waits a random thinking time;
  - before each message, it also waits a typing time for the message's length.

  The builder picks the ranges, matched to how long people take within the timers. Mafia already has typing pauses.
- **After the game:**
  - Players see the full game (roles, cards, night actions), but never the seat types or the accounts behind the in-game names.
  - Spectators never see seat types either.
  - Only admins see seat types and accounts, in Supabase.

## Build order

Each step is usable on its own.

1. **Foundation.**
   - The new server, with all current pages and the admin dashboard working as before.
   - Supabase project and tables, and Google sign-in.
   - The records writer for AI-only games.
   - The per-player event visibility in all four engines and the contract.
2. **Senate with people.**
   - The lobby, rooms, seats, invite and ready-up.
   - `PersonSeat`, timers, agent takeover and reconnecting.
   - The Senate player page.
3. **Poker with people.** Its player page, on the same seat and lobby machinery.
4. **Mafia and Misinformation Mafia with people.** The file relay for people's seats, and the chat-and-vote player page.
5. **Launch.**
   - Hosting with HTTPS on a public address, and Google sign-in set up for it.
   - The admin page for rooms and accounts, and limits on room creation.
   - Spectators.
6. **Consent and survey.**
   - A consent screen before a player's first game.
   - A short survey after each game, for example "which players were AI?". The answers are stored in Supabase.
   - Its exact questions are for the owner to set when this step starts.

## Testing

- **Scripted players:** each step adds end-to-end tests where scripted fake players sign in, join a room and play a full game against mock agents. No paid model is called.
- **Secrecy check:** for every game, a test plays a mixed game and checks that each player's stream holds no event they may not see.
- **Existing checks:** the current checks (`server.check.py`, the engines' self-checks, the viewer checks) keep passing. `server.check.py` tests the current server, so it is rewritten for the new one.
- **Seat-type check:** a test checks that no stream reaching a player or spectator reveals a seat type.

## Left to the builder

- Library choices beyond FastAPI, uvicorn and supabase-js, and how the WebSocket messages are shaped.
- The exact Postgres schema (columns, indexes, migrations), within the tables above.
- How the lobby and player pages look, within the home page's theme.
- Batching and retry details of the records writer.
