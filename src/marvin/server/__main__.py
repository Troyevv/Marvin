"""Run the headless Core in the foreground with local MCP."""

from marvin.core.language import entrypoint, tr

import argparse
import asyncio
import json
import os
import signal
import sys
from pathlib import Path


async def serve(core, port, systemd, directory=None, provision=False, admin=None, policy_socket=None):
    from contextlib import AsyncExitStack
    from .linux import Linux
    from .n8n.history import read_file
    from .n8n.runtime import Browser, browser_listener, workflows
    from .transport import local_server

    async with (
        local_server(core, port, systemd=systemd) as (server, listener),
        AsyncExitStack() as stack,
    ):
        shell = None
        if not admin:
            await stack.enter_async_context(core.registry.provider(Linux(core)))
        else:
            shell = server.config.app.enable_admin(admin)
            await stack.enter_async_context(core.registry.provider(shell))
            if not directory:
                settings = Browser.model_validate_json(read_file(admin / "browser.json"))
                await stack.enter_async_context(browser_listener(None, settings, admin, shell))
        await stack.enter_async_context(workflows(core, directory, provision, shell, policy_socket=policy_socket))

        if systemd:
            from .metadata import listener as metadata_listener
            from .link import listener as link_listener

            await stack.enter_async_context(metadata_listener(server.config.app))
            await stack.enter_async_context(link_listener(server.config.app))

        def stop(*_):
            server.should_exit = True

        # Uvicorn re-raises the captured signal after draining the listener.
        # Return through Jobs.stop and open_core's final audit on either signal.
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, stop)
        listener.listen()
        print(json.dumps({"device_id": core.device_id, "instance_id": core.instance_id,
                          "port": listener.getsockname()[1]}), flush=True)
        await server.serve(sockets=[listener])


@entrypoint
def main():
    from marvin.core import language
    initial = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    initial.add_argument("--profile", type=Path, default=Path("/var/lib/marvin-server/state"))
    profile = initial.parse_known_args()[0].profile
    language.activate(language.resolve(language.server_profile(profile)))
    parser = argparse.ArgumentParser(description=tr("server.__main__", "Start Marvin Server Core"))
    parser.add_argument("--profile", required=True, type=Path, help=tr("server.__main__", "Separate Marvin Server directory"))
    parser.add_argument("--systemd", action="store_true", help="LoadCredential=marvin-route, 127.0.0.1:8766")
    parser.add_argument("--port", type=int, help=tr("server.__main__", "Standalone 127.0.0.1 port, selected by OS by default"))
    parser.add_argument("--admin", type=Path, help=tr("server.__main__", "Private administrative connection directory"))
    parser.add_argument("--workflows", type=Path, help=tr("server.__main__", "Trusted n8n registration settings directory"))
    parser.add_argument("--provision-workflows", action="store_true", help=tr("server.__main__", "Initial directory setup only"))
    args = parser.parse_args()
    if args.systemd:
        if not args.admin and os.environ.get("MARVIN_ADMIN_DIRECTORY"):
            args.admin = Path(os.environ["MARVIN_ADMIN_DIRECTORY"])
        if not args.workflows and os.environ.get("MARVIN_WORKFLOWS_DIRECTORY"):
            args.workflows = Path(os.environ["MARVIN_WORKFLOWS_DIRECTORY"])
    if args.provision_workflows and not args.workflows:
        parser.error(tr("server.__main__", "Specify --workflows"))
    if args.systemd and args.port not in (None, 8766):
        parser.error(tr("server.__main__", "Service requires port 8766"))
    port = 8766 if args.systemd else args.port or 0
    if not 0 <= port <= 65535:
        parser.error(tr("server.__main__", "Port must be between 0 and 65535"))
    if sys.platform != "linux":
        parser.error(tr("server.__main__", "Linux required"))

    import pysqlite3 as sql

    from .runtime import open_core

    try:
        with open_core(args.profile, create=not args.systemd) as core:
            if language.server_profile(args.profile) == args.profile and not (args.profile / language.FILE).exists():
                language.save(args.profile, language.current())
            policy_socket = args.profile.absolute().parent / "operator.sock" if args.systemd else None
            asyncio.run(serve(core, port, args.systemd, args.workflows, args.provision_workflows,
                              args.admin, policy_socket))
            # Only an orderly return after draining the listeners can hand off
            # this particular systemd invocation to a waiting offline restore.
            if args.systemd and (invocation := os.environ.get("INVOCATION_ID")):
                from marvin.core.storage import audit

                core.registry.core.run(audit, "server.handoff", invocation + ":" + core.instance_id)
    except BlockingIOError:
        parser.exit(1, tr("server.__main__", "Profile in use.\n"))
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, tr("server.__main__", "Could not start or stop Core ({0}). Check profile, permissions, policy, SQLite, port and route secret.\n").format(type(exc).__name__))


if __name__ == "__main__":
    main()
