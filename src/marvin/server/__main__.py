"""Run the headless Core in the foreground with local MCP."""

import argparse
import asyncio
import json
import os
import signal
import sys
from pathlib import Path


async def serve(core, port, systemd, directory=None, provision=False, admin=None, policy_socket=None, gaming=False):
    from contextlib import AsyncExitStack
    from .linux import Linux
    from .n8n.history import read_file
    from .n8n.runtime import Browser, browser_listener, workflows
    from .transport import local_server

    async with (
        local_server(core, port, systemd=systemd) as (server, listener),
        AsyncExitStack() as stack,
    ):
        if gaming:
            from .gaming import Gaming
            await stack.enter_async_context(core.registry.provider(Gaming(core)))
        shell = None
        if not admin:
            await stack.enter_async_context(core.registry.provider(Linux(core)))
        else:
            unified = systemd and os.environ.get("MARVIN_UNIFIED_SHELL") == "1"
            shell = server.config.app.enable_shell() if unified else server.config.app.enable_admin(admin)
            if unified and os.environ.get("MARVIN_MOBILE_ADDRESS"):
                from .n8n.runtime import private
                shell.mobile_origin = "https://" + private(os.environ["MARVIN_MOBILE_ADDRESS"]) + ":18446"
            await stack.enter_async_context(core.registry.provider(shell))
            # The installer provisions a dedicated owner origin. Keep the
            # original shared P2-G setup for existing manual installations.
            if not directory or unified:
                settings = Browser.model_validate_json(read_file(admin / "browser.json"))
                await stack.enter_async_context(browser_listener(None, settings, admin, shell))
                # Never expose the same administrative session in P2-G.
                shell = None
        providers = await stack.enter_async_context(AsyncExitStack())
        await providers.enter_async_context(workflows(core, directory, provision, shell, policy_socket=policy_socket))
        active_shell = server.config.app.shell
        if systemd and active_shell and active_shell.unified and not directory:
            async def activate():
                nonlocal directory
                if directory is not None:
                    return
                target = Path("/var/lib/marvin-server/workflow-settings")
                await providers.aclose()
                try:
                    await providers.enter_async_context(workflows(core, target, True, policy_socket=policy_socket))
                    if core.registry.workflow_provider is None:
                        raise ValueError("needs_review")
                    directory = target
                except BaseException:
                    await providers.aclose()
                    await providers.enter_async_context(workflows(core, None, policy_socket=policy_socket))
                    raise
            active_shell.activate_workflows = activate

        if systemd:
            from .metadata import listener as metadata_listener
            from .link import listener as link_listener

            await stack.enter_async_context(metadata_listener(server.config.app))
            await stack.enter_async_context(link_listener(server.config.app))
            if active_shell and active_shell.unified and (cidr := os.environ.get("MARVIN_DEVICE_NETWORK")):
                from .private_link import managed
                await stack.enter_async_context(managed(server.config.app.gateway.devices, cidr, admin / "devices"))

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


def main():
    parser = argparse.ArgumentParser(description="Запуск ядра Marvin Server")
    parser.add_argument("--profile", required=True, type=Path, help="Отдельный каталог Marvin Server")
    parser.add_argument("--systemd", action="store_true", help="LoadCredential=marvin-route, 127.0.0.1:8766")
    parser.add_argument("--port", type=int, help="Автономный порт 127.0.0.1, по умолчанию выбирает ОС")
    parser.add_argument("--gaming", action="store_true", help="Подключить провайдер игровых данных")
    parser.add_argument("--admin", type=Path, help="Закрытый каталог административного подключения")
    parser.add_argument("--workflows", type=Path, help="Доверенный каталог настроек регистрации n8n")
    parser.add_argument("--provision-workflows", action="store_true", help="Только начальная подготовка каталога")
    args = parser.parse_args()
    if args.systemd:
        if not args.admin and os.environ.get("MARVIN_ADMIN_DIRECTORY"):
            args.admin = Path(os.environ["MARVIN_ADMIN_DIRECTORY"])
        if not args.workflows and os.environ.get("MARVIN_WORKFLOWS_DIRECTORY"):
            args.workflows = Path(os.environ["MARVIN_WORKFLOWS_DIRECTORY"])
    if args.provision_workflows and not args.workflows:
        parser.error("Укажите --workflows")
    if args.systemd and args.port not in (None, 8766):
        parser.error("Для службы требуется порт 8766")
    port = 8766 if args.systemd else args.port or 0
    if not 0 <= port <= 65535:
        parser.error("Требуется порт от 0 до 65535")
    if sys.platform != "linux":
        parser.error("Требуется Linux")

    import pysqlite3 as sql

    from .runtime import open_core

    try:
        with open_core(args.profile, create=not args.systemd) as core:
            gaming = args.gaming or args.systemd and os.environ.get("MARVIN_GAMING_ENABLED") == "1"
            policy_socket = args.profile.absolute().parent / "operator.sock" if args.systemd or gaming else None
            asyncio.run(serve(core, port, args.systemd, args.workflows, args.provision_workflows,
                              args.admin, policy_socket, gaming))
            # Only an orderly return after draining the listeners can hand off
            # this particular systemd invocation to a waiting offline restore.
            if args.systemd and (invocation := os.environ.get("INVOCATION_ID")):
                from marvin.core.storage import audit

                core.registry.core.run(audit, "server.handoff", invocation + ":" + core.instance_id)
    except BlockingIOError:
        parser.exit(1, "Профиль уже занят.\n")
    except (OSError, ValueError, RuntimeError, sql.Error) as exc:
        parser.exit(1, f"Не удалось запустить или остановить Core ({type(exc).__name__}). "
                       "Проверьте профиль, права, политику, SQLite, порт и секрет маршрута.\n")


if __name__ == "__main__":
    main()
