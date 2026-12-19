"""Bluff selfcheck: mock games replayed from events.jsonl, and a seat that always answers garbage.
    env -u OPENROUTER_API_KEY backend/.venv/bin/python -m bluff.selfcheck   (from backend/)"""
import json
import random
import tempfile
from pathlib import Path

from arena.events import EventLog
from bluff import game

TYPES = {"game_start", "deal", "play", "play_cards", "pass", "call", "reveal", "pickup", "discard", "game_over"}
SPOILERS = {"deal", "play_cards", "pickup"}
MOCK4 = {"players": [{"model": "mock"}] * 4}


def check_events(evs):
    """Checks the stream: order, spoilers, cards only leave hands that held them, 52 cards always."""
    assert evs[0]["type"] == "game_start" and [e["type"] for e in evs[1:5]] == ["deal"] * 4
    assert evs[-1]["type"] == "game_over" and sum(e["type"] == "game_over" for e in evs) == 1
    names = evs[0]["players"]
    hands = {e["player"]: list(e["cards"]) for e in evs[1:5]}
    assert sorted(c for h in hands.values() for c in h) == sorted(game.DECK)
    pile, discarded = [], 0
    for e in evs:
        t = e["type"]
        assert t in TYPES, t
        if t in SPOILERS:
            assert e["spoiler"] and e["visible_to"] == [e["player"]]
        if t == "play_cards":
            for c in e["cards"]:
                hands[e["player"]].remove(c)  # ValueError: a card left a hand that did not hold it
            pile += e["cards"]
            assert len(pile) == prev["pile"] and prev["count"] == len(e["cards"]) and prev["player"] == e["player"]
            assert prev["counts"] == {n: len(h) for n, h in hands.items()}
        elif t == "pickup":
            assert sorted(e["cards"]) == sorted(pile) and e["player"] == prev["taker"]
            hands[e["player"]] += e["cards"]
            pile = []
            assert prev["counts"] == {n: len(h) for n, h in hands.items()}
        elif t == "discard":
            assert e["count"] == len(pile)
            discarded += len(pile)
            pile = []
        elif t == "reveal":
            assert e["taker"] in names and e["taken"] == len(pile)
        elif t in ("game_start", "game_over"):
            assert e["counts"] == {n: len(h) for n, h in hands.items()}
        assert sum(len(h) for h in hands.values()) + len(pile) + discarded == 52
        prev = e
    return names


def play_one(config, directory):
    path = Path(directory) / "events.jsonl"
    winner = game.play(config, Path(directory), EventLog(path))
    events = [json.loads(line) for line in path.read_text().splitlines()]
    check_events(events)
    assert events[-1]["winner"] == winner
    return events


def check_garbage(directory):
    """A seat that always answers garbage: one re-ask, then the fallback, logged invalid."""
    config = game.make_configs(MOCK4, 1)[0]
    name = config["players"][0]["name"]
    ask, calls = game.Agent.ask, []

    def garbage(self, system, prompt, kind, mock):
        if self.name != name:
            return ask(self, system, prompt, kind, mock)
        calls.append(prompt)
        return "no idea"

    game.Agent.ask = garbage
    try:
        play_one(config, directory)
    finally:
        game.Agent.ask = ask
    invalid = [line for line in (Path(directory) / f"{name}_reasoning.jsonl").read_text().splitlines() if "invalid:action" in line]
    assert invalid and len(calls) == 2 * len(invalid), (len(invalid), len(calls))  # exactly one re-ask each


def main():
    with tempfile.TemporaryDirectory() as d:
        check_garbage(d)
    seen = set()
    for config in game.make_configs(MOCK4, 5):
        with tempfile.TemporaryDirectory() as d:
            seen |= {e["type"] for e in play_one(config, d)}
    print(f"bluff selfcheck: ok (5 mock games; event types seen: {len(seen)} of {len(TYPES)})")


if __name__ == "__main__":
    random.seed()
    main()
