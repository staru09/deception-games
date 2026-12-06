"""One running room game's live stream: every event, filtered per viewer, and each person's open request.
The game thread calls publish/end and the channels; all hub state lives on the event loop."""
import asyncio
import threading

from arena.person import Channel

from .views import held, player_config, redact, releases


class GameHub:

    def __init__(self, game: str, config: dict, loop: asyncio.AbstractEventLoop):
        self.game, self.config, self.loop = game, config, loop
        self.events = []  # every event in the game's order: the over message
        self.stream = []  # the order viewers get them in, held events moved to where they were released
        self.held = []
        self.subscribers = {}  # queue -> viewer (an in-game name, or None for a spectator)
        self.channels = {}  # in-game name -> Channel
        self.requests = {}  # in-game name -> the open request its subscribers were last sent
        self.over = False
        self.over_message = None
        self.stop = threading.Event()  # an admin's stop for this game alone: its agents and channels raise StopGame

    # ---- from the game thread
    def _call(self, fn, *args):
        try:
            self.loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:  # the loop is closed (server shutdown): nobody is listening
            pass

    def publish(self, event: dict):
        self._call(self._publish, event)

    def end(self, winner):
        self._call(self._end, winner)

    def channel(self, name) -> Channel:
        if name not in self.channels:
            self.channels[name] = Channel(on_change=lambda: self._call(self._sync, name), stop=self.stop)
        return self.channels[name]

    # ---- on the loop
    def _send(self, viewer_filter, message):
        for queue, viewer in self.subscribers.items():
            if viewer_filter(viewer):
                queue.put_nowait(message)

    def _publish(self, event):
        self.events.append(event)
        if held(self.game, event):
            self.held.append(event)
            return
        out, self.held = (self.held + [event], []) if releases(self.game, event) else ([event], self.held)
        for e in out:
            self.stream.append(e)
            for queue, viewer in self.subscribers.items():
                if (seen := redact(self.game, e, viewer, self.config)) is not None:
                    queue.put_nowait({"type": "event", "event": seen})

    def _sync(self, name):
        """Send what changed in name's open request since the last sync."""
        now, before = self.channels[name].open(), self.requests.get(name)
        if before and (not now or now["id"] != before["id"]):
            self._send(lambda v: v == name, {"type": "request_done", "id": before["id"]})
        if now and (not before or now["id"] != before["id"]):
            self._send(lambda v: v == name, {"type": "request", **now})
        self.requests[name] = now

    def _end(self, winner):
        self.over = True
        players = [{k: p[k] for k in ("name", "role") if k in p} for p in self.config["players"]]
        config = {**{k: v for k, v in self.config.items() if k not in ("players", "pace")}, "players": players}
        self.over_message = {"type": "over", "winner": winner, "events": self.events, "config": config}
        self._send(lambda v: True, self.over_message)

    def subscribe(self, viewer) -> asyncio.Queue:
        queue = asyncio.Queue()
        queue.put_nowait({"type": "start", "config": player_config(self.game, self.config, viewer), "you": viewer})
        for event in self.stream:  # every reconnect gets the same order, so live.js can dedupe by position
            if (seen := redact(self.game, event, viewer, self.config)) is not None:
                queue.put_nowait({"type": "event", "event": seen})
        if self.over:
            queue.put_nowait(self.over_message)
        elif viewer is not None and self.requests.get(viewer):
            queue.put_nowait({"type": "request", **self.requests[viewer]})
        self.subscribers[queue] = viewer
        return queue

    def unsubscribe(self, queue):
        self.subscribers.pop(queue, None)
