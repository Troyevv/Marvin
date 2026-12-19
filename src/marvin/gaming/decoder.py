"""One bounded stream, including gzip trailer and XML EOF. No DOM or extraction."""

import gzip
import json
import os
import zlib
from xml.parsers import expat

import psutil

from .projection import MAX_OUTPUT, Projection, field, table
from .adapters import BUILTINS

MIB = 1024**2
VERSION = "xml-v1.1"


def reject(*args):
    raise ValueError("unsupported_version")


class Records(Projection):
    def __init__(self, profile):
        super().__init__([record.view for record in profile.records])
        self.paths = {tuple(r.path.split("/")): r for r in profile.records}
        self.active = None
        self.text = ""
        self.present = set()

    def start(self, path, tag, attrs):
        self.text = ""
        key = tuple(path)
        if key in self.paths:
            item = self.paths[key]
            self.active = item, len(path), {"@" + k: v for k, v in attrs.items()}
        for p, r in self.paths.items():
            if key == p[:-1]:
                self.present.add(r.view.view_id)

    def data(self, value):
        if self.active:
            self.text += value
            if len(self.text) > 4096:
                raise ValueError("resource_limit")

    def end(self, path, tag):
        if not self.active:
            return
        item, depth, values = self.active
        if depth + 1 == len(path):
            values[tag] = self.text.strip()
        if depth == len(path):
            values["#"] = self.text.strip()
            row = []
            for f in item.view.fields:
                value = values.get(item.fields[f.field_id])
                if value is not None and f.type == "integer":
                    value = int(value)
                if value is not None and f.type == "boolean":
                    value = {"true": True, "false": False, "0": False, "1": True}[value.lower()]
                row.append(value)
            self.add(item.view.view_id, *row)
            self.active = None

    def finish(self):
        counts = []
        for key in self.views:
            if key not in self.present:
                self.partial(key, "section_missing")
            counts.append(len(self.rows[key]) if key in self.present else None)
        self.section(
            table(
                "metrics", "Игровое состояние", *(field(k, v.title, "integer") for k, v in self.views.items())
            ),
            [counts],
        )
        return self.export()


def decode(stream, profile, expanded, progress=lambda: None):
    constructor = Records if profile.projection == "records" else BUILTINS.get(profile.projection)
    if constructor is None:
        reject()
    adapter = constructor(profile)
    path = []
    meta = profile.metadata.split("/")
    version = profile.version_path.split("/")
    found = False
    checked = False
    text = ""
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = parser.ExternalEntityRefHandler = reject

    def start(tag, attrs):
        nonlocal found, checked
        if len(path) >= 128 or len(attrs) > 256 or len(tag) > 128:
            raise ValueError("resource_limit")
        path.append(tag)
        if path == meta:
            if found:
                reject()
            found = True
        if path == version and "version" in attrs:
            check(attrs["version"])
        adapter.start(path, tag, attrs)

    def check(value):
        nonlocal checked
        if checked or value not in profile.versions:
            reject()
        checked = True
        adapter.version = value

    def data(value):
        nonlocal text
        if path == version and not checked:
            text += value
            if len(text) > 128:
                reject()
        adapter.data(value)

    def end(tag):
        if path == version and not checked:
            check(text.strip())
        adapter.end(path, tag)
        path.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    if isinstance(adapter, Records):
        parser.CharacterDataHandler = data
    xml = gzip.GzipFile(fileobj=stream) if profile.compression == "gzip" else stream
    remaining = expanded * MIB
    while block := xml.read(min(131072, remaining + 1)):
        remaining -= len(block)
        if remaining < 0:
            raise ValueError("resource_limit:expanded")
        parser.Parse(block, False)
        progress()
    parser.Parse(b"", True)
    if not found or not checked:
        reject()
    return adapter.finish()


def worker(path, profile, budget, percent, output):
    try:
        process = psutil.Process()
        process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)
        with open(path, "rb") as stream:
            size = max(1, os.fstat(stream.fileno()).st_size)

            def progress():
                percent.value = min(99, stream.tell() * 100 // size)

            result = decode(stream, profile, budget.expanded, progress)
        message = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        if len(message) > MAX_OUTPUT:
            raise ValueError("resource_limit")
    except (MemoryError, OverflowError):
        message = b"memory"
    except EOFError:
        message = b"incomplete"
    except expat.ExpatError as exc:
        message = b"incomplete" if exc.code in (3, 5, 6) else b"unsupported_version"
    except (gzip.BadGzipFile, zlib.error):
        message = b"unsupported_version"
    except ValueError as exc:
        message = {"resource_limit": b"projection", "resource_limit:expanded": b"expanded"}.get(
            str(exc), b"unsupported_version"
        )
    except (KeyError, TypeError, OSError, psutil.Error):
        message = b"unsupported_version"
    output.send_bytes(message)
    output.close()
