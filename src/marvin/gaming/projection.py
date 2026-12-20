"""Small, JSON-compatible projections shared by trusted adapters and XML profiles."""

from datetime import datetime
from decimal import Decimal
import re

from .models import Column, View

MAX_ROWS = 30000
MAX_OUTPUT = 8 * 1024 * 1024


def typed(field, value):
    if value is None and field.nullable:
        return None
    if field.type == "integer" and type(value) is int and abs(value) < 2**53:
        return value
    if field.type == "boolean" and type(value) is bool:
        return value
    if isinstance(value, str) and len(value) <= 256:
        if field.type == "string" or field.type == "enum" and value in field.enum_values:
            return value
        if field.type == "decimal" and re.fullmatch(r"-?(0|[1-9]\d*)(\.\d*[1-9])?", value, re.ASCII):
            return Decimal(value)
        if field.type == "timestamp" and value.endswith(("Z", "+00:00")):
            return datetime.fromisoformat(value)
    raise ValueError("invalid_argument")


def field(key, label, kind="string", unit=None):
    ops = ["eq", "in"]
    if kind == "string":
        ops.append("contains")
    if kind in ("integer", "decimal", "timestamp"):
        ops += ["gte", "lte"]
    return Column(field_id=key, label=label, type=kind, unit=unit, filter_ops=ops)


def table(name, title, *fields):
    return View(view_id=name, title=title, fields=list(fields))


class Projection:
    def __init__(self, views):
        self.views = {v.view_id: v for v in views}
        self.rows = {k: [] for k in self.views}
        self.sections = []
        self.saved = self.elapsed = self.version = None
        self.count = 0

    def version_label(self, value):
        return value

    def add(self, view, *values):
        self.count += 1
        if self.count > MAX_ROWS:
            raise ValueError("resource_limit")
        for f, value in zip(self.views[view].fields, values, strict=True):
            typed(f, value)
        self.rows[view].append(values)

    def partial(self, view, reason):
        descriptor = self.views[view]
        descriptor.completeness = "partial"
        if reason not in descriptor.limitations:
            descriptor.limitations.append(reason)

    def section(self, view, rows):
        self.sections.append(dict(view=view.model_dump(), rows=rows[:10], total=len(rows)))

    def export(self):
        return dict(
            views=[v.model_dump() for v in self.views.values()],
            rows=self.rows,
            sections=self.sections,
            saved=self.saved,
            elapsed=self.elapsed,
            version=self.version,
        )
