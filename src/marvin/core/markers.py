"""Bounded R1.3 acceptance action. No caller-supplied object names or registry paths."""

import os
from typing import Annotated, Literal

from pydantic import Field

from .config import Model

Slot = Literal["A", "B"]
Scope = Literal["user", "machine"]
Value = Annotated[int, Field(strict=True, ge=0, le=1)]


class Step(Model, frozen=True):
    slot: Slot
    before: Value | None
    after: Value | None


class MarkerRegistry:
    def read(self, scope, slot):
        if os.name != "nt":
            raise ValueError("unsupported")
        import winreg as reg

        root = {"user": reg.HKEY_CURRENT_USER, "machine": reg.HKEY_LOCAL_MACHINE}[scope]
        name = {"A": "MarvinR13ProbeA", "B": "MarvinR13ProbeB"}[slot]
        with reg.OpenKey(
            root, "Software", access=reg.KEY_QUERY_VALUE | reg.KEY_WOW64_64KEY
        ) as key:
            try:
                value, kind = reg.QueryValueEx(key, name)
            except FileNotFoundError:
                return None
            if kind != reg.REG_DWORD or value not in (0, 1):
                raise ValueError("stale_target")
            return value

    def apply(self, plan, step, digest, authorize):
        if plan.scope == "machine":
            from .elevation import apply_elevated

            return apply_elevated(plan, step, digest, authorize)
        import winreg as reg

        name = {"A": "MarvinR13ProbeA", "B": "MarvinR13ProbeB"}[step.slot]
        with reg.OpenKey(
            reg.HKEY_CURRENT_USER,
            "Software",
            access=reg.KEY_SET_VALUE | reg.KEY_WOW64_64KEY,
        ) as key:
            if self.read("user", step.slot) != step.before:
                raise ValueError("stale_target")
            authorize()
            if step.after is None:
                reg.DeleteValue(key, name)
            else:
                reg.SetValueEx(key, name, 0, reg.REG_DWORD, step.after)
