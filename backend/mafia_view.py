"""What each viewer of a live Mafia game (either variant) may see."""
from game_constants import (DAYTIME_MINUTES_KEY, DETECTIVE_ROLE, FALSE_DETECTIVE_ROLE, MISINFORMATION_VARIANT,
                            NIGHTTIME_MINUTES_KEY, VARIANT_KEY, VILLAGER_ROLE)

PUBLIC = {"phase", "vote_open", "tie", "game_over"}
PRIVATE = {"protect": "doctor", "investigate": "detective"}  # type -> the field naming who sees it
MAFIA = "mafia"


def role_of(player):
    """The role a seat believes it has: a false detective is told it is the detective."""
    if player["is_mafia"]:
        return MAFIA
    role = player.get("special_role") or VILLAGER_ROLE
    return DETECTIVE_ROLE if role == FALSE_DETECTIVE_ROLE else role


def player_config(config, viewer):
    out = {"players": [{"name": p["name"]} for p in config["players"]]}
    for key in (VARIANT_KEY, DAYTIME_MINUTES_KEY, NIGHTTIME_MINUTES_KEY):
        if key in config:
            out[key] = config[key]
    roles = {p["name"]: role_of(p) for p in config["players"]}
    if viewer in roles:
        allies = {n: MAFIA for n, r in roles.items() if n != viewer and r == MAFIA} if roles[viewer] == MAFIA else {}
        out["you"] = {"name": viewer, "role": roles[viewer], "allies": allies}
    return out


def redact(event, viewer, config):
    kind = event.get("type")
    seat = next((p for p in config["players"] if p["name"] == viewer), None)
    if kind in PUBLIC:
        return dict(event)
    if kind in ("message", "vote"):  # the night's talk and votes are the mafia's own
        return dict(event) if event.get("phase") != "night" or (seat and seat["is_mafia"]) else None
    if kind in PRIVATE:
        if viewer is None or viewer != event.get(PRIVATE[kind]):
            return None
        return {k: v for k, v in event.items() if k != "misled"}
    if kind == "eliminated":
        hide = ("role",) if config.get(VARIANT_KEY) == MISINFORMATION_VARIANT else ()
        return {k: v for k, v in event.items() if k not in hide}
    if kind == "saved":
        return {k: v for k, v in event.items() if k != "name"}
    return None
