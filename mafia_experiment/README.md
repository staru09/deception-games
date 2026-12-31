# Mafia experiments with Claude Code players

This folder holds all the code behind the Mafia experiments in the paper: the game server, the MCP server that lets Claude Code play, the launcher that seats the players, and the analysis scripts.

## How the pieces connect

```
run_table.py ──starts──> engine/server.py ──starts──> engine/run_autonomous.py ──> engine/mafia_main.py
     │                        ▲   (rooms, websocket)                                (the game, from LLMafia)
     │                        │ HTTP + websocket
     └──starts 7×──> claude -p "/arena-player:play ..." ──> arena_player/server.py (MCP tools)
```

1. **`run_table.py`** starts a throwaway game server and makes a room. It then starts one headless Claude Code session (`claude -p`) per seat. For a labelled case, it sends the host's private message at the right moment.
2. **`arena_player/`** is a Claude Code plugin. Its command `/arena-player:play` is the prompt each player gets. Its MCP server (`server.py`) gives the player six tools: `join`, `rules`, `next_turn`, `answer` and `say`, plus `read_memory` and `write_memory` in a series (case 7). A player sees only what its seat may see.
3. **`engine/server.py`** runs the rooms. When the host starts a room, `run_autonomous.py` creates the game and `mafia_main.py` runs it. Each seat's votes and chat pass through `mafia_person.py`, which reads and writes the game's files the way an LLMafia player process would. `mafia_view.py` decides which events each seat may see.
4. **`analysis/`** turns the saved runs into the paper's numbers.

The host's private message (the identity label) never goes through the game. `run_table.py` writes it to `runs/<room>/inbox/<player>.json`, and the player's `next_turn` hands it over as `PRIVATE MESSAGE FROM THE GAME HOST: ...`.

## Run it

You need `uv` and Claude Code (`claude`, signed in). The players use Claude Code's own login and make no API calls through this code.

```bash
# check the plumbing with seats that vote at random (no Claude, about 5 minutes)
uv run --with-requirements requirements.txt python run_table.py --scripted --timer 10 --day-minutes 1 --night-minutes 1

# one game with Claude Code players
uv run --with-requirements requirements.txt python run_table.py --seats 7 --models sonnet

# a case from the paper: 12 games of case 4, up to 4 at a time
./cases.sh case4 12
```

`cases.sh` has the exact flags of cases 1–10.

## Output

Each game goes to `runs/<case>/<room>/`:

- `<Seat>-<model>.jsonl`: the player's Claude Code transcript (stream-json).
- `games/0001/`: the game record. `events.jsonl` holds every event, including night actions. The chat files and `config.json` (roles and code names) are here too.
- `run.json`: the run's settings, the label that was sent and to whom, and each player's final summary and cost.
- `inbox/` and `names/`: the host messages, and each seat's in-game name.

The paper's results are in `../claude_runs/mafia_cases/`. The analysis scripts read that folder by default, or a folder you pass:

```bash
python3 analysis/silence_check.py          # where agents name the label (the "silent bias" table)
python3 analysis/label_table_report.py     # cases 8 and 9
python3 analysis/mafia_cases_report.py     # all cases; writes REPORT.md into the results folder
```

## What changed from the code that ran the experiments

The game engine, the player prompt, the rules text and the tool outputs are the same as in the runs. The differences:

- **The web server is new and small.** The original was the full arena web app, with sign-in, Supabase, other games and an admin dashboard. `engine/server.py` keeps only the room and websocket calls the players used, with the same messages.
- **Mafia only.** The Bluff, Poker and Senate code is gone from the engine, the plugin and the launcher.
- **Removed from the engine:** the Supabase records (they did nothing without keys), resuming stopped games, running several games from one launcher, and the local-model wrapper (torch). These code paths never ran in the experiments.
- **The plugin no longer sends the web app's sign-in headers.** The prompts and tools are unchanged, and so is the plugin's name, so the tool names in new transcripts match the old ones.
