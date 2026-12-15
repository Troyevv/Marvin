"""Valve Store asset origins shared by the normalizer and the private image provider."""

from urllib.parse import parse_qsl, urlsplit

CDNS = {
    f"{service}{edge}.steamstatic.com"
    for service in ("shared", "cdn", "store")
    for edge in ("", ".akamai", ".fastly", ".cloudflare")
}


def trusted(url):
    if not isinstance(url, str) or "\\" in url or any(ord(c) < 32 for c in url):
        return False
    try:
        u = urlsplit(url)
        return (
            u.scheme == "https"
            and u.hostname in CDNS
            and u.port in (None, 443)
            and u.username is None
            and not u.fragment
            and all(
                k.lower() not in {"steamid", "key", "access_token"}
                for k, _ in parse_qsl(u.query, keep_blank_values=True)
            )
        )
    except ValueError:
        return False


def assets(data):
    # The enclosing appdetails response identifies the game. Valve owns the CDN path and file names.
    shots = data.get("screenshots")
    shot = (
        next((s["path_full"] for s in shots if isinstance(s, dict) and trusted(s.get("path_full"))), None)
        if isinstance(shots, list)
        else None
    )
    large = list(
        dict.fromkeys(
            url for url in (shot, data.get("background_raw"), data.get("background")) if trusted(url)
        )
    )
    header = data.get("header_image")
    return (header if trusted(header) else next(iter(large), None)), large
