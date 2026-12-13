"""One Linux owner and one Gateway group, also when the admin route is enabled."""

from threading import Lock

from marvin.core.modules import Module


class Linux(Module):
    def __init__(self, core):
        super().__init__(core.registry.catalog.modules["linux"], {})
        self.core = core
        self.access = core.registry.access
        self.session = None
        self._build = Lock()
        self._published = None

    async def start(self):
        from .tools import tools

        self._reads = tools(self.core)
        self._published = None
        await super().start()

    def command_tools(self):
        raise ValueError("permission_denied")

    def publish(self, session=None):
        # Like n8n, serialize schema builders, never compile under LocalAccess.lock.
        with self._build:
            with self.access.lock:
                if self.state != "running":
                    return
                reads = tuple(t for t in self._reads if self.access.live[t.grant].value)
                # A normal request can keep guarded admin bindings but must never
                # publish them itself. Gateway checks the route on every use.
                if self._published and self._published[0] == reads and (
                        session is None or session == self._published[1]):
                    return
                commands = self.command_tools() if session else ()
            self.core.registry.gateway.replace_group(self, reads + commands)
            with self.access.lock:
                if session is None or session == self.session:
                    self._published = reads, session
