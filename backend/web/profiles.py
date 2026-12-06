"""Accounts seen so far, kept in <data_dir>/profiles.json (written atomically)."""
import json
import os
import threading
from datetime import datetime, timezone


class Profiles:
    def __init__(self, settings):
        self.path = settings.data_dir / "profiles.json"
        self._lock = threading.Lock()

    def _load(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self, rows: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows))
        os.replace(tmp, self.path)

    def _mirror(self, row: dict) -> None:
        """Task 4 wires this to the Supabase `profiles` table through records.records()."""

    def upsert(self, user) -> dict:
        with self._lock:
            rows = self._load()
            row = rows.get(user.id, {"consented_at": None})
            row.update(id=user.id, email=user.email, name=user.name, is_admin=user.is_admin)
            rows[user.id] = row
            self._save(rows)
        self._mirror(row)
        return row

    def get(self, user_id: str) -> dict | None:
        return self._load().get(user_id)

    def set_consent(self, user_id: str) -> None:
        with self._lock:
            rows = self._load()
            if user_id not in rows:
                return
            rows[user_id]["consented_at"] = datetime.now(timezone.utc).isoformat()
            self._save(rows)
            row = rows[user_id]
        self._mirror(row)

    def all(self) -> list[dict]:
        return list(self._load().values())
