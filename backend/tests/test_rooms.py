import json

import pytest

from web.auth import User
from web.rooms import DEFAULT_SETTINGS, LIMITS, RoomError, Rooms, mafia_roles, senate_roles, view

HOST = User("h", "h@x", "Hosty", False)
ADMIN = User("a", "a@x", "Adm", True)


def person(i):
    return User(f"u{i}", f"u{i}@x", f"Player{i}", False)


def agents(n, **kw):
    return [{"kind": "person"}] + [{"kind": "agent", **kw} for _ in range(n - 1)]


def code(fn):
    with pytest.raises(RoomError) as e:
        fn()
    return e.value.status


def test_create_defaults():
    rooms = Rooms()
    r = rooms.create("senate", HOST)
    assert len(r.seats) == 5 and r.status == "lobby" and r.settings == DEFAULT_SETTINGS
    assert (r.seats[0].kind, r.seats[0].user_id) == ("person", "h")
    assert {s.kind for s in r.seats[1:]} == {"person"} and not any(s.user_id for s in r.seats[1:])  # no AI
    assert len(r.id) == 10 and len(r.invite) == 16


def test_create_takes_a_player_count():
    rooms = Rooms()
    r = rooms.create("mafia", HOST, 7)
    assert len(r.seats) == 7 and {s.kind for s in r.seats} == {"person"}
    rooms.cancel(r.id, HOST)
    for bad in (3, 11, "6", 6.0, True):
        assert code(lambda: rooms.create("mafia", HOST, bad)) == 400
    assert code(lambda: rooms.create("bluff", HOST, 5)) == 400


def test_join_window():
    t = [1000.0]
    rooms = Rooms(clock=lambda: t[0])
    r = rooms.create("mafia", HOST, 6)
    rooms.join(r.invite, person(1))
    t[0] += DEFAULT_SETTINGS["join_window_s"] + 1
    assert code(lambda: rooms.join(r.invite, person(2))) == 409  # late: turned away
    assert rooms.join(r.invite, person(1)) is r  # already seated: fine
    assert rooms.due() == []  # 2 players: Mafia needs 4
    assert code(lambda: rooms.start(r.id, HOST)) == 409
    rooms.restart_timer(r.id, HOST)
    assert code(lambda: rooms.restart_timer(r.id, person(1))) == 403
    for i in (2, 3):
        rooms.join(r.invite, person(i))
    assert rooms.due() == []  # 4 of 6, window still open
    t[0] += DEFAULT_SETTINGS["join_window_s"] + 1
    assert rooms.due() == [r.id]
    rooms.start(r.id)  # the server starts it: no user
    assert [s.user_id for s in r.seats] == ["h", "u1", "u2", "u3"]  # empty seats dropped, none made AI
    assert [s.seat_no for s in r.seats] == [0, 1, 2, 3] and {s.kind for s in r.seats} == {"person"}
    assert sorted(s.role for s in r.seats) == sorted(mafia_roles(4))


def test_full_room_is_due_at_once():
    rooms = Rooms()
    r = rooms.create("poker", HOST)
    assert rooms.due() == []
    rooms.join(r.invite, person(1))
    assert rooms.due() == [r.id]


@pytest.mark.parametrize("game", list(LIMITS))
def test_seat_limits(game):
    rooms = Rooms()
    r = rooms.create(game, HOST)
    lo, hi = LIMITS[game]
    assert code(lambda: rooms.set_seats(r.id, HOST, agents(lo - 1))) == 400
    assert code(lambda: rooms.set_seats(r.id, HOST, agents(hi + 1))) == 400
    assert len(rooms.set_seats(r.id, HOST, agents(hi)).seats) == hi
    assert len(rooms.set_seats(r.id, HOST, agents(lo)).seats) == lo


def test_only_host_edits():
    rooms = Rooms()
    r = rooms.create("mafia", HOST)
    assert code(lambda: rooms.set_seats(r.id, person(1), agents(5))) == 403
    assert code(lambda: rooms.set_settings(r.id, person(1), {"hands": 5})) == 403
    assert code(lambda: rooms.kick(r.id, person(1), 0)) == 403
    assert code(lambda: rooms.start(r.id, person(1))) == 403


def test_settings_validation():
    rooms = Rooms()
    r = rooms.create("poker", HOST)
    assert rooms.set_settings(r.id, HOST, {"hands": 5, "default_model": "mock"}).settings["hands"] == 5
    for bad in ({"hands": 0}, {"hands": 201}, {"poker_action_s": 5}, {"day_minutes": 16},
                {"discussion_rounds": 4}, {"nope": 1}, {"default_model": "no/such"}, {"hands": True}):
        assert code(lambda: rooms.set_settings(r.id, HOST, bad)) == 400
    assert rooms.set_settings(r.id, HOST, {"discussion_rounds": 0}).settings["discussion_rounds"] == 0


