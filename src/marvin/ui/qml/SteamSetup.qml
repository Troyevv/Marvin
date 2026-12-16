import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs
import "Steam.js" as S

ColumnLayout {
    id: setup
    objectName: "steamSetup"
    property int step: 0
    property var folders: steam.profile.folders || []
    readonly property var interests: apps.text.trim() ? apps.text.trim().split(/[,;\s]+/) : []
    readonly property bool existing: steam.config.has_key && account.text.trim() === steam.profile.steam_id
    readonly property bool validId: /^76561\d{12}$/.test(account.text.trim()) && account.text.trim() > "76561197960265728" && account.text.trim() < "76561202255233024"
    readonly property string problem: step === 0 && !(lib.checked || store.checked || wishlist.checked || news.checked || local.checked) ? "Выберите хотя бы один источник." : step === 1 && !validId ? "Нужен SteamID64 из 17 цифр." : step === 1 && lib.checked && !existing && !key.text.trim() ? "Введите ключ или вернитесь к выбору источников." : step === 2 && local.checked && !folders.length ? "Укажите корень библиотеки с папкой steamapps." : step === 2 && (interests.length > 100 || interests.some(v => !/^[1-9]\d{0,9}$/.test(v) || Number(v) > 4294967295)) ? "Укажите до 100 номеров игр через запятую." : ""
    onStepChanged: steam.scrollTop()
    Connections {
        target: steam
        function onFailedSaveChanged() {
            if (steam.failedSave && setup.step === 3 && lib.checked)
                setup.step = 1;
        }
    }
    function commit() {
        const fx = store.checked && country.currentIndex === 0 && rate.checked ? (steam.profile.fx?.mode === "manual" ? steam.profile.fx : {
                mode: "auto",
                adjustment: steam.profile.fx?.adjustment || "0"
            }) : {
            mode: "off"
        };
        const p = {
            steam_id: account.text.trim(),
            library: lib.checked,
            store: store.checked,
            wishlist: wishlist.checked,
            news: news.checked,
            folders: local.checked ? folders : [],
            activity: local.checked,
            interests: interests.map(Number),
            country: S.regions[country.currentIndex],
            language: ["russian", "english", "german", "japanese"][language.currentIndex],
            alerts: alerts.checked,
            notify_news: alerts.checked && news.checked && updates.checked ? Object.keys(S.news) : [],
            fx: fx
        };
        steam.save("connect", p, lib.checked ? key.text.trim() : "");
        key.clear();
    }
    Card {
        border.width: 0
        Layout.fillWidth: true
        Layout.maximumWidth: 800
        Layout.alignment: Qt.AlignHCenter
        pad: steam.compact ? 14 : 28
        spacing: 16
        enabled: !steam.busy
        GridLayout {
            Layout.fillWidth: true
            columns: 4
            columnSpacing: 5
            Repeater {
                model: ["Источники", "Аккаунт", "Настройки", "Итог"]
                Rectangle {
                    required property int index
                    required property string modelData
                    color: "transparent"
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    implicitHeight: 36
                    Txt {
                        anchors.centerIn: parent
                        text: (index + 1) + (steam.compact ? "" : ". " + modelData)
                        size: 14
                        strong: index === setup.step
                        color: index < setup.step ? Theme.green : index === setup.step ? Theme.blue : Theme.muted
                    }
                    Rectangle {
                        width: parent.width
                        height: 4
                        radius: 2
                        anchors.bottom: parent.bottom
                        color: index <= setup.step ? Theme.blue : Theme.border
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Tile {
                visible: !steam.compact
                glyph: ["stack", "lock-simple", "gear-six", "check-circle"][setup.step]
            }
            SteamTitle {
                size: steam.compact ? 21 : 26
                text: ["Выберите данные Steam", "Подтвердите аккаунт Steam", "Настройте витрину и сессии", "Проверьте подключение"][setup.step]
            }
        }
        ColumnLayout {
            visible: setup.step === 0
            Layout.fillWidth: true
            spacing: 15
            SteamOption {
                id: lib
                objectName: "steamLibraryOption"
                title: "Библиотека и достижения"
                note: "Для личных данных нужен ключ Steam Web API."
                checked: !!steam.profile.library
            }
            SteamOption {
                id: store
                objectName: "steamStoreOption"
                title: "Витрина и цены"
                note: "По вашей команде. Обложки загружаются с серверов Steam."
                checked: !!steam.profile.store
            }
            SteamOption {
                id: wishlist
                title: "Список желаемого"
                note: "Разовая синхронизация зависит от видимости списка в Steam."
                checked: !!steam.profile.wishlist
            }
            SteamOption {
                id: news
                title: "Официальные новости"
                note: "Из библиотек, желаемого и выбранных интересов."
                checked: !!steam.profile.news
            }
            SteamOption {
                id: local
                title: "Сессии на этом ПК"
                note: "Наблюдать только выбранные библиотеки при активном Steam."
                checked: !!steam.profile.activity
            }
            SteamButton {
                variant: "link"
                text: "Только цены и новости"
                onClicked: {
                    lib.checked = false;
                    wishlist.checked = false;
                    local.checked = false;
                    news.checked = true;
                    store.checked = true;
                    setup.step = 1;
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: setup.step === 1
            SteamTitle {
                text: "SteamID64"
                size: 15
            }
            Entry {
                id: account
                objectName: "steamAccount"
                Layout.fillWidth: true
                maximumLength: 17
                text: steam.profile.steam_id || steam.dataSet.detected?.steam_id || ""
                placeholderText: "17 цифр из профиля Steam"
                echoMode: activeFocus ? TextInput.Normal : TextInput.Password
                inputMethodHints: Qt.ImhDigitsOnly
            }
            SteamNote {
                text: steam.pending.detected ? "Ищем локальный профиль…" : steam.dataSet.detected?.steam_id === account.text ? "Найден локальный аккаунт. При необходимости замените его." : steam.dataSet.detected ? "Профиль не найден. Запустите Steam или введите номер вручную." : "Введите номер профиля или выберите локальный поиск."
            }
            SteamButton {
                text: steam.dataSet.detected ? "Определить снова" : "Определить через Steam на этом ПК"
                variant: "link"
                onClicked: {
                    account.text = Qt.binding(() => steam.dataSet.detected?.steam_id || "");
                    steam.ask("detected", "detect");
                }
            }
            SteamTitle {
                text: "Ключ Steam Web API"
                size: 15
                visible: lib.checked
            }
            Entry {
                id: key
                objectName: "steamSecret"
                visible: lib.checked
                Layout.fillWidth: true
                echoMode: TextInput.Password
                maximumLength: 128
                placeholderText: setup.existing ? "Оставьте пустым, чтобы сохранить ключ" : "Ключ для личных данных"
            }
            SteamButton {
                visible: lib.checked
                variant: "link"
                text: "Страница ключа Steam"
                glyph: "arrow-square-out"
                onClicked: steam.open("https://steamcommunity.com/dev/apikey")
            }
            SteamNote {
                text: lib.checked ? "Ключ защищён Windows. Запрос к Steam начнётся после подтверждения на последнем шаге." : "Публичные источники не требуют ключа."
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: setup.step === 2
            spacing: 10
            GridLayout {
                columns: steam.compact ? 1 : 2
                Layout.fillWidth: true
                SteamTitle {
                    text: "Витрина Steam"
                    size: 15
                }
                Choice {
                    id: country
                    Layout.fillWidth: true
                    model: S.countries
                    currentIndex: Math.max(0, S.regions.indexOf(steam.profile.country || "KZ"))
                }
                SteamTitle {
                    text: "Язык Steam"
                    size: 15
                }
                Choice {
                    id: language
                    Layout.fillWidth: true
                    model: ["Русский", "English", "Deutsch", "日本語"]
                    currentIndex: Math.max(0, ["russian", "english", "german", "japanese"].indexOf(steam.profile.language))
                }
            }
            SteamOption {
                id: rate
                title: "Оценка в RUB"
                visible: country.currentIndex === 0 && store.checked
                objectName: "steamAutoRate"
                checked: !steam.connected || steam.profile.fx?.mode !== "off"
                note: "Цена остаётся в KZT. Для оценки используется курс НБК или сохранённый ручной курс."
            }
            SteamTitle {
                text: "Локальные библиотеки Steam"
                size: 15
                visible: local.checked
            }
            FolderDialog {
                id: picker
                title: "Папка библиотеки Steam"
                onAccepted: {
                    const path = panel.steam.folder(selectedFolder.toString());
                    if (path && !setup.folders.includes(path))
                        setup.folders = setup.folders.concat([path]);
                }
            }
            Repeater {
                model: local.checked ? setup.folders : []
                RowLayout {
                    required property int index
                    required property string modelData
                    Layout.fillWidth: true
                    SteamNote {
                        text: modelData
                    }
                    SteamButton {
                        text: "Убрать"
                        variant: "link"
                        onClicked: setup.folders = setup.folders.filter((v, i) => i !== index)
                    }
                }
            }
            SteamButton {
                visible: local.checked
                enabled: setup.folders.length < 16
                text: "Добавить папку"
                glyph: "folder-open"
                onClicked: picker.open()
            }
            SteamTitle {
                visible: news.checked || store.checked
                text: "Интересы · AppID игр"
                size: 15
            }
            Entry {
                id: apps
                visible: news.checked || store.checked
                Layout.fillWidth: true
                placeholderText: "Номера из ссылок Steam через запятую"
                text: (steam.profile.interests || []).join(", ")
            }
            SteamOption {
                id: alerts
                title: "Местные уведомления"
                note: "Скидки, снижение цены и релизы при обновлении витрины."
                checked: !!steam.profile.alerts
            }
            SteamOption {
                id: updates
                title: "Уведомлять о публикациях"
                visible: alerts.checked && news.checked
                checked: !!steam.profile.notify_news?.length
            }
        }
        ColumnLayout {
            visible: setup.step === 3
            Layout.fillWidth: true
            spacing: 14
            SteamTitle {
                text: "Профиль •••• " + account.text.slice(-4)
                size: 16
            }
            Repeater {
                model: [lib.checked ? "Библиотека и достижения" : "", store.checked ? "Витрина · " + country.currentText + " · " + S.currencies[country.currentIndex] : "", store.checked && country.currentIndex === 0 && rate.checked ? (steam.profile.fx?.mode === "manual" ? "Оценка RUB · вручную" : "Оценка RUB · ежедневно по курсу НБК") : "", wishlist.checked ? "Список желаемого по запросу" : "", news.checked ? "Официальные новости" : "", local.checked ? "Папок наблюдения — " + setup.folders.length : ""].filter(Boolean)
                RowLayout {
                    required property string modelData
                    Layout.fillWidth: true
                    Glyph {
                        symbol: "check-circle"
                        color: Theme.green
                    }
                    SteamNote {
                        text: modelData
                        color: Theme.text
                    }
                }
            }
            SteamNote {
                text: "Разрешения Dot и MCP выдаются отдельно. Можно пользоваться доступными источниками, если часть данных скрыта."
            }
            SteamNote {
                text: !lib.checked && steam.config.has_key ? "При отключении библиотеки сохранённый ключ будет удалён." : ""
                color: Theme.amber
            }
            SteamNote {
                text: "Желаемое, цены и новости обновляются в фоне при действующих правах чтения. «Загрузить игры» — отдельный разовый проход по всей коллекции."
            }
        }
        SteamNote {
            text: setup.problem
            color: Theme.amber
        }
        Flow {
            Layout.fillWidth: true
            spacing: 6
            SteamButton {
                text: setup.step ? "Назад" : "Отмена"
                onClicked: {
                    if (setup.step)
                        setup.step--;
                    else
                        steam.detail = "";
                }
            }
            SteamButton {
                visible: setup.step > 0
                text: "Отмена"
                variant: "link"
                onClicked: steam.detail = ""
            }
            SteamButton {
                objectName: "steamNext"
                variant: "primary"
                text: setup.step === 3 ? "Подключить и проверить" : "Продолжить"
                enabled: !setup.problem
                onClicked: setup.step < 3 ? setup.step++ : setup.commit()
            }
        }
    }
}
