
from marvin.core.language import tr
from hashlib import sha256

from .contracts import Bound, ByDisplay, ByWindow, Region


def identifier(value: str):
    return sha256(value.encode()).hexdigest()[:32]


def bind(target, inventory):
    displays = inventory.displays
    if not displays:
        raise ValueError("source_unavailable")
    revision = displays[0].revision
    if isinstance(target, (ByDisplay, Region)) and target.revision != revision:
        raise ValueError("stale_target")
    window = None
    if isinstance(target, ByWindow):
        window = next(
            (w for w in inventory.windows if w.window_id == target.window_id), None
        )
    elif target.kind in ("foreground_window", "active_window_display"):
        window = next((w for w in inventory.windows if w.foreground), None)
    if isinstance(target, ByWindow) or target.kind in (
        "foreground_window",
        "active_window_display",
    ):
        if window is None or not window.visible or window.minimized:
            raise ValueError("stale_target")
        window = window.model_copy(update={"foreground": False})
    if isinstance(target, Region):
        bounds = target.bounds
        selected = [d for d in displays if bounds.intersection(d.bounds)]
        kind = "region"
        source_id = identifier(revision + bounds.model_dump_json())
        label = tr("desktop.targets", "Desktop area")
    else:
        if window:
            selected = [d for d in displays if d.display_id == window.display_id]
        elif isinstance(target, ByDisplay):
            selected = [d for d in displays if d.display_id == target.display_id]
        else:
            selected = [d for d in displays if d.primary]
        if len(selected) != 1:
            raise ValueError("stale_target")
        d = selected[0]
        if window and target.kind != "active_window_display":
            kind, bounds, source_id = "window", window.bounds, window.window_id
            label = tr("desktop.targets", "Window {0} · PID {1} · {2}").format(window.process, window.pid, source_id[:10])
        else:
            kind, bounds, source_id = "display", d.bounds, d.display_id
            label = d.name
    if not selected:
        raise ValueError("stale_target")
    bounds.check_size()
    return Bound(
        kind=kind,
        source_id=source_id,
        revision=revision,
        bounds=bounds,
        window=window,
        label=label,
        displays=tuple(
            d.model_copy(update={"active_window_display": False}) for d in selected
        ),
    )


def verify(bound, inventory):
    if not inventory.displays or inventory.displays[0].revision != bound.revision:
        raise ValueError("stale_target")
    if bound.window:
        current = next(
            (w for w in inventory.windows if w.window_id == bound.window.window_id),
            None,
        )
        if (
            current is None
            or current.model_copy(update={"foreground": False}) != bound.window
        ):
            raise ValueError("stale_target")
