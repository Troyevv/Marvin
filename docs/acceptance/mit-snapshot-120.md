# #120 · Обход и Store под MIT

## Журнал происхождения

Ветка `codex/120-mit-block-snapshot` создана на проверенном `origin/main` [38a3a121153637e35d71ca6ee8c0876444e56807](https://github.com/Troyevv/Marvin/tree/38a3a121153637e35d71ca6ee8c0876444e56807). Действует [лицензия MIT](../../LICENSE). Из [спецификации ea62fb0](https://github.com/Troyevv/Marvin/blob/ea62fb0/qa/secure/MIT-SPEC.md) прочитан только текст требований. Исходники WinDirStat, исследовательские реализации и их артефакты не использовались. Изменения написаны в этой ветке. Новых зависимостей или исполняемых программ нет.

В таблице каждый путь одновременно указывает предшественника в MIT-базе. Для первых семи строк корень пути — `native/system-directory-scan/`.

| Файл | Основание и интерфейсы |
|---|---|
| CMakeLists.txt | §3, §7. Отдельная конфигурация тестов того же DLL target, другое имя и символ открытия. |
| directory.h | §2. Внутренний callback и признак потери корня, существующие Grant, Task и DirectoryBatch. |
| directory.cpp | §2. [GetFileInformationByHandleEx](https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-getfileinformationbyhandleex), [FILE_ID_EXTD_DIR_INFO](https://learn.microsoft.com/windows/win32/api/winbase/ns-winbase-file_id_extd_dir_info), [FILE_ID_INFO](https://learn.microsoft.com/windows/win32/api/winbase/ns-winbase-file_id_info), [CreateFileW](https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-createfilew), [GetFinalPathNameByHandleW](https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew). Тот же разбор записей и проверки каталогов. |
| snapshot.cpp | §1–3, §5. Session, ordinary token и [CancelSynchronousIo](https://learn.microsoft.com/windows/win32/api/ioapiset/nf-ioapiset-cancelsynchronousio). Сбор ID предков из Store и фиксация только после EOF. |
| snapshot_store.h | §1–2. C++17 PMR, страницы незавершённого каталога на Budget. |
| snapshot_store.cpp | §2–3. Существующие связи очереди, индексы имён и ID, расчёт уникального объёма. Без вызовов ОС в новом коде. |
| tests/snapshot_store.cpp | §7. Новые синтетические записи и точные суммы, откат префикса, бюджет и LIFO. C++17. |
| tests/native_snapshot_windows.py | §7. Новое дерево из размеров и имён, независимый NTFS oracle на stat и FileStandardInfo. Проверки ACL через существующие функции и CreateFileW. |
| tests/system_standard_windows.ps1 | §7. Сборка тестовой DLL вне пакета, существующий одноразовый VHDX и обычная учётная запись. |

## Что можно проверять

Штатная DLL сохраняет текущий reader. В конфигурации `BUILD_TESTING=ON`, `MARVIN_SNAPSHOT_PROBE=ON` нет экспорта `marvin_snapshot_open`. Только тест обращается к `marvin_snapshot_probe_open`. Системный runtime, UI, MCP, Operations и панель согласия не изменены. Включение исторического пути в продукт заблокировано до отдельной приёмки §3–5. Тестовые страницы могут содержать имена из LIST, в том числе при недоступности самого файла.

Каждый Store привязан к одному проверенному тому. Размеры по именам берутся из EndOfFile и AllocationSize. Уникальный итог относится к наблюдаемым ID на этом томе. Это не оценка освобождаемого места. Для противоречивого AllocationSize исключаем объект из известной части, учитываем один неизвестный объект и отмечаем неполноту. Противоречие EOF тоже отмечает неполноту. Число ссылок за пределами поддерева из блока неизвестно. Фильтр кандидатов сохранён, но такие записи не получают признака безопасного кандидата на очистку.

До повторной проверки цепочки и EOF временные записи не попадают в индексы, рейтинги и очередь. Память учитывается в Budget, освобождается блоками либо целиком при ошибке или паузе. Кэш между заданиями в блочном режиме отключён до A/B. Одновременно удерживаются исходная цепочка и повторная проверка, до 256 компонентов каждая на поток.

## Измерения

Linux x86-64, GCC 14.2, C++17, `-O2`. До и после изменений локальная проверка Store прошла на 30 000 файлов и 181 каталоге. В обоих случаях 152 байта на узел и 9 815 300 байт пика Budget в исходном сценарии. Это проверка RAM, без Windows I/O.

Windows PR CI запускает `tests/system_standard_windows.ps1 -SnapshotProbe` с упакованным Python. Для новой серии предусмотрены прогрев и три чередующихся прогона каждого варианта на неизменном временном NTFS-дереве (12 305 имён файлов, 105 каталогов с корнем, один дополнительный hard link). Четыре потока, 256 МиБ, обычный токен. Контроль — штатная DLL того же дерева исходников. Вариант lifo меняет только очередь, blocks также меняет чтение и момент фиксации. Результаты сохраняются в `System-native-snapshot-probe/native-snapshot.json`, раздел `mit`. Метрика первого рейтинга следует [протоколу](../integration/file-analysis-acceptance.md). Полная готовность в этом опыте означает завершённую нативную сессию и чтение рейтинга корня. Внешняя публикация не измеряется.

Сравнение с WinDirStat 2.2.2 требует отдельного стенда с эталонным EXE и наблюдаемыми точками готовности. Холодная серия, внешний результат и предел 1,25× не подтверждены. Физические диски владельца не входят в эти проверки.
