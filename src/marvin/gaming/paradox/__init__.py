"""Single Gaming decoder. All input comes from the pinned worker copy."""

import re

from .envelope import blocks, open_save, META_LIMIT
from .eu4 import EuropaIV
from .hoi4 import HeartsOfIron
from .vic3 import Victoria
from .stellaris import Stellaris
from .ck3 import CrusaderKings
from .eu5 import EuropaV
from .text import Group, parse, require

GAMES = {
    "eu4": EuropaIV,
    "eu5": EuropaV,
    "ck3": CrusaderKings,
    "stellaris": Stellaris,
    "vic3": Victoria,
    "hoi4": HeartsOfIron,
}


def version_label(version):
    if isinstance(version, Group):
        parts = [version.need(k) for k in ("first", "second", "third", "forth")]
        require(all(isinstance(part, str) for part in parts))
        version = ".".join(parts)
    require(isinstance(version, str), "missing_fields")
    label = re.fullmatch(
        r"(?:[\w .-]+ v)?(\d+\.\d+\.\d+(?:\.[\da-f]+){0,2})(?: \([\da-f]+\))?", version, re.ASCII
    )
    require(label and len(label[1]) <= 64)
    return label[1]


def decode(stream, profile, expanded, progress=lambda: None, detected=lambda label: None):
    adapter = GAMES[profile.projection](profile)
    fields = f"{profile.metadata} {profile.version_path} {adapter.metadata}"
    with open_save(stream, profile, expanded * 1024**2, progress) as (header, body, mode):
        require(mode in adapter.modes)
        adapter.mode = mode
        if header is None:
            start = body.tell()
            meta = parse(
                [body.read(META_LIMIT)], fields, encoding=adapter.encoding, stop=profile.version_path
            )
            body.seek(start)
        else:
            meta = parse([header], fields, encoding=adapter.encoding)
        adapter.version = version_label(meta.at(profile.version_path))
        detected(adapter.version)
        require(adapter.version in profile.versions, "unsupported_version")
        adapter.date = meta.at(profile.metadata)
        require(
            isinstance(adapter.date, str)
            and re.fullmatch(
                r"[0-9]{1,6}\.(?:0?[1-9]|1[0-2])\.(?:0?[1-9]|[12][0-9]|3[01])(?:\.(?:[01]?[0-9]|2[0-3]))?",
                adapter.date,
            ),
            "missing_fields",
        )
        selectors, handlers = adapter.selections(meta)
        try:
            root = parse(
                blocks(body, progress), fields + " " + selectors, handlers, encoding=adapter.encoding
            )
            if header is None or mode == "sav-zip" or profile.projection == "stellaris":
                require(
                    root.at(profile.metadata) == adapter.date
                    and root.at(profile.version_path) == meta.at(profile.version_path)
                )
                if mode == "sav-zip":
                    require(root.get("meta_data") == meta.get("meta_data"))
                meta = root
            else:
                require(root.at(profile.metadata) is None and root.at(profile.version_path) is None)
            return adapter.project(meta, root)
        except (AttributeError, TypeError, LookupError) as exc:
            raise ValueError("missing_fields") from exc
