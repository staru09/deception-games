"""Accounts seen so far, kept in <data_dir>/profiles.json (written atomically)."""
import json
import os
import tempfile
import threading
from datetime import datetime, timezone

from records import records


_LOCK = threading.Lock()  # shared: a new Profiles is built per request


def _write(path, rows: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(rows, f)
    os.replace(tmp, path)


class Profiles:
    def __init__(self, settings):
        self.path = settings.data_dir / "profiles.json"
        self._lock = _LOCK

    def _load(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self, rows: dict) -> None:
        _write(self.path, rows)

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


_WAITLIST_LOCK = threading.Lock()


class Waitlist:
    """Who asked to play, and who was let in: <data_dir>/waitlist.json, by lowercase email."""

    def __init__(self, settings):
        self.path = settings.data_dir / "waitlist.json"

    def _load(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self, rows: dict) -> None:
        _write(self.path, rows)

    def get(self, email: str) -> dict | None:
        return self._load().get(email.lower())

    def join(self, email: str) -> dict:
        """Adds the email if it is new; an existing row (invited or not) stays as it is."""
        email = email.lower()
        with _WAITLIST_LOCK:
            rows = self._load()
            if email in rows:
                return rows[email]
            row = rows[email] = {"email": email, "joined_at": datetime.now(timezone.utc).isoformat(), "invited_at": None}
            self._save(rows)
        records().upsert("waitlist", row, "email")
        return row

    def invite(self, email: str) -> dict:
        email = email.lower()
        with _WAITLIST_LOCK:
            rows = self._load()
            now = datetime.now(timezone.utc).isoformat()
            row = rows.setdefault(email, {"email": email, "joined_at": now, "invited_at": None})
            row["invited_at"] = now
            self._save(rows)
        records().upsert("waitlist", row, "email")
        return row

    def all(self) -> list[dict]:
        return list(self._load().values())


def has_access(user, settings) -> bool:
    """May play: an admin, a dev account (dev mode is never public), or an invited email behind Google
    sign-in (like admins: Supabase's Email provider could hand out an address its owner never confirmed)."""
    if user.is_admin or user.id.startswith("dev-"):
        return True
    if user.google is not True:
        return False
    return not settings.waitlist or bool((Waitlist(settings).get(user.email) or {}).get("invited_at"))
