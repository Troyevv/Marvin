"""National Bank of Kazakhstan. Keep source nominal and date separate from Steam facts."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from xml.etree import ElementTree

from pydantic import AwareDatetime, Field, model_validator

from .models import DisplayFx, Estimate, Model, Money, Quote

RSS = "https://nationalbank.kz/rss/get_rates.cfm"
TABLE = "https://nationalbank.kz/ru/exchangerates/ezhednevnye-oficialnye-rynochnye-kursy-valyut"
KZ = timezone(timedelta(hours=5))  # Kazakhstan nationwide since March 2024, including Windows without tzdata


class Preferences(Model):
    mode: Literal["off", "manual", "auto"] = "off"
    adjustment: Decimal = Field(Decimal(0), ge=-50, le=50, decimal_places=2)
    manual: Decimal | None = Field(None, gt=0, max_digits=18, decimal_places=12)
    until: AwareDatetime | None = None
    share_manual: bool = False

    @model_validator(mode="after")
    def check_manual(self):
        if self.mode == "manual" and (not self.manual or not self.until):
            raise ValueError("invalid_argument")
        return self


def local_day(now):
    return datetime.fromtimestamp(now, KZ).date()


def parse_nbk(content, expected=None):
    if b"<!DOCTYPE" in content.upper():
        raise ValueError("invalid_quote")
    root = ElementTree.fromstring(content)
    rows = root.findall("./item" if root.tag == "rates" else "./channel/item")
    (row,) = [r for r in rows if r.findtext("title") == "RUB"]
    day = datetime.strptime(root.findtext("date") or row.findtext("pubDate"), "%d.%m.%Y").replace(tzinfo=KZ)
    if expected is not None and day.date() != expected:
        raise ValueError("invalid_quote_date")
    nominal = int(row.findtext("quant"))
    value = Decimal(row.findtext("description"))
    if not value.is_finite() or not 0 < value <= 1000000 or not 0 < nominal <= 100000:
        raise ValueError("invalid_quote")
    return day.astimezone(UTC).timestamp(), nominal, str(value)


def decimal(value):
    return format(value.quantize(Decimal("0.000000000001"), rounding=ROUND_HALF_UP).normalize(), "f")


def display(db, country, prefs, configured, now, local):
    def missing(reason):
        return DisplayFx(state="unavailable", reason=reason)

    if prefs.mode == "off":
        return DisplayFx(state="disabled", reason="disabled")
    if country != "KZ":
        return missing("unsupported_pair")
    if prefs.mode == "manual":
        if not local and not prefs.share_manual:
            return missing("permission_denied")
        quote = Quote(
            source="manual",
            rate=decimal(prefs.manual),
            effective_rate=decimal(prefs.manual),
            configured_at=configured,
            valid_until=prefs.until,
            adjustment_pct="0",
        )
    else:
        row = db.execute(
            "SELECT * FROM fx WHERE effective<=? ORDER BY effective DESC LIMIT 1", (now,)
        ).fetchone()
        if not row:
            return missing("missing")
        rate = Decimal(row["nominal"]) / Decimal(row["value"])
        start = datetime.fromtimestamp(row["effective"], KZ)
        quote = Quote(
            source="nbk",
            source_url=TABLE,
            rate=decimal(rate),
            adjustment_pct=str(prefs.adjustment),
            effective_rate=decimal(rate * (1 + prefs.adjustment / 100)),
            effective_date=start.date(),
            checked_at=row["checked"],
            valid_until=(start + timedelta(hours=96)).astimezone(UTC),
        )
    if quote.valid_until.timestamp() <= now:
        return missing("expired")
    return DisplayFx(state="available", quote=quote)


def estimate(price, fx):
    if not price or not fx.quote or price.currency != "KZT":
        return None
    minor = Decimal(price.current.minor) * Decimal(fx.quote.effective_rate)
    return Estimate(
        amount=Money(currency="RUB", scale=2, minor=int(minor.to_integral_value(rounding=ROUND_HALF_UP)))
    )
