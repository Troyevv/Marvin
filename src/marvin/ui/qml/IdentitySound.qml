import QtMultimedia

SoundEffect {
    volume: panel.preferences.volume / 100
    muted: !panel.preferences.sound
}
