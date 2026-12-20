"""Checked cells, campaign identity and overview for the Paradox family."""

from decimal import Decimal, localcontext
import hashlib
import re

from ..projection import Projection, field, table
from .text import Group, require


def number(value):
    if value is None:
        return None
    require(isinstance(value, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,12})?", value))
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return "0" if value == "-0" else value


def difference(left, right):
    if left is None or right is None:
        return None
    with localcontext() as context:
        context.prec = 40
        return number(format(Decimal(number(left)) - Decimal(number(right)), "f"))


def identifier(value):
    require(isinstance(value, str) and re.fullmatch("[0-9]{1,15}", value), "missing_fields")
    return value


def unit_id(record):
    if not record or record.get("type") is None or record.get("id") is None:
        return None
    return identifier(record.get("type")) + ":" + identifier(record.get("id"))


def tag(value):
    require(isinstance(value, str) and re.fullmatch("[A-Z0-9_]{3,8}", value), "missing_fields")
    return value


def fingerprint(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:32]


def database():
    rows = {}

    def add(key, record):
        require(key not in rows and len(rows) < 150000, "resource_limit")
        if isinstance(record, Group):
            rows[identifier(key)] = record
        else:
            require(record == "none")

    return rows, add


class Campaign(Projection):
    encoding = "utf-8"
    metadata = ""
    views = ()
    empty_allowed = ()

    def __init__(self, profile):
        super().__init__(
            [v.model_copy(deep=True) for v in self.views]
            + [
                table(
                    "campaign",
                    "Кампания",
                    field("game", "Игра"),
                    field("date", "Игровая дата"),
                    field("campaign_id", "Ключ кампании"),
                    field("version", "Версия"),
                    field("format", "Формат"),
                    field("coverage", "Покрытие"),
                    field("comparison_key", "Ключ сравнения"),
                )
            ]
        )
        self.profile = profile

    def add(self, view, *values):
        super().add(view, *values)
        if view == "campaign" or None not in values:
            return
        for column, value in zip(self.views[view].fields, values, strict=True):
            if value is None:
                self.partial(view, f"missing.{view}.{column.field_id}")

    def finish(self, identity, primary, *metrics):
        game = self.profile.game_id
        key = fingerprint(game, identity) if isinstance(identity, str) and identity.strip() else None
        if not key:
            self.partial("campaign", "campaign_id_missing")
        for view in self.views:
            if view != "campaign" and view not in self.empty_allowed and not self.rows[view]:
                self.partial(view, "no_records")
        for descriptor, value in metrics:
            if value is None:
                self.partial(primary, "missing.metrics." + descriptor.field_id)
        partial = any(v.limitations for v in self.views.values())
        # A client can join only compatible snapshots. Never use row offsets,
        # dates, file names or display names as cross-revision identity.
        schemas = [f"{v.view_id}@{v.view_schema_version}" for v in self.views.values()]
        comparison = None
        if key and not partial:
            comparison = fingerprint(key, self.profile.version, self.version, *schemas)
        else:
            self.partial("campaign", "comparison_unavailable")
        self.add(
            "campaign",
            game,
            self.date,
            key,
            self.version,
            self.mode,
            "partial" if partial else "complete",
            comparison,
        )
        fields, values = zip(*metrics)
        self.section(table("metrics", "Игровое состояние", *fields), [values])
        view = self.views[primary]
        self.section(
            table("focus", view.title, field("date", "Игровая дата"), *view.fields),
            [[self.date, *self.rows[primary][0]]],
        )
        return self.export() | {"saved_from_file": True}
