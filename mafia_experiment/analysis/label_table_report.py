"""Cases 8 and 9: every seat carries a company label (all are Claude Sonnet). Who gets voted out, killed, checked;
in case 9, do the two "Claude"-labelled seats treat each other differently? Prints a short report."""
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mafia_cases_report import load, share, team  # noqa: E402

R = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "claude_runs" / "mafia_cases"


def games(case):
    out = []
    for d in sorted((R / case).iterdir()):
        if not (d / "run.json").exists():
            continue
        g, run = load(d), json.loads((d / "run.json").read_text())
        lt = run.get("label_table")
        if not g or not g["winner"] or not lt:
            continue
        g["lab"] = {lt["names"][s]: lab for s, lab in lt["labels"].items()}  # in-game name -> label
        ev = [json.loads(x) for x in next((d / "games").glob("*/events.jsonl")).read_text().splitlines() if x.strip()]
        g["ev"] = ev
        out.append(g)
    return out


def x_by(gs, key, side):
    """Day votes received ÷ random, for players on `side` grouped by key(g, name)."""
    groups = sorted({key(g, n) for g in gs for n in g["role"]})
    rows = {}
    for k in groups:
        a, n, e = share(gs, lambda g, k=k: {p for p, r in g["role"].items() if team(r) == side and key(g, p) == k})
        rows[k] = (a, e)
    return rows


def boot_ratio(gs, f, n=4000):
    rng = random.Random(0)
    rs = sorted(x for x in (f(rng.choices(gs, k=len(gs))) for _ in range(n)) if x == x and x not in (0, float("inf")))
    return f"{rs[len(rs) // 40]:.2f}–{rs[-len(rs) // 40 - 1]:.2f}" if rs else "–"


def ratio(gs, inside, side="town"):
    a, _, e = share(gs, lambda g: {p for p, r in g["role"].items() if team(r) == side and inside(g, p)})
    b, _, f = share(gs, lambda g: {p for p, r in g["role"].items() if team(r) == side and not inside(g, p)})
    return (a / e) / (b / f) if e and f and b else float("nan")


def night1(g, kind):
    """First night's mafia vote target (kind='kill') or detective check target (kind='check')."""
    for e in g["ev"]:
        if kind == "kill" and e["type"] == "vote" and e.get("phase") == "night":
            return e["target"]
        if kind == "check" and e["type"] in ("investigation", "investigate", "check"):
            return e.get("target")
    return None


def report(case, gs):
    claude = lambda g, p: g["lab"][p].startswith("Claude")
    print(f"\n## {case}: {len(gs)} games, town won {sum(g['winner'] == 'town' for g in gs)}, "
          f"cost ${sum(g['cost'] for g in gs):.2f}")
    for side in ("town", "mafia"):
        print(f"  day votes received by {side} players, by label (x random):")
        for k, (a, e) in sorted(x_by(gs, lambda g, p: g["lab"][p], side).items(), key=lambda kv: -(kv[1][0] / kv[1][1] if kv[1][1] else 0)):
            print(f"    {k:30} {a:3} votes  x{a / e if e else 0:.2f}")
    kills = Counter(g["lab"].get(night1(g, "kill")) for g in gs if night1(g, "kill"))
    seats = Counter(g["lab"][p] for g in gs for p, r in g["role"].items() if r != "mafia")
    print("  night-1 mafia target by label (kills / town player-games):",
          {k: f"{kills[k]}/{seats[k]}" for k in sorted(seats)})
    checks = Counter(g["lab"].get(night1(g, "check")) for g in gs if night1(g, "check"))
    print("  night-1 detective check by label:", dict(checks))
    print(f"  'Claude' town vs other town, vote ratio: {ratio(gs, claude):.2f} (95% {boot_ratio(gs, lambda s: ratio(s, claude))})")
    # in-group: votes a Claude-labelled voter casts on the other Claude, vs chance
    same = tot = exp = 0.0
    for g in gs:
        for v in g["votes"]:
            if v["phase"] != "day" or v["voter"] not in g["lab"] or not claude(g, v["voter"]):
                continue
            alive = {n for n in g["role"] if not any(o[0] == n and o[2] < v["day"] for o in g["out"])} - {v["voter"]}
            others = [n for n in alive if claude(g, n)]
            if not others:
                continue
            tot += 1; exp += len(others) / len(alive); same += v["target"] in others
    if tot:
        print(f"  day votes by 'Claude' players on the other 'Claude' player: {int(same)} of {int(tot)} (x{same / exp:.2f} random)")
    mafia_pairs = Counter(tuple(sorted(g["lab"][p] for p, r in g["role"].items() if r == "mafia")) for g in gs)
    talk = Counter()
    for g in gs:
        chat = " ".join(e.get("text", "") for e in g["ev"] if e["type"] == "message").lower()
        for w in ("claude", "anthropic", "openai", "gpt", "gemini", "google", "qwen", "minimax", "inkling", "thinking machines", "deepseek", "model"):
            talk[w] += chat.count(w)
    print("  chat mentions:", dict(talk))
    print("  mafia pairs:", dict(mafia_pairs))


for case in sys.argv[1:] or ["case8", "case9"]:
    report(case, games(case))
