"""Compare redacted state emitted by WotC before and after restoring a save."""

import argparse
from pathlib import Path

from marvin.gaming.protocol.xcom2 import Frame, MARKER


def checkpoints(path):
    passed = False
    frames = {}
    session = None
    with path.open("rb") as stream:
        for raw in stream:
            if b"MARVIN_GR_TEST_RULES FAIL" in raw:
                raise ValueError("GRTestRules reported FAIL")
            passed |= b"MARVIN_GR_TEST_RULES PASS" in raw
            marker = MARKER.match(raw.removeprefix(b"\xef\xbb\xbf"))
            if not marker or marker[1] != b"1" or not raw.endswith(b"\n"):
                continue
            frame = Frame.model_validate_json(marker.string[marker.end():])
            if frame.session != session:
                frames.clear()
                session = frame.session
            frames[frame.step, frame.magnetic] = frame
    return list(frames.values()), passed


def verify(before, after, research=None):
    original, passed = checkpoints(before)
    restored, restored_passed = checkpoints(after)
    if not (passed or restored_passed):
        raise ValueError("Run GRTestRules in WotC before capturing the trace")
    if len(original) < 2 or len(restored) < 2:
        raise ValueError("Capture at least two consecutive strategic steps in each run")
    first = original[-2:]
    second = restored[-2:]
    if first[0].session == second[0].session:
        raise ValueError("Use separate sessions before and after restoring the save")
    if any(frames[1].step != frames[0].step + 1 for frames in (first, second)):
        raise ValueError("Compare the saved state and the very next strategic step")
    if any(a.model_dump(exclude={"session"}) != b.model_dump(exclude={"session"})
           for a, b in zip(first, second)):
        raise ValueError("Restored game state or the next deterministic step differed")

    if research is not None:
        tech, _ = checkpoints(research)
        if not any(a.step == b.step and not a.magnetic and b.magnetic and a.regions == b.regions
                   for a, b in zip(tech, tech[1:])):
            raise ValueError("No magnetic research transition at the same strategic step")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--restored", type=Path, required=True)
    parser.add_argument("--research", type=Path)
    args = parser.parse_args()
    try:
        verify(args.before, args.restored, args.research)
    except ValueError as exc:
        parser.exit(1, f"Global Resistance: {exc}\n")
    print("Global Resistance: save restoration and deterministic next step matched")
    if args.research:
        print("Global Resistance: research changed at the same strategic step")


if __name__ == "__main__":
    main()
