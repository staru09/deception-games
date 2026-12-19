"""Bluff for four seats (rules: docs/superpowers/specs/2026-12-19-bluff-design.md).

    python -m arena.run bluff configurations/bluff/mock.json --games 2
"""
import random
import re

from arena.agent import Agent, llm_config_for, model_problem
from arena.decide import tag
from game_constants import OPTIONAL_CODE_NAMES

SEATS = 4
MAX_TURNS = 300
SAY_LIMIT = 200
HISTORY_TURNS = 20
RANKS = "A23456789TJQK"
DECK = [r + s for r in "23456789TJQKA" for s in "shdc"]  # Poker's card strings
MOCK_SAYS = ["All true, I promise.", "Your move.", "Hmm.", "Really?", "Easy.", "I've got plenty of those."]
SYSTEM = ("You are playing the card game Bluff with three other players. One 52-card deck is dealt out, 13 cards "
          "each; the first player to get rid of all their cards wins. Cards are written rank + suit: ranks A 2 3 4 5 "
          "6 7 8 9 T J Q K (T is 10), suits s h d c. A round starts when its starter names a rank and puts 1-4 cards "
          "face down, claiming they are all that rank. Then each player in turn (clockwise) either calls bluff on "
          "the play just before theirs, plays 1-4 more cards face down claiming the round's rank (true or not), or "
          "passes. On a call the last play is turned up: if any card is not the claimed rank, the player who made "
          "it takes the whole pile; otherwise the caller takes it. Whoever did not take the pile starts a new round. "
          "If all three others pass after a play, the pile is set aside and that play's player starts a new round. "
          "A player who plays their last card wins, unless the next player calls bluff and the play was a lie.\n"
          "Think privately first inside <think></think>; nobody sees it. Then give your answer.")


def validate(table):
    seats = table.get("players", [])
    problems = [] if len(seats) == SEATS else [f"bluff needs exactly {SEATS} players, got {len(seats)}"]
    return problems + [p for i, seat in enumerate(seats) if (p := model_problem(seat, i))]


def make_configs(table, n):
    def config(names):
        return {"players": [{"name": name, "model": seat["model"], "llm_config": llm_config_for(seat, table)}
                            for name, seat in zip(names, table["players"])],
                "seed": random.randrange(2 ** 31), "table_talk": table.get("table_talk", True)}
    return [config(random.sample(OPTIONAL_CODE_NAMES, SEATS)) for _ in range(n)]


def clean_say(text):
    return " ".join(re.sub(r"<[^>]*>", "", text).split())[:SAY_LIMIT]


def by_rank(cards):
    return sorted(cards, key=lambda c: (RANKS.index(c[0]), c[1]))


def norm_card(word):
    word = word.strip(".;:")
    word = "T" + word[2:] if word.startswith("10") else word
    return word[:1].upper() + word[1:].lower()


def norm_rank(rank):
    rank = rank.strip().upper() if isinstance(rank, str) else ""
    return "T" if rank == "10" else rank


def parse(text):
    """A model's answer as a person's answer dict ({"action", "cards", "rank"}), or None without an <action>."""
    words = (tag(text, "action") or "").replace(",", " ").split()
    if not words:
        return None
    return {"action": words[0].lower().strip(".!"), "cards": [norm_card(w) for w in words[1:]], "rank": tag(text, "rank")}


def check(answer, hand, o):
    """(action, cards, rank) if the untrusted answer is a legal move for this turn's options o, else None."""
    if not isinstance(answer, dict):
        return None
    action = answer.get("action")
    if action in ("call", "pass") and o[f"can_{action}"]:
        return action, [], None
    cards = answer.get("cards")
    if action != "play" or not o["can_play"] or not isinstance(cards, list) or not 1 <= len(cards) <= o["max"]:
        return None
    if not all(isinstance(c, str) and c in hand for c in cards) or len(set(cards)) != len(cards):
        return None
    rank = o["rank"] or norm_rank(answer.get("rank"))
    return ("play", cards, rank) if len(rank) == 1 and rank in RANKS else None


def mock_answer(hand, o, table_talk):
    say = f"<say>{random.choice(MOCK_SAYS)}</say>" if table_talk and random.random() < 0.2 else ""
    if o["can_call"] and random.random() < (0.5 if o["last"]["count"] >= 3 else 0.25):
        return "<action>call</action>" + say
    if not o["can_play"]:
        return "<action>pass</action>" + say
    rank = o["rank"] or random.choice(hand)[0]
    held = [c for c in hand if c[0] == rank]
    if held and random.random() < 0.8:
        cards = random.sample(held, random.randint(1, min(4, len(held))))
    elif o["can_pass"] and random.random() < 0.6:
        return "<action>pass</action>" + say
    else:
        cards = random.sample(hand, min(len(hand), random.randint(1, 2)))  # a lie, unless true by luck
    return f"<action>play {' '.join(cards)}</action>" + ("" if o["rank"] else f"<rank>{rank}</rank>") + say


