"""Production Qt windows, loopback Gateway and isolated storage. Recording is separate from timing."""

import json
import time
from pathlib import Path

from PIL import Image, ImageChops
from PySide6.QtCore import QObject, QPointF
from control_center_capture import click, visual_item
from identity_evidence import bitmap


def clip(path, seconds, snapshot, spin, rate=30, until=None):
    import imageio_ffmpeg

    def phase(stage):
        data = {"clip": path.name, "stage": stage, "monotonic_ns": time.monotonic_ns()}
        (path.parent / "last-clip.json").write_text(json.dumps(data))
        print("Capture", data, flush=True)

    phase("snapshot")
    first = snapshot()
    width, height = (v // 2 * 2 for v in first.size)
    writer = imageio_ffmpeg.write_frames(
        str(path),
        (width, height),
        fps=rate,
        codec="libx264",
        quality=8,
        macro_block_size=1,
        ffmpeg_log_level="error",
    )
    phase("encoder.start")
    writer.send(None)
    phase("record")
    start = time.perf_counter()
    deadline = start + seconds
    observed = until is None
    index = 0
    try:
        while time.perf_counter() < deadline or not observed:
            if time.perf_counter() - start > seconds + 15:
                raise AssertionError(f"No visible transition in {path.name}")
            if not observed and until():
                observed = True
                deadline = max(deadline, time.perf_counter() + 0.4)
            spin(max(0.001, start + index / rate - time.perf_counter()))
            image = snapshot().crop((0, 0, width, height)).convert("RGB")
            target = min(
                index + rate,
                max(index + 1, round((time.perf_counter() - start) * rate)),
            )
            while index < target:
                writer.send(image.tobytes())
                index += 1
    finally:
        writer.close()
    phase("saved")


def verify_scroll_chrome(window, spin, out, profile):
    """Compare rendered bands while content is actively flicking, with a settled one-shot signal."""
    body = visual_item(window, "answerMarkdown")
    header = visual_item(window, "answerHeader")
    footer = visual_item(window, "answerFooter")
    strip = visual_item(window, "answerSignal")
    origin = QPointF(0, 0)

    def positions():
        return [
            round(item.mapToScene(origin).y(), 2)
            for item in (header, strip, body, footer)
        ]

    # The first composition of a mixed report may still be uploading resources.
    # Start the pixel comparison only after the delivery impulse actually settles.
    start = time.perf_counter()
    while strip.property("awake") and time.perf_counter()-start < 3:
        spin(.03)
    original = positions()
    assert not strip.property("awake") and 24 <= strip.height() <= 32, (
        strip.height(), strip.property("awake"), strip.property("receiving"), positions()
    )
    count = strip.property("paintedFrames")
    body.setProperty("contentY", 0)
    spin(0.12)
    reference = bitmap(window.grabWindow())
    ratio = reference.width / window.width()
    upper = int(original[2] * ratio) - 1
    lower = round((original[2] + body.height()) * ratio) + 1
    bands = [
        (0, 0, reference.width, int(original[1] * ratio)),
        (0, round((original[1] + strip.height()) * ratio) + 1, reference.width, upper),
        (0, lower, reference.width, reference.height),
    ]
    # The render thread publishes the terminal frame independently of the QML timer.
    # Establish a stable pixel baseline before measuring motion caused by scrolling.
    stable_since = time.perf_counter()
    deadline = stable_since + 3
    while time.perf_counter() - stable_since < .22:
        window.update()
        spin(.03)
        current = bitmap(window.grabWindow())
        if any(ImageChops.difference(reference.crop(b), current.crop(b)).getbbox() for b in bands):
            stable_since = time.perf_counter()
        reference = current
        assert time.perf_counter() < deadline, "Terminal chrome did not settle"
    body.flick(0.0, -1600.0)
    offsets = []
    peak_delta = changed = 0
    for _ in range(9):
        spin(0.025)
        current = bitmap(window.grabWindow())
        offsets.append(round(body.property("contentY"), 1))
        assert positions() == original, (original, positions())
        for band in bands:
            expected, actual = reference.crop(band), current.crop(band)
            diff = ImageChops.difference(expected, actual)
            if diff.getbbox():
                channels = diff.convert("RGB").split()
                magnitude = ImageChops.lighter(channels[0], ImageChops.lighter(channels[1], channels[2]))
                delta = magnitude.getextrema()[1]
                changed += sum(magnitude.histogram()[1:])
                peak_delta = max(peak_delta, delta)
                # D3D can round antialiased glyph coverage differently when allocating
                # an atlas during a flick. Keep original evidence on a visible change.
                if delta > 3:
                    expected.save(out / (profile + "-failed-band-reference.png"))
                    actual.save(out / (profile + "-failed-band-current.png"))
                    diff.point(lambda v: min(255, v*8)).save(out / (profile + "-failed-band-difference.png"))
                    raise AssertionError((band, diff.getbbox(), offsets, delta, changed))
    assert max(offsets) > 10 and strip.property("calm"), offsets
    body.cancelFlick()
    return dict(
        band_positions=original,
        scroll_offsets=offsets,
        signal_height=strip.height(),
        protected_pixel_differences=changed,
        peak_channel_difference=peak_delta,
        calm_signal_frames=strip.property("paintedFrames") - count,
    )


def record_placement(panel, profile, out, spin, wait):
    """Inspect real HWNDs against rcWork, including the taskbar exclusion."""
    import win32api
    import win32gui

    window, notice = panel.overlay, panel.notification
    from marvin.ui.placement import foreground_screen

    panel.window.go("settings", "", 2)
    foreground = win32gui.GetForegroundWindow()
    if foreground:
        target = foreground_screen(panel.app)
        native = win32api.GetMonitorInfo(win32api.MonitorFromWindow(foreground, 2))["Monitor"]
        assert target and target.geometry().topLeft().toTuple() == native[:2]
    panel.preference("screen", "@active")
    panel.previewAnswer()
    spin(.3)

    def geometry(popup, anchor):
        hwnd = int(popup.winId())
        x, y, right, bottom = win32gui.GetWindowRect(hwnd)
        work = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Work"]
        left, top, end_x, end_y = work
        margin = round(panel.prefs.offset * popup.devicePixelRatio())
        extra_x, extra_y = end_x - left - (right - x), end_y - top - (bottom - y)
        expected_x = left + (margin, extra_x // 2, extra_x - margin)[anchor % 3]
        expected_y = top + (margin, extra_y // 2, extra_y - margin)[anchor // 3]
        assert abs(x - expected_x) <= 2 and abs(y - expected_y) <= 2, (anchor, (x,y,right,bottom), work)
        return [x,y,right,bottom]

    samples = []
    picker_images = []
    for index in range(9):
        click(panel.window, "anchor-" + str(index))
        mini = visual_item(panel.window, "placementThumbnail")
        wait(lambda: mini.property("column") == (index % 3)/2 and mini.property("row") == (index // 3)/2)
        rect = geometry(window, index)
        area = window.screen().availableGeometry()
        display = visual_item(panel.window, "placementMonitor")
        sx, sy = display.width()/area.width(), display.height()/area.height()
        expected = ((window.x()-area.x())*sx, (window.y()-area.y())*sy, window.width()*sx, window.height()*sy)
        actual = (mini.x(), mini.y(), mini.width(), mini.height())
        assert max(abs(a-b) for a,b in zip(expected,actual)) <= 1, (expected, actual)
        samples.append(dict(anchor=index, answer=rect, miniature=list(actual)))
        page = bitmap(panel.window.grabWindow())
        ratio = page.width / panel.window.width()
        origin = display.mapToScene(QPointF(0, 0))
        bounds = (origin.x(), origin.y(), origin.x() + display.width(), origin.y() + display.height())
        picker_images.append(page.crop(tuple(round(v * ratio) for v in bounds)))
    width, height = picker_images[0].size
    gallery = Image.new("RGB", (3 * width + 16, 3 * height + 16), "#101214")
    for index, shot in enumerate(picker_images):
        gallery.paste(shot, ((index % 3) * (width + 8), (index // 3) * (height + 8)))
    gallery.save(out / (profile + "-nine-positions.png"))
    assert panel.window.grabWindow().save(str(out / (profile + "-picker.png")))
    panel.updateOpenPreview(True)
    spin(.35)
    geometry(window, 8)
    panel.info.emit("Настройки сохранены")
    spin(.25)
    assert notice.isVisible() and not window.geometry().intersects(notice.geometry())
    assert window.screen().grabWindow(0).save(str(out / (profile + "-placement.png")))
    panel.closeAnswer("dismissed")
    for index in range(9):
        panel.preference("anchor", index)
        panel.previewNotification()
        spin(.04)
        samples[index]["notification"] = geometry(notice, index)
        assert notice.isVisible()
    (out / (profile + "-placement.json")).write_text(json.dumps(samples))
    notice.hide()
    panel.preference("screen", "")
    panel.preference("anchor", 0)


def run(panel, out, spin, wait, call, remote):
    win = panel.window
    panel.grant("message", True)
    panel.grant("operations", True)
    window = panel.overlay
    out = Path(out)
    panel.preference("animations", True)
    panel.setNumber("maxHeightPercent", 80)
    panel.setNumber("width", 475)
    panel.preference("widthMode", "adaptive")
    sample = json.loads(
        (Path(__file__).parents[1] / "docs/integration/rich-example.json").read_text(
            "utf8"
        )
    )
    def resize(width, height):
        from PySide6.QtTest import QSignalSpy
        frames = QSignalSpy(win.frameSwapped)
        win.resize(width, height)
        win.update()
        wait(lambda: win.isExposed() and (win.width(), win.height()) == (width, height) and frames.count())

    for profile in ("marvin", "covas"):
        win.go("settings", "", 5)
        spin(0.25)
        click(win, "profile-" + profile)
        win.go("overview", "", 0)
        spin(0.45)
        win.grabWindow().save(str(out / (profile + "-overview.png")))
        click(win, "assistantDiagnostics")
        spin(0.35)
        assert visual_item(win, "assistantConnectionAction").isVisible()
        win.grabWindow().save(str(out / (profile + "-diagnostics.png")))
        click(win, "assistantDiagnostics")
        spin(0.35)
        resize(768, 650)
        assert win.grabWindow().save(str(out / (profile + "-overview-compact.png")))
        resize(1272, 890)
        clip(
            out / (profile + "-wave.mp4"), 3, lambda: bitmap(win.grabWindow()), spin, 60
        )
        mid = "native-stream-" + profile
        initial = dict(
            op="create",
            title="Сводка измерений",
            source="Приёмочный стенд",
            response={"version": 1, "blocks": [sample["rich_response"]["blocks"][0]]},
        )

        def update(rev, data):
            return call(
                "marvin_update_message", dict(message_id=mid, revision=rev, update=data)
            )

        def overlay_frame():
            frame = Image.new("RGB", (980, 900), "#0c121a")
            if window.isVisible():
                frame.paste(bitmap(window.grabWindow()), (12, 12))
            return frame

        started = remote(
            "marvin_update_message", dict(message_id=mid, revision=1, update=initial)
        )
        clip(
            out / (profile + "-appear.mp4"),
            1.6,
            overlay_frame,
            spin,
            until=lambda: window.isExposed() and panel.acked == mid,
        )
        assert not started.result()["isError"]
        wait(lambda: panel.message.get("id") == mid and panel.acked == mid)
        timer = window.findChild(QObject, "answerTimer")
        assert not timer.property("running")
        small = window.height()
        small_width = window.width()
        window.grabWindow().save(str(out / (profile + "-stream-open.png")))
        position = window.position()
        click(window, "pinAnswer")
        trajectory = []
        resize_start = time.perf_counter()

        def record_size(*_):
            trajectory.append(
                [
                    round((time.perf_counter() - resize_start) * 1000, 1),
                    window.width(),
                    window.height(),
                ]
            )

        window.widthChanged.connect(record_size)
        window.heightChanged.connect(record_size)
        record_size()
        pending = remote(
            "marvin_update_message",
            dict(
                message_id=mid,
                revision=2,
                update={
                    "op": "append",
                    "blocks": sample["rich_response"]["blocks"][1:],
                },
            ),
        )
        clip(
            out / (profile + "-update.mp4"),
            2,
            overlay_frame,
            spin,
            until=lambda: panel.message.get("stream", {}).get("revision") == 2,
        )
        assert not pending.result()["isError"]
        wait(lambda: panel.message.get("stream", {}).get("revision") == 2)
        body = visual_item(window, "answerMarkdown")
        if body.property("revealing"):
            click(window, "revealAnswer")
        wait(lambda: not body.property("revealing"))
        spin(0.4)
        assert (
            window.width() > small_width
            and window.height() > small
            and window.property("pinned")
            and window.position() == position
        )
        window.widthChanged.disconnect(record_size)
        window.heightChanged.disconnect(record_size)
        assert len({w for _, w, _ in trajectory}) >= 3, trajectory
        (out / (profile + "-resize.json")).write_text(
            json.dumps(trajectory), encoding="utf8"
        )
        body = visual_item(window, "answerMarkdown")
        for name, fraction in (
            ("overview", 0),
            ("charts", 0.25),
            ("data", 0.55),
            ("detail", 1),
        ):
            body.setProperty(
                "contentY",
                round((body.property("contentHeight") - body.height()) * fraction),
            )
            spin(0.16)
            assert window.grabWindow().save(
                str(out / (profile + "-response-" + name + ".png"))
            )
        distance_from_end = (
            body.property("contentHeight") - body.height() - body.property("contentY")
        )
        update(
            3,
            dict(
                op="replace",
                index=0,
                block={"type": "heading", "text": "Измерения завершены"},
            ),
        )
        update(4, dict(op="finish"))
        wait(lambda: panel.message.get("stream", {}).get("state") == "complete")
        assert (
            window.property("pinned")
            and abs(
                body.property("contentHeight")
                - body.height()
                - body.property("contentY")
                - distance_from_end
            )
            < 3
            and window.position() == position
        ), (
            window.property("pinned"),
            window.position(),
            position,
            distance_from_end,
            body.property("contentY"),
            body.property("contentHeight"),
            body.height(),
        )
        click(window, "copyAnswer")
        assert "p95" in panel.app.clipboard().text()
        window.finish("dismissed")
        clip(out / (profile + "-dismiss.mp4"), 0.5, overlay_frame, spin)
        wait(lambda: not window.isVisible())
        state = call("marvin_get_stream_status", dict(message_id=mid))
        assert state["revision"] == 4 and state["stream_state"] == "complete"
        for kind, message in (
            (
                "short",
                {
                    "title": "Результат проверки",
                    "content_markdown": "Проверка завершена. Обе серии измерений сохранены.",
                },
            ),
            (
                "long",
                {
                    "title": "Протокол измерений",
                    "content_markdown": panel.longPreviewContent["content_markdown"],
                },
            ),
            ("mixed", sample),
        ):
            one_id = profile + "-oneshot-" + kind
            call(
                "marvin_show_message",
                dict(
                    message,
                    source="Приёмочный стенд",
                    message_id=one_id,
                    persistent=True,
                ),
            )
            wait(lambda: panel.acked == one_id and window.isExposed())
            body = visual_item(window, "answerMarkdown")
            wait(lambda: not body.property("revealing"), timeout=45)
            spin(0.25)
            assert window.grabWindow().save(str(out / (profile + "-" + kind + ".png")))
            if kind == "mixed":
                checked = verify_scroll_chrome(window, spin, out, profile)
                (out / (profile + "-clipping.json")).write_text(
                    json.dumps(checked), encoding="utf8"
                )
                body = visual_item(window, "answerMarkdown")
                for i, block in enumerate(sample["rich_response"]["blocks"]):
                    # Capture the beginning of each actual delegate, at native window size.
                    item = visual_item(window, "responseBlock-" + str(i))
                    body.setProperty(
                        "contentY",
                        max(
                            0,
                            min(
                                item.y(), body.property("contentHeight") - body.height()
                            ),
                        ),
                    )
                    spin(0.10)
                    assert window.grabWindow().save(
                        str(
                            out
                            / (
                                profile
                                + "-"
                                + str(i + 1).zfill(2)
                                + "-"
                                + block.get("kind", block["type"])
                                + ".png"
                            )
                        )
                    )
            panel.closeAnswer("dismissed")
            spin(0.1)
        error_id = profile + "-terminal-check"
        call(
            "marvin_update_message",
            dict(message_id=error_id, revision=1, update=initial),
        )
        wait(lambda: panel.acked == error_id)
        strip = visual_item(window, "answerSignal")
        assert strip.property("receiving") and strip.property("moving")
        panel.preference("animations", False)
        spin(0.08)
        assert not strip.property("moving")
        panel.preference("animations", True)
        spin(0.08)
        assert strip.property("moving")
        remote(
            "marvin_update_message",
            dict(
                message_id=error_id,
                revision=2,
                update={"op": "error", "detail": "Источник прекратил обновление."},
            ),
        )
        clip(
            out / (profile + "-stream-error.mp4"),
            1.6,
            overlay_frame,
            spin,
            until=lambda: panel.message.get("stream", {}).get("state") == "error",
        )
        wait(lambda: strip.property("failed") and not strip.property("awake"))
        assert not strip.property("receiving")
        window.grabWindow().save(str(out / (profile + "-stream-error.png")))
        panel.closeAnswer("dismissed")
        spin(0.13)
        if panel.app.platformName() == "windows":
            record_placement(panel, profile, out, spin, wait)
    geom = []

    def decision_frame():
        frame = Image.new("RGB", (830, 980), "#0c121a")
        if panel.consent.isVisible():
            img = bitmap(panel.consent.grabWindow())
            frame.paste(img, (8, 8))
            geom.append(
                (
                    panel.consent.width(),
                    panel.consent.height(),
                    panel.dialog.get("kind"),
                    panel.dialog.get("state"),
                )
            )
        return frame

    remote(
        "system_prepare_probe_markers",
        dict(idempotency_key="visual-approval", scope="user", slots=["A"], value=1),
    )
    wait(lambda: panel.dialog.get("kind") == "plan" and panel.presented)
    details = panel.consent.findChild(QObject, "planDetails")
    clip(out / "decision-plan.mp4", 0.45, decision_frame, spin)
    details.setProperty("expanded", True)
    clip(out / "decision-expand.mp4", 0.6, decision_frame, spin)
    details.setProperty("expanded", False)
    click(panel.consent, "approveDecision")
    clip(out / "decision-execution-result.mp4", 4.8, decision_frame, spin, 12)
    wait(lambda: panel.dialog.get("state") == "succeeded")
    decision_frame().save(out / "result.png")
    (out / "decision-geometry.json").write_text(
        json.dumps(list(dict.fromkeys(geom)), ensure_ascii=False), encoding="utf8"
    )
