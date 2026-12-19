"""Per-viewer event and config filters, by game key."""
import mafia_view
from bluff import view as bluff_view
from poker import view as poker_view
from senate import view as senate_view

VIEWS = {"senate": senate_view, "poker": poker_view, "bluff": bluff_view, "mafia": mafia_view, "misinformation": mafia_view}


def redact(game, event, viewer, config):
    return VIEWS[game].redact(event, viewer, config)


def player_config(game, config, viewer):
    return VIEWS[game].player_config(config, viewer)


def held(game, event):
    """An event the browsers get only when a later one releases it (Mafia's votes, at the vote's close)."""
    return event.get("type") in getattr(VIEWS[game], "HELD", ())


def releases(game, event):
    return event.get("type") in getattr(VIEWS[game], "RELEASED_BY", ())
