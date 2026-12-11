"""Bounded query-only normalization; source text and quoted groups stay literal."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal, assert_never
from unicodedata import normalize

from sb.life_contracts import LifeInputError
from sb.life_values import day_window, zone
from sb.search_errors import SearchQueryError
from sb.search_query import LexicalQuery, group_sources


def query_variants(query: str) -> tuple[str, ...]:
    """Keep the original first, with at most three explicit question variants."""
    groups = group_sources(query, unique=False)
    if not groups:
        return (query,)
    normalized = [
        source if source.startswith('"') else normalize("NFC", source)
        for source, _ in groups
    ]
    variants = [query, " ".join(normalized)]
    # Only an unquoted terminal question mark opens the bounded particle profile.
    if not normalized[-1].startswith('"') and normalized[-1].endswith("?"):
        bare = [*normalized[:-1], normalized[-1][:-1]]
        if bare[-1]:
            variants.append(" ".join(bare))
            stripped: list[str] = []
            for term in bare:
                stem = term[:-1]
                if (
                    not term.startswith('"') and term[-1] in "은는을를의"
                    and len(stem) >= 2 and all("가" <= char <= "힣" for char in stem)
                ):
                    stripped.append(stem)
                else:
                    stripped.append(term)
            variants.append(" ".join(stripped))
    return tuple(dict.fromkeys(variants))


@dataclass(frozen=True, slots=True)
class WrittenQuestion:
    kind: Literal["date", "assignee", "status"]
    subject: str


def written_question(query: str) -> WrittenQuestion | None:
    """Parse one explicit written-field family, preserving original subject slices."""
    tokens = query.split(maxsplit=1)
    marker = tokens[0] if tokens else ""
    if marker not in ("[date-answer-v1]", "[assignee-field-v1]", "[status-field-v1]"):
        return None
    kind: Literal["date", "assignee", "status"]
    match marker:
        case "[date-answer-v1]":
            kind = "date"
        case "[assignee-field-v1]":
            kind = "assignee"
        case "[status-field-v1]":
            kind = "status"
        case _:
            assert_never(marker)
    match kind:
        case "date":
            terminal, code = "날짜는?", "LIFE_DATE_ANSWER_INTENT_INVALID"
        case "assignee":
            terminal, code = "담당자는?", "LIFE_ASSIGNEE_FIELD_INTENT_INVALID"
        case "status":
            terminal, code = "상태는?", "LIFE_STATUS_FIELD_INTENT_INVALID"
        case _:
            assert_never(kind)
    try:
        _ = LexicalQuery.parse(query)
        groups = group_sources(query, unique=False)
    except SearchQueryError as exc:
        raise LifeInputError("LIFE_QUERY_INVALID") from exc
    subject = [source for source, _ in groups[1:-1]]
    if (
        not subject
        or normalize("NFC", groups[-1][0]) != terminal
        or any(
            source.startswith('"') or "?" in source or source == marker
            for source in subject
        )
    ):
        raise LifeInputError(code)
    return WrittenQuestion(kind, " ".join(subject))


def recent_days(query: str, anchor: datetime) -> tuple[str, datetime, datetime]:
    """Extract one unquoted recent-days-v1 phrase; the supplied anchor owns the clock."""
    try:
        groups = group_sources(query, unique=False)
    except SearchQueryError as exc:
        raise LifeInputError("LIFE_QUERY_INVALID") from exc
    phrases: list[tuple[int, int]] = []
    for index, (source, _) in enumerate(groups[:-1]):
        following = groups[index + 1][0]
        if source.startswith('"') or following.startswith('"') or normalize("NFC", source) != "최근":
            continue
        count = normalize("NFC", following)
        if re.fullmatch(r"\d+일\??", count) is None:
            continue
        if (
            re.fullmatch(r"(?:[1-9]|[12][0-9]|3[01])일\??", count) is None
            or count.endswith("?") and index + 1 != len(groups) - 1
        ):
            raise LifeInputError("LIFE_TIME_INTENT_INVALID")
        phrases.append((index, int(count.removesuffix("?").removesuffix("일"))))
    if len(phrases) != 1:
        raise LifeInputError("LIFE_TIME_INTENT_INVALID")
    index, days = phrases[0]
    remainder = " ".join(
        source for position, (source, _) in enumerate(groups)
        if position not in {index, index + 1}
    )
    if not remainder:
        raise LifeInputError("LIFE_QUERY_INVALID")
    upper = anchor.astimezone(UTC)
    try:
        lower = upper - timedelta(days=days)
    except OverflowError as exc:
        raise LifeInputError("LIFE_TIME_INTENT_INVALID") from exc
    return remainder, lower, upper


def yesterday(
    query: str, anchor: datetime, timezone: str,
) -> tuple[str, datetime, datetime] | None:
    """One explicit local calendar day, with original quoted slices left literal."""
    try:
        _ = LexicalQuery.parse(query)
        groups = group_sources(query, unique=False)
    except SearchQueryError as exc:
        raise LifeInputError("LIFE_QUERY_INVALID") from exc
    matches = [
        index for index, (source, _) in enumerate(groups)
        if not source.startswith('"') and normalize("NFC", source) in {"어제", "어제?"}
    ]
    if not matches:
        return None
    if len(matches) != 1:
        raise LifeInputError("LIFE_TIME_INTENT_INVALID")
    index = matches[0]
    if groups[index][0].endswith("?") and index != len(groups) - 1:
        raise LifeInputError("LIFE_TIME_INTENT_INVALID")
    remainder = " ".join(source for position, (source, _) in enumerate(groups) if position != index)
    if not remainder:
        raise LifeInputError("LIFE_QUERY_INVALID")
    tz = zone(timezone)
    try:
        today = anchor.astimezone(tz).date()
        previous = today - timedelta(days=1)
        lower, upper = day_window(previous.isoformat(), timezone)
        if (
            lower >= upper
            or lower.astimezone(tz).replace(tzinfo=None) != datetime.combine(previous, time.min)
            or upper.astimezone(tz).replace(tzinfo=None) != datetime.combine(today, time.min)
        ):
            raise LifeInputError("LIFE_TIME_INTENT_INVALID")
    except LifeInputError as exc:
        if exc.code == "LIFE_DAY_INVALID":
            raise LifeInputError("LIFE_TIME_INTENT_INVALID") from exc
        raise
    except (ValueError, OverflowError) as exc:
        raise LifeInputError("LIFE_TIME_INTENT_INVALID") from exc
    return remainder, lower, upper
