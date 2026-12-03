"""One process per consented frame. The parent can terminate a stalled GPU call."""

import asyncio
import ctypes
import logging
import time
import traceback
from contextlib import ExitStack
from datetime import UTC, datetime

from .contracts import MAX_BYTES
from .targets import verify
from .windows import ensure_interactive, inventory, physical_pixels


def frame_time(relative):
    # WGC SystemRelativeTime and QueryPerformanceCounter share the QPC clock.
    ticks, frequency = ctypes.c_longlong(), ctypes.c_longlong()
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(frequency))
    ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(ticks))
    age = ticks.value / frequency.value - relative.total_seconds()
    return datetime.fromtimestamp(time.time() - age, UTC)


async def read_item(device, item, bounds, check):
    from PySide6.QtGui import QImage
    from winrt.windows.graphics.capture import Direct3D11CaptureFramePool
    from winrt.windows.graphics.directx import DirectXPixelFormat
    from winrt.windows.graphics.imaging import SoftwareBitmap

    bounds.check_size()
    size = item.size
    if (size.width, size.height) != (bounds.width, bounds.height):
        raise ValueError("stale_target")
    with ExitStack() as resources:
        pool = resources.enter_context(
            Direct3D11CaptureFramePool.create_free_threaded(
                device, DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED, 1, size
            )
        )
        session = resources.enter_context(pool.create_capture_session(item))
        check()
        session.start_capture()
        while (frame := pool.try_get_next_frame()) is None:
            await asyncio.sleep(0.01)
            check()
        resources.enter_context(frame)
        if frame.content_size.unpack() != size.unpack():
            raise ValueError("stale_target")
        timestamp = frame_time(frame.system_relative_time)
        bitmap = resources.enter_context(
            await SoftwareBitmap.create_copy_from_surface_async(frame.surface)
        )
        if (bitmap.pixel_width, bitmap.pixel_height) != (bounds.width, bounds.height):
            raise ValueError("stale_target")
        raw = bytearray(bounds.width * bounds.height * 4)
        bitmap.copy_to_buffer(raw)
        image = QImage(
            raw,
            bounds.width,
            bounds.height,
            bounds.width * 4,
            QImage.Format.Format_RGB32,
        )
        return image.copy(), timestamp


async def one_frame(bound, access, epoch, deadline):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage, QPainter
    from winrt.windows.graphics.capture import GraphicsCaptureSession
    from winrt.windows.graphics.capture.interop import (
        create_for_monitor,
        create_for_window,
    )
    from winrt.windows.graphics.directx.direct3d11.interop import (
        D3dDriverType,
        create_direct3d11_device,
    )

    def check():
        access.require("desktop_capture", epoch)
        if time.monotonic() >= deadline:
            raise ValueError("timeout")
        ensure_interactive()

    def validate():
        check()
        state, displays, windows = inventory(include_windows=bool(bound.window))
        verify(bound, state)
        return displays, windows

    handles, hwnds = validate()
    if not GraphicsCaptureSession.is_supported():
        raise ValueError("unsupported")
    # Bind WGC items to the resolved native objects, then verify their identities
    # again before starting any session. Never use a name-based API.
    if bound.kind == "window":
        sources = [(create_for_window(hwnds[bound.source_id]), bound.bounds)]
    else:
        sources = [
            (create_for_monitor(handles[d.display_id]), d.bounds)
            for d in bound.displays
        ]
    output = QImage(bound.bounds.width, bound.bounds.height, QImage.Format.Format_RGB32)
    output.fill(0xFF000000)
    stamps = []
    try:
        device = create_direct3d11_device()
    except OSError:
        # WARP is a software D3D device. WGC owns the exact same protected item.
        device = create_direct3d11_device(driver_type=D3dDriverType.WARP)
    with device:
        for item, rect in sources:
            validate()
            image, stamp = await read_item(device, item, rect, check)
            stamps.append(stamp)
            clip = bound.bounds.intersection(rect)
            with QPainter(output) as painter:
                painter.drawImage(
                    clip.x - bound.bounds.x,
                    clip.y - bound.bounds.y,
                    image,
                    clip.x - rect.x,
                    clip.y - rect.y,
                    clip.width,
                    clip.height,
                )
    validate()
    raw = QByteArray()
    stream = QBuffer(raw)
    stream.open(QIODevice.OpenModeFlag.WriteOnly)
    if not output.save(stream, "PNG"):
        raise ValueError("source_unavailable")
    if raw.size() > MAX_BYTES:
        raise ValueError("size_limit")
    validate()
    return bytes(raw), stamps


def run(channel, bound, access, epoch, deadline):
    import psutil

    start = time.monotonic()
    try:
        with physical_pixels():
            from winrt.runtime import ApartmentType, init_apartment, uninit_apartment

            init_apartment(ApartmentType.MULTI_THREADED)
            try:
                png, stamps = asyncio.run(one_frame(bound, access, epoch, deadline))
            finally:
                uninit_apartment()
        access.require("desktop_capture", epoch)
        proc = psutil.Process()
        cpu = proc.cpu_times()
        channel.send(
            (
                None,
                png,
                stamps,
                {
                    "worker_ms": round((time.monotonic() - start) * 1000),
                    "cpu_ms": round((cpu.user + cpu.system) * 1000),
                    "peak_rss_bytes": proc.memory_info().peak_wset,
                },
            )
        )
    except Exception as exc:  # noqa: BLE001 - only stable failure codes cross the worker pipe.
        code = (
            str(exc)
            if isinstance(exc, ValueError)
            and str(exc)
            in {
                "stale_target",
                "timeout",
                "permission_denied",
                "unsupported",
                "size_limit",
            }
            else "source_unavailable"
        )
        location = traceback.extract_tb(exc.__traceback__)[-1]
        logging.getLogger(__name__).warning(
            "Desktop capture failed in %s:%d (%s, HRESULT=%s)",
            location.name,
            location.lineno,
            type(exc).__name__,
            getattr(exc, "winerror", None),
        )
        channel.send((code, None, None, None))
    finally:
        channel.close()
