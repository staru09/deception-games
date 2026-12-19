// The room socket of a running game (docs/ARENA_CONTRACT.md §9), for the player pages.
//
//   const live = await connectRoom(roomId);   // resolves on the first "start"
//   connectRoom(roomId, { watch: true })       // as a spectator, even when seated: public events only
//   live.config, live.you                      // player_config, your in-game name (null: watching)
//   live.onEvent(cb) onRequest(cb) onRequestDone(cb) onOver(cb)   // what came before is handed over too
//   live.onRefused(cb)                         // after the start: refused, cb(reason); no more retries
//   live.answer(id, value) -> false when offline
//   live.say(text) -> false when offline; onSaid(cb) gets the server's verdict, cb(ok)   (Mafia chat)
//
// It reconnects after 1, 2, 4 … 15 s. Every connection replays the stream from the start, so events
// are told apart by their position in it and each reaches onEvent once. A refusal ends it: the server
// accepts, then closes with 1008 and the reason "session", "origin" or "room". A cancelled room or the
// end of the game ends it too.
// A reconnect's "start" closes the open request (request_done): one that closed while we were offline
// never gets its own, and one still open is sent again after the catch-up, so it reaches onRequest anew.

const BACKOFF = [1, 2, 4, 8, 15];

export function connectRoom(roomId, {
  watch = false,
  WebSocket: WS = globalThis.WebSocket,
  url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/rooms/${encodeURIComponent(roomId)}${watch ? '?watch=1' : ''}`,
  wait = (s, fn) => setTimeout(fn, s * 1000),
} = {}) {
  const events = [];
  let open = null, over = null, ws = null, tries = 0, ended = false, live = null;
  const subs = { event: [], request: [], done: [], over: [], refused: [], said: [] };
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
          if (!live) resolve(live = { config: m.config, you: m.you ?? null, onEvent, onRequest, onRequestDone, onOver, onRefused, answer, onSaid, say });
          else if (open) { const id = open.id; open = null; emit('done', id); }
        } else if (m.type === 'event') {
          if (++pos > events.length) { events.push(m.event); emit('event', m.event); }
        } else if (m.type === 'request') {
          if (open?.id !== m.id) { open = m; emit('request', m); }
        } else if (m.type === 'request_done') {
          if (open?.id === m.id) open = null;
          emit('done', m.id);
        } else if (m.type === 'said') {
          emit('said', m.ok === true);
        } else if (m.type === 'over') {
          if (!over) { over = m; ended = true; open = null; emit('over', m); }
        } else if (m.type === 'room' && m.room?.status === 'cancelled') {
          ended = true;
          if (!live) reject(new Error('This room was cancelled.'));
        }
      };
      sock.onclose = (e) => {
        if (sock !== ws || ended) return;
        if (e.code === 1008) {
          ended = true;
          if (live) emit('refused', e.reason);
          else reject(new Error(e.reason === 'session' ? 'Sign in to see this table.' : e.reason === 'room' ? 'This table was not found.' : 'This table refused the connection.'));
          return;
        }
        wait(BACKOFF[Math.min(tries++, BACKOFF.length - 1)], connect);
      };
    };

    function onEvent(cb) { events.forEach(cb); subs.event.push(cb); }
    function onRequest(cb) { if (open) cb(open); subs.request.push(cb); }
    function onRequestDone(cb) { subs.done.push(cb); }
    function onOver(cb) { if (over) cb(over); subs.over.push(cb); }
    function onRefused(cb) { subs.refused.push(cb); }
    function answer(id, value) {
      if (ws?.readyState !== 1) return false;   // offline: the request comes again on reconnecting
      ws.send(JSON.stringify({ type: 'answer', id, answer: value }));
      return true;
    }
    function onSaid(cb) { subs.said.push(cb); }
    function say(text) {
      if (ws?.readyState !== 1) return false;
      ws.send(JSON.stringify({ type: 'say', text }));
      return true;
    }
    connect();
  });
}
