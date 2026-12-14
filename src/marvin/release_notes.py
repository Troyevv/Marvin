"""Portable release-note format shared by the publisher and installed readers."""
from datetime import date
from functools import cache
from pathlib import Path
import hashlib
import json
import re
import unicodedata

ENGLISH = "release-notes-en-v1.json"
ASSET = "release-notes-v1.json"
LIMIT = 2 * 1024 * 1024
CATEGORIES = {"important": "Важные изменения", "known_issue": "Известные ограничения",
              "new": "Новое", "improved": "Улучшения", "fixed": "Исправления"}
FLAGS = {"incompatible": "Несовместимость", "migration": "Миграция", "restart": "Перезапуск"}
COMPONENTS = {"core": "Marvin Core", "edgpt": "EDGPT", "system": "System", "dot": "Dot",
              "desktop": "Desktop", "codex": "Codex"}
NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
ID = re.compile(rf"{NAME.pattern}\.{NAME.pattern}")
VER = re.compile(r"v(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})(?:-preview\.([1-9][0-9]{0,8}))?")
HASH = re.compile("[0-9a-f]{64}")
LEGACY_HINT = "Полная история доступна в разделе обновлений Marvin."


def require(condition):
    if not condition:
        raise ValueError("Некорректный формат истории изменений")


def version_key(version):
    require(isinstance(version, str) and (match := VER.fullmatch(version)))
    a, b, c, preview = match.groups()
    return int(a), int(b), int(c), preview is None, int(preview or 0)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def checksum(raw):
    return hashlib.sha256(raw).hexdigest()


def decode(raw):
    require(len(raw) <= LIMIT)
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def prose(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and all(unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value))


def fragment(item):
    fields = {"schema", "id", "component", "category", "pr", "title", "detail"}
    require(isinstance(item, dict) and fields <= item.keys() <= fields | {"flags"})
    require(type(item["schema"]) is int and item["schema"] == 1 and isinstance(item["component"], str)
            and NAME.fullmatch(item["component"]) and isinstance(item["id"], str) and ID.fullmatch(item["id"])
            and item["id"].split(".")[0] == item["component"])
    require(isinstance(item["category"], str) and item["category"] in CATEGORIES and type(item["pr"]) is int and item["pr"] > 0)
    require(prose(item["title"], 120) and prose(item["detail"], 600))
    flags = item.get("flags", [])
    require(isinstance(flags, list) and all(isinstance(f, str) and f in FLAGS for f in flags) and len(flags) == len(set(flags)))
    return item


def document(doc, package, version):
    require(isinstance(doc, dict) and set(doc) - {"dates"} == {"schema", "package", "version", "revision", "history",
                                                   "owners", "active", "entries", "manifest"})
    require(type(doc["schema"]) is int and doc["schema"] == 1 and doc["package"] == package
            and NAME.fullmatch(package) and doc["version"] == version)
    version_key(version)
    require(isinstance(doc["revision"], str) and re.fullmatch("[0-9a-f]{40}", doc["revision"]))
    require(doc["manifest"] is None or isinstance(doc["manifest"], str) and HASH.fullmatch(doc["manifest"]))
    history, owners, active, entries = (doc[k] for k in ("history", "owners", "active", "entries"))
    require(isinstance(history, dict) and version not in history)
    dates = doc.get("dates", {})
    require(isinstance(dates, dict) and dates.keys() <= history.keys() | {version})
    for value in dates.values():
        require(isinstance(value, str) and len(value) == 10 and date.fromisoformat(value).isoformat() == value)
    for tag, digest in history.items():
        version_key(tag)
        require(digest is None or isinstance(digest, str) and HASH.fullmatch(digest))
    require(isinstance(owners, dict) and isinstance(entries, list) and isinstance(active, list))
    for ident, owner in owners.items():
        require(ID.fullmatch(ident) and isinstance(owner, list) and len(owner) == 2 and isinstance(owner[0], str)
                and (owner[0] == version or history.get(owner[0])) and isinstance(owner[1], str) and HASH.fullmatch(owner[1]))
    require(all(isinstance(i, str) and i in owners for i in active) and len(active) == len(set(active)))
    ids = set()
    for entry in entries:
        ident = fragment(entry)["id"]
        require(ident not in ids and ident in active and owners[ident] == [version, checksum(encode(entry))])
        ids.add(ident)
    require(ids == {i for i, owner in owners.items() if owner[0] == version})
    return doc


def assemble(package, version, revision, fragments, history, previous=None, dates=None):
    owners = dict(previous["owners"]) if previous else {}
    entries, active = [], set()
    for item in fragments:
        ident = fragment(item)["id"]
        require(ident not in active)
        active.add(ident)
        fingerprint = checksum(encode(item))
        if ident in owners:
            require(owners[ident][1] == fingerprint)
        else:
            owners[ident] = [version, fingerprint]
            entries.append(item)
    doc = dict(schema=1, package=package, version=version, revision=revision, manifest=None,
               history=history, owners=owners, active=sorted(active), entries=sorted(entries, key=priority))
    if dates:
        doc["dates"] = dates
    document(doc, package, version)
    require(len(encode(doc)) < LIMIT - 128)
    return doc


def priority(item):
    flags = item.get("flags", [])
    urgent = bool(flags or item["category"] in ("important", "known_issue"))
    return not urgent, list(CATEGORIES).index(item["category"]), item["component"], item["id"]


def markdown_text(text):
    # Literal text even for HTML, images, mentions, autolinks or Markdown punctuation.
    return "".join(c if c.isalnum() or c == " " else f"&#{ord(c)};" for c in text)


def markdown(doc):
    by_module = {}
    for item in sorted(doc["entries"], key=priority):
        by_module.setdefault(item["component"], {}).setdefault(item["category"], []).append(item)
    lines = []
    for component, categories in by_module.items():
        lines.extend(["", "### " + COMPONENTS.get(component, component)])
        for category, items in categories.items():
            lines.extend(["", "#### " + CATEGORIES[category], ""])
            for item in items:
                flags = " · ".join(FLAGS[f] for f in FLAGS if f in item.get("flags", []))
                prefix = f"{flags} · " if flags else ""
                lines.append(f"- **{prefix}{markdown_text(item['title'])}** — {markdown_text(item['detail'])}")
    return lines


def legacy_summary(doc):
    lines = []
    size = 0
    for item in doc["entries"][:39]:
        line = item["title"] + ". " + item["detail"]
        size += len(encode(line)) + 8
        if size > 60000:
            break
        lines.append(line)
    return lines + [LEGACY_HINT]


@cache
def local_translations():
    return decode(Path(__file__).with_name("release-notes.en.json").read_bytes())


def english_resource(doc):
    translations = {key: row for key, row in local_translations().items()
                    if key in doc["owners"] and doc["owners"][key][1] == row[0]}
    return dict(schema=1, package=doc["package"], version=doc["version"], revision=doc["revision"],
                manifest=doc["manifest"], translations=translations)


def validate_english(resource, doc):
    require(isinstance(resource, dict) and set(resource) == {
        "schema", "package", "version", "revision", "manifest", "translations"})
    require(all(resource[k] == doc[k] for k in ("schema", "package", "version", "revision", "manifest")))
    require(type(resource["schema"]) is int and resource["manifest"] is not None)
    translations = resource["translations"]
    require(isinstance(translations, dict))
    for key, row in translations.items():
        require(key in doc["owners"] and isinstance(row, list) and len(row) == 3
                and doc["owners"][key][1] == row[0] and prose(row[1], 120) and prose(row[2], 600))
    return translations
