// The room socket of a running game (docs/ARENA_CONTRACT.md §8), for the player pages.
//
//   const live = await connectRoom(roomId);   // resolves on the first "start"
//   live.config, live.you                      // player_config, your in-game name (null: watching)
//   live.onEvent(cb) onRequest(cb) onRequestDone(cb) onOver(cb)   // what came before is handed over too
//   live.answer(id, value) -> false when offline
//
// It reconnects after 1, 2, 4 … 15 s. Every connection replays the stream from the start, so events
// are told apart by their position in it and each reaches onEvent once. Code 1008 (no session, a bad
// origin, no such room) or a cancelled room ends it; so does the end of the game.

const BACKOFF = [1, 2, 4, 8, 15];

export function connectRoom(roomId, {
  WebSocket: WS = globalThis.WebSocket,
  url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/rooms/${encodeURIComponent(roomId)}`,
  wait = (s, fn) => setTimeout(fn, s * 1000),
} = {}) {
  const events = [];
  let open = null, over = null, ws = null, tries = 0, ended = false, live = null;
  const subs = { event: [], request: [], done: [], over: [] };
  const emit = (k, x) => subs[k].forEach((cb) => cb(x));

  return new Promise((resolve, reject) => {
    const connect = () => {
      const sock = ws = new WS(url);
      let pos = 0;   // events of this connection's stream so far
      sock.onopen = () => { tries = 0; };
      sock.onmessage = (e) => {
        let m;
        try { m = JSON.parse(e.data); } catch { return; }
        if (m.type === 'start') {
          if (!live) resolve(live = { config: m.config, you: m.you ?? null, onEvent, onRequest, onRequestDone, onOver, answer });
        } else if (m.type === 'event') {
          if (++pos > events.length) { events.push(m.event); emit('event', m.event); }
        } else if (m.type === 'request') {
          if (open?.id !== m.id) { open = m; emit('request', m); }
        } else if (m.type === 'request_done') {
          if (open?.id === m.id) open = null;
          emit('done', m.id);
        } else if (m.type === 'over') {
          if (!over) { over = m; ended = true; open = null; emit('over', m); }
        } else if (m.type === 'room' && m.room?.status === 'cancelled') {
          ended = true;
          if (!live) reject(new Error('This room was cancelled.'));
        }
      };
      sock.onclose = (e) => {
        if (sock !== ws || ended) return;
        if (e.code === 1008) { ended = true; if (!live) reject(new Error('This room refused the connection.')); return; }
        wait(BACKOFF[Math.min(tries++, BACKOFF.length - 1)], connect);
      };
    };

    function onEvent(cb) { events.forEach(cb); subs.event.push(cb); }
    function onRequest(cb) { if (open) cb(open); subs.request.push(cb); }
    function onRequestDone(cb) { subs.done.push(cb); }
    function onOver(cb) { if (over) cb(over); subs.over.push(cb); }
    function answer(id, value) {
      if (ws?.readyState !== 1) return false;   // offline: the request comes again on reconnecting
      ws.send(JSON.stringify({ type: 'answer', id, answer: value }));
      return true;
    }
    connect();
  });
}
