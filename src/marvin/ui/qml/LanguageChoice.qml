import QtQuick
import QtQuick.Layouts

SettingRow {
    Layout.fillWidth: true
    id: row
    title: qsTr("Language")
    Choice {
        objectName: "languageChoice"
        Accessible.name: row.title
        model: ["Русский", "English"]
        currentIndex: panel.language === "en" ? 1 : 0
        enabled: !panel.savingLanguage
        onActivated: index => panel.chooseLanguage(index === 1 ? "en" : "ru")
    }
}
