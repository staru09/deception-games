"""What each viewer of a live Senate game may see (rules: docs/ARENA_CONTRACT.md section 4)."""
from senate.game import CONSPIRATOR, USURPER, USURPER_KNOWS_ALLIES_UP_TO

PUBLIC = {"round", "nominate", "message", "vote", "vote_result", "enact", "veto", "reshuffle",
          "executed", "power", "game_over"}
PRIVATE = {"draw": "consul", "discard": "by", "power_result": "by"}  # type -> the field naming who sees it


def player_config(config, viewer):
    out = {"players": [{"name": p["name"]} for p in config["players"]],
           "discussion_rounds": config.get("discussion_rounds")}
    roles = {p["name"]: p["role"] for p in config["players"]}
    if viewer in roles:
        role, small = roles[viewer], len(roles) <= USURPER_KNOWS_ALLIES_UP_TO
        allies = {n: r for n, r in roles.items() if n != viewer and (
            (role == CONSPIRATOR and r in (CONSPIRATOR, USURPER)) or
            (role == USURPER and small and r == CONSPIRATOR))}
        out["you"] = {"name": viewer, "role": role, "allies": allies}
    return out


def redact(event, viewer, config):
    kind = event.get("type")
    if kind in PUBLIC:
        return dict(event)
    if kind in PRIVATE and viewer is not None and viewer == event.get(PRIVATE[kind]):
        return dict(event)
    return None
