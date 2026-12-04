"""Read-only synthetic image provider. Desktop decides consent for each transfer."""

from marvin.mcp.window import CONSENT_SECONDS, MAX_PNG

from .contracts import VisionInfo


class DotVisionProvider:
    def __init__(self, probe):
        self.probe = probe

    def ticket(self):
        epoch = self.probe.check("dot_image")
        self.probe.access.require_module("desktop", epoch)
        return epoch

    def describe(self):
        try:
            self.ticket()
            readiness = "consent_required"
        except ValueError:
            readiness = "permission_denied"
        return VisionInfo(
            readiness=readiness, timeout_seconds=CONSENT_SECONDS, max_bytes=MAX_PNG
        )

    def capture(self, response_format):
        epoch = self.ticket()
        reply = self.probe.capture(epoch, response_format, "dot_image")
        self.probe.check("dot_image", epoch)
        self.probe.access.require_module("desktop", epoch)
        return reply
