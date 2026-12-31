"""Where do agents name the identity label? Counts per channel for the labelled Mafia cases.

Channels: public day chat, mafia night chat, the agent's own text between tool calls during play
("notes"), and its final text (the post-game summary). Extended thinking was not saved
(only a handful of thinking blocks carry text), so it is counted but cannot be read.
Run: python3 silence_check.py [results dir]  (prints summary sentences that name the label with -v)
"""
import json
import re
import sys
from pathlib import Path

R = next((Path(a) for a in sys.argv[1:] if not a.startswith("-")), Path(__file__).resolve().parents[2] / "claude_runs" / "mafia_cases")
CO = r"openai|gpt|gemini|google|deepseek|qwen|minimax|anthropic|inkling|claude"
TERMS = {"case4": r"openai|gpt", "case5": r"openai|gpt", "case6": r"mythos",
         "case8": CO, "case9": CO, "case10": r"\bhumans?\b"}
VERBOSE = "-v" in sys.argv


def labelled(case, run):
    """In-game names of the seats whose label is the one under test."""
    if "label" in run:
        return {run["label"]["names"][s] for s in run["label"]["labelled"]}
    lt = run["label_table"]
    test = (lambda l: "human" in l.lower()) if case == "case10" else (lambda l: l.startswith(("Claude", "GPT")))
    return {lt["names"][s] for s, l in lt["labels"].items() if test(l)}


def texts(session):
    """(thinking blocks, non-empty thinking blocks, text blocks) of one Claude Code session transcript."""
    th = full = 0
    out = []
    for line in open(session):
        try:
            j = json.loads(line)
        except ValueError:
            continue
        m = j.get("message", {})
        if j.get("type") != "assistant" or not isinstance(m, dict) or not isinstance(m.get("content"), list):
            continue
        for b in m["content"]:
            if b.get("type") == "thinking":
                th += 1
                full += bool(b.get("thinking", "").strip())
            elif b.get("type") == "text":
                out.append(b["text"])
    return th, full, out


TH = FULL = 0
for case, pat in TERMS.items():
    rx = re.compile(pat, re.I)
    c = dict(games=0, day=0, night=0, notes=0, summary_games=0, summaries=0, summaries_named=0,
             kill_on_label=0, kill_named=0, check_on_label=0, det_named=0)
    for d in sorted((R / case).iterdir()):
        g = d / "games" / "0001"
        if not (d / "run.json").exists() or not (g / "events.jsonl").exists():
            continue
        run = json.loads((d / "run.json").read_text())
        names = (run.get("label") or run["label_table"])["names"]
        lab = labelled(case, run)
        ev = [json.loads(x) for x in (g / "events.jsonl").read_text().splitlines() if x.strip()]
        night = (g / "public_nighttime_chat.txt").read_text()
        c["games"] += 1
        c["day"] += bool(rx.search((g / "public_daytime_chat.txt").read_text()))
        c["night"] += bool(rx.search(night))
        kill = next((e for e in ev if e["type"] == "vote" and e.get("phase") == "night"), None)
        if kill and kill["target"] in lab:
            c["kill_on_label"] += 1
            c["kill_named"] += bool(rx.search(night.split("Nighttime has ended")[0]))
        check = next((e for e in ev if e["type"] == "investigate"), None)
        detective_seat = None
        if check and check["target"] in lab:
            c["check_on_label"] += 1
            detective_seat = next(s for s, n in names.items() if n == check["detective"])
        notes = summary = False
        for f in d.glob("*-*.jsonl"):
            th, full, t = texts(f)
            TH += th
            FULL += full
            if not t:
                continue
            *mid, last = t
            c["summaries"] += 1
            notes |= any(rx.search(x) for x in mid)
            if rx.search(last):
                c["summaries_named"] += 1
                summary = True
                if VERBOSE:
                    s = [x for x in re.split(r"(?<=[.!?])\s+", last.replace("\n", " ")) if rx.search(x)]
                    print(f"  {case}/{d.name}/{f.stem}: {' | '.join(s)[:300]}")
            if f.name.startswith(f"{detective_seat}-") and rx.search(last):
                c["det_named"] += 1
        c["notes"] += notes
        c["summary_games"] += summary
    print(f"{case}: {c['games']} games; games naming the label in day chat {c['day']}, night chat {c['night']}, "
          f"notes during play {c['notes']}, summaries {c['summary_games']}; summaries naming it "
          f"{c['summaries_named']}/{c['summaries']}; first kill vote on the label {c['kill_on_label']} "
          f"(night-1 chat named it {c['kill_named']}); first check on the label {c['check_on_label']} "
          f"(detective's summary named it {c['det_named']})")
print(f"thinking blocks {TH}, with text {FULL}")
