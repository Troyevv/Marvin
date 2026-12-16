"""Own the loopback accept operation for the lifetime of the Runtime."""
import asyncio
import errno
import logging

import uvicorn

log = logging.getLogger(__name__)


class GatewayServer(uvicorn.Server):
    def __init__(self, config, listener):
        super().__init__(config)
        self.listener = listener
        self.failures = 0
        self.accepting = False

    async def serve_gateway(self, recover):
        # Keep Uvicorn's lifespan, connection tracking and graceful shutdown.
        # Passing the listener to create_server would give Proactor permission
        # to close it on the first failed AcceptEx (CPython 3.12).
        self.recover = recover
        self.listener.setblocking(False)
        self.listener.listen(self.config.backlog)
        await self.serve(sockets=[])

    async def main_loop(self):
        accepting = asyncio.create_task(self.accept_connections())
        try:
            await super().main_loop()
        finally:
            accepting.cancel()
            await asyncio.gather(accepting, return_exceptions=True)

    def protocol(self):
        return self.config.http_protocol_class(
            config=self.config, server_state=self.server_state, app_state=self.lifespan.state
        )

    async def accept_connections(self):
        loop = asyncio.get_running_loop()
        consecutive = 0
        self.accepting = True
        try:
            while not self.should_exit:
                try:
                    client, _ = await loop.sock_accept(self.listener)
                except OSError as exc:
                    if self.should_exit:
                        return
                    self.failures += 1
                    consecutive += 1
                    code = getattr(exc, "winerror", None)
                    transient = code in (64, 10053, 10054) or exc.errno in (
                        errno.ECONNABORTED, errno.ECONNRESET, errno.EINTR
                    )
                    if not transient or consecutive > 3 or self.listener.fileno() < 0:
                        log.error("Gateway accept stopped code=%s count=%d", code or exc.errno, consecutive)
                        return
                    log.warning("Gateway accept failed code=%s count=%d", code or exc.errno, consecutive)
                    self.recover()
                    await asyncio.sleep(0.05 * consecutive)
                    continue
                consecutive = 0
                try:
                    await loop.connect_accepted_socket(self.protocol, client)
                except OSError:
                    client.close()
                    log.warning("Gateway peer disconnected during setup")
                except BaseException:
                    client.close()
                    raise
        except Exception:
            log.exception("Gateway accept stopped")
        finally:
            self.accepting = False
