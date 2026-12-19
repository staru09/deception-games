"""What each viewer of a live Bluff game may see (rules: docs/ARENA_CONTRACT.md section 6)."""

PUBLIC = {"play", "pass", "call", "reveal", "discard", "game_over"}
OWN = {"deal", "play_cards", "pickup"}  # only to the seat named in visible_to


def player_config(config, viewer):
    out = {"players": [{"name": p["name"]} for p in config["players"]], "table_talk": config.get("table_talk", True)}
    if any(p["name"] == viewer for p in config["players"]):
        out["you"] = {"name": viewer, "role": None, "allies": {}}
    return out


def redact(event, viewer, config):
    kind = event.get("type")
    if kind == "game_start":  # the seed would give every hand away
        return {k: v for k, v in event.items() if k != "seed"}
    if kind in PUBLIC:
        return dict(event)
    if kind in OWN and viewer is not None and viewer in (event.get("visible_to") or ()):
        return dict(event)
    return None