def test_join_fills_person_seats_only():
    rooms = Rooms()
    r = rooms.create("mafia", HOST)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}, {"kind": "agent"}, {"kind": "person"}, {"kind": "agent"}])
    rooms.join(r.invite, person(1))
    rooms.join(r.invite, person(1))  # no-op
    assert [s.user_id for s in r.seats] == ["h", None, "u1", None]
    assert code(lambda: rooms.join(r.invite, person(2))) == 409
    assert code(lambda: rooms.join("nope", person(2))) == 404


def test_kicked_player_cannot_rejoin():
    rooms = Rooms()
    r = rooms.create("mafia", HOST)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}] * 3 + [{"kind": "agent"}])
    rooms.join(r.invite, person(1))
    rooms.kick(r.id, HOST, 1)
    assert r.seats[1].user_id is None and code(lambda: rooms.join(r.invite, person(1))) == 403


def test_leave_and_unseat():
    rooms = Rooms()
    r = rooms.create("mafia", HOST)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}] * 2 + [{"kind": "agent"}] * 2)
    rooms.join(r.invite, person(1))
    rooms.set_seats(r.id, HOST, [{"kind": "person"}] + [{"kind": "agent"}] * 3)  # seat of u1 removed
    assert [s.user_id for s in r.seats] == ["h", None, None, None]
    assert rooms.for_user(person(1)) == []


def test_start_needs_the_minimum_not_ready():
    rooms = Rooms()
    r = rooms.create("senate", HOST, 6)
    for i in (1, 2, 3):
        rooms.join(r.invite, person(i))
    assert code(lambda: rooms.start(r.id, HOST)) == 409  # 4 of 6: Senate needs 5
    rooms.join(r.invite, person(4))
    assert code(lambda: rooms.start(r.id, person(1))) == 403  # only the host
    assert rooms.start(r.id, HOST).status == "running"  # nobody pressed Ready
    assert len(r.seats) == 5 and {s.kind for s in r.seats} == {"person"}
    assert code(lambda: rooms.start(r.id, HOST)) == 409


def test_admin_agent_seats_still_play():  # the experiments' API: an admin's agent seats count as players
    rooms = Rooms()
    r = rooms.create("mafia", HOST)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}, {"kind": "person"}, {"kind": "agent"}, {"kind": "agent"}])
    assert code(lambda: rooms.start(r.id, HOST)) == 409  # 3 players: the empty person seat isn't filled by AI
    rooms.join(r.invite, person(1))
    rooms.start(r.id, HOST)
    assert [s.kind for s in r.seats] == ["person", "person", "agent", "agent"]
    assert r.seats[2].model == "mock" and r.seats[0].model is None


def test_role_counts():
    assert sorted(mafia_roles(4)) == ["detective", "doctor", "mafia", "villager"]
    assert mafia_roles(7).count("mafia") == 2 and mafia_roles(10).count("mafia") == 3
    assert mafia_roles(10).count("villager") == 5
    assert senate_roles(7).count("loyalist") == 4 and senate_roles(10).count("conspirator") == 3
    assert senate_roles(5).count("usurper") == 1


def test_roles_random_for_non_admin():
    rooms = Rooms()
    r = rooms.create("senate", HOST)
    assert code(lambda: rooms.set_seats(r.id, HOST, [{"kind": "person", "role": "usurper"}] + [{"kind": "agent"}] * 5)) == 403
    seen = set()
    for _ in range(200):
        r = rooms.create("senate", ADMIN)
        rooms.set_seats(r.id, ADMIN, agents(6))
        rooms.set_ready(r.id, ADMIN, True)
        rooms.start(r.id, ADMIN)
        seen.add(r.seats[0].role)
    assert len(seen) > 1
    assert sorted(s.role for s in r.seats) == sorted(senate_roles(6))


def test_admin_fixed_roles_kept():
    rooms = Rooms()
    for _ in range(20):
        r = rooms.create("senate", ADMIN)
        rooms.set_seats(r.id, ADMIN, [{"kind": "person", "role": "usurper"}] + [{"kind": "agent"}] * 5)
        rooms.set_ready(r.id, ADMIN, True)
        rooms.start(r.id, ADMIN)
        assert r.seats[0].role == "usurper" and sorted(s.role for s in r.seats) == sorted(senate_roles(6))
    r = rooms.create("senate", ADMIN)
    assert code(lambda: rooms.set_seats(r.id, ADMIN, [{"kind": "agent", "role": "wizard"}] * 5)) == 400
    assert code(lambda: rooms.set_seats(r.id, ADMIN, [{"kind": "agent", "role": "usurper"}] * 5)) == 400  # too many


def test_poker_has_no_roles():
    rooms = Rooms()
    r = rooms.create("poker", ADMIN)
    assert code(lambda: rooms.set_seats(r.id, ADMIN, [{"kind": "person", "role": "x"}, {"kind": "agent"}])) == 400
    rooms.join(r.invite, person(1))
    assert rooms.start(r.id, ADMIN).seats[0].role is None


