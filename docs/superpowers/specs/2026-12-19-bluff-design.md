# Bluff: a fifth arena game

## Intent

Add the card game Bluff to the deception arena. Four seats (AI models, people, or both) lie about
the cards they put down and doubt each other's claims. It is a deception game with hidden
information that a person can also play against the models, and its records (moves, table talk,
each model's reasoning) can be studied like the other games' records.

## Goals

- A 4-seat Bluff game that runs in a room (people + AI seats, from the lobby) and as an AI-only run
  (from the dashboard), like Poker.
- A table screen of its own (`/bluff/`), live and archived, like Poker's.
- Controls for a person's turn: pick cards, play, pass, call bluff.
- Table talk: each turn a player may say something to the table (public).
- The models' chain of thought is kept: every call's reasoning goes to `<Name>_reasoning.jsonl`
  in the game folder (the existing `Agent`/`Logger` does this; nothing new).

## Non-goals

- No moderator. No narrator model, no voice. The engine deals and settles challenges.
- No other player counts. Exactly 4 seats.
- No "anyone may call" challenges (see Approaches).
- No duplicate/mirrored pairs (Poker has them; Bluff does not need them for now).

## Anti-goals

- A viewer or a seat must never learn the face-down cards before a challenge shows them, or another
  player's hand. A leak spoils the game.
- No model names, seat types or reasoning on the live screen.

## Rules (decided)

- One standard 52-card deck, shuffled from the game's seed, 13 cards to each of the 4 seats.
- The first round is started by a seat chosen from the seed.
- **Starting a round:** the starter names a rank (A, 2–10, J, Q, K) and puts 1–4 cards face down,
  claiming they are all that rank. The starter cannot pass.
- **Each later turn** (the next seat clockwise) has three choices:
  1. **Call bluff** on the last play. The last play's cards are turned up.
     - Any card not of the claimed rank: the player who made the play takes the whole pile.
     - All of the claimed rank: the caller takes the whole pile.
     - The seat that did not take the pile starts a new round.
  2. **Play** 1–4 cards face down, claiming the round's rank (no other rank).
  3. **Pass.**
- Passing does not lock a seat out of the round.
- If the turn comes back to the seat whose play is on top (every other seat passed since), the pile
  is set aside, out of the game, and that seat starts a new round.
- **Winning:** a seat that has played its last card wins when that play stands, that is, when the
  next seat plays or passes instead of calling, or calls and is wrong. If the call shows a lie,
  that seat takes the pile and the game goes on.
- **Turn cap:** 300 turns. After that the game ends and the seat with the fewest cards wins
  (`"draw"` on a tie for fewest). (Builder may tune the number; it exists so a game cannot loop.)
- Only the seat whose turn it is may call bluff, and only on the play right before its turn.

## Approaches

- **Who may call (decided with the user): only the next seat, at the start of its turn.** One model
  call per turn. Rejected: asking all three other seats after each play, closer to the table game
  but 4 calls per turn and 30+ minute games at human pace.
- **Moderator (decided with the user): none.** Rejected: a paid narrator model like Mafia's.
- **How it is built (only sensible way): a fifth arena game shaped like Poker.** Engine
  `backend/bluff/game.py` (`validate`, `make_configs`, `play(config, game_dir, log, seats)`), view
  filter `backend/bluff/view.py`, screen `frontend/bluff/`, person controls
  `frontend/play/controls/bluff.js`, then one entry in each list of games. Anything else would
  repeat the room, records and replay code that Poker already uses.

## How it fits (decided)

- Engine runs in the server process like Poker and Senate (`web/runner.py`), with `PersonSeat`s for
  people and `Agent`s for models; registered in `arena/run.py GAMES`, `web/runner.py PLAYABLE` /
  `MIXED_GAMES`, `web/views.py VIEWS`, `web/rooms.py LIMITS` = (4, 4), `server.py` game info (no
  sides; wins counted per model like Poker), lobby and dashboard game lists. Data in
  `bluff_games/` and `bluff_mixed_games/` (env `BLUFF_GAMES_DIR`, as for the others).
- Room setting `bluff_action_s` (default 30 s, range 10–600), shown in the lobby as "Turn timer (s)".
  A person who does not answer in time passes, or, when starting a round, plays one random card as
  its true rank. A person who leaves is taken over by an agent, as in the other games.
- Mock seats: random legal moves; they lie sometimes and call bluff sometimes, so a mock game shows
  every event type. Mock games make no paid calls.
- Model prompt: the seat's own hand, every seat's card count, pile size, the round's rank, the last
  play (who, how many, claimed rank), the turns so far this round, and the last 20 turns before it
  (with what each challenge showed), plus recent table talk. Answer:
  `<action>call</action>` | `<action>pass</action>` | `<action>play Ks Kd</action>` (+
  `<rank>K</rank>` when starting a round), and optional `<say>…</say>` (at most 200 characters,
  public). Unreadable answer: one retry, then a pass (or, when starting, one random card as its true
  rank), logged as `invalid:action`, like Poker.
- Cards are written as in Poker (`"Ks"`, `"Td"`).

## Events and who sees what (decided)

The public stream says who played **how many** cards **as** which rank; the cards themselves are in
a spoiler event visible only to the player who played them, until a challenge turns them up.
Seats see their own hand (a spoiler `deal` with `visible_to: [player]`) and the public events.
Spectators see public events only. Everyone sees the whole game once it is over (the existing rule).
A seat that takes the pile learns every card in it (a spoiler event `visible_to: [taker]`), since
those cards join its hand; the other seats learn only the turned-up last play.
The view filter is default-deny, like the others. Exact event names and fields are the builder's,
written into `docs/ARENA_CONTRACT.md` as a new Bluff section.

## The screen (decided)

```
            [ North seat: name, fanned card backs, count, speech bubble ]
 [ West ]        center: face-down pile (height ~ size), round rank,        [ East ]
                 "Ava: 2 × King"; on a call the cards flip,
                 green when true, red when a lie, and slide to the taker
            [ South seat: you (your hand face up when seated) ]
                                                         side panel: table talk + move log
```

- Live: no playback bar (as in the other games); archived: playback bar, like Poker.
- Same look as Poker: `frontend/common/arena.css`, dark and light, 360 px wide, names only.
- Archived and broadcast view may show all hands, like Poker's "Broadcast view".
- A person's controls: tap cards to select, a rank picker when starting a round, buttons
  "Play", "Pass", "Call bluff", and the turn timer.

## Calls made without the user (check these)

- Seat names: 4 random picks from `OPTIONAL_CODE_NAMES`; seat order and first starter from the seed.
- The dashboard's AI-only form has 4 fixed seats and no "hands" field; its cost estimate is shown as
  rough (up to 300 calls a game at the cap).

## Left to the builder

- Exact event names and fields, file names inside `frontend/bluff/`, CSS, animations.
- Mock move probabilities, the exact prompt wording.
- Fixtures and checks, following Poker's (`selfcheck.py`, `state.check.mjs`, `poker.check.mjs`).
