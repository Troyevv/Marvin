"""Pack original 1× PNGs, measured boxes and an offline pair viewer for review."""

import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

NAMES = {
    "overview": "Обзор",
    "catalog": "Модули",
    "tasks": "Задачи",
    "history": "История",
    "desktop": "Desktop",
    **{
        "system-" + str(i): "Система · " + name
        for i, name in enumerate(
            [
                "Оборудование",
                "Диски",
                "Процессы",
                "Автозагрузка",
                "Службы",
                "Приложения",
                "Сеть",
                "События",
            ]
        )
    },
    **{
        "edgpt-" + str(i): "EDGPT · " + name
        for i, name in enumerate(
            [
                "Сводка",
                "Корабль",
                "Материалы",
                "Миссии",
                "Сессии",
                "Источники",
                "Справочник",
            ]
        )
    },
    **{
        "settings-" + str(i): "Настройки · " + name
        for i, name in enumerate(
            ["Подключение", "Доступ", "Окно ответов", "Данные", "Приложение"]
        )
    },
    "overview-disks": "Обзор · накопители",
    "system-1-d": "Диски · выбран D:",
    "system-1-drives": "Карточки обоих томов",
    "system-1-storage": "Распределение места · C:",
    "system-1-d-storage": "Распределение места · D:",
    "answer": "Окно ответа · Markdown",
    "plan": "Согласие · план",
    "capture": "Согласие · снимок",
}

VIEWER = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Сверка R1.4 · Marvin</title><style>
*{box-sizing:border-box}body{margin:0;background:#111214;color:#e9ecf2;font:16px/1.5 "Segoe UI",Arial,sans-serif}main{max-width:2000px;margin:auto;padding:24px}h1{margin:0 0 20px;font-size:26px}nav{display:flex;gap:18px;flex-wrap:wrap;align-items:center}label{display:grid;gap:4px;color:#bac2d1}select,button{font:inherit;background:#20232a;color:inherit;border:1px solid #485265;border-radius:6px;padding:6px 10px}section{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:18px}figure{margin:0;min-width:0}figcaption{padding:6px 0;color:#bac2d1}img{max-width:100%;height:auto;display:block}a{color:#a4baff}p{color:#bac2d1}.full section{display:block}.full img{max-width:none}.full figure{overflow:auto;margin:12px 0}button{cursor:pointer}@media(max-width:650px){section{grid-template-columns:1fr}}
</style><main><h1>Сверка R1.4</h1><nav><label>Экран<select id="route"></select></label><label>Размер рабочего окна<select id="size"><option>1272x890</option><option>768x650</option></select></label><button id="mode" type="button" aria-pressed="false">Масштаб 1:1</button></nav><section>
<figure><figcaption>Утверждённый HTML</figcaption><a id="left"><img id="ref" alt="Эталон"></a></figure>
<figure><figcaption>PySide6 / QML</figcaption><a id="right"><img id="impl" alt="Реализация"></a></figure>
</section><p id="geometry"></p><p>Щелчок по снимку открывает исходный PNG. Измерения карточек и профиль сравнения лежат рядом со снимками.</p></main>
<script>const names=NAMEMAP,geo=GEODATA;for(const [key,label] of Object.entries(names)){route.add(new Option(label,key))}function show(){const key=route.value,s=size.value;ref.src=left.href=s+'/html/'+key+'.png';impl.src=right.href=s+'/qml/'+key+'.png';geometry.textContent=geo[s][key]||''}route.onchange=size.onchange=show;mode.onclick=()=>{const v=document.body.classList.toggle('full');mode.setAttribute('aria-pressed',String(v))};show()</script></html>"""


def pack(directory, target):
    sizes = ["1272x890", "768x650"]
    facts = {size: {} for size in sizes}
    descriptions = {size: {} for size in sizes}
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for size in sizes:
            folder = directory / size
            left = json.loads((folder / "html-geometry.json").read_text())
            right = json.loads((folder / "qml-geometry.json").read_text())
            for name in NAMES:
                dims = []
                for renderer in ["html", "qml"]:
                    p = folder / renderer / (name + ".png")
                    with Image.open(p) as image:
                        dims.append(image.size)
                    archive.write(p, str(p.relative_to(directory)))
                assert dims[0] == dims[1], (size, name, dims)
                if name in ("answer", "plan", "capture"):
                    descriptions[size][name] = (
                        f"Обе поверхности {dims[0][0]} × {dims[0][1]} px."
                    )
                    continue
                cards = left[name][1:]  # heading followed by top-level reference cards
                candidates = [
                    v for v in right[name] if v["key"] != "remoteOfflineBanner"
                ]
                if name == "history":
                    candidates = candidates[1:]  # reference summary is outside .card
                if name in (
                    "system-1",
                    "system-1-d",
                    "system-1-storage",
                    "system-1-d-storage",
                ):
                    cards = cards[2:]
                    candidates = [
                        v for v in candidates if v["key"] == "section-storage"
                    ]
                if name == "system-1-drives":
                    cards = [v for v in left[name] if v["text"] == "Windows (C:)"]
                    candidates = [v for v in candidates if v["key"] == "choose-drive-0"]
                if name == "overview-disks":
                    cards = [v for v in left[name] if v["text"] == "Накопители"]
                    candidates = [v for v in candidates if v["key"] == "overviewDisks"]
                if name == "edgpt-6":
                    candidates = [v for v in candidates if v["width"] > 180]
                a, b = cards[0]["rect"], candidates[0]
                diffs = {
                    key: round(b[key]) - round(a[key])
                    for key in ["x", "y", "width", "height"]
                }
                facts[size][name] = diffs
                descriptions[size][name] = (
                    "Первая сопоставимая карточка. Отклонение QML в px · "
                    + ", ".join(
                        f"{n} {diffs[k]:+d}"
                        for k, n in [
                            ("x", "X"),
                            ("y", "Y"),
                            ("width", "ширина"),
                            ("height", "высота"),
                        ]
                    )
                    + "."
                )
            for percent in (20, 60, 90):
                f = folder / "qml" / f"height-{percent}.png"
                with Image.open(f) as img:
                    assert img.height == round(int(size.split("x")[1]) * percent / 100)
                archive.write(f, str(f.relative_to(directory)))
            for f in folder.glob("*.json"):
                archive.write(f, str(f.relative_to(directory)))
        archive.writestr(
            "index.html",
            VIEWER.replace("NAMEMAP", json.dumps(NAMES, ensure_ascii=False)).replace(
                "GEODATA", json.dumps(descriptions, ensure_ascii=False)
            ),
        )
    return facts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    print(json.dumps(pack(args.directory, args.archive), ensure_ascii=False, indent=2))
