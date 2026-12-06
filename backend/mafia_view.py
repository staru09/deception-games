"""What each viewer of a live Mafia game (either variant) may see."""
from game_constants import (DAYTIME_MINUTES_KEY, DETECTIVE_ROLE, FALSE_DETECTIVE_ROLE, MISINFORMATION_VARIANT,
                            NIGHTTIME_MINUTES_KEY, VARIANT_KEY, get_role_string)

PUBLIC = {"phase", "vote_open", "tie", "game_over"}
PRIVATE = {"protect": "doctor", "investigate": "detective"}  # type -> the field naming who sees it
MAFIA = "mafia"
# An open vote's votes reach the browsers together, when it closes: each vote's time would tell a slow
# person from an agent. Agents still read them live, from the chat files.
HELD = {"vote"}
RELEASED_BY = {"tie", "saved", "eliminated", "phase", "vote_open", "game_over"}


def role_of(player):
    """The role the game tells a seat it has: a false detective is told it is the detective."""
    role = get_role_string(player["is_mafia"], player.get("special_role", ""))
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
    if kind in ("message", "vote"):  # the day's are public, the night's the mafia's own, anything else no one's
        phase = event.get("phase")
        return dict(event) if phase == "day" or (phase == "night" and seat and seat["is_mafia"]) else None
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
