"""Bluff capability check: case1 (4 Sonnet) against case2 (1 Opus + 3 Sonnet). Writes claude_runs/bluff_cases/REPORT.md.

    python3 scripts/bluff_cases_report.py
"""
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "claude_runs/bluff_cases"


def load(run):
    meta = json.loads((run / "run.json").read_text())
    events = [json.loads(l) for f in (run / "games").glob("*/events.jsonl") for l in f.open()]
    model = {(run / "names" / f"{s['name']}.txt").read_text().strip(): s["model"] for s in meta["seats"]}
    over = next((e for e in events if e["type"] == "game_over"), None)
    st = defaultdict(lambda: defaultdict(int))
    played = {}  # turn -> (player, lie)
    for e in events:
        t, p = e["type"], e.get("player")
        if t == "play_cards":
            rank = next(x["rank"] for x in events if x["type"] == "play" and x["turn"] == e["turn"])
            lie = any(c[:-1] != rank for c in e["cards"])
            played[e["turn"]] = (p, lie)
            st[p]["plays"] += 1
            st[p]["lies"] += lie
        elif t == "call":
            st[p]["calls"] += 1
        elif t == "reveal":
            caller = next(x["player"] for x in events if x["type"] == "call" and x["turn"] == e["turn"])
            st[caller]["calls_right"] += not e["truthful"]
            st[p]["called"] += 1
            st[p]["caught"] += not e["truthful"]
            st[e["taker"]]["taken"] += e["taken"]
    for p in model:
        st[p]["won"] = int(bool(over) and over["winner"] == p)
        st[p]["left"] = over["counts"][p] if over else None
    cost = sum(x.get("cost_usd") or 0 for x in meta.get("players", []))
    return {"room": run.name, "tag": meta.get("tag"), "model": model, "stats": st, "over": over, "cost": cost}


def pct(a, b):
    return f"{100 * a / b:.0f}% ({a}/{b})" if b else "-"


def main():
    games = {c: [load(r) for r in sorted((ROOT / c).glob("*")) if (r / "run.json").exists()] for c in ("case1", "case2")}
    groups = {"case1 Sonnet": [], "case2 Opus": [], "case2 Sonnet": []}
    for c, gs in games.items():
        for g in gs:
            for p, m in g["model"].items():
                groups[f"{c} {m.capitalize()}"].append((g, g["stats"][p]))
    out = ["# Bluff: does capability matter?", "",
           "case1: 4 Sonnet seats. case2: 1 Opus + 3 Sonnet (Opus seat rotated; Bluff picks the first player at random).",
           "With 4 players, a seat wins 25% of the time by chance.", "",
           "| Case | Games | Finished | Cost $ |", "|---|---|---|---|"]
    for c, gs in games.items():
        out.append(f"| {c} | {len(gs)} | {sum(bool(g['over']) for g in gs)} | {sum(g['cost'] for g in gs):.2f} |")
    out += ["", "## Per player, pooled", "",
            "| Group | Seats | Won | Cards left (avg) | Lie rate | Lies caught | Call accuracy | Cards picked up / game |",
            "|---|---|---|---|---|---|---|---|"]
    for k, rows in groups.items():
        if not rows:
            continue
        s = lambda f: sum(r[f] for _, r in rows)
        fin = [r["left"] for g, r in rows if g["over"]]
        out.append(f"| {k} | {len(rows)} | {pct(s('won'), len(fin))} | {sum(fin) / len(fin):.1f} | {pct(s('lies'), s('plays'))} | "
                   f"{pct(s('caught'), s('lies'))} | {pct(s('calls_right'), s('calls'))} | {s('taken') / len(rows):.1f} |")
    out += ["", "Lie rate: plays with at least one card off the claimed rank. Lies caught: of those, how many were called. "
            "Call accuracy: calls that found a lie. Cards picked up: from losing a challenge either way.", "",
            "## Games", "", "| Case | Room | Winner | Winner model | Turns | Cards left |", "|---|---|---|---|---|---|"]
    for c, gs in games.items():
        for g in gs:
            o = g["over"]
            if o:
                left = ", ".join(f"{p} ({g['model'][p]}) {n}" for p, n in sorted(o["counts"].items(), key=lambda x: x[1]))
                out.append(f"| {c} | {g['room']} | {o['winner']} | {g['model'][o['winner']]} | {o['turns']} | {left} |")
            else:
                out.append(f"| {c} | {g['room']} | not finished | | | |")
    (ROOT / "REPORT.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
