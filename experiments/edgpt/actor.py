"""Synthetic-profile pilot. Requests come only from the benchmark's inherited pipes."""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))
from pydantic import BaseModel  # Common dependency already loaded in the host.
import psutil


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode() + b"\n"


def send(obj):
    sys.stdout.buffer.write(encode(obj))
    sys.stdout.buffer.flush()


async def receive():
    line = await asyncio.to_thread(sys.stdin.buffer.readline, 1024 * 1024)
    if not line or not line.endswith(b"\n"):
        raise EOFError("incomplete frame")
    return json.loads(line)


class Local:
    async def open(self, profile, source):
        from marvin.core.storage import Store
        from marvin.core.modules import EventBus
        from marvin.edgpt.module import EDGPT
        self.store = Store(profile, "edgpt")
        self.module = EDGPT(self.store, EventBus(), source)
        await self.module.start()
        async with asyncio.timeout(45):
            while self.module.metrics.get("records") != 32 or not self.module.metrics.get("complete"):
                if self.module.error:
                    raise RuntimeError(self.module.error)
                await asyncio.sleep(.005)
            while not (await self.call("page"))["up_to_date"]:
                await asyncio.sleep(.005)
        return {"pid": os.getpid(), "records": self.module.metrics["records"]}

    async def call(self, kind):
        if kind == "ping":
            return {"ok": True}
        if kind == "page":
            return self.module.queries.page("observations", None, None, 20, fields=True)
        raise ValueError(kind)

    async def close(self):
        await self.module.stop()
        self.store.close()


class Remote:
    async def open(self, profile, source):
        exe = HERE / json.loads((HERE / "module.json").read_text())["python"]
        self.process = await asyncio.create_subprocess_exec(
            str(exe), "-IB", str(HERE / "actor.py"), "worker", str(profile), str(source),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=1024 * 1024)
        return await self.read()

    async def read(self):
        async with asyncio.timeout(60):
            line = await self.process.stdout.readline()
        if not line:
            raise RuntimeError("child exited")
        return json.loads(line)

    async def call(self, kind):
        self.process.stdin.write(encode(kind))
        await self.process.stdin.drain()
        return await self.read()

    async def close(self):
        await self.call("stop")
        assert await self.process.wait() == 0


async def run(mode, profile, source):
    service = Remote() if mode == "split" else Local()
    start = time.perf_counter_ns()
    result = await service.open(profile, source)
    result["host_pid"] = os.getpid()
    result["enable_ms"] = (time.perf_counter_ns() - start) / 1e6
    send(result)
    try:
        while True:
            command = await receive()
            if command == "stop":
                break
            if mode == "worker":
                send(await service.call(command))
                continue
            assert command == "measure"
            results = {}
            for kind in ("ping", "page"):
                timings = []
                for i in range(220):
                    start = time.perf_counter_ns()
                    value = await service.call(kind)
                    elapsed = (time.perf_counter_ns() - start) / 1e6
                    if i >= 20:
                        timings.append(elapsed)
                    if kind == "page":
                        assert len(value["rows"]) == 20 and value["up_to_date"]
                    await asyncio.sleep(0)
                results[kind] = {"ms": timings, "response_bytes": len(encode(value))}
            send(results)
    finally:
        await service.close()
    send({"stopped": True})


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])))
