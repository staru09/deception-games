import atexit
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import records
import records.games
from arena import run
from arena.events import EventLog
from records.writer import Records

BACKEND = Path(__file__).resolve().parent.parent


class Fake:
    """A PostgREST and Storage stand-in that records every request."""

    def __init__(self, statuses=(), delay=0.0):
        self.requests, self.statuses, self.delay = [], list(statuses), delay
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fake.requests.append((self.path, dict(self.headers), body))
                time.sleep(fake.delay)
                status = fake.statuses.pop(0) if fake.statuses else 201
                if "/rest/v1/game_events" in self.path and any(
                        not (r.get("visible_to") is None or isinstance(r["visible_to"], list))
                        for r in json.loads(body)):
                    status = 400  # PostgREST: malformed array literal
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def rows(self, table):
        return [row for path, _, body in self.requests if path.startswith(f"/rest/v1/{table}")
                for row in json.loads(body)]


@pytest.fixture
def fake(request):
    fake = Fake(**getattr(request, "param", {}))
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def fake_400():
    fake = Fake(statuses=[400])
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def make(fake):
    writer = Records(fake.url, "key", flush_s=0.05)
    atexit.unregister(writer.flush)  # the fake is gone at exit
    return writer


def test_disabled_is_noop():
    writer = Records(None, None)
    start = time.time()
    for i in range(1000):
        writer.insert("game_events", {"seq": i})
    assert time.time() - start < 0.5 and not writer.enabled and writer.flush(1)


def test_batches_and_headers(fake):
    writer = make(fake)
    for i in range(3):
        writer.insert("game_events", {"seq": i})
    assert writer.flush(5)
    (path, headers, body), = fake.requests
    assert path == "/rest/v1/game_events" and len(json.loads(body)) == 3
    assert headers["apikey"] == "key" and headers["Authorization"] == "Bearer key"


def test_one_request_never_upserts_a_key_twice(fake):
    # Postgres refuses an upsert that touches one row twice (21000), e.g. a sign-in then a consent
    writer = make(fake)
    writer.upsert("profiles", {"id": "u1", "name": "a"}, "id")
    writer.upsert("profiles", {"id": "u2", "name": "b"}, "id")
    writer.upsert("profiles", {"id": "u1", "name": "c"}, "id")
    writer.upsert("seats", {"room_id": "r", "seat_no": 0, "role": "x"}, "room_id,seat_no")
    writer.upsert("seats", {"room_id": "r", "seat_no": 1, "role": "y"}, "room_id,seat_no")
    assert writer.flush(5)
    batches = [[r["id"] for r in json.loads(b)] for p, _, b in fake.requests if p.startswith("/rest/v1/profiles")]
    assert batches == [["u1", "u2"], ["u1"]]  # in order, the repeat in a later request
    assert [len(json.loads(b)) for p, _, b in fake.requests if p.startswith("/rest/v1/seats")] == [2]


@pytest.mark.parametrize("fake", [{"statuses": [503, 503]}], indirect=True)
def test_retries_until_accepted(fake, monkeypatch):
    monkeypatch.setattr("records.writer.BACKOFF_START_S", 0.05)
    writer = make(fake)
    writer.insert("game_events", {"seq": 0})
    assert writer.flush(5)
    assert len(fake.requests) == 3
    assert fake.rows("game_events")[-1] == {"seq": 0}


@pytest.mark.parametrize("fake", [{"delay": 5}], indirect=True)
def test_never_blocks(fake):
    writer = make(fake)
    start = time.time()
    for i in range(500):
        writer.insert("game_events", {"seq": i})
    assert time.time() - start < 0.5
    with writer._cond:  # let the thread end quietly when the fake goes away
        writer._queue.clear()


def test_eventlog_sink_error_is_swallowed(tmp_path, capsys):
    def broken(event):
        raise RuntimeError("boom")
    log = EventLog(tmp_path / "events.jsonl", broken)
    log.emit("hello", x=1)
    assert json.loads((tmp_path / "events.jsonl").read_text())["x"] == 1
    assert "boom" in capsys.readouterr().err


def test_mock_senate_game_recorded(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", fake.url)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "key")
    monkeypatch.setenv("SENATE_GAMES_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_BASE_URL", "http://127.0.0.1:9")
    records.reset()
    atexit.unregister(records.records().flush)
    table_path = BACKEND / "configurations/senate/mock_5p.json"
    module = run.importlib.import_module(run.GAMES["senate"])
    config = module.make_configs(json.loads(table_path.read_text()), 1)[0]
    winner = run.run_one("senate", module, tmp_path, config, table_path, 0)
    assert records.records().flush(10)
    records.reset()
    lines = (tmp_path / "0001" / "events.jsonl").read_text().splitlines()
    assert [row["seq"] for row in fake.rows("game_events")] == list(range(len(lines)))
    games = fake.rows("games")
    assert games[0]["kind"] == "ai" and games[0]["id"] == games[1]["id"]
    assert games[-1]["winner"] == winner
    assert any(path.endswith("/events.jsonl") for path, _, _ in fake.requests)


def test_poker_style_event_does_not_send_a_bad_visible_to(fake, monkeypatch):
    writer = make(fake)
    monkeypatch.setattr(records.games, "records", lambda: writer)
    sink = records.games.event_sink("g", start=7)
    sink({"ts": 1.0, "type": "action", "to": 40})
    sink({"ts": 2.0, "type": "whisper", "visible_to": ["Ann"]})
    assert writer.flush(5)
    rows = fake.rows("game_events")
    assert [(r["seq"], r["visible_to"]) for r in rows] == [(7, None), (8, ["Ann"])]


def test_rejected_batch_is_dropped_and_later_rows_arrive(fake_400):
    writer = make(fake_400)
    writer.insert("game_events", {"seq": 0})
    assert writer.flush(5)
    writer.insert("game_events", {"seq": 1})
    assert writer.flush(5)
    assert len(fake_400.requests) == 2
