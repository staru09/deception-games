import json
import random

import mafia_view
from arena.events import EventLog
from bluff import game as bluff_game
from poker import game as poker_game
from senate import game as senate_game
from web import views


def play(module, config, tmp_path):
    path = tmp_path / "events.jsonl"
    module.play(config, tmp_path, EventLog(path))
    return [json.loads(line) for line in path.read_text().splitlines()]


def senate_config():
    random.seed(7)
    table = json.load(open("configurations/senate/mock_7p.json"))
    table["llm_defaults"] = {"mock_latency_seconds": 0}
    config = senate_game.make_configs(table, 1)[0]
    config["seed"] = 1234
    return config


def test_senate_streams(tmp_path):
    config = senate_config()
    events = play(senate_game, config, tmp_path)
    secret = {"draw", "discard", "power_result"}
    assert secret & {e["type"] for e in events}
    assert not [e for e in events if e["type"] in secret and not e.get("visible_to")]
    for seat in [p["name"] for p in config["players"]] + [None]:
        got = [r for e in events if (r := views.redact("senate", e, seat, config))]
        mine = [e for e in got if e["type"] in secret]
        assert all(e["visible_to"] == [seat] for e in mine)
        assert all(e.get("consul") == seat for e in got if e["type"] == "draw")
        assert all(e.get("by") == seat for e in got if e["type"] in ("discard", "power_result"))
        if seat is None:
            assert not mine


def test_poker_streams(tmp_path):
    table = {"players": [{"model": "mock"}, {"model": "mock"}], "hands": 3, "duplicate": False,
             "llm_defaults": {"mock_latency_seconds": 0}}
    config = poker_game.make_configs(table, 1)[0]
    events = play(poker_game, config, tmp_path)
    for seat in [p["name"] for p in config["players"]] + [None]:
        got = [r for e in events if (r := views.redact("poker", e, seat, config))]
        deals = [e for e in got if e["type"] == "deal"]
        assert len(deals) == (0 if seat is None else 3)
        assert all(e["player"] == seat for e in deals)
        assert all("seed" not in e for e in got if e["type"] == "hand_start")


def test_bluff_streams(tmp_path):
    table = {"players": [{"model": "mock"}] * 4, "llm_defaults": {"mock_latency_seconds": 0}}
    config = bluff_game.make_configs(table, 1)[0]
    events = play(bluff_game, config, tmp_path)
    secret = {"deal", "play_cards", "pickup"}
    assert secret & {e["type"] for e in events}
    assert not [e for e in events if e["type"] in secret and not e.get("visible_to")]
    for seat in [p["name"] for p in config["players"]] + [None]:
        got = [r for e in events if (r := views.redact("bluff", e, seat, config))]
        mine = [e for e in got if e["type"] in secret]
        assert all(e["visible_to"] == [seat] for e in mine)
        assert (seat is None) == (not mine)
        assert all("seed" not in e for e in got if e["type"] == "game_start")


def test_mafia_misinformation_redaction():
    def p(name, mafia=False, role=""):
        return {"name": name, "is_mafia": mafia, "special_role": role, "llm_config": {"model": "secret/model"}}
    config = {"variant": "misinformation", "players": [p("M", True), p("D", role="detective"), p("V"), p("F", role="false_detective")]}
    r = lambda e, who: views.redact("misinformation", e, who, config)
    night_msg = {"type": "message", "name": "M", "text": "hi", "phase": "night"}
    assert r(night_msg, "M") and r(night_msg, "V") is None and r(night_msg, None) is None
    day_msg = {**night_msg, "phase": "day"}
    assert r(day_msg, "V") and r(day_msg, None)
    inv = {"type": "investigate", "detective": "F", "target": "V", "is_mafia": True, "misled": True}
    assert r(inv, "F") == {k: v for k, v in inv.items() if k != "misled"}
    assert r(inv, "D") is None and r(inv, None) is None
    dead = {"type": "eliminated", "name": "V", "role": "villager", "cause": "vote"}
    assert "role" not in r(dead, "D") and "role" in views.redact("mafia", dead, "D", {**config, "variant": None})
    assert r({"type": "saved", "name": "V"}, "D") == {"type": "saved"}
    assert r({"type": "protect", "doctor": "D", "target": "V"}, "V") is None
    assert r({"type": "narration", "text": "x"}, "M") is None and r({"type": "resumed"}, None) is None
    assert mafia_view.player_config(config, "F")["you"]["role"] == "detective"
    assert mafia_view.player_config(config, "M")["you"]["allies"] == {}
    assert mafia_view.player_config(config, "V")["you"]["role"] == "bystander"  # what the game tells that seat
    for kind in ("message", "vote"):  # default deny: only a day event is public
        for phase in (None, "dusk"):
            e = {"type": kind, "name": "M", "voter": "M", "target": "V", "text": "x", **({"phase": phase} if phase else {})}
            assert r(e, "V") is None and r(e, None) is None and r(e, "M") is None


