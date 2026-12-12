# Изолированный опыт #120

[Технический отчёт, измерения и модель доступа](REPORT.md)

Только для синтетического NTFS-тома в одноразовой Windows VM. Сборка из GitHub Actions на этой ветке, без публикации бинарников. В проект Marvin ничего из этого каталога не подключается. Исходники WinDirStat загружаются отдельно по точному хешу, изменяются во временной копии.

В заголовках FileFind.cpp, FileFind.h и BlockingQueue.h указано GPL v2 или более поздняя. Для приложения [README](https://github.com/windirstat/windirstat/blob/2a696e21fbee3041439f8f17fc5f4a751278888e/README.md#copyright--licenses) явно запрещает переход на более позднюю версию. В опыте используется общая [GPL v2](https://github.com/windirstat/windirstat/blob/2a696e21fbee3041439f8f17fc5f4a751278888e/LICENSE.md). Авторские права WinDirStat Team. Код проекта Marvin сохраняет собственную лицензию. Не поставлять тестовые бинарники или их части с Marvin.
