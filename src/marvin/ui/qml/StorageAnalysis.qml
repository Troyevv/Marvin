import QtQuick
import QtQuick.Layouts

Card {
    id: analysis
    required property var volume
    required property var observation
    objectName: "section-storage"
    pad: 0
    spacing: 0
    readonly property var titles: volume?.system === false ? ["Игры","Медиа","Проекты","Прочее"] : ["Приложения","Windows и системные файлы","Документы и загрузки","Игры","Прочее","Временные файлы"]
    readonly property var colors: ["#91aaff","#a69aee","#72bfb0","#e9b879","#6f778a","#d99687"]
    RowLayout {
        Layout.fillWidth: true; Layout.margins: 23; spacing: 16
        SectionTitle {
            Layout.fillWidth: true
            title: "Распределение места" + (analysis.volume?.path ? " на " + analysis.volume.path.replace(/\\$/, "") : "")
            subtitle: analysis.observation.subtitle || "Нет завершённого анализа · R3"
        }
        MarvinButton { text: "Сканировать диск"; glyph: "arrows-clockwise"; hint: "Анализ файлов · R3"; enabled: false }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    ColumnLayout {
        Layout.fillWidth: true; Layout.margins: 24; spacing: 22
        Repeater {
            model: analysis.observation.fields?.length ? analysis.observation.fields.map(f=>f.label) : analysis.titles
            GridLayout {
                id: categoryRow
                required property int index
                required property string modelData
                readonly property var field: analysis.observation.fields?.[index] || ({})
                Layout.minimumHeight: 21
                Layout.fillWidth: true; columns: analysis.width < 530 ? 2 : 3; columnSpacing: analysis.width < 820 ? 16 : 24
                Txt { Layout.columnSpan: categoryRow.columns === 2 ? 2 : 1; Layout.preferredWidth: analysis.width < 820 ? 175 : 210; Layout.fillWidth: categoryRow.columns === 2; text: categoryRow.modelData; size: 14 }
                Bar { Layout.fillWidth: true; value: categoryRow.field.percent || 0; ink: categoryRow.modelData === "Прочее" ? "#6f778a" : analysis.colors[categoryRow.index % analysis.colors.length] }
                Txt { Layout.preferredWidth: analysis.width < 820 ? 75 : 85; text: categoryRow.field.text || "—"; size: 14; font.weight: Font.Medium; horizontalAlignment: Text.AlignRight }
            }
        }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
    RowLayout {
        Layout.fillWidth: true; Layout.margins: 20; spacing: 16
        Txt { Layout.fillWidth: true; text: "Очистка выполняется после просмотра конкретного плана."; size: 14; color: Theme.muted }
        MarvinButton { text: "Посмотреть план очистки"; glyph: "trash"; variant: "primary"; hint: "Очистка · R3"; enabled: false }
    }
}