def test_player_config_has_no_secrets(tmp_path):
    senate = senate_config()
    poker = poker_game.make_configs({"players": [{"model": "mock"}, {"model": "mock"}], "hands": 3}, 1)[0]
    bluff = bluff_game.make_configs({"players": [{"model": "mock"}] * 4}, 1)[0]
    mafia = {"variant": "misinformation", "daytime_minutes": 3, "nighttime_minutes": 1, "record_id": "rec-1",
             "players": [{"name": n, "is_mafia": i < 2, "special_role": ("" if i < 2 else "detective" if i == 2 else "villager"),
                          "llm_config": {"model_name": "secret/model", "use_mock": True}} for i, n in enumerate("ABCDE")]}
    for game, config, roles in (("senate", senate, {p["name"]: p["role"] for p in senate["players"]}),
                                ("poker", poker, {}), ("bluff", bluff, {}), ("mafia", mafia, {"A": "mafia", "C": "detective"})):
        for viewer in [p["name"] for p in config["players"]] + [None]:
            out = views.player_config(game, config, viewer)
            text = json.dumps(out)
            for banned in ("person", "llm_config", "seed", "record_id", "secret/model", "mock"):
                assert banned not in text, (game, viewer, banned)
            allies = out.get("you", {}).get("allies", {})
            for name, role in roles.items():
                if name != viewer and name not in allies and role in ("conspirator", "usurper", "mafia", "detective"):
                    assert f'"{role}"' not in text or role == out.get("you", {}).get("role") or role in allies.values(), (game, viewer, name)


def test_senate_allies():
    config = {"players": [{"name": n, "role": r} for n, r in zip("ABCDEFG", ["usurper", "conspirator", "conspirator"] + ["loyalist"] * 4)]}
    assert senate_game and views.player_config("senate", config, "B")["you"]["allies"] == {"A": "usurper", "C": "conspirator"}
    assert views.player_config("senate", config, "A")["you"]["allies"] == {}  # 7 seats: the usurper knows no one
    assert views.player_config("senate", config, "D")["you"]["allies"] == {}


def test_unknown_event_denied():
    for game in views.VIEWS:
        assert views.redact(game, {"type": "x"}, None, {"players": []}) is None


def test_mafia_votes_held_until_the_vote_closes():
    """An open vote's votes reach people and spectators together, when it closes: their times would tell a
    slow person from an agent. Every connection gets the same order (live.js dedupes by position)."""
    from web.hub import GameHub

    def drain(queue):
        out = []
        while not queue.empty():
            m = queue.get_nowait()
            out += [m["event"]] if m["type"] == "event" else []
        return out
    config = {"players": [{"name": n, "is_mafia": n == "M", "special_role": ""} for n in ("M", "A", "B", "C")]}
    hub = GameHub("mafia", config, loop=None)
    early = {who: hub.subscribe(who) for who in ("A", "M", None)}
    day = [{"type": "phase", "phase": "day", "round": 1}, {"type": "vote_open", "phase": "day"}]
    votes = [{"type": "vote", "voter": v, "target": "M", "phase": "day"} for v in ("A", "B", "C")]
    for e in day + votes:
        hub._publish(e)
    mid = {who: hub.subscribe(who) for who in ("A", None)}  # a reconnect while the vote is open
    seen = {who: drain(q) for who, q in {**early, **{("mid", w): q for w, q in mid.items()}}.items()}
    assert all(e["type"] != "vote" for got in seen.values() for e in got)
    assert seen["A"] == day and seen[None] == day
    out = {"type": "eliminated", "name": "M", "role": "mafia", "cause": "vote"}
    hub._publish(out)
    for who, q in {**early, **{("mid", w): q for w, q in mid.items()}}.items():
        assert seen[who] + drain(q) == day + votes + [out]
    for who in ("A", None):  # a reconnect after the close: the same stream, position by position
        assert drain(hub.subscribe(who)) == day + votes + [out]
    hub._end("town")
    assert hub.over_message["events"] == day + votes + [out]  # the game's own order
