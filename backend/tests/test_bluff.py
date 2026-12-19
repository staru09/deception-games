import json

import pytest

from arena.agent import Agent
from arena.events import EventLog
from arena.person import PersonSeat
from llm_players.logger import Logger
from bluff import game
from bluff.selfcheck import MOCK4, TYPES, check_events as replay



@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setenv("ARENA_AGENT_PACE", "0")


def read(path):
    return [json.loads(line) for line in (path / "events.jsonl").read_text().splitlines()]


def run(tmp_path, brain, takeover=None):
    """All four seats people; brain(name, payload) answers."""
    config = game.make_configs(MOCK4, 1)[0]
    config["seed"] = 7
    asked = []

    def seat(name):
        def ask(kind, payload, timeout):
            assert kind == "turn"
            asked.append((name, payload))
            return brain(name, payload)
        return PersonSeat(name, ask, {"turn": 1}, takeover or (lambda: Agent(name, {"model_name": "mock"}, tmp_path)),
                          Logger(name, tmp_path))
    seats = {p["name"]: seat(p["name"]) for p in config["players"]}
    winner = game.play(config, tmp_path, EventLog(tmp_path / "events.jsonl"), seats=seats)
    evs = read(tmp_path)
    replay(evs)
    assert evs[-1]["winner"] == winner
    return evs, asked, seats


def honest(name, p):
    """Starting: all cards of one rank; later: pass. Ends the game: the starter empties its hand."""
    if p["rank"] is None:
        rank = p["hand"][0][0]
        return {"action": "play", "cards": [c for c in p["hand"] if c[0] == rank][:4], "rank": rank}
    return {"action": "pass"}


def test_validate():
    assert game.validate({"players": [{"model": "mock"}] * 3})
    assert game.validate({"players": [{"model": "mock"}] * 3 + [{"model": ""}]})
    assert game.validate(MOCK4) == []
    configs = game.make_configs(MOCK4, 2)
    assert len(configs) == 2 and all(len({p["name"] for p in c["players"]}) == 4 for c in configs)
    assert all(c["table_talk"] is True and isinstance(c["seed"], int) for c in configs)


def test_mock_games_end_and_conserve_cards(tmp_path):
    seen, reasons = set(), set()
    for k, config in enumerate(game.make_configs(MOCK4, 20)):
        d = tmp_path / str(k)
        d.mkdir()
        winner = game.play(config, d, EventLog(d / "events.jsonl"))
        evs = read(d)
        names = replay(evs)
        assert winner in names or winner == "draw"
        assert evs[-1]["winner"] == winner and evs[-1]["turns"] <= game.MAX_TURNS
        assert "seed" in evs[0] and evs[0]["first"] in names and evs[0]["counts"] == dict.fromkeys(names, 13)
        seen |= {e["type"] for e in evs}
        reasons.add(evs[-1]["reason"])
        assert all(len(e["say"]) <= game.SAY_LIMIT for e in evs if e.get("say"))
    assert seen == TYPES, TYPES - seen
    assert reasons <= {"emptied_hand", "turn_cap"}


def test_call_on_a_lie_gives_pile_to_liar(tmp_path):
    def brain(name, p):
        if p["turn"] == 1:
            lie = next(r for r in game.RANKS if r != p["hand"][0][0])
            return {"action": "play", "cards": [p["hand"][0]], "rank": lie, "say": "trust me"}
        if p["turn"] == 2:
            assert p["can_call"] and p["can_pass"] and p["can_play"] and p["last"]["count"] == 1
            return {"action": "call", "say": "<b>no</b> way"}
        return honest(name, p)
    evs, asked, _ = run(tmp_path, brain)
    liar, caller = asked[0][0], asked[1][0]
    reveal = next(e for e in evs if e["type"] == "reveal")
    call = next(e for e in evs if e["type"] == "call")
    assert call["player"] == caller and call["target"] == liar and call["say"] == "no way"
    assert not reveal["truthful"] and reveal["taker"] == liar and reveal["player"] == liar and reveal["taken"] == 1
    assert reveal["counts"][liar] == 13
    nxt = next(e for e in evs if e["type"] == "play" and e["turn"] == 3)
    assert nxt["new_round"] and nxt["player"] == caller


