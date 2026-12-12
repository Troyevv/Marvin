"""Dot Events never owns a receiver in a disposable PR Testing profile."""
from pathlib import Path

DOT_EVENTS_ISOLATION = 1
MARKER = ".pr-testing"


def is_test_profile(profile: Path) -> bool:
    # Preview launchers before isolation pass the same session path but no marker.
    return profile.match("pr-testing/session-*/profile") or (profile / MARKER).exists()