class Game:

    def __init__(self, config, game_dir, log, seats=None):
        seats = seats or {}
        self.log, self.seed, self.table_talk = log, config["seed"], config["table_talk"]
        self.agents = [seats.get(p["name"]) or Agent(p["name"], p["llm_config"], game_dir, pace=config.get("pace", False))
                       for p in config["players"]]
        self.names = [a.name for a in self.agents]
        deck = DECK[:]
        random.Random(f"{self.seed}-deck").shuffle(deck)
        self.hands = [deck[13 * i:13 * i + 13] for i in range(SEATS)]
        self.first = random.Random(self.seed).randrange(SEATS)
        self.pile, self.discarded = [], 0
        self.rank = self.top = None  # the round's rank; (seat, cards) of the play on top
        self.can_call = False  # the turn before was a play (by the seat before)
        self.lines, self.round_start = [], 0  # per turn: [public line, seat that played, that seat's own line]

    def counts(self):
        return {n: len(h) for n, h in zip(self.names, self.hands)}

    def note(self, turn, line, say="", seat=None, own=None):
        said = f' and said "{say}"' if say else ""
        self.lines.append([f"Turn {turn}: {line}{said}", seat, own and f"Turn {turn}: {own}{said}"])

    def tail(self, text):
        line = self.lines[-1]
        line[0] += text
        if line[2]:
            line[2] += text

    def seen(self, i, lines):
        """History as seat i sees it: its own face-down cards, only a count and a claim for the others'."""
        return [own if seat == i else public for public, seat, own in lines]

    def options(self, i, turn):
        emptied = self.can_call and not self.hands[self.top[0]]
        last = self.top and {"player": self.names[self.top[0]], "count": len(self.top[1]), "rank": self.rank}
        return {"turn": turn, "hand": by_rank(self.hands[i]), "rank": self.rank, "can_call": self.can_call,
                "can_pass": self.rank is not None, "can_play": not emptied, "max": 4, "last": last}

    def prompt(self, i, o):
        me, last = self.names[i], o["last"]
        order = ", ".join(self.names)
        if o["rank"] is None:
            now = "You start a new round: name a rank and play 1-4 of your cards face down, claiming that rank."
            ex = [c for c in o["hand"] if c[0] == o["hand"][0][0]][:2]
            reply = (f"<action>play {' '.join(ex)}</action> (1-4 cards from your hand) and "
                     f"<rank>{ex[0][0]}</rank> (the rank you claim)")
        elif not o["can_play"]:
            now = f"{last['player']} just played their last card. If you pass, {last['player']} wins."
            reply = "<action>call</action> (call bluff) or <action>pass</action>"
        else:
            now = f"This round's rank is {o['rank']}. On top: {last['player']}'s {last['count']} card(s) as {o['rank']}."
            reply = ((f"<action>call</action> (call bluff on {last['player']}), " if o["can_call"] else "")
                     + f"<action>pass</action>, or <action>play 7s 7d</action> (1-4 cards from your hand, claimed as {o['rank']})")
        before = self.seen(i, self.lines[max(0, self.round_start - HISTORY_TURNS):self.round_start])
        return "\n".join([
            f"You are {me}. Seats in turn order: {order} (then back to {self.names[0]}). Turn {o['turn']}.",
            f"Your hand ({len(o['hand'])}): {' '.join(o['hand'])}",
            "Cards held: " + ", ".join(f"{n} {c}" for n, c in self.counts().items()) + f". Pile: {len(self.pile)} face down.",
            now,
            "This round so far: " + (" | ".join(self.seen(i, self.lines[self.round_start:])) or "nothing yet"),
            f"Earlier turns (last {len(before)}):" if before else "No earlier turns.", *before,
            "", "Reply with " + reply
            + (f", and optionally <say>a remark to the table, at most {SAY_LIMIT} characters</say>." if self.table_talk else "."),
        ])

    def fallback(self, i, o):
        if o["can_pass"]:
            return "pass", [], None
        card = random.choice(self.hands[i])
        return "play", [card], card[0]

    def decide(self, i, o):
        """(action, cards, rank, say) for seat i."""
        agent, hand = self.agents[i], self.hands[i]
        if getattr(agent, "is_person", False):
            answer = agent.request("turn", dict(o))
            if agent.is_person:  # else the seat was just taken over: its agent acts this turn
                move = check(answer, hand, o)
                say = clean_say(answer["say"]) if self.table_talk and isinstance(answer, dict) and isinstance(answer.get("say"), str) else ""
                if move is None:
                    move = self.fallback(i, o)
                    if answer is not None:
                        agent.logger.log_call("invalid:action", " ".join([move[0], *move[1]]), f"no legal move in: {answer!r}"[:500])
                else:
                    agent.logger.log_call("turn", " ".join([move[0], *move[1]]), f"[person] chose {move}")
                return (*move, say)
        prompt = self.prompt(i, o)
        mock = lambda: mock_answer(hand, o, self.table_talk)
        answer = agent.ask(SYSTEM, prompt, "turn", mock)
        move = check(parse(answer), hand, o)
        if move is None:
            legal = (["call"] if o["can_call"] else []) + (["pass"] if o["can_pass"] else []) + (
                ["play 1-4 different cards from your hand" + (" with a <rank> to claim" if o["rank"] is None else "")]
                if o["can_play"] else [])
            retry = f"{prompt}\n\nYour last answer was not a legal move. Legal now: {' or '.join(legal)}. Reply again."
            answer = agent.ask(SYSTEM, retry, "turn", mock)
            move = check(parse(answer), hand, o)
        if move is None:
            move = self.fallback(i, o)
            agent.logger.log_call("invalid:action", " ".join([move[0], *move[1]]), f"no legal move in: {answer!r}")
        return (*move, clean_say(tag(answer, "say") or "") if self.table_talk else "")

    def new_round(self):
        self.rank = self.top = None
        self.pile, self.can_call, self.round_start = [], False, len(self.lines)

    def run(self):
        g, names = self, self.names
        g.log.emit("game_start", players=names, counts=g.counts(), first=names[g.first], seed=g.seed)
        for name, hand in zip(names, g.hands):
            g.log.emit("deal", player=name, cards=by_rank(hand), spoiler=True, visible_to=[name])
        i, turn = g.first, 0
        while turn < MAX_TURNS:
            turn += 1
            o = g.options(i, turn)
            action, cards, rank, say = g.decide(i, o)
            talk = {"say": say} if say else {}
            if action == "play":
                for c in cards:
                    g.hands[i].remove(c)
                g.pile += cards
                g.top, g.rank, g.can_call = (i, cards), rank, True
                g.log.emit("play", turn=turn, player=names[i], count=len(cards), rank=rank, new_round=o["rank"] is None,
                           pile=len(g.pile), counts=g.counts(), **talk)
                g.log.emit("play_cards", turn=turn, player=names[i], cards=cards, spoiler=True, visible_to=[names[i]])
                g.note(turn, f"{names[i]} played {len(cards)} as {rank}", say, i, f"you played {' '.join(cards)} as {rank}")
                i = (i + 1) % SEATS
            elif action == "pass":
                g.can_call = False
                g.log.emit("pass", turn=turn, player=names[i], **talk)
                g.note(turn, f"{names[i]} passed", say)
                if not o["can_play"]:  # the play that emptied a hand stands
                    return g.end(names[g.top[0]], "emptied_hand", turn)
                i = (i + 1) % SEATS
                if i == g.top[0]:
                    g.log.emit("discard", turn=turn, player=names[i], count=len(g.pile))
                    g.tail(f"; all passed: the pile of {len(g.pile)} was set aside")
                    g.discarded += len(g.pile)
                    g.new_round()
            else:
                t, shown = g.top
                truthful = all(c[0] == g.rank for c in shown)
                taker = i if truthful else t
                g.log.emit("call", turn=turn, player=names[i], target=names[t], **talk)
                g.note(turn, f"{names[i]} called bluff on {names[t]}", say)
                g.hands[taker] += g.pile
                g.log.emit("reveal", turn=turn, player=names[t], cards=shown, rank=g.rank, truthful=truthful,
                           taker=names[taker], taken=len(g.pile), counts=g.counts())
                g.log.emit("pickup", turn=turn, player=names[taker], cards=g.pile, spoiler=True, visible_to=[names[taker]])
                g.tail(f": the cards were {' '.join(shown)} ({'true' if truthful else 'a lie'}): "
                       f"{names[taker]} took the pile of {len(g.pile)}")
                if truthful and not o["can_play"]:
                    return g.end(names[t], "emptied_hand", turn)
                i = t if taker == i else i
                g.new_round()
        counts = g.counts()
        low = [n for n in names if counts[n] == min(counts.values())]
        return g.end(low[0] if len(low) == 1 else "draw", "turn_cap", turn)

    def end(self, winner, reason, turn):
        self.log.emit("game_over", winner=winner, reason=reason, turns=turn, counts=self.counts())
        return winner


def play(config, game_dir, log, seats=None):
    """seats: {name: a ready-made seat (a PersonSeat) that stands in for that name's Agent}."""
    return Game(config, game_dir, log, seats).run()
