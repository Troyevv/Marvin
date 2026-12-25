"""Expand an explicitly selected directory into a bounded, reviewable list of steps."""

import stat

from marvin.core.file_plan import FileStep
from .file_scope import FileTargetDenied, file_info, is_link, stamp


def tree_plan(scope, change, token):
    if (
        change.method not in {"copy", "move", "delete", "recycle"}
        or change.text is not None
    ):
        raise ValueError("invalid_argument")
    transfer = change.method in {"copy", "move"}
    if transfer != (change.destination is not None):
        raise ValueError("invalid_argument")
    root, _ = scope.current(token)
    with scope.pinned(change.path, token, directory=True) as src:
        if root == src:
            raise ValueError("permission_denied")
        if transfer:
            with scope.pinned(change.destination, token) as destination:
                if (
                    destination.is_relative_to(src)
                    or destination.exists()
                    or destination.is_symlink()
                ):
                    raise ValueError("stale_target")
        else:
            destination = None
    steps = []

    def add(step):
        if len(steps) >= 32:
            raise ValueError("queue_full")
        steps.append((step, None))

    def visit(folder):
        if len(folder.relative_to(src).parts) >= 32:
            raise ValueError("queue_full")
        rel = str(folder.relative_to(root))
        with scope.pinned(rel, token, directory=True):
            original = stamp(folder.stat())
            if destination:
                to = destination / folder.relative_to(src)
                add(
                    FileStep(
                        method="create_directory",
                        path=str(to.relative_to(root)),
                        before=None,
                        bytes=0,
                    )
                )
            # The limit applies during enumeration, including a directory with many entries.
            children = []
            for item in folder.iterdir():
                if scope.blocked(item):
                    raise FileTargetDenied("protected")
                if len(children) >= 32:
                    raise ValueError("queue_full")
                children.append(item)
            for item in sorted(children):
                info = item.lstat()
                if is_link(info) or info.st_dev != original.device:
                    raise FileTargetDenied("link_or_special")
                if stat.S_ISDIR(info.st_mode):
                    visit(item)
                else:
                    before = file_info(item)
                    target = (
                        str((destination / item.relative_to(src)).relative_to(root))
                        if destination
                        else None
                    )
                    add(
                        FileStep(
                            method=change.method,
                            path=str(item.relative_to(root)),
                            destination=target,
                            before=before,
                            bytes=before.size,
                        )
                    )
            if change.method != "copy":
                add(
                    FileStep(
                        method="remove_empty_directory",
                        path=rel,
                        before=original,
                        bytes=0,
                    )
                )

    visit(src)
    return steps
