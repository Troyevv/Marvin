# Измерения GitHub Actions для #77

## Время до зелёного результата

По одному наблюдению на ветку и head SHA. Время в мин:с. Старт — событие push, конец — завершение последнего job всех наблюдаемых PR-workflow. Время runners суммирует фактическое исполнение уникальных job ID всех попыток, без тарифных коэффициентов и округления по jobs. Колонка «попытка» — максимальный номер попытки среди workflow этой ревизии. Задержка до старта отсчитана от создания критического workflow и для повторных попыток может включать предыдущее выполнение и ожидание перезапуска.

| Ветка | Head SHA | Push UTC, 03.12 | Критический Runtime | Последний job | Попытка | Push → зелёный | До старта | Исполнение | Сумма runners |
|---|---|---|---|---|---:|---:|---:|---:|---:|
| codex/r23-edgpt-queries | 1300c32a3a | 20:56:58 | [47201385935](https://github.com/Troyevv/Marvin/actions/runs/47201385935) | runtime (windows-latest, 0.0.21) | 1 | 21:11 | 0:03 | 21:02 | 76:30 |
| feat/windows-onboarding | 6f76190a17 | 20:24:21 | [47195598685](https://github.com/Troyevv/Marvin/actions/runs/47195598685) | response-windows | 2 | 30:22 | 23:23 | 6:52 | 133:15 |
| docs/first-run-onboarding | 0dafc03c69 | 19:59:13 | [47191004368](https://github.com/Troyevv/Marvin/actions/runs/47191004368) | runtime (windows-latest, 0.0.21) | 2 | 36:12 | 17:11 | 18:54 | 73:37 |
| codex/r32-disk-file-operations | 690183e367 | 19:58:07 | [47190804665](https://github.com/Troyevv/Marvin/actions/runs/47190804665) | runtime (windows-latest, 0.0.21) | 2 | 39:38 | 19:11 | 20:22 | 84:53 |
| codex/r161-proactive-assistant | 3e71f84e09 | 19:05:43 | [47181181393](https://github.com/Troyevv/Marvin/actions/runs/47181181393) | runtime (windows-latest, 0.0.21) | 2 | 29:14 | 11:43 | 17:24 | 77:56 |
| codex/r24-edgpt-live | 779f337bc5 | 18:57:13 | [47179608038](https://github.com/Troyevv/Marvin/actions/runs/47179608038) | runtime (windows-latest, 0.0.21) | 2 | 26:18 | 8:07 | 18:04 | 79:27 |
| docs/windows-update-architecture | 6f41c4912c | 18:51:00 | [47178443703](https://github.com/Troyevv/Marvin/actions/runs/47178443703) | runtime (windows-latest, 0.0.21) | 1 | 30:04 | 11:39 | 18:18 | 66:49 |
| codex/r23-edgpt-queries | e209a2b01c | 18:44:17 | [47177186270](https://github.com/Troyevv/Marvin/actions/runs/47177186270) | runtime (windows-latest, 0.0.21) | 3 | 26:32 | 7:56 | 18:29 | 77:56 |
| codex/r32-disk-file-operations | ac737870fb | 18:44:09 | [47177162054](https://github.com/Troyevv/Marvin/actions/runs/47177162054) | runtime (windows-latest, 0.0.21) | 1 | 19:30 | 3:28 | 15:55 | 68:03 |
| codex/r32-disk-file-operations | 3ccda41aec | 18:34:35 | [47175370820](https://github.com/Troyevv/Marvin/actions/runs/47175370820) | runtime (windows-latest, 0.0.21) | 1 | 21:37 | 2:47 | 18:43 | 72:19 |
| codex/r161-proactive-assistant | 83f07c4e11 | 18:14:04 | [47171495246](https://github.com/Troyevv/Marvin/actions/runs/47171495246) | runtime (windows-latest, 0.0.13) | 3 | 38:20 | 28:09 | 9:57 | 186:10 |
| codex/r23-edgpt-queries | 0889557f3b | 17:34:29 | [47163964240](https://github.com/Troyevv/Marvin/actions/runs/47163964240) | runtime (windows-latest, 0.0.21) | 2 | 19:44 | 2:46 | 16:51 | 66:14 |
| codex/r23-edgpt-queries | 4d8ad324ca | 17:10:35 | [47159420531](https://github.com/Troyevv/Marvin/actions/runs/47159420531) | runtime (windows-latest, 0.0.21) | 1 | 23:07 | 4:23 | 18:18 | 68:57 |
| codex/r161-proactive-assistant | af52d910bf | 16:37:12 | [47152754450](https://github.com/Troyevv/Marvin/actions/runs/47152754450) | runtime (windows-latest, 0.0.21) | 2 | 24:17 | 6:14 | 17:56 | 71:38 |
| codex/r31-system-diagnostics | 3a65bc0f2b | 16:27:57 | [47150903733](https://github.com/Troyevv/Marvin/actions/runs/47150903733) | runtime (windows-latest, 0.0.21) | 3 | 17:40 | 0:02 | 17:31 | 72:12 |
| codex/r161-event-contract | 9fdf3b4d04 | 16:03:10 | [47145975869](https://github.com/Troyevv/Marvin/actions/runs/47145975869) | runtime (windows-latest, 0.0.21) | 4 | 17:36 | 0:03 | 17:26 | 72:12 |
| codex/r161-event-contract | 115fad439d | 15:46:54 | [47142700599](https://github.com/Troyevv/Marvin/actions/runs/47142700599) | runtime (windows-latest, 0.0.21) | 3 | 26:44 | 11:13 | 15:24 | 104:42 |
| codex/automatic-windows-releases | 380604d748 | 15:04:39 | [47134190820](https://github.com/Troyevv/Marvin/actions/runs/47134190820) | runtime (windows-latest, 0.0.21) | 2 | 21:15 | 4:53 | 16:15 | 66:12 |

## Критическая Windows-задача по шагам

Из последней попытки jobs API для Runtime. Пропущенный шаг помечен отдельно. Длительности шагов имеют секундную точность и могут не включать межшаговые интервалы. [PR #67](https://github.com/Troyevv/Marvin/actions/runs/47190804665) · [PR #72](https://github.com/Troyevv/Marvin/actions/runs/47191004368)

| Шаг Windows 0.0.21 | #67 | #72 |
|---|---:|---:|
| Set up job | 0:01 | 0:03 |
| Run actions/checkout@v6 | 0:10 | 0:10 |
| Run astral-sh/setup-uv@v7 | 0:03 | 0:04 |
| Install locked environment | 0:04 | 0:04 |
| Render EDGPT telemetry in both profiles on Windows | 1:55 | 1:48 |
| Publish EDGPT telemetry screenshots | 0:01 | 0:02 |
| Qt libraries for offscreen Linux tests | пропуск | пропуск |
| Fetch verified official client for loopback wire tests | 0:02 | 0:02 |
| Build native helper and offline package on Windows | 0:23 | 0:19 |
| First BAT launch, reuse and repair on a clean Windows runner | 0:17 | 0:15 |
| Verify the pinned official Codex v2 schema and expose the binary to integration tests | 0:21 | 0:16 |
| Verify real Codex isolation under a standard Windows token | 0:45 | 0:29 |
| Integration tests | 9:13 | 8:10 |
| Verify MCP Events using the official 0.0.22 client | 0:07 | 0:06 |
| Publish pre-request transport evidence | 0:01 | 0:02 |
| Capture full-size Dot pages in both native profiles | 0:39 | 0:38 |
| Publish full-size Dot screenshots | 0:02 | 0:03 |
| Record both native Daily Briefing profiles | 1:52 | 1:51 |
| Publish Daily Briefing videos | 0:02 | 0:04 |
| Capture Codex states and diagnostics in both native Windows profiles | 0:20 | 0:18 |
| Record automatic and manual checks in both Windows profiles | 0:28 | 0:27 |
| Publish Codex connection recordings and observed stages | 0:01 | 0:02 |
| Publish full-resolution Codex screenshots | 0:01 | 0:03 |
| Capture native Windows control center and verify MCP delivery | 3:14 | 3:15 |
| Measure pre-iteration baseline on the same Windows desktop | пропуск | пропуск |
| Publish Windows visual evidence | 0:02 | 0:04 |
| Publish x64 build for maintainers | пропуск | пропуск |
| Build wheel and sdist | 0:12 | 0:11 |
| Post Run astral-sh/setup-uv@v7 | 0:00 | 0:00 |
| Post Run actions/checkout@v6 | 0:03 | 0:02 |
| Complete job | 0:00 | 0:01 |

## Стоимость тестовых файлов на Windows

Тот же Git tree, что у базы аудита. Windows 0.0.21 в PR #68 выполнил discovery с 260 тестами, из них четыре пропущены. Для каждого файла суммированы интервалы между сообщениями о завершении последовательных тестов в логе, включая подготовку и завершение fixtures. Это приближённое распределение времени шага для выбора границ групп. Первый интервал включает импорт. unittest сообщил 574,677 с, сумма интервалов составила около 576,5 с. Внешние сценарии, например Windows 11 и BAT, измерены отдельными шагами workflow. [Лог исходного прогона](https://github.com/Troyevv/Marvin/actions/runs/47201385935)

| Файл в tests/ | Основная область риска | Тестов с учётом пропусков | Секунды, округлённо |
|---|---|---:|---:|
| test_profile_relaunch.py | Core, lifecycle, профиль | 2 | 96.3 |
| test_system_diagnostics.py | System | 10 | 69.7 |
| test_bootstrap.py | Core, lifecycle, профиль | 8 | 68.9 |
| test_overlay_geometry.py | Desktop, общий UI и overlay | 1 | 40.2 |
| test_probe.py | Gateway и wire MCP | 10 | 35.3 |
| test_policy_crash.py | Core, lifecycle, профиль | 2 | 28.6 |
| test_dot_ui.py | Dot и события | 2 | 28.0 |
| test_r18_integration.py | Core, lifecycle, профиль | 5 | 19.9 |
| test_proactive.py | Dot и события | 11 | 19.9 |
| test_dot_companion.py | Dot и события | 1 | 18.3 |
| test_codex.py | Codex | 20 | 17.2 |
| test_dev_profiles.py | Core, lifecycle, профиль | 4 | 14.7 |
| test_popup_placement.py | Desktop, общий UI и overlay | 1 | 14.2 |
| test_native_approval.py | Core, lifecycle, профиль | 4 | 12.8 |
| test_edgpt_queries.py | EDGPT | 11 | 12.7 |
| test_dot.py | Dot и события | 20 | 11.8 |
| test_system_files.py | System | 25 | 11.7 |
| test_startup_landing.py | Desktop, общий UI и overlay | 1 | 8.7 |
| test_windows_release.py | Упаковка/релиз | 11 | 7.3 |
| test_dot_runtime.py | Dot и события | 1 | 7.0 |
| test_decision_geometry.py | Desktop, общий UI и overlay | 1 | 6.3 |
| test_module_controls.py | Core, lifecycle, профиль | 1 | 5.2 |
| test_edgpt.py | EDGPT | 16 | 3.9 |
| test_codex_route_wire.py | Codex | 1 | 3.4 |
| test_game_projections.py | EDGPT | 12 | 2.6 |
| test_desktop_visual_geometry.py | Desktop, общий UI и overlay | 1 | 2.6 |
| test_runtime.py | Core, lifecycle, профиль | 8 | 2.3 |
| test_operations.py | Core, lifecycle, профиль | 12 | 2.3 |
| test_tunnel_client.py | Gateway и wire MCP | 12 | 1.2 |
| test_modular_core.py | Core, lifecycle, профиль | 7 | 0.9 |
| test_dot_dev_profiles.py | Dot и события | 1 | 0.7 |
| test_discoveries.py | Dot и события | 3 | 0.5 |
| test_policy_versions.py | Core, lifecycle, профиль | 6 | 0.5 |
| test_desktop_capture.py | Desktop, общий UI и overlay | 12 | 0.4 |
| test_rich_response.py | Desktop, общий UI и overlay | 4 | 0.3 |
| test_control_center.py | Desktop, общий UI и overlay | 3 | 0.2 |
| test_components.py | Core, lifecycle, профиль | 6 | 0.0 |
| test_callback_route.py | Gateway и wire MCP | 1 | 0.0 |
| test_observations.py | Core, lifecycle, профиль | 3 | 0.0 |
