"""Accounts seen so far, kept in <data_dir>/profiles.json (written atomically)."""
import json
import os
import tempfile
import threading
from datetime import datetime, timezone

from records import records


_LOCK = threading.Lock()  # shared: a new Profiles is built per request


class Profiles:
    def __init__(self, settings):
        self.path = settings.data_dir / "profiles.json"
        self._lock = _LOCK

    def _load(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self, rows: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(rows, f)
        os.replace(tmp, self.path)

    def _mirror(self, row: dict) -> None:
        records().upsert("profiles", row, "id")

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

    def set_consent(self, user) -> None:
        """Makes the account's row if it has none (profiles.json lost while its session lives on)."""
        with self._lock:
            rows = self._load()
            row = rows.setdefault(user.id, {"id": user.id, "email": user.email, "name": user.name,
                                            "is_admin": user.is_admin})
            row["consented_at"] = datetime.now(timezone.utc).isoformat()
            self._save(rows)
        self._mirror(row)

    def all(self) -> list[dict]:
        return list(self._load().values())
