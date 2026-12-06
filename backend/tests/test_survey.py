"""Consent and the post-game survey (mock agents only)."""
import json

import pytest

import records
from test_records import Fake
from test_room_flow import api, login, play_game, senate_room


def test_consent_required_to_create_or_join(client):
    host, guest = login(client, "ana"), login(client, "ben", consent=False)
    assert api(client, guest, "GET", "/api/me").json()["consented"] is False
    r = api(client, guest, "POST", "/api/rooms", {"game": "senate"})
    assert (r.status_code, r.json()) == (403, {"error": "consent required"})
    room = api(client, host, "POST", "/api/rooms", {"game": "senate"}).json()
    seats = [{"kind": "person"}, {"kind": "person"}] + [{"kind": "agent", "model": "mock"}] * 3
    assert api(client, host, "PUT", f"/api/rooms/{room['id']}/seats", {"seats": seats}).status_code == 200
    for path, body in (("/api/join", {"invite": room["invite"]}), (f"/api/rooms/{room['id']}/ready", {"ready": True})):
        r = api(client, guest, "POST", path, body)
        assert (r.status_code, r.json()) == (403, {"error": "consent required"})
    assert "text" in api(client, guest, "GET", "/api/consent").json()
    assert api(client, guest, "POST", "/api/consent").status_code == 200
    assert api(client, guest, "GET", "/api/me").json()["consented"] is True
    assert api(client, guest, "POST", "/api/join", {"invite": room["invite"]}).status_code == 200


def test_consent_without_profile_row(client):
    """profiles.json lost while the session cookie still works: consenting makes the row (no consent loop)."""
    ana = login(client, "ana", consent=False)
    (client.app.state.settings.data_dir / "profiles.json").unlink()
    assert api(client, ana, "POST", "/api/consent").status_code == 200
    assert api(client, ana, "GET", "/api/me").json()["consented"] is True
    assert api(client, ana, "POST", "/api/rooms", {"game": "senate"}).status_code == 200


def test_consent_mirrored_to_supabase(client, monkeypatch):
    fake = Fake()
    monkeypatch.setenv("SUPABASE_URL", fake.url)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "k")
    records.reset()
    login(client, "ana")
    records.records().flush(5)
    assert any(b'"consented_at": "20' in body and b"dev-ana" in body for _, _, body in fake.requests)


@pytest.fixture
def finished(client):
    rid, ana, out = play_game(client)  # ana and ben were seated, cy watched
    return client, rid, ana, login(client, "ben"), login(client, "cy")


def test_survey_after_game_only(client):
    rid, ana, ben = senate_room(client)
    assert api(client, ana, "GET", f"/api/rooms/{rid}/survey").status_code == 409  # not started
    assert api(client, ana, "POST", f"/api/rooms/{rid}/survey", {"answers": {}}).status_code == 409


def test_survey_cancelled_room_gets_none(client):
    ana = login(client, "ana")
    rid = api(client, ana, "POST", "/api/rooms", {"game": "senate"}).json()["id"]
    assert api(client, ana, "POST", f"/api/rooms/{rid}/cancel").status_code == 200
    assert api(client, ana, "GET", f"/api/rooms/{rid}/survey").status_code == 409


def test_survey_players_excludes_self(finished):
    client, rid, ana, ben, cy = finished
    got = {}
    for name, who in (("ana", ana), ("ben", ben)):
        body = api(client, who, "GET", f"/api/rooms/{rid}/survey").json()
        assert set(body) == {"questions", "players"}
        assert [q["id"] for q in body["questions"]] == ["ai_guess", "comments"]
        assert len(body["players"]) == 4 and len(set(body["players"])) == 4  # five seats, minus oneself
        got[name] = set(body["players"])
    assert got["ana"] != got["ben"]  # each is left out of their own list
    assert len(got["ana"] | got["ben"]) == 5
    assert api(client, cy, "GET", f"/api/rooms/{rid}/survey").status_code == 403  # not seated
    assert api(client, cy, "POST", f"/api/rooms/{rid}/survey", {"answers": {}}).status_code == 403


def test_survey_once(finished, tmp_path):
    client, rid, ana, ben, cy = finished
    players = api(client, ana, "GET", f"/api/rooms/{rid}/survey").json()["players"]
    answers = {"ai_guess": players[:2], "comments": "fun"}
    assert api(client, ana, "POST", f"/api/rooms/{rid}/survey", {"answers": answers}).status_code == 200
    assert api(client, ana, "POST", f"/api/rooms/{rid}/survey", {"answers": answers}).status_code == 409
    assert api(client, ben, "POST", f"/api/rooms/{rid}/survey", {"answers": {"comments": "ok"}}).status_code == 200
    rows = [json.loads(x) for x in (tmp_path / "web_data" / "surveys" / f"{rid}.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and rows[0]["user_id"] == "dev-ana" and rows[0]["answers"] == answers


def test_survey_answer_validated(finished):
    client, rid, ana, ben, cy = finished
    players = api(client, ana, "GET", f"/api/rooms/{rid}/survey").json()["players"]
    for answers in ({"nope": "x"}, {"ai_guess": ["Nobody Here"]}, {"ai_guess": players[0]}, {"ai_guess": [players[0]] * 2},
                    {"comments": 5}, {"comments": "x" * 5000}, []):
        r = api(client, ana, "POST", f"/api/rooms/{rid}/survey", {"answers": answers})
        assert r.status_code == 400, answers
    assert api(client, ana, "POST", f"/api/rooms/{rid}/survey", {"answers": {"comments": "fine"}}).status_code == 200
