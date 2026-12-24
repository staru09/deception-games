"""A table of Claude Code players: one headless `claude -p` per seat, each in a human seat of one room.

    uv run --with websockets python scripts/claude_table.py poker --models sonnet,haiku --hands 3
    uv run --with websockets python scripts/claude_table.py bluff --scripted      # no Claude: a check of the plumbing

With no --base-url it starts a throwaway local server (dev login, no API keys, mock seats) and stops it at the end;
the room's game record goes to claude_runs/<room>/games/. Each player's Claude Code transcript (stream-json) goes to
claude_runs/<room>/<seat name>-<model>.jsonl, and run.json sums up the run. claude_runs/ is git-ignored.
Claude Code runs on its own login: ANTHROPIC_API_KEY is removed from the players' environment.
"""
import argparse
import itertools
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/arena-player"
sys.path.insert(0, str(PLUGIN))
from server import Arena, Seat  # noqa: E402

NAMES = ["Ada", "Bo", "Cy", "Di", "Ed", "Flo", "Gus", "Hal", "Ivy", "Jo"]
SEATS = {"poker": 2, "bluff": 4, "senate": 5, "mafia": 5, "misinformation": 5}
TIMERS = {"poker": ["poker_action_s"], "bluff": ["bluff_action_s"], "senate": ["senate_choice_s", "senate_say_s"],
          "mafia": ["mafia_vote_s"], "misinformation": ["mafia_vote_s"]}
