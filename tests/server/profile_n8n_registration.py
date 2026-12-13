"""Manual cProfile run for the installed Server wheel, without networking."""

import cProfile
import os
from pathlib import Path
import pstats
import statistics
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_n8n_catalogue import target
from test_n8n_registration import WorkflowCatalogue, commit, open_core, request


class SyntheticSource:
    def bind(self, proposal, snapshot):
        return target(proposal.n8n_workflow_id)

    def verify(self, manifest):
        pass


def main():
    with TemporaryDirectory() as tmp, open_core(Path(tmp) / "server") as core:
        core.set_policy("server_operations", "session")
        book = WorkflowCatalogue(core, credential_refs=frozenset({"alias"}), max_registered_workflows=128)
        book.connect(provision=True)
        reg = core.operations.registration
        reg.attach(book, SyntheticSource(), operator_uid=os.geteuid())
        samples = []
        profiler = cProfile.Profile()
        for index in range(128):
            item = request(cat=index, key=str(index), n8n_workflow_id=f"s{index}")
            profiler.enable()
            started = perf_counter()
            result = commit(reg, item)
            samples.append((perf_counter() - started) * 1000)
            profiler.disable()
            if result.state != "succeeded":
                raise RuntimeError(result.error)
        print(f"n={len(samples)} p50={statistics.median(samples):.2f}ms "
              f"p95={sorted(samples)[121]:.2f}ms total={sum(samples):.2f}ms")
        pstats.Stats(profiler).strip_dirs().sort_stats("cumtime").print_stats(
            r"\((encode|_view|_save|plan|execute|_verified_bytes|preview|_commit|authorize|validate_json|run)\)"
        )


if __name__ == "__main__":
    main()
