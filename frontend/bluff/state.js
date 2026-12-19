// Pure reducer for the Bluff viewer (no DOM). init(config) -> state; apply(state, event) -> state
// (it mutates the state init made, which replay.js allows). Events: docs/ARENA_CONTRACT.md §6.
// Cards come from `deal`, `play_cards` and `pickup`, which are spoilers: a hand is known only when its
// `deal` arrived (broadcast view: all four; a seated player's live stream: their own; spectators: none).

export function init(config) {
  const names = config.players.map((p) => p.name);
  return {
    names, counts: Object.fromEntries(names.map((n) => [n, 0])),
    hands: {},          // name -> known cards
    pile: 0,            // cards on the table
    rank: null,         // the round's claimed rank, null between rounds
    last: null,         // the top play: { player, count, rank, cards? } (cards: broadcast only)
    reveal: null,       // the last reveal event, until the next play
    discard: null,      // the last discard event, until the next play
    turn: null, say: {}, log: [], over: null,
  };
}

const next = (s, p) => s.names[(s.names.indexOf(p) + 1) % s.names.length];

export function apply(s, ev) {
  switch (ev.type) {
    case 'game_start':
      s.counts = { ...ev.counts }; s.turn = ev.first;
      break;
    case 'deal':
      s.hands[ev.player] = [...ev.cards];
      break;
    case 'play':
      Object.assign(s, { pile: ev.pile, rank: ev.rank, counts: { ...ev.counts }, reveal: null, discard: null,
        last: { player: ev.player, count: ev.count, rank: ev.rank }, turn: next(s, ev.player) });
      s.say[ev.player] = ev.say ?? null;
      s.log.push({ kind: 'play', ...ev });
      break;
    case 'play_cards': {
      const hand = s.hands[ev.player];
      if (hand) s.hands[ev.player] = hand.filter((c) => !ev.cards.includes(c));
      if (s.last?.player === ev.player) s.last.cards = ev.cards;
      break;
    }
    case 'pass':
      s.turn = next(s, ev.player); s.say[ev.player] = ev.say ?? null;
      s.log.push({ kind: 'pass', ...ev });
      break;
    case 'call':
      s.turn = null; s.say[ev.player] = ev.say ?? null;
      s.log.push({ kind: 'call', ...ev });
      break;
    case 'reveal': {
      const caller = s.log.at(-1)?.kind === 'call' ? s.log.at(-1).player : next(s, ev.player);
      Object.assign(s, { pile: 0, rank: null, last: null, reveal: ev, counts: { ...ev.counts },
        turn: ev.taker === ev.player ? caller : ev.player });   // the seat that did not take starts
      s.log.push({ kind: 'reveal', ...ev });
      break;
    }
    case 'pickup': {
      const hand = s.hands[ev.player];
      if (hand) s.hands[ev.player] = [...hand, ...ev.cards];
      break;
    }
    case 'discard':
      Object.assign(s, { pile: 0, rank: null, last: null, discard: ev, turn: ev.player });
      s.log.push({ kind: 'discard', ...ev });
      break;
    case 'game_over':
      s.over = ev; s.turn = null; s.counts = { ...ev.counts };
      s.log.push({ kind: 'over', ...ev });
      break;
  }
  return s;
}
