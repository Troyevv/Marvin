"""Disposable version assignments for UI and native tests; never production release input."""
import sys
from pathlib import Path
from marvin import release_notes as notes

VERSIONS = ["v0.1.0-preview.31", "v0.1.0", "v0.1.1-preview.1", "v0.1.1-preview.2", "v0.1.2"]


def fixture(module, slug, category, title, detail, flags=()):
    return dict(schema=1, id=module + "." + slug, component=module, category=category,
                title=title, detail=detail, flags=list(flags), pr=71)


ITEMS = [
    fixture("edgpt", "journals", "improved", "Выбор папки игровых журналов",
            "В настройках EDGPT можно указать папку журналов Elite Dangerous."),
    fixture("core", "restore", "important", "Возврат к рабочей версии",
            "Если запуск после установки прервётся, Marvin восстановит предыдущую версию и сохранённый профиль.", ["restart"]),
    fixture("system", "sensors", "known_issue", "Доступность показаний датчиков",
            "Если источник не передал значение, в панели показано отсутствие данных."),
    fixture("dot", "access", "improved", "Управление доступом Dot",
            "Разрешения модуля можно проверить в центре управления Marvin."),
    fixture("core", "notes", "new", "История версий без сети",
            "Загруженные и проверенные описания версий доступны в настройках."),
]

# Real behaviours covered by the existing module tests. The distribution across QA
# versions below is synthetic, including the deliberately dense fourth release.
DENSE = [
    fixture("dot", "quiet", "improved", "Тихие часы для уведомлений",
            "Dot учитывает тихие часы и срок жизни уведомления перед доставкой."),
    fixture("dot", "history", "important", "Перенос сохранённых ответов",
            "При переходе на новую схему ответы остаются в истории. У старых записей без отметки времени дата остаётся неизвестной.", ["migration"]),
    fixture("edgpt", "resume", "fixed", "Продолжение импорта после нехватки места",
            "EDGPT сохраняет позицию чтения и продолжает импорт после освобождения места."),
    fixture("edgpt", "rotation", "improved", "Чтение при смене игрового журнала",
            "Импорт подхватывает новый журнал и продолжает обработку истории."),
    fixture("edgpt", "clock", "fixed", "Время последнего игрового события",
            "Повторное чтение статуса корабля сохраняет исходное время события."),
    fixture("system", "evidence", "improved", "Диагностика длительной нагрузки",
            "System учитывает длительность нагрузки при формировании диагностической записи."),
    fixture("desktop", "sources", "new", "Выбор источника снимка",
            "Экран и окно выбираются отдельно перед подтверждением захвата."),
    fixture("desktop", "consent", "important", "Повторное подтверждение при смене источника",
            "Если выбранное окно изменилось, заново проверьте источник перед захватом."),
    fixture("core", "channels", "new", "Выбор канала обновлений",
            "В настройках можно выбрать Stable или Preview и сразу проверить доступные версии."),
    fixture("core", "progress", "improved", "Объём скачанного пакета",
            "Во время загрузки видны полученный объём и полный размер обновления."),
    fixture("system", "missing", "known_issue", "Показания недоступного датчика",
            "Когда датчик не передал данные, поле остаётся без числового значения."),
]



def build(root, version, revision):
    import json
    versions = json.loads((root / "versions.json").read_bytes()) if (root / "versions.json").exists() else VERSIONS
    index = versions.index(version)
    history, previous = {}, None
    for earlier in versions[:index]:
        raw = (root / earlier / notes.ASSET).read_bytes()
        previous = notes.document(notes.decode(raw), "marvin", earlier)
        history[earlier] = notes.checksum(raw)
    items = ITEMS + [
        fixture("core", "legacy", "important", "Возврат к рабочей версии после приёмки",
                "Перед обновлением закройте окно завершённой проверки PR."),
        fixture("core", "return", "fixed", "Окно приёмки закрывается после возврата",
                "После сохранения оценок подготовленную версию можно установить перезапуском."),
    ]
    fragments = items[:index+1] + (DENSE if index >= 3 else [])
    dates = {tag: f"2026-11-{20+n:02}" for n, tag in enumerate(versions[:index+1])}
    doc = notes.assemble("marvin", version, revision, fragments, history, previous, dates)
    path = root / version / notes.ASSET
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(notes.encode(doc))
    return doc


if __name__ == "__main__":
    build(Path(sys.argv[1]), *sys.argv[2:])
