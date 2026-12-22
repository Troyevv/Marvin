"""Linux release discovery. No side effects on the active installation."""
import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path

from common import run, digest, require

API = "https://api.github.com/repos/Troyevv/Marvin/releases"


def version(value):
    require(re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", value), "Неверная версия")
    return tuple(map(int, value.split(".")))


def metadata(folder, key, *, complete=True):
    sums = folder / "SHA256SUMS"
    run("sqv", "--keyring", key, "--signature-file", folder / "SHA256SUMS.sig", sums)
    entries = sums.read_text().splitlines()
    require(len(entries) == 5 and all(re.fullmatch(r"[a-f0-9]{64}  [A-Za-z0-9.-]+", row)
                                      for row in entries), "Повреждён манифест")
    require(digest(folder / "release.json") == entries[3][:64], "Подмена метаданных")
    info = json.loads((folder / "release.json").read_bytes())
    sha = info["revision"]
    require(info["platform"] == "debian13-amd64" and info["format"] == 1
            and re.fullmatch("[a-f0-9]{40}", sha) and info["history"][0]["version"] == info["version"],
            "Неподходящий выпуск")
    version(info["version"])
    names = ["install.py", f"marvin-server-{sha}.tar.gz", "marvin", "release.json", "Marvin-Forms.cmd"]
    for row, name in zip(entries, names, strict=True):
        require(row[66:] == name and (not complete or digest(folder / name) == row[:64]),
                "Файл не совпадает с манифестом")
    info["digest"] = entries[1][:64]
    return info


def fetch(url, limit=4_000_000):
    with urllib.request.urlopen(url, timeout=20) as response:
        require(response.url.startswith("https://"), "Нужен HTTPS")
        data = response.read(limit + 1)
        require(len(data) <= limit, "Слишком большой ответ")
        return data


def latest(key):
    tags = []
    for page in range(1, 21):
        releases = json.loads(fetch(f"{API}?per_page=100&page={page}", 32_000_000))
        for item in releases:
            tag = item["tag_name"]
            if not item["draft"] and re.fullmatch(r"server-v[0-9]+\.[0-9]+\.[0-9]+", tag):
                tags.append(tag)
        if len(releases) < 100:
            break
    require(tags, "Подписанных выпусков Linux не найдено")
    tag = max(tags, key=lambda s: version(s[8:]))
    with tempfile.TemporaryDirectory() as work:
        for name in ("SHA256SUMS", "SHA256SUMS.sig", "release.json"):
            url = f"https://github.com/Troyevv/Marvin/releases/download/{tag}/{name}"
            Path(work, name).write_bytes(fetch(url))
        info = metadata(Path(work), key, complete=False)
    require(tag == "server-v" + info["version"], "Тег и подпись не совпадают")
    return info
