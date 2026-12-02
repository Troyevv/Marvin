"""Production Qt windows, loopback Gateway and isolated storage. Recording is separate from timing."""

import json
import time
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject
from control_center_capture import click, visual_item
from identity_evidence import bitmap


def clip(path, seconds, snapshot, spin, rate=30, until=None):
    import imageio_ffmpeg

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
    writer.send(None)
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
        win.resize(768, 650)
        spin(0.3)
        win.grabWindow().save(str(out / (profile + "-overview-compact.png")))
        win.resize(1272, 890)
        spin(0.45)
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
        spin(0.4)
        assert (
            window.width() > small_width
            and window.height() > small
            and window.property("pinned")
            and window.position() == position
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
            spin(0.45)
            assert window.grabWindow().save(str(out / (profile + "-" + kind + ".png")))
            if kind == "mixed":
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
