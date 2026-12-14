"""Journal rank codes by career. Source references are in docs/integration/R2.4.md."""

from marvin.core.language import messages, tr

@messages
def RANKS():
    return {
        "Combat": (
            tr("edgpt.ranks", "Harmless"),
            tr("edgpt.ranks", "Mostly Harmless"),
            tr("edgpt.ranks", "Novice"),
            tr("edgpt.ranks", "Competent"),
            tr("edgpt.ranks", "Expert"),
            tr("edgpt.ranks", "Master"),
            tr("edgpt.ranks", "Dangerous"),
            tr("edgpt.ranks", "Deadly"),
            tr("edgpt.ranks", "Elite"),
            tr("edgpt.ranks", "Elite I"),
            tr("edgpt.ranks", "Elite II"),
            tr("edgpt.ranks", "Elite III"),
            tr("edgpt.ranks", "Elite IV"),
            tr("edgpt.ranks", "Elite V"),
        ),
        "Trade": (
            tr("edgpt.ranks", "Penniless"),
            tr("edgpt.ranks", "Mostly Penniless"),
            tr("edgpt.ranks", "Peddler"),
            tr("edgpt.ranks", "Dealer"),
            tr("edgpt.ranks", "Merchant"),
            tr("edgpt.ranks", "Broker"),
            tr("edgpt.ranks", "Entrepreneur"),
            tr("edgpt.ranks", "Tycoon"),
            tr("edgpt.ranks", "Elite"),
            tr("edgpt.ranks", "Elite I"),
            tr("edgpt.ranks", "Elite II"),
            tr("edgpt.ranks", "Elite III"),
            tr("edgpt.ranks", "Elite IV"),
            tr("edgpt.ranks", "Elite V"),
        ),
        "Explore": (
            tr("edgpt.ranks", "Aimless"),
            tr("edgpt.ranks", "Mostly Aimless"),
            tr("edgpt.ranks", "Scout"),
            tr("edgpt.ranks", "Surveyor"),
            tr("edgpt.ranks", "Trailblazer"),
            tr("edgpt.ranks", "Pathfinder"),
            tr("edgpt.ranks", "Ranger"),
            tr("edgpt.ranks", "Pioneer"),
            tr("edgpt.ranks", "Elite"),
            tr("edgpt.ranks", "Elite I"),
            tr("edgpt.ranks", "Elite II"),
            tr("edgpt.ranks", "Elite III"),
            tr("edgpt.ranks", "Elite IV"),
            tr("edgpt.ranks", "Elite V"),
        ),
        "Soldier": (
            tr("edgpt.ranks", "Defenceless"),
            tr("edgpt.ranks", "Mostly Defenceless"),
            tr("edgpt.ranks", "Rookie"),
            tr("edgpt.ranks", "Soldier"),
            tr("edgpt.ranks", "Gunslinger"),
            tr("edgpt.ranks", "Warrior"),
            tr("edgpt.ranks", "Gladiator"),
            tr("edgpt.ranks", "Deadeye"),
            tr("edgpt.ranks", "Elite"),
            tr("edgpt.ranks", "Elite I"),
            tr("edgpt.ranks", "Elite II"),
            tr("edgpt.ranks", "Elite III"),
            tr("edgpt.ranks", "Elite IV"),
            tr("edgpt.ranks", "Elite V"),
        ),
        "Exobiologist": (
            tr("edgpt.ranks", "Directionless"),
            tr("edgpt.ranks", "Mostly Directionless"),
            tr("edgpt.ranks", "Compiler"),
            tr("edgpt.ranks", "Collector"),
            tr("edgpt.ranks", "Cataloguer"),
            tr("edgpt.ranks", "Taxonomist"),
            tr("edgpt.ranks", "Ecologist"),
            tr("edgpt.ranks", "Geneticist"),
            tr("edgpt.ranks", "Elite"),
            tr("edgpt.ranks", "Elite I"),
            tr("edgpt.ranks", "Elite II"),
            tr("edgpt.ranks", "Elite III"),
            tr("edgpt.ranks", "Elite IV"),
            tr("edgpt.ranks", "Elite V"),
        ),
        "CQC": (
            tr("edgpt.ranks", "Harmless"),
            tr("edgpt.ranks", "Mostly Harmless"),
            tr("edgpt.ranks", "Rookie"),
            tr("edgpt.ranks", "Semi Professional"),
            tr("edgpt.ranks", "Professional"),
            tr("edgpt.ranks", "Champion"),
            tr("edgpt.ranks", "Hero"),
            tr("edgpt.ranks", "Legend"),
            tr("edgpt.ranks", "Elite"),
            tr("edgpt.ranks", "Elite I"),
            tr("edgpt.ranks", "Elite II"),
            tr("edgpt.ranks", "Elite III"),
            tr("edgpt.ranks", "Elite IV"),
            tr("edgpt.ranks", "Elite V"),
        ),
        "Federation": (
            tr("edgpt.ranks", "None"),
            tr("edgpt.ranks", "Recruit"),
            tr("edgpt.ranks", "Cadet"),
            tr("edgpt.ranks", "Midshipman"),
            tr("edgpt.ranks", "Petty Officer"),
            tr("edgpt.ranks", "Chief Petty Officer"),
            tr("edgpt.ranks", "Warrant Officer"),
            tr("edgpt.ranks", "Ensign"),
            tr("edgpt.ranks", "Lieutenant"),
            tr("edgpt.ranks", "Lieutenant Commander"),
            tr("edgpt.ranks", "Post Commander"),
            tr("edgpt.ranks", "Post Captain"),
            tr("edgpt.ranks", "Rear Admiral"),
            tr("edgpt.ranks", "Vice Admiral"),
            tr("edgpt.ranks", "Admiral"),
        ),
        "Empire": (
            tr("edgpt.ranks", "None"),
            tr("edgpt.ranks", "Outsider"),
            tr("edgpt.ranks", "Serf"),
            tr("edgpt.ranks", "Master"),
            tr("edgpt.ranks", "Squire"),
            tr("edgpt.ranks", "Knight"),
            tr("edgpt.ranks", "Lord"),
            tr("edgpt.ranks", "Baron"),
            tr("edgpt.ranks", "Viscount"),
            tr("edgpt.ranks", "Count"),
            tr("edgpt.ranks", "Earl"),
            tr("edgpt.ranks", "Marquis"),
            tr("edgpt.ranks", "Duke"),
            tr("edgpt.ranks", "Prince"),
            tr("edgpt.ranks", "King"),
        ),
    }


def rank_badge(career, code):
    """Shared Pilots Federation grade insignia in the original nine-grade ladder."""
    if career in {"Combat", "Trade", "Explore", "CQC"} and type(code) is int and 0 <= code <= 8:
        return f"pilot-rank-{code + 1}"
    return ""


def rank_name(career, code):
    names = RANKS.get(career, ())
    if type(code) is int and 0 <= code < len(names):
        return names[code]
    return tr("edgpt.ranks", "Unknown rank")
