import asyncio
import multiprocessing
import time
from collections import deque
from uuid import uuid4

from marvin.core.models import now

from . import windows, worker
from .contracts import Snapshot, VisionFrame, VisionRecipient
from .targets import bind, verify


class DesktopCapture:
    def __init__(self, panel, check):
        self.panel, self.check = panel, check
        self.lock = asyncio.Lock()
        self.recent = deque(maxlen=24)
        self.phase = "idle"
        self.current = {}

    async def inventory(self, include_windows=True):
        state, _, _ = await asyncio.wait_for(
            asyncio.to_thread(windows.inventory, include_windows), timeout=3
        )
        return state

    async def acquire(self, bound, epoch, deadline, session_check=None):
        context = multiprocessing.get_context("spawn")
        rx, tx = context.Pipe(duplex=False)
        child = context.Process(
            target=worker.run,
            args=(tx, bound, self.panel.access, epoch, deadline),
            daemon=True,
        )
        try:
            child.start()
            tx.close()
            while not rx.poll():
                self.check("desktop_capture", epoch)
                if session_check is not None:
                    session_check()
                if time.monotonic() >= deadline:
                    raise ValueError("timeout")
                await asyncio.sleep(0.025)
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                error, png, stamps, metrics = await asyncio.to_thread(rx.recv)
            if time.monotonic() >= deadline:
                raise ValueError("timeout")
            if error:
                raise ValueError(error)
            return png, stamps, metrics
        finally:
            tx.close()
            if child.pid:
                if child.is_alive():
                    child.terminate()
                await asyncio.to_thread(child.join)
                child.close()
            rx.close()

    async def deliver(self, target, recipient: VisionRecipient, *, progress=None, local_turn=None, session_check=None):
        def stage(name):
            self.phase = name
            if progress is not None:
                progress("desktop." + name)

        if self.lock.locked():
            raise ValueError("busy")
        async with self.lock:
            epoch = self.check("desktop_capture")
            start = time.monotonic()
            deadline = local_turn.deadline if local_turn is not None else start + 38
            destination = recipient.destination
            if session_check is not None and (local_turn is not None or destination.route != "mcp_reply"):
                raise ValueError("permission_denied")
            entry = {
                "requested_at": now(),
                "route": destination.route,
                "snapshot_id": uuid4().hex,
                "recipient": destination.label,
            }

            def recheck():
                self.check("desktop_capture", epoch)
                if session_check is not None:
                    session_check()
                recipient.require_available()
                if recipient.destination != destination:
                    raise ValueError("permission_denied")
                if time.monotonic() >= deadline:
                    raise ValueError("timeout")

            try:
                recheck()
                self.current = entry
                stage("resolving")
                bound = bind(target, await self.inventory())
                box = bound.bounds
                geometry = f"{box.width} × {box.height} px · ({box.x}, {box.y})"
                entry.update(
                    source_id=bound.source_id, target=bound.label, geometry=geometry,
                    bounds=box.model_dump(), kind=bound.kind
                )
                if local_turn is not None:
                    # Only the authenticated panel can mint this single-use decision.
                    allowed = local_turn.consume(bound, recipient, destination, epoch)
                else:
                    # The local panel still enforces the selected source and capture protection.
                    if session_check is None:
                        stage("consent")
                    recheck()
                    allowed = await asyncio.to_thread(
                        self.panel.call,
                        "desktop_capture",
                        epoch,
                        {
                            "target": bound.label,
                            "geometry": geometry,
                            "recipient": destination.label,
                            "source_id": bound.source_id,
                            "session_approved": session_check is not None,
                        },
                    )
                approved_at = time.monotonic()
                if allowed is not True:
                    raise ValueError("permission_denied")
                stage("capturing")
                recheck()
                if local_turn is None:
                    verify(bound, await self.inventory(bool(bound.window)))
                recheck()
                png, stamps, metrics = await self.acquire(
                    bound, epoch, min(deadline, time.monotonic() + 8), session_check
                )
                recheck()
                verify(bound, await self.inventory(bool(bound.window)))
                recheck()
                metadata = Snapshot(
                    snapshot_id=entry["snapshot_id"],
                    source_id=bound.source_id,
                    kind=bound.kind,
                    bounds=box,
                    revision=bound.revision,
                    display_dpi={d.display_id: d.dpi for d in bound.displays},
                    window_dpi=bound.window.dpi if bound.kind == "window" else None,
                    captured_at=min(stamps),
                    frame_times=stamps,
                    png_bytes=len(png),
                    limitations=["protected_content_may_be_blank"]
                    + (["non_simultaneous_displays"] if len(stamps) > 1 else []),
                )
                stage("delivering")

                async def authorize_transfer():
                    recheck()
                    verify(bound, await self.inventory(bool(bound.window)))
                    recheck()

                result = await recipient.deliver(
                    VisionFrame(png, metadata), authorize_transfer
                )
                entry.update(
                    status="prepared", png_bytes=len(png),
                    metadata=metadata.model_dump(mode="json"),
                    after_consent_ms=round((time.monotonic() - approved_at) * 1000),
                    **metrics,
                )
                return result
            except asyncio.CancelledError:
                if self.phase == "consent":
                    self.panel.access.invalidate_capture()
                entry["status"] = "cancelled"
                raise
            except TimeoutError:
                entry["status"] = "timeout"
                raise
            except Exception as exc:
                entry["status"] = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    and str(exc)
                    in {
                        "timeout",
                        "permission_denied",
                        "unsupported",
                        "stale_target",
                        "busy",
                        "size_limit",
                    }
                    else "source_unavailable"
                )
                raise
            finally:
                entry["end_phase"] = self.phase
                self.phase = "idle"
                self.current = {}
                entry["elapsed_ms"] = round((time.monotonic() - start) * 1000)
                self.recent.appendleft(entry)
