"""Read release history by package. Only authenticated bytes reach the panel."""

from marvin.core.language import Notice, current, render, tr
import httpx
import base64
import json


from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from marvin import release_notes as notes
from marvin.core.config import atomic_write
from .feed import MANIFEST, asset_url, signed_release, small, UpdateError


class History:
    def __init__(self, directory, key, package="marvin", locate=asset_url):
        notes.require(notes.NAME.fullmatch(package))
        self.directory = directory / package
        self.public_key = key
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(key.strip(), validate=True))
        self.package = package
        self.locate = locate

    def read(self, version, http=None, digest=None, manifest=None, revision=None):
        notes.version_key(version)
        path = self.directory / (version + ".json")
        signature = path.with_suffix(".sig")

        def verify(raw, sig):
            if digest is not None:
                notes.require(notes.checksum(raw) == digest)
            else:
                self.key.verify(base64.b64decode(sig.strip(), validate=True), raw)
            doc = notes.document(notes.decode(raw), self.package, version)
            notes.require(manifest is None or manifest == doc["manifest"])
            notes.require(revision is None or revision == doc["revision"])
            return doc

        try:
            if path.stat().st_size <= notes.LIMIT and (digest or signature.stat().st_size <= 128):
                return verify(path.read_bytes(), None if digest else signature.read_bytes())
        except (ValueError, InvalidSignature, FileNotFoundError):
            if http is None:
                raise
        if http is None:
            raise UpdateError(Notice("updates.history", "Saved description unavailable"))
        raw = small(http, self.locate(version, notes.ASSET), notes.LIMIT)
        sig = None if digest else small(http, self.locate(version, notes.ASSET + ".sig"), 128)
        doc = verify(raw, sig)
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic_write(path, raw)
        if sig:
            atomic_write(signature, sig)
        return doc

    def translations(self, doc, http=None):
        """Only verified translations may supplement the built-in, signed package."""
        local = notes.local_translations()
        if all(key in local and local[key][0] == owner[1] for key, owner in doc["owners"].items()):
            return local
        version = doc["version"]
        path = self.directory / (version + ".en.json")
        signature = path.with_suffix(".sig")

        def verify(raw, sig):
            self.key.verify(base64.b64decode(sig.strip(), validate=True), raw)
            return notes.validate_english(notes.decode(raw), doc)

        try:
            if path.stat().st_size <= notes.LIMIT and signature.stat().st_size <= 128:
                return local | verify(path.read_bytes(), signature.read_bytes())
        except (OSError, ValueError, InvalidSignature):
            pass
        if http is not None:
            try:
                raw = small(http, self.locate(version, notes.ENGLISH), notes.LIMIT)
                sig = small(http, self.locate(version, notes.ENGLISH + ".sig"), 128)
                translated = verify(raw, sig)
                atomic_write(path, raw)
                atomic_write(signature, sig)
                return local | translated
            except (OSError, ValueError, InvalidSignature, httpx.HTTPError):
                pass
        return local

    def legacy(self, version, revision=None, http=None, supplied=None):
        """Cache an old signed v1 summary only if its manifest predates structured notes."""
        notes.version_key(version)
        path = self.directory / (version + ".legacy")
        def verify(raw, sig):
            release = signed_release(raw, sig, self.public_key)
            notes.require(release.version == version and (revision is None or revision == release.revision)
                          and notes.LEGACY_HINT not in release.changes)
            return [dict(version=version, message=text) for text in release.changes if notes.prose(text, 1000)]
        if supplied is None:
            try:
                notes.require(path.stat().st_size <= 100000)
                pair = json.loads(path.read_bytes())
                notes.require(isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair))
                raw, sig = (base64.b64decode(value, validate=True) for value in pair)
                return verify(raw, sig)
            except (FileNotFoundError, ValueError, InvalidSignature):
                if http is None:
                    raise
            raw = small(http, self.locate(version, MANIFEST), 65536)
            sig = small(http, self.locate(version, MANIFEST + ".sig"), 128)
        else:
            raw, sig = supplied
        rows = verify(raw, sig)
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic_write(path, notes.encode([base64.b64encode(value).decode() for value in (raw, sig)]))
        return rows

    def interval(self, target, installed=None, channel="Stable", http=None):
        """Attribute a change to the first eligible delivery after the installed snapshot."""
        version = target["version"]
        docs = {version: target}

        def get(tag):
            if tag not in docs:
                digest = target["history"][tag]
                docs[tag] = self.read(tag, http, digest=digest) if digest else None
            return docs[tag]

        if installed == version:
            installed = None
        lower = notes.version_key(installed) if installed else None
        installed_doc = get(installed) if installed in target["history"] else None
        seen = set(installed_doc["active"]) if installed_doc else set()
        tags = sorted([*target["history"], version], key=notes.version_key)
        groups = []
        for tag in tags:
            key = notes.version_key(tag)
            if lower and key <= lower or key > notes.version_key(version):
                continue
            if channel == "Stable" and "-preview." in tag:
                continue
            doc = get(tag)
            entries = []
            message = ""
            if doc is None:
                message = Notice("updates.history", "No detailed description for this version.")
            else:
                wanted = set(doc["active"]) - seen
                for origin in sorted({doc["owners"][i][0] for i in wanted}, key=notes.version_key):
                    entries.extend(e for e in get(origin)["entries"] if e["id"] in wanted)
                notes.require({e["id"] for e in entries} == wanted)
                seen.update(wanted)
                if not entries:
                    message = Notice("updates.history", "No new user-facing changes.")
            groups.append((tag, sorted(entries, key=notes.priority), message))
        return list(reversed(groups))


