"""events.jsonl: one JSON object per line, {"ts", "type", ...}, the same shape as Mafia's."""
import json
import sys
import time


class EventLog:

    def __init__(self, path, sink=None):
        self.path = path
        self.sink = sink  # called with each event after its line is written; never allowed to break the game

    def emit(self, type, **fields):
        # one write per line, flushed at once: the viewer polls this file while the game runs
        event = {"ts": time.time(), "type": type, **fields}
        with open(self.path, "a") as f:
            f.write(json.dumps(event) + "\n")
        if self.sink:
            try:
                self.sink(event)
            except Exception as error:
                print(f"event sink failed: {error!r}", file=sys.stderr)
