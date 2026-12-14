# Translation workflow

Use English source text and a Russian translation. Keep the scope of each message small enough to translate the entire phrase in context. Pass names, numbers and addresses as parameters. Never derive a permission, wire value or database key from translated text.

| Surface | Source and translator input |
| --- | --- |
| Control Center, tray, consent dialogs, System, Desktop, Dot, Media, Codex, EDGPT Command and HUD, update and PR Testing windows | QML and JS use `qsTr` or `qsTranslate`. Python Qt views use `qt_tr(context, source)`. Edit `src/marvin/ui/marvin_ru.ts` with Qt Linguist. |
| Runtime, module projections, update and PR coordinators, Server CLI and HTML | Use `marvin.core.language.tr(context, source)` and `plural(context, singular, plural, n)`. Add msgctxt and msgid to `src/marvin/core/locale/ru/LC_MESSAGES/marvin.po`. Supply all three Russian plural forms. Inject server-owned labels into JS as encoded data. |
| Installation | Velopack owns its system language. Windows startup errors before Python use paired wide strings in `packaging/launcher/Marvin.cpp`. The isolated Debian installer embeds its gettext catalog from `packaging/server/deploy/install.ru.po` so it can run before loading any package code. |
| Game terms | Add matching Journal keys to the Russian and English files in `src/marvin/edgpt/locales`. Preserve class, rating, mount and internal tokens. Keep EDEXO species IDs, names, credits and English and Russian appearance fields together. |
| Version history | Keep v1 fragments in `changes/<component>`. Add a row to `src/marvin/release-notes.en.json` keyed by the same ID with the SHA-256 of `release_notes.encode(fragment)`, English title and detail. Never edit a published fragment. The publisher signs English metadata separately against the same manifest. |

From the repository root after `uv sync --locked`, extract the Qt catalog, translate new entries, compile and check. Run the first command in Bash. On Windows use Git Bash for the glob expansion.

```bash
uv run --no-sync pyside6-lupdate src/marvin/ui/qml src/marvin/ui/*.py src/marvin/pr_testing/{window,review_panel}.py -tr-function-alias translate+=qt_tr -locations none -target-language ru_RU -no-obsolete -ts src/marvin/ui/marvin_ru.ts
uv run --no-sync --with babel==2.17.0 python ci/i18n.py --build
uv run --no-sync --with babel==2.17.0 python ci/i18n.py
uv run --no-sync python -m unittest discover -s tests -p test_language.py
```

The checker re-extracts gettext calls using Python AST and Qt strings using Linguist. Missing, obsolete and empty entries, incomplete forms, fuzzy or unfinished translations, placeholder mismatches and stale runtime catalogs fail the check. Commit TS/QM, PO/MO and the embedded installer data together. Babel is a build tool only. The server wheel needs no Qt.

Direct literals are checked in Python, QML, JS, the native launcher and Windows packaging dialogs. Each exception in `ci/i18n-literals.json` specifies an exact file, field, value and reason. Keep protocol descriptors, legacy values, Journal aliases, external names and source diagnostics separate from visible interface text. Inspect computed text in the running UI as well. Static checks cannot establish semantic accuracy, layout or the provenance of arbitrary strings supplied by users or services.

## Game sources

Use English Frontier terminology from the game and Journal, including Frame Shift Drive, Outfitting, Shipyard, Material Trader, Genetic Sampler, Vista Genomics and First Footfall. The bilingual module, engineering, material and commodity lookups use [EDCD/EDDI at 6e73a37](https://github.com/EDCD/EDDI/tree/6e73a37d5308cf8e65bd715f4b2edb5e5c0d34ea) and the existing Marvin token mappings. See the [EDDI license](../../../src/marvin/edgpt/locales/LICENSE-EDDI.md). English species descriptions adapt the existing local EDEXO data under [its attribution and license](../../../src/marvin/edgpt/edexo/NOTICE.md). Never use a Russian Journal localization as an English fallback. Test with both Journal languages and unknown tokens.

[Windows evidence](README.md) · [User guide](../../../README.en.md)