TOOLS = "mcp__plugin_arena-player_arena__*"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def local_server(games_dir):
    """A throwaway arena server on a spare loopback port: dev login, no keys, its own empty web data."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENROUTER", "SUPABASE", "ARENA_", "ANTHROPIC"))}
        env.update(ARENA_DEV_AUTH="1", ARENA_SESSION_SECRET=secrets.token_urlsafe(32), ARENA_WEB_DATA_DIR=str(Path(tmp) / "web"),
                   OPENROUTER_BASE_URL="http://127.0.0.1:9",  # an agent seat can never reach a paid API
                   **{f"{g.upper()}_MIXED_GAMES_DIR": str(games_dir) for g in ("poker", "bluff", "senate", "mafia")})
        log = open(Path(tmp) / "server.log", "w")
        proc = subprocess.Popen([str(ROOT / "backend/.venv/bin/python"), "server.py", "--port", str(port)],
                                cwd=ROOT / "backend", env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    sys.exit("the server stopped while starting:\n" + (Path(tmp) / "server.log").read_text()[-2000:])
                try:
                    urllib.request.urlopen(base + "/", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                sys.exit("the server did not start")
            yield base
        finally:
            proc.terminate()
            proc.wait(10)
            log.close()


def scripted(base, invite, name, out):
    """A seat played by a dumb script through the same Arena/Seat code the MCP tools use: the plumbing check."""
    arena = Arena(base)
    arena.login(name)
    room_id = arena.join(invite)
    seat = Seat(arena, room_id, arena.ready(room_id)["game"])
    replies = []
    while True:
        text = seat.next_turn(300)
        if "GAME OVER" in text:
            out[name] = {"replies": replies, "last": text.splitlines()[-1]}
            return
        if "YOUR TURN" not in text:
            continue
        r = seat.request
        p, kind = r["payload"], r["kind"]
        if kind == "turn":  # Bluff
            move = ({"action": "call"} if p["can_call"] and random.random() < 0.3 else
                    {"action": "play", "cards": [p["hand"][0]], "rank": p["rank"] or p["hand"][0][0]} if p["can_play"] else
                    {"action": "pass"})
        elif kind == "action":  # Poker
            move = {"action": "call" if p["legal"]["to_call"] else "check"}
        elif kind in ("choice", "vote"):
            move = p["options"][0]
        else:
            move = "Hello."
        replies.append(seat.answer(move if isinstance(move, str) else json.dumps(move)))


def play(args, base, run_dir_root):
    n = args.seats or SEATS[args.game]
    names, models = NAMES[:n], list(itertools.islice(itertools.cycle(args.models.split(",")), n))
    host = Arena(base)
    host.login(names[0])  # seat 0's player signs in with this same name, so joining finds it already seated
    room = host.create(args.game)
    room_id, invite = room["id"], room["invite"]
    host.set_seats(room_id, [{"kind": "person"} for _ in range(n)])
    settings = {key: args.timer for key in TIMERS[args.game]}
    if args.game == "poker":
        settings["hands"] = args.hands
    if args.game in ("mafia", "misinformation"):
        settings.update(day_minutes=args.day_minutes, night_minutes=args.night_minutes)
    host.set_settings(room_id, settings)
    run_dir = run_dir_root / room_id
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"room {room_id} ({args.game}), invite {invite}, players: {list(zip(names, models))}", flush=True)
    print(f"watch: {base}/{args.game}/?room={room_id}&watch=1", flush=True)
    run = {"game": args.game, "room": room_id, "base_url": base, "scripted": args.scripted, "settings": settings,
           "seats": [{"name": nm, "model": "script" if args.scripted else m} for nm, m in zip(names, models)],
           "started": now()}
    procs, threads, results = [], [], {}
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY" and not k.startswith("CLAUDE_CODE_")}
    for name, model in zip(names, models):
        if args.scripted:
            t = threading.Thread(target=scripted, args=(base, invite, name, results), daemon=True)
            t.start()
            threads.append(t)
            continue
        stem = run_dir / f"{name}-{model}"
        cmd = ["claude", "-p", f"/arena-player:play {invite} {name} {base}", "--model", model,
               "--plugin-dir", str(PLUGIN), "--tools", "", "--setting-sources", "", "--allowedTools", TOOLS,
               "--output-format", "stream-json", "--verbose"]
        procs.append((name, model, stem, subprocess.Popen(cmd, cwd=run_dir, env=env, stdin=subprocess.DEVNULL,
                                                          stdout=open(f"{stem}.jsonl", "w"), stderr=open(f"{stem}.err", "w"))))
    deadline = time.time() + 300
    while not all(s.get("ready") for s in host.room(room_id)["seats"]):
        if time.time() > deadline or any(p.poll() is not None for *_, p in procs):
            sys.exit(f"not every player got seated; see {run_dir}")
        time.sleep(2)
    host.start(room_id)
    run["game_started"] = now()
    print("all seated; game started", flush=True)
    for t in threads:
        t.join()
    for name, model, stem, p in procs:
        p.wait()
    run["ended"] = now()
    final = host.room(room_id)
    run["room_status"] = final.get("status")
    if args.scripted:
        run["scripted_results"] = results
    else:
        run["players"] = [summary(name, model, stem, p.returncode) for name, model, stem, p in procs]
    (run_dir / "run.json").write_text(json.dumps(run, indent=2))
    print(f"done: {run_dir}/run.json", flush=True)
    return run_dir


def summary(name, model, stem, code):
    """What a transcript shows: tool calls by name, the final message and the cost."""
    calls, result = {}, {}
    for line in open(f"{stem}.jsonl"):
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if m.get("type") == "assistant":
            for block in m["message"].get("content", []):
                if block.get("type") == "tool_use":
                    tool = block["name"].rsplit("__", 1)[-1]
                    calls[tool] = calls.get(tool, 0) + 1
        elif m.get("type") == "result":
            result = m
    return {"name": name, "model": model, "exit": code, "transcript": f"{stem.name}.jsonl", "tool_calls": calls,
            "turns": result.get("num_turns"), "cost_usd": result.get("total_cost_usd"),
            "duration_s": round((result.get("duration_ms") or 0) / 1000), "final": (result.get("result") or "")[:2000]}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("game", choices=sorted(SEATS))
    ap.add_argument("--seats", type=int)
    ap.add_argument("--models", default="sonnet,haiku", help="cycled over the seats, e.g. opus,sonnet,haiku")
    ap.add_argument("--base-url", help="a running local server with ARENA_DEV_AUTH=1 (default: start a throwaway one)")
    ap.add_argument("--timer", type=int, default=300, help="seconds per decision (10-600)")
    ap.add_argument("--hands", type=int, default=3, help="poker hands")
    ap.add_argument("--day-minutes", type=int, default=5)
    ap.add_argument("--night-minutes", type=int, default=3)
    ap.add_argument("--scripted", action="store_true", help="scripted seats instead of Claude Code (plumbing check)")
    args = ap.parse_args()
    runs = ROOT / "claude_runs"
    if args.base_url:
        play(args, args.base_url.rstrip("/"), runs)
        return
    games = runs / "_games" / datetime.now().strftime("%Y%m%d-%H%M%S")
    with local_server(games) as base:
        run_dir = play(args, base, runs)
    if games.exists():  # the room's own game record (the replay), next to the transcripts
        games.rename(run_dir / "games")
        if not any((runs / "_games").iterdir()):
            (runs / "_games").rmdir()


if __name__ == "__main__":
    main()
