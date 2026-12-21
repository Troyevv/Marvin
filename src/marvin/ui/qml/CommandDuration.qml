import QtQuick

Choice {
    model: ["10 минут", "30 минут", "1 час", "2 часа"]
    readonly property int minutes: [10, 30, 60, 120][currentIndex] ?? 0
    Accessible.name: "Продолжительность доступа"
}
