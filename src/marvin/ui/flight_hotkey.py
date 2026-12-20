"""Portable spelling and Win32 values for the user-assigned Command shortcut."""

DEFAULT_HOTKEY = "Ctrl+F10"
MODIFIERS = {"Ctrl": 2, "Alt": 1, "Shift": 4}
KEYS = {
    "Space": 0x20, "Tab": 0x09, "Enter": 0x0D, "Backspace": 0x08, "Pause": 0x13,
    "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
    "PageUp": 0x21, "PageDown": 0x22,
    "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28,
    **{chr(key): key for key in range(ord("A"), ord("Z") + 1)},
    **{str(key): ord(str(key)) for key in range(10)},
    **{f"F{key}": 0x6F + key for key in range(1, 25)},
}
_NAMES = {key.casefold(): key for key in (*MODIFIERS, *KEYS)}
_NAMES.update({"control": "Ctrl", "return": "Enter", "pgup": "PageUp",
               "pgdown": "PageDown", "ins": "Insert", "del": "Delete", "backtab": "Tab"})


def parse_hotkey(value, *, allow_function=False):
    """Return (modifier mask, virtual key, canonical spelling), or a UI reason."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Нажмите сочетание с Ctrl или Alt и основной клавишей.")
    parts = [part.strip() for part in value.split("+")]
    if parts[-1].casefold() == "backtab" and not any(part.casefold() == "shift" for part in parts[:-1]):
        parts.insert(0, "Shift")
    if any(part.casefold() in {"win", "meta", "super"} for part in parts):
        raise ValueError("Сочетания с Windows зарезервированы системой. Используйте Ctrl или Alt.")
    if any(part.casefold() in {"esc", "escape"} for part in parts):
        raise ValueError("Escape закрывает Command и отменяет назначение. Выберите другую клавишу.")
    names = [_NAMES.get(part.casefold(), "") for part in parts]
    if not all(names) or not names or names[-1] not in KEYS or any(name not in MODIFIERS for name in names[:-1]):
        raise ValueError("Используйте Ctrl или Alt, при необходимости Shift, и букву, цифру, F-клавишу или клавишу навигации.")
    modifiers, key = names[:-1], names[-1]
    if len(set(modifiers)) != len(modifiers):
        raise ValueError("Каждый модификатор можно указать только один раз.")
    single_function = allow_function and not modifiers and 0x70 <= KEYS[key] <= 0x87
    if not single_function and not {"Ctrl", "Alt"}.intersection(modifiers):
        raise ValueError("Добавьте Ctrl или Alt: обычные клавиши должны оставаться доступными игре и приложениям.")
    if key == "F12":
        raise ValueError("F12 зарезервирована Windows для отладчика. Выберите другую клавишу.")
    ordered = [name for name in MODIFIERS if name in modifiers]
    return sum(MODIFIERS[name] for name in ordered), KEYS[key], "+".join((*ordered, key))


def normalize_hotkey(value, *, allow_function=False):
    return parse_hotkey(value, allow_function=allow_function)[2]


def chord_keys(modifiers, key):
    return (key, *[vk for bit, vk in ((2, 0x11), (1, 0x12), (4, 0x10)) if modifiers & bit])