def test_call_on_truth_gives_pile_to_caller(tmp_path):
    def brain(name, p):
        if p["turn"] == 2:
            return {"action": "call"}
        return honest(name, p)
    evs, asked, _ = run(tmp_path, brain)
    starter, caller = asked[0][0], asked[1][0]
    reveal = next(e for e in evs if e["type"] == "reveal")
    assert reveal["truthful"] and reveal["taker"] == caller and reveal["player"] == starter
    assert reveal["counts"][caller] == 13 + reveal["taken"]
    nxt = next(e for e in evs if e["type"] == "play" and e["turn"] == 3)
    assert nxt["new_round"] and nxt["player"] == starter


def test_all_pass_discards_and_last_player_starts(tmp_path):
    evs, asked, _ = run(tmp_path, honest)
    first = evs[0]["first"]
    kinds = [e["type"] for e in evs[5:12]]
    assert kinds == ["play", "play_cards", "pass", "pass", "pass", "discard", "play"]
    assert evs[10]["player"] == first and evs[10]["count"] == evs[5]["count"] and evs[10]["turn"] == 4
    assert evs[11]["player"] == first and evs[11]["new_round"] and evs[11]["turn"] == 5
    assert asked[4][1]["rank"] is None and not asked[4][1]["can_pass"] and not asked[4][1]["can_call"]
    assert asked[1][1]["can_call"] and not asked[2][1]["can_call"]  # only right after a play


def test_emptied_hand_offers_only_call_or_pass(tmp_path):
    evs, asked, _ = run(tmp_path, honest)
    over = evs[-1]
    assert over["reason"] == "emptied_hand" and over["winner"] == evs[0]["first"] and over["counts"][over["winner"]] == 0
    name, last = asked[-1]
    assert last["can_call"] and last["can_pass"] and not last["can_play"]
    assert all(p["can_play"] for _, p in asked[:-1])
    assert evs[-2]["type"] == "pass" and evs[-2]["player"] == name


def test_emptied_hand_call_on_truth_wins(tmp_path):
    def brain(name, p):
        return {"action": "call"} if not p["can_play"] else honest(name, p)
    evs, _, _ = run(tmp_path, brain)
    assert [e["type"] for e in evs[-4:]] == ["call", "reveal", "pickup", "game_over"]
    assert evs[-3]["truthful"] and evs[-1]["reason"] == "emptied_hand" and evs[-1]["winner"] == evs[-3]["player"]


def test_emptied_hand_call_on_a_lie_goes_on(tmp_path):
    called = []

    def brain(name, p):
        if not p["can_play"] and not called:
            called.append(name)
            return {"action": "call"}
        if p["rank"] is None and len(p["hand"]) <= 4 and len({c[0] for c in p["hand"]}) > 1:
            return {"action": "play", "cards": p["hand"], "rank": p["hand"][0][0]}  # last cards, a lie
        return honest(name, p)
    evs, _, _ = run(tmp_path, brain)
    reveal = next(e for e in evs if e["type"] == "reveal")
    assert not reveal["truthful"] and reveal["taker"] == reveal["player"] and reveal["counts"][reveal["player"]] > 0
    nxt = next(e for e in evs if e["type"] == "play" and e["turn"] == reveal["turn"] + 1)
    assert nxt["new_round"] and nxt["player"] == called[0]
    assert evs[-1]["reason"] == "emptied_hand" and evs[-1]["turns"] > reveal["turn"]


def junk_for(kind):
    def brain(name, p):
        h = p["hand"]
        if kind in ("bad_rank", "call_first") and p["rank"] is not None:
            return {"action": "pass"}  # legal later: the round's rank is used, a call is allowed
        others = [c for c in game.DECK if c not in h]
        return {"bad_card": {"action": "play", "cards": ["XX"]},
                "five": {"action": "play", "cards": (h * 5)[:5], "rank": "K"},
                "dupes": {"action": "play", "cards": [h[0], h[0]], "rank": h[0][0]},
                "not_held": {"action": "play", "cards": [others[0]], "rank": "K"},
                "zero": {"action": "play", "cards": [], "rank": "K"},
                "bad_rank": {"action": "play", "cards": [h[0]], "rank": "Z"},
                "unhashable": {"action": "play", "cards": [{"a": 1}], "rank": ["K"]},
                "call_first": {"action": "call"},
                "garbage": [1, 2],
                "none": None}[kind]
    return brain


