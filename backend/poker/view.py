"""What each viewer of a live Poker game may see (rules: docs/ARENA_CONTRACT.md section 5)."""

PUBLIC = {"hand_start", "action", "street", "refund", "showdown", "hand_end", "game_over"}


def player_config(config, viewer):
    out = {"players": [{"name": p["name"]} for p in config["players"]],
           "hands": config["hands"], "blinds": config["blinds"], "stack": config["stack"]}
    if any(p["name"] == viewer for p in config["players"]):
        out["you"] = {"name": viewer, "role": None, "allies": {}}
    return out


def redact(event, viewer, config):
    kind = event.get("type")
    if kind == "hand_start":  # the seed would give the whole deck away
        return {k: v for k, v in event.items() if k != "seed"}
    if kind in PUBLIC:
        return dict(event)
    if kind == "deal" and viewer is not None and viewer == event.get("player"):
        return dict(event)
    return None
