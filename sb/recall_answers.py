"""Bounded extraction of exact written answers from already authorized source text."""

import re
from datetime import date
from typing import Final, Literal, assert_never
from unicodedata import category

from sb.life_contracts import LifeInputError

WRITTEN_BODY_CHARS: Final = 4000


def date_excerpt(text: str) -> str:
    """Return a written date field, or a finite content-uncertainty outcome."""
    if len(text) >= WRITTEN_BODY_CHARS:
        raise LifeInputError("DATE_ANSWER_TEXT_BOUND")
    values: set[str] = set()
    for match in re.finditer(
        r"(?<![0-9A-Za-z_-])([0-9]{4}-[0-9]{2}-[0-9]{2})(?![0-9A-Za-z_-])", text,
    ):
        value = match.group(1)
        try:
            _ = date.fromisoformat(value)
        except ValueError:
            raise LifeInputError("DATE_ANSWER_INVALID") from None
        values.add(value)
    if not values:
        raise LifeInputError("DATE_ANSWER_ABSENT")
    if len(values) > 1:
        raise LifeInputError("DATE_ANSWER_AMBIGUOUS")
    value = next(iter(values))
    if re.search(rf"(?m)^[ \t]*날짜:[ \t]*{re.escape(value)}[ \t]*\r?$", text) is None:
        raise LifeInputError("DATE_ANSWER_UNSUPPORTED_FORM")
    return value


def written_field_excerpt(text: str, kind: Literal["assignee", "status"]) -> str:
    """Return one opaque written value, never a resolved person, state or instruction."""
    match kind:
        case "assignee":
            label, family = "담당자", "ASSIGNEE_FIELD"
        case "status":
            label, family = "상태", "STATUS_FIELD"
        case _:
            assert_never(kind)
    if len(text) >= WRITTEN_BODY_CHARS:
        raise LifeInputError(family + "_TEXT_BOUND")
    values: set[str] = set()
    invalid = False
    unsupported = False
    lines = text.split("\n")
    for index, physical in enumerate(lines):
        line = physical.removesuffix("\r") if index < len(lines) - 1 else physical
        indented = line.lstrip(" \t")
        if indented.startswith(label + ":"):
            value = indented[len(label) + 1:].strip(" \t")
            if (
                not 1 <= len(value) <= 160
                or any(category(char) in {"Cc", "Cf", "Zl", "Zp"} for char in value)
                or value[0].isspace() or value[-1].isspace()
            ):
                invalid = True
            else:
                values.add(value)
        elif re.search(label + r"[ \t]*[:：]", line) is not None:
            unsupported = True
    if invalid:
        raise LifeInputError(family + "_INVALID")
    if unsupported:
        raise LifeInputError(family + "_UNSUPPORTED_FORM")
    if len(values) > 1:
        raise LifeInputError(family + "_AMBIGUOUS")
    if not values:
        raise LifeInputError(family + "_ABSENT")
    return next(iter(values))
