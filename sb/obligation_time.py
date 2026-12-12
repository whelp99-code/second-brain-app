"""Explicit due values preserve local dates, source clocks, and DST offsets."""

from datetime import date, datetime, timedelta
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sb.life_contracts import LifeEventV1, LifeInputError
from sb.life_values import instant, zone


class DueFields(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    timezone: str
    original_text: Annotated[str, Field(min_length=1, max_length=4096)]

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        _ = zone(value)
        return value


class DateDueV1(DueFields):
    kind: Literal["date"]
    value: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]

    @field_validator("value")
    @classmethod
    def real_day(cls, value: str) -> str:
        _ = date.fromisoformat(value)
        return value


class InstantDueV1(DueFields):
    kind: Literal["instant"]
    value: Annotated[str, Field(max_length=64)]
    precision: Literal["minute", "exact"]

    @model_validator(mode="after")
    def explicit_local_time(self) -> "InstantDueV1":
        _ = instant(self.value)
        original = datetime.fromisoformat(self.value)
        local = original.astimezone(zone(self.timezone))
        if original.utcoffset() != local.utcoffset():
            raise ValueError("due offset does not exist in its original timezone")
        if self.precision == "minute" and (original.second or original.microsecond):
            raise ValueError("due has finer detail than its declared precision")
        return self


class RelativeDayDueV1(DueFields):
    kind: Literal["relative_days"]
    days: Annotated[int, Field(ge=0, le=3650)]


type DueInput = Annotated[
    DateDueV1 | InstantDueV1 | RelativeDayDueV1, Field(discriminator="kind")
]


class ResolvedDueV1(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    kind: Literal["date", "instant", "unresolved"]
    value: str | None
    original_timezone: str
    precision: Literal["day", "minute", "exact", "unknown"]
    original_text: str
    source_revision: int
    anchor_occurred_start: str | None


def resolve_due(due: DueInput, source: LifeEventV1) -> ResolvedDueV1:
    kind: Literal["date", "instant", "unresolved"]
    value: str | None
    precision: Literal["day", "minute", "exact", "unknown"]
    match due:
        case DateDueV1():
            kind, value, precision = "date", due.value, "day"
        case InstantDueV1():
            kind, value, precision = "instant", due.value, due.precision
        case RelativeDayDueV1():
            if source.occurred_start is None or source.time_precision in {"unknown", "range"}:
                kind, value, precision = "unresolved", None, "unknown"
            else:
                day = instant(source.occurred_start).astimezone(zone(due.timezone)).date()
                try:
                    value = (day + timedelta(days=due.days)).isoformat()
                except OverflowError as exc:
                    raise LifeInputError("LIFE_OBLIGATION_DUE_INVALID") from exc
                kind, precision = "date", "day"
    return ResolvedDueV1(
        kind=kind,
        value=value,
        original_timezone=due.timezone,
        precision=precision,
        original_text=due.original_text,
        source_revision=source.revision,
        anchor_occurred_start=source.occurred_start,
    )