def display_rows(rows):
    rows = [dict(row, message=str(render(row["message"]))) if isinstance(row.get("message"), Notice)
            else row for row in rows]
    if current() == "ru":
        return rows
    categories = {
        "important": tr("updates.history", "Important changes"),
        "known_issue": tr("updates.history", "Known issues"),
        "new": tr("updates.history", "New"),
        "improved": tr("updates.history", "Improvements"),
        "fixed": tr("updates.history", "Fixes"),
    }
    flags = {"incompatible": tr("updates.history", "Breaking change"),
             "migration": tr("updates.history", "Migration"), "restart": tr("updates.history", "Restart")}
    result = []
    for row in rows:
        if "message" in row:
            if row.get("legacy"):
                row = dict(row, original=True, message=tr("updates.history", "Release notes in Russian only"))
            result.append(row)
            continue
        if "kind" not in row:
            result.append(row)
            continue
        title, detail = row.get("english") or (
            tr("updates.history", "Release notes in Russian only"),
            tr("updates.history", "Open the original release notes on GitHub for details."))
        result.append(dict(row, title=title, detail=detail, original=not row.get("english"),
                           category=categories[row["kind"]], flags=" · ".join(flags[k] for k in row["flagIds"])))
    return result


def page_rows(groups, dates=None, translations=None):
    """Bound each status reply independently of the size of the complete history."""
    rows = []
    for version, items, message in groups:
        published = (dates or {}).get(version, "")
        if message:
            rows.append(dict(version=version, published=published, message=message))
        for item in items:
            translation = (translations or notes.local_translations()).get(item.get("id"))
            verified = translation and translation[0] == notes.checksum(notes.encode(item))
            rows.append(dict(version=version, english=translation[1:] if verified else [],
                             flagIds=[f for f in notes.FLAGS if f in item.get("flags", [])], published=published, kind=item["category"], component=item["component"],
                             module=notes.COMPONENTS.get(item["component"], item["component"]),
                             category=notes.CATEGORIES[item["category"]],
                             urgent=not notes.priority(item)[0], title=item["title"], detail=item["detail"],
                             flags=" · ".join(notes.FLAGS[f] for f in notes.FLAGS if f in item.get("flags", []))))
    return rows

def history_page(rows, scope, version="", module="", page=0, offset=0):
    """Send only the selected release and a window of its version index over IPC."""
    modules = {r["component"]: r["module"] for r in rows if r.get("component")}
    module = module if module in modules else ""
    releases = {}
    for row in rows:
        if not module or row.get("component") == module:
            releases.setdefault(row["version"], []).append(row)
    tags = list(releases)
    index_pages = max(1, (len(tags) + 11) // 12)
    offset = max(0, min(index_pages - 1, offset))
    if version not in releases:
        version = tags[offset*12] if tags else ""
    else:
        offset = tags.index(version) // 12
    selected = releases.get(version, [])
    pages = max(1, (len(selected) + 11) // 12)
    page = max(0, min(pages-1, page))
    versions = [dict(version=v, date=releases[v][0].get("published", ""),
                     count=sum(bool(r.get("title")) for r in releases[v]))
                for v in tags[offset*12:offset*12+12]]
    return dict(scope=scope, version=version, module=module, modules=modules, versions=versions,
                page=page, pages=pages, offset=offset, indexPages=index_pages, count=len(selected),
                rows=selected[page*12:page*12+12], date=selected[0].get("published", "") if selected else "")
