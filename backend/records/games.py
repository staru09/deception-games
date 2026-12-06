"""What a game writes to Supabase: its row, its events, and its files at the end."""
import itertools
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from records import records


def _now():
    return datetime.now(timezone.utc).isoformat()


def new_record_id():
    return str(uuid.uuid4())


def start_game(game, kind, local_dir, config, room_id=None, record_id=None):
    """The game's row; record_id may be made beforehand (new_record_id) so the files can name it."""
    record_id = record_id or new_record_id()
    records().upsert("games", {"id": record_id, "room_id": room_id, "game": game, "kind": kind,
                               "local_dir": str(local_dir), "config": json.loads(json.dumps(config, default=str)),
                               "started_at": _now()}, "id")
    return record_id


def event_sink(record_id, start=0):
    count = itertools.count(start)

    def sink(event):
        # upsert, not insert: a retried request whose answer was lost must not fail on the key
        visible_to = event.get("visible_to")  # Poker's "to" is a bet, so it is not read here
        if not (isinstance(visible_to, list) and all(isinstance(n, str) for n in visible_to)):
            visible_to = None
        records().upsert("game_events", {
            "game_id": record_id, "seq": next(count), "ts": event.get("ts"), "type": event.get("type"),
            "data": {k: v for k, v in event.items() if k not in ("ts", "type")},
            "visible_to": visible_to}, "game_id,seq")
    return sink


def end_game(record_id, winner, reason, local_dir):
    records().upsert("games", {"id": record_id, "ended_at": _now(), "winner": winner,
                               "reason": reason}, "id")
    local_dir = Path(local_dir)
    for pattern in ("events.jsonl", "config.json", "*_log.txt", "*_reasoning.jsonl"):
        for file in sorted(local_dir.glob(pattern)):
            records().upload(f"{record_id}/{file.name}", file)
