"""One ship identity for the station filter, Shipyard snapshots and provider offers."""
from .player_labels import SHIPS
from marvin.core.config import Model


class ShipOffer(Model):
    name: str
    ed_symbol: str


def key(value):
    return value.casefold().replace(" ", "") if isinstance(value, str) else ""


# Mk II and MkII are the same catalogue spelling. Never match a prefix or family.
SYMBOLS = {key(name): symbol for symbol, (name, _) in SHIPS.items()}


def symbol(value):
    token = key(value)
    return token if token in SHIPS else SYMBOLS.get(token)


def offer(wanted, actual, name=None):
    code = symbol(wanted)
    if (not code or not isinstance(actual, str) or actual.casefold() != code
            or (name is not None and key(name) != key(SHIPS[code][0]))):
        return None
    return ShipOffer(name=SHIPS[code][0], ed_symbol=actual)
