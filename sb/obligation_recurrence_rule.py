"""Explicit bounded DATE recurrence profile; unsupported RFC 5545 parts fail closed."""

import calendar
import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final

from sb.life_contracts import LifeInputError

_DAYS: Final = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_PARTS: Final = frozenset({
    "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH", "WKST",
})


class Frequency(StrEnum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    YEARLY = "YEARLY"


def _numbers(value: str, *, low: int, high: int) -> tuple[int, ...]:
    tokens = value.split(",")
    if not tokens or any(re.fullmatch(r"-?[0-9]{1,5}", token) is None for token in tokens):
        raise LifeInputError("LIFE_RRULE_INVALID")
    result = tuple(sorted({int(token) for token in tokens}))
    if any(not low <= number <= high or number == 0 for number in result):
        raise LifeInputError("LIFE_RRULE_INVALID")
    return result


@dataclass(frozen=True, slots=True)
class DateRule:
    frequency: Frequency
    interval: int
    count: int | None
    until: date | None
    weekdays: tuple[int, ...]
    monthdays: tuple[int, ...]
    months: tuple[int, ...]
    week_start: int
    normalized: str

    def matches(self, anchor: date, candidate: date) -> bool:
        if self.months and candidate.month not in self.months:
            return False
        if self.weekdays and candidate.weekday() not in self.weekdays:
            return False
        if self.monthdays:
            days = calendar.monthrange(candidate.year, candidate.month)[1]
            allowed = {day if day > 0 else days + day + 1 for day in self.monthdays}
            if candidate.day not in allowed:
                return False
        match self.frequency:
            case Frequency.DAILY:
                return (candidate - anchor).days % self.interval == 0
            case Frequency.WEEKLY:
                origin = anchor.toordinal() - (anchor.weekday() - self.week_start) % 7
                current = candidate.toordinal() - (candidate.weekday() - self.week_start) % 7
                return (
                    (current - origin) // 7 % self.interval == 0
                    and (bool(self.weekdays) or candidate.weekday() == anchor.weekday())
                )
            case Frequency.MONTHLY:
                distance = (candidate.year - anchor.year) * 12 + candidate.month - anchor.month
                return distance % self.interval == 0 and (
                    bool(self.weekdays or self.monthdays) or candidate.day == anchor.day
                )
            case Frequency.YEARLY:
                if (candidate.year - anchor.year) % self.interval != 0:
                    return False
                return (
                    (bool(self.months or self.weekdays or self.monthdays)
                     or candidate.month == anchor.month)
                    and (bool(self.weekdays or self.monthdays) or candidate.day == anchor.day)
                )


def parse_rule(value: str) -> DateRule:
    if not 1 <= len(value) <= 1024 or "\n" in value or "\r" in value:
        raise LifeInputError("LIFE_RRULE_INVALID")
    encoded = value.strip().upper().removeprefix("RRULE:")
    parts: dict[str, str] = {}
    for item in encoded.split(";"):
        key, separator, content = item.partition("=")
        if not separator or not content or key in parts:
            raise LifeInputError("LIFE_RRULE_INVALID")
        if key not in _PARTS:
            raise LifeInputError("LIFE_RRULE_PART_UNSUPPORTED")
        parts[key] = content
    try:
        frequency = Frequency(parts.get("FREQ", ""))
    except ValueError as exc:
        raise LifeInputError("LIFE_RRULE_FREQUENCY_UNSUPPORTED") from exc
    if "," in parts.get("INTERVAL", "") or "," in parts.get("COUNT", ""):
        raise LifeInputError("LIFE_RRULE_INVALID")
    interval_values = _numbers(parts.get("INTERVAL", "1"), low=1, high=1000)
    if len(interval_values) != 1 or ("COUNT" in parts and "UNTIL" in parts):
        raise LifeInputError("LIFE_RRULE_INVALID")
    counts = _numbers(parts["COUNT"], low=1, high=36600) if "COUNT" in parts else ()
    if len(counts) > 1:
        raise LifeInputError("LIFE_RRULE_INVALID")
    until = None
    if "UNTIL" in parts:
        if re.fullmatch(r"[0-9]{8}", parts["UNTIL"]) is None:
            raise LifeInputError("LIFE_RRULE_DATE_UNTIL_REQUIRED")
        try:
            until = date.fromisoformat(parts["UNTIL"])
        except ValueError as exc:
            raise LifeInputError("LIFE_RRULE_INVALID") from exc
    weekdays: tuple[int, ...] = ()
    if "BYDAY" in parts:
        tokens = parts["BYDAY"].split(",")
        if any(token not in _DAYS for token in tokens):
            raise LifeInputError("LIFE_RRULE_ORDINAL_DAY_UNSUPPORTED")
        weekdays = tuple(sorted({_DAYS.index(token) for token in tokens}))
    monthdays = _numbers(parts["BYMONTHDAY"], low=-31, high=31) if "BYMONTHDAY" in parts else ()
    months = _numbers(parts["BYMONTH"], low=1, high=12) if "BYMONTH" in parts else ()
    week_start = parts.get("WKST", "MO")
    if (
        week_start not in _DAYS
        or ("WKST" in parts and frequency != Frequency.WEEKLY)
        or (frequency == Frequency.WEEKLY and monthdays)
    ):
        raise LifeInputError("LIFE_RRULE_INVALID")
    canonical = {"FREQ": frequency.value, "INTERVAL": str(interval_values[0])}
    if counts:
        canonical["COUNT"] = str(counts[0])
    if until is not None:
        canonical["UNTIL"] = f"{until.year:04d}{until.month:02d}{until.day:02d}"
    if weekdays:
        canonical["BYDAY"] = ",".join(_DAYS[day] for day in weekdays)
    if monthdays:
        canonical["BYMONTHDAY"] = ",".join(str(day) for day in monthdays)
    if months:
        canonical["BYMONTH"] = ",".join(str(month) for month in months)
    if frequency == Frequency.WEEKLY:
        canonical["WKST"] = week_start
    return DateRule(
        frequency, interval_values[0], counts[0] if counts else None, until,
        weekdays, monthdays, months, _DAYS.index(week_start),
        ";".join(f"{key}={canonical[key]}" for key in sorted(canonical)),
    )
