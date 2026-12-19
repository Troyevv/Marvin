"""One ship identity for the station filter, Shipyard snapshots and provider offers."""
import json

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


def ship_text(value):
    """Journal sometimes pads an unnamed hull with spaces."""
    if not isinstance(value, str):
        return ""
    return value.strip().strip("\u200b\ufeff").strip()


def hull_symbol(*values):
    for value in values:
        token = ship_text(value).casefold()
        if token.startswith("$") and token.endswith("_name;"):
            token = token[1:-6]
        if code := symbol(token):
            return code
    return None


def observed_hulls(db, base):
    """Last observations within a save. Only the current ship and fleet establish ownership."""
    return {key: json.loads(data) for key, data in db.execute(
        "SELECT object,data FROM entities WHERE edition=? AND scope=? AND section='ships' AND owner=''", base)}


def fleet_identity(ship_id, ship, stored):
    code = hull_symbol(ship.get("Ship"), ship.get("ShipType"), stored.get("ShipType"))
    model = SHIPS[code][0] if code else "Неизвестный корабль"
    name = ship_text(ship.get("ShipName")) or ship_text(stored.get("Name")) or model
    label = f"{model} · {ship_id}"
    if code and name != model:
        label += f" · {name}"
    return dict(model=model, name=name, silhouette=code or "unknown", label=label)


def offer(wanted, actual, name=None):
    code = symbol(wanted)
    if (not code or not isinstance(actual, str) or actual.casefold() != code
            or (name is not None and key(name) != key(SHIPS[code][0]))):
        return None
    return ShipOffer(name=SHIPS[code][0], ed_symbol=actual)
