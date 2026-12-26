"""Direction for the resident's own drawings. Durations are in model ms."""

# Habit shown between projects. All three portions meet at the same hand
# pose. A habit is a gesture, not a second job: it cannot finish a project.
HABITS = {
    "orbi": ("radio", "var_radio_accent0"),          # cup the receiver to listen
    "mira": ("bookmark", "var_bookmark_accent1"),   # smooth the ribbon
    "koda": ("book", "var_book_accent0"),           # glance up from a book
    "iva": ("part", "var_part_accent1"),            # hold a nut up to the light
    "rin": ("beat", "var_beat_accent2"),            # two-finger drum fill
    "sol": ("garden", "var_garden_accent3"),       # turn the pot to the light
    "nimi": ("hologram", "var_hologram_accent3"),   # float the panel over a palm
    "sei": ("tea", "var_tea_accent0"),              # pause to smell the tea
}

# A familiar second tap is an invitation to share what is in hand.
SHOW = {
    "chart": "var_chart_accent3", "radio": "var_radio_accent1", "radar": "var_radar_accent2",
    "archive": "var_archive_accent1", "letter": "var_letter_accent1", "bookmark": "var_bookmark_accent1",
    "console": "var_console_accent2", "book": "var_book_accent2",
    "plans": "var_plans_accent2", "part": "var_part_accent1", "assembly": "var_assembly_accent2",
    "beat": "var_beat_accent2", "tuning": "var_tuning_accent2", "garden": "var_garden_accent3",
    "seeds": "var_seeds_accent1", "hologram": "var_hologram_accent2", "data": "var_data_accent1",
    "tea": "var_tea_accent2", "brew": "var_brew_accent2", "leaves": "var_leaves_accent1",
    "calibration": "var_calibration_accent0", "coffee": "var_coffee_accent1",
    "biscuit": "var_biscuit_accent1", "pear": "var_pear_accent1", "cookie": "var_cookie_accent0",
}


def habit(clips, name):
    item, gesture = HABITS[name]
    return [*clips[f"life_{item}_setup"], *clips[gesture], *clips[f"life_{item}_away"], (0, 360)]


def greeting(clips, name, returning=False):
    if returning:
        return clips["touch" if name == "koda" else "welcome"]
    return clips["hello"]


def response(clips, name, kind, clip, occurrence=1):
    if kind == "notice":
        # Look at the pointer first. A half blink releases the gaze.
        gaze = clips[clip]
        return [(0, 68), (gaze[3][0], 540), gaze[-2], (0, 125)]
    if kind in ("returned", "tap"):
        if occurrence > 1 and occurrence % 2 == 0:
            return clips["deadpan"] if name == "koda" else greeting(clips, name, kind == "tap")
        return greeting(clips, name, kind == "returned")
    if name == "koda" and kind in ("lost", "back", "briefing", "request", "background"):
        return clips["shrug" if kind in ("lost", "briefing") else "deadpan"]
    if kind == "success" and clip == "touch":
        return clips["hello"]
    if kind in ("confirm", "error", "success"):
        # Don't string two arm gestures together with a single neutral
        # drawing between them. A repeated signal can get a quieter look.
        if kind != "error" and clip.startswith("gaze"):
            return clips["deadpan" if name == "koda" else clip]
        return clips[kind]
    if name == "koda":
        return clips[clip]
    if kind == "lost":
        return clips["outage"]
    if kind == "back":
        return clips["touch"]
    if kind in ("request", "background", "briefing", "result"):
        # Acknowledge the signal without celebrating an unknown outcome.
        glance = 3 if clip == "gazeLeft" else 4
        return [(0, 138), (glance, 310), *clips["listen"]]
    return clips[clip]