def test_room_expires_after_30_minutes():
    t = [1000.0]
    rooms = Rooms(clock=lambda: t[0])
    old = rooms.create("senate", HOST)
    t[0] += 20 * 60
    new = rooms.create("senate", ADMIN)
    assert rooms.expire() == []
    t[0] += 11 * 60
    assert rooms.expire() == [old] and old.status == "cancelled" and new.status == "lobby"
    assert code(lambda: rooms.join(old.invite, person(1))) == 409


def test_rate_limits():
    t = [0.0]
    rooms = Rooms(clock=lambda: t[0])
    made = [rooms.create("senate", HOST)]  # one open room per player
    assert rooms.can_create(HOST) and code(lambda: rooms.create("senate", HOST)) == 429
    rooms.cancel(made[0].id, HOST)
    assert rooms.can_create(HOST) is None
    for _ in range(40):
        assert rooms.create("senate", ADMIN) and rooms.can_create(ADMIN) is None
    other = person(9)  # 20 per 24 h
    for i in range(20):
        rooms.cancel(rooms.create("senate", other).id, other)
    assert "day" in rooms.can_create(other)
    t[0] += 24 * 3600 + 1
    assert rooms.can_create(other) is None


def test_view_hides_seat_types():
    rooms = Rooms(clock=lambda: 1000.0)
    r = rooms.create("mafia", HOST)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}, {"kind": "person"}, {"kind": "agent", "model": "openai/gpt-5"}, {"kind": "agent"}])
    rooms.join(r.invite, person(1))
    rooms.set_ready(r.id, person(1), True)
    v = view(r, person(1))
    assert v["seats_total"] == 4 and v["you"] == {"ready": True} and view(r, None)["you"] is None
    assert not {"seats_filled", "seats_ready"} & v.keys()
    other = rooms.create("mafia", ADMIN)  # same seat count, other person/agent mix
    rooms.set_seats(other.id, ADMIN, [{"kind": "person"}] + [{"kind": "agent"}] * 3)
    assert {**view(other, None), "id": 0} == {**view(r, None), "id": 0}
    text = json.dumps(v) + json.dumps(view(r, None))
    for bad in ("agent", "person", "gpt-5", "Player1", "Hosty", "u1", '"h"', "mock"):
        assert bad not in text
    assert "mock" in json.dumps(view(r, HOST)) and view(r, HOST)["seats"][2]["model"] == "openai/gpt-5"
    assert view(r, ADMIN)["seats"]  # admins see everything
    assert "joined" not in v  # with agent seats, a count of people would tell them apart
    plain = rooms.create("mafia", person(5), 6)
    rooms.join(plain.invite, person(6))
    assert view(plain, None)["joined"] == 2 and view(plain, None)["join_deadline"] == 1000.0 + DEFAULT_SETTINGS["join_window_s"]


def test_bad_input_is_400():
    rooms = Rooms()
    r = rooms.create("mafia", HOST)
    assert code(lambda: rooms.join("\u00e9\u4e2d", person(1))) == 404
    for bad in ("x", None, {"kind": 1}, {"kind": "agent", "model": 5}, {"kind": "agent", "role": ["mafia"]}):
        assert code(lambda: rooms.set_seats(r.id, HOST, [{"kind": "person"}, {"kind": "agent"}, {"kind": "agent"}, bad])) == 400


def test_finish_only_from_running():
    rooms = Rooms()
    r = rooms.create("senate", HOST)
    rooms.finish(r.id, "finished")
    assert r.status == "lobby"
    for i in range(1, 5):
        rooms.join(r.invite, person(i))
    rooms.start(r.id, HOST)
    rooms.cancel(r.id, HOST)
    rooms.finish(r.id, "finished")
    assert r.status == "cancelled"


def test_one_seat_per_user():  # the runner maps each user id to one in-game name
    rooms = Rooms()
    r = rooms.create("senate", HOST)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}] * 3 + [{"kind": "agent"}] * 2)
    for user in (person(1), person(1), HOST):
        rooms.join(r.invite, user)
    rooms.set_seats(r.id, HOST, [{"kind": "person"}] * 5)
    assert sorted(s.user_id for s in r.seats if s.user_id) == ["h", "u1"]


@pytest.mark.parametrize("game", list(LIMITS))
def test_all_agent_seats_allowed(game):
    rooms = Rooms()
    r = rooms.create(game, HOST)
    n = LIMITS[game][0]
    rooms.set_seats(r.id, HOST, [{"kind": "agent"}] * n)
    assert [s.kind for s in r.seats] == ["agent"] * n
    assert all(s.user_id is None for s in r.seats)
    assert view(r, HOST)["you"] is None and len(view(r, HOST)["seats"]) == n
    assert rooms.start(r.id, HOST).status == "running"
    rooms.finish(r.id, "finished")  # one open room per player
    # host can still cancel an all-AI lobby via leave
    r2 = rooms.create(game, HOST)
    rooms.set_seats(r2.id, HOST, [{"kind": "agent"}] * n)
    assert rooms.leave(r2.id, HOST).status == "cancelled"
