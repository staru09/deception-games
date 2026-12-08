"""Queues rows and files for Supabase's REST API; a daemon thread sends them. Callers never wait."""
import atexit
import collections
import sys
import threading
import time
from pathlib import Path

import requests

BACKOFF_START_S, BACKOFF_MAX_S = 1.0, 60.0
EXIT_FLUSH_S = 10.0


class Records:
    def __init__(self, url, service_key, flush_s=1.0, batch=200):
        self.enabled = bool(url and service_key)
        if not self.enabled:
            return
        self.url, self.flush_s, self.batch = url.rstrip("/"), flush_s, batch
        self.headers = {"apikey": service_key}
        if not service_key.startswith("sb_"):  # a legacy JWT key also goes as Bearer; sb_secret_ keys must not
            self.headers["Authorization"] = f"Bearer {service_key}"
        self._queue = collections.deque()  # FIFO, so an end update never overtakes its start
        self._pending = 0  # queued or being sent
        self._cond = threading.Condition()
        threading.Thread(target=self._run, daemon=True).start()
        atexit.register(self.flush, EXIT_FLUSH_S)

    def upsert(self, table, row, on_conflict):
        self._put(("upsert", table, on_conflict, frozenset(row)), row)

    def insert(self, table, row):
        self._put(("insert", table, None, frozenset(row)), row)

    def upload(self, bucket_path, file):
        self._put(("upload", bucket_path, None, None), Path(file))

    def _put(self, key, payload):
        if not self.enabled:
            return
        with self._cond:
            self._queue.append((key, payload))
            self._pending += 1
            self._cond.notify_all()

    def flush(self, timeout_s):
        if not self.enabled:
            return True
        with self._cond:
            return self._cond.wait_for(lambda: self._pending == 0, timeout_s)

    def _run(self):
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._queue)
            if len(self._queue) < self.batch and self._queue[0][0][0] != "upload":
                time.sleep(self.flush_s)  # let a burst gather into one request
            with self._cond:  # take the head and the rows after it that go in the same request
                key, payload = self._queue.popleft()
                taken = [payload]
                # an upsert may not touch one row twice (Postgres 21000): a repeated key waits for the next request
                row_key = (lambda row: tuple(row.get(c) for c in key[2].split(","))) if key[0] == "upsert" else id
                seen = {row_key(payload)}
                while key[0] != "upload" and self._queue and len(taken) < self.batch \
                        and self._queue[0][0] == key and row_key(self._queue[0][1]) not in seen:
                    taken.append(self._queue.popleft()[1])
                    seen.add(row_key(taken[-1]))
            delay = BACKOFF_START_S
            while not self._send(key, taken):
                time.sleep(delay)
                delay = min(delay * 2, BACKOFF_MAX_S)
            with self._cond:
                self._pending -= len(taken)
                self._cond.notify_all()

    def _send(self, key, taken):
        verb, target, on_conflict, _ = key
        try:
            if verb == "upload":
                if not taken[0].exists():
                    return True  # nothing to send, ever
                response = requests.post(
                    f"{self.url}/storage/v1/object/game-files/{target}", data=taken[0].read_bytes(),
                    headers={**self.headers, "x-upsert": "true"}, timeout=30)
            else:
                headers = {**self.headers, "Prefer": "return=minimal"}
                params = {}
                if verb == "upsert":
                    headers["Prefer"] += ",resolution=merge-duplicates"
                    params["on_conflict"] = on_conflict
                response = requests.post(f"{self.url}/rest/v1/{target}", json=taken, params=params,
                                         headers=headers, timeout=30)
            if response.ok:
                return True
            print(f"records: {target}: HTTP {response.status_code} {response.text[:200]}", file=sys.stderr)
            if 400 <= response.status_code < 500 and response.status_code not in (408, 429):
                return True  # the server will never accept this batch: drop it, don't stall the rest
        except Exception as error:  # connection errors are retried
            print(f"records: {target}: {error}", file=sys.stderr)
        return False