@pytest.mark.parametrize("kind", ["bad_card", "five", "dupes", "not_held", "zero", "bad_rank", "unhashable",
                                  "call_first", "garbage", "none"])
def test_bad_person_answers_fall_back(tmp_path, kind):
    evs, asked, seats = run(tmp_path, junk_for(kind))
    limit = 8 if kind == "none" else game.MAX_TURNS  # three timeouts in a row: an agent takes the seat
    if kind == "none":
        assert all(not s.is_person for s in seats.values())
    for e, nxt in zip(evs, evs[1:]):
        if e.get("turn", 0) > limit or e["type"] not in ("play", "pass", "call"):
            continue
        assert e["type"] != "call"
        if e["type"] == "play":
            assert e["new_round"] and e["count"] == 1 and nxt["cards"][0][0] == e["rank"]


def test_turn_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(game, "MAX_TURNS", 5)
    config = game.make_configs(MOCK4, 1)[0]
    winner = game.play(config, tmp_path, EventLog(tmp_path / "events.jsonl"))
    over = read(tmp_path)[-1]
    assert over["reason"] == "turn_cap" and over["turns"] == 5 and over["winner"] == winner
    low = min(over["counts"].values())
    leaders = [n for n, c in over["counts"].items() if c == low]
    assert winner == (leaders[0] if len(leaders) == 1 else "draw")


def test_model_answers_parsed_and_garbage_falls_back(tmp_path, monkeypatch):
    assert game.parse("<think>x</think><action>Play ks, 10d</action><rank>10</rank>") == \
        {"action": "play", "cards": ["Ks", "Td"], "rank": "10"}
    assert game.parse("<action>Pass.</action>")["action"] == "pass" and game.parse("no tags") is None
    config = game.make_configs(MOCK4, 1)[0]
    name = config["players"][0]["name"]
    ask, calls = game.Agent.ask, []

    def garbage(self, system, prompt, kind, mock):
        if self.name != name:
            return ask(self, system, prompt, kind, mock)
        assert "<think>" in system
        calls.append(prompt)
        return "no idea <say><i>hm</i></say>"
    monkeypatch.setattr(game.Agent, "ask", garbage)
    game.play(config, tmp_path, EventLog(tmp_path / "events.jsonl"))
    replay(read(tmp_path))
    invalid = [line for line in (tmp_path / f"{name}_reasoning.jsonl").read_text().splitlines() if "invalid:action" in line]
    assert invalid and len(calls) == 2 * len(invalid)
    assert all(e.get("say") in (None, "hm") for e in read(tmp_path) if e.get("player") == name and e["type"] != "reveal")


def test_own_face_down_cards_only_in_own_prompt(tmp_path, monkeypatch):
    prompts = []  # (seat, turn, prompt)
    make = game.Game.prompt

    def spy(self, i, o):
        text = make(self, i, o)
        prompts.append((i, o["turn"], text))
        return text
    monkeypatch.setattr(game.Game, "prompt", spy)
    for k, config in enumerate(game.make_configs(MOCK4, 5)):
        prompts.clear()
        d = tmp_path / str(k)
        d.mkdir()
        game.play(config, d, EventLog(d / "events.jsonl"))
        names = [p["name"] for p in config["players"]]
        plays = [e for e in read(d) if e["type"] == "play_cards"]
        assert plays
        for e in plays:
            me, cards = names.index(e["player"]), " ".join(e["cards"])
            mine = [text for i, t, text in prompts if i == me and t > e["turn"]]
            if mine:
                assert f"Turn {e['turn']}: you played {cards} as" in mine[0]
            others = [text for i, _, text in prompts if i != me and f"Turn {e['turn']}: " in text]
            public = f"Turn {e['turn']}: {e['player']} played {len(e['cards'])} as"
            assert all(public in text and f"Turn {e['turn']}: you played" not in text for text in others)
