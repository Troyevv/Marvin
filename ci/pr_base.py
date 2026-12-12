"""Resolve the base of the exact pull_request tree checked out by Actions."""
import re
import subprocess


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def tested_base(pr, tested_merge):
    event_base, head = pr["base"]["sha"], pr["head"]["sha"]
    for label, value in (("merge", tested_merge), ("base", event_base), ("head", head)):
        if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{40}", value):
            raise ValueError(f"PR: некорректный SHA {label}")
    actual, *parents = git("show", "-s", "--format=%H %P", "HEAD").split()
    if actual != tested_merge:
        raise ValueError(f"PR: checkout {actual} не совпадает с проверяемым merge {tested_merge}")
    if len(parents) != 2 or parents[0] == parents[1]:
        raise ValueError(f"PR: у {actual} ожидаются два разных родителя, получены {parents}")
    base, second = parents
    if second != head:
        raise ValueError(f"PR: второй родитель {second} не совпадает с head {head}")
    if base != event_base:
        # The event can predate another PR landing. Verify the immutable first
        # parent against the target history, never diff against a moving tip.
        ref = "refs/heads/" + pr["base"]["ref"]
        try:
            git("check-ref-format", ref)
            depth = ["--unshallow"] if git("rev-parse", "--is-shallow-repository") == "true" else []
            git("fetch", "--no-tags", "--filter=blob:none", *depth, "origin", ref)
        except subprocess.CalledProcessError as error:
            raise ValueError(f"PR: не удалось подтвердить первого родителя {base} по истории {ref}") from error
        if base not in git("rev-list", "--first-parent", "FETCH_HEAD").splitlines():
            raise ValueError(f"PR: первый родитель {base} не подтверждён историей {ref}")
        if subprocess.run(["git", "merge-base", "--is-ancestor", event_base, base]).returncode:
            raise ValueError(f"PR: база события {event_base} не является предком первого родителя {base}")
    print(f"PR merge={actual} base={base} head={head} event_base={event_base}")
    return base
