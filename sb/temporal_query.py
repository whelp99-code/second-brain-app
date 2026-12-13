"""Korean + English temporal expression extraction and proximity scoring for 4-way recall."""

from __future__ import annotations

import calendar
import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final


@dataclass(frozen=True, slots=True)
class TemporalWindow:
    start_date: str
    end_date: str
    label: str
    matched_text: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "start_date": self.start_date,
            "end_date": self.end_date,
            "label": self.label,
            "matched_text": self.matched_text,
        }


_ISO_FULL_RE: Final = re.compile(r"\b(20\d{2})[-./](\d{1,2})[-./](\d{1,2})\b")
_KR_FULL_RE: Final = re.compile(r"(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_ISO_YM_RE: Final = re.compile(r"\b(20\d{2})[-./](\d{1,2})\b")
_KR_YM_RE: Final = re.compile(r"(20\d{2})\s*년\s*(\d{1,2})\s*월")
_QUARTER_RE: Final = re.compile(r"(?:(20\d{2})\s*년?\s*)?(?:Q([1-4])\b|([1-4])\s*분기)", re.IGNORECASE)
_HALF_RE: Final = re.compile(r"(?:(20\d{2})\s*년?\s*)?(상반기|하반기)")
_KR_MONTH_RE: Final = re.compile(r"(?<!\d)(1[0-2]|0?[1-9])\s*월")
_KR_YEAR_RE: Final = re.compile(r"(20\d{2})\s*년")
_RECENT_DAYS_RE: Final = re.compile(r"(?:최근\s*(\d{1,3})\s*일|(?:last|past)\s+(\d{1,3})\s+days?)", re.IGNORECASE)
_RECENT_WEEKS_RE: Final = re.compile(r"(?:최근\s*(\d{1,2})\s*주|(?:last|past)\s+(\d{1,2})\s+weeks?)", re.IGNORECASE)
_RECENT_MONTHS_RE: Final = re.compile(
    r"(?:최근\s*(\d{1,2})\s*(?:개월|달)|(?:last|past)\s+(\d{1,2})\s+months?)",
    re.IGNORECASE,
)
_EN_MONTHS: Final[dict[str, int]] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}
_EN_MONTH_RE: Final = re.compile(
    r"\b(" + "|".join(sorted(_EN_MONTHS.keys(), key=len, reverse=True)) + r")(?:\s+(20\d{2}))?\b",
    re.IGNORECASE,
)


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _shift_months(ref: date, months_back: int) -> date:
    total = ref.year * 12 + (ref.month - 1) - months_back
    year, month0 = divmod(total, 12)
    month = month0 + 1
    day = min(ref.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    m = re.match(r"^\s*(\d{4})-(\d{2})-(\d{2})", value)
    if not m:
        return None
    return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def extract_temporal_window(
    query: str,
    *,
    reference_date: date | None = None,
) -> TemporalWindow | None:
    """Extract an explicit or relative date window from a Korean or English query."""
    text = query.strip()
    if not text:
        return None
    ref = reference_date if reference_date is not None else datetime.now(UTC).date()
    lower = text.casefold()

    # 1. Explicit YYYY-MM-DD / YYYY년 M월 D일
    for pat in (_ISO_FULL_RE, _KR_FULL_RE):
        m = pat.search(text)
        if m:
            dt = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if dt is not None:
                iso = dt.isoformat()
                return TemporalWindow(iso, iso, f"day:{iso}", m.group(0))

    # 2. Explicit YYYY-MM / YYYY년 M월
    for pat in (_ISO_YM_RE, _KR_YM_RE):
        m = pat.search(text)
        if m:
            y, mo = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12:
                s, e = _month_bounds(y, mo)
                return TemporalWindow(s.isoformat(), e.isoformat(), f"month:{y:04d}-{mo:02d}", m.group(0))

    # 3. Relative N days / weeks / months
    m = _RECENT_DAYS_RE.search(text)
    if m:
        n = max(1, min(int(m.group(1) or m.group(2)), 365))
        s = ref - timedelta(days=n)
        return TemporalWindow(s.isoformat(), ref.isoformat(), f"recent_{n}d", m.group(0))

    m = _RECENT_WEEKS_RE.search(text)
    if m:
        n = max(1, min(int(m.group(1) or m.group(2)), 52))
        s = ref - timedelta(days=n * 7)
        return TemporalWindow(s.isoformat(), ref.isoformat(), f"recent_{n}w", m.group(0))

    m = _RECENT_MONTHS_RE.search(text)
    if m:
        n = max(1, min(int(m.group(1) or m.group(2)), 36))
        s = _shift_months(ref, n)
        return TemporalWindow(s.isoformat(), ref.isoformat(), f"recent_{n}m", m.group(0))

    # 4. Relative Korean / English named periods
    if "오늘" in text or re.search(r"\btoday\b", lower):
        iso = ref.isoformat()
        return TemporalWindow(iso, iso, "today", "오늘" if "오늘" in text else "today")

    if "어제" in text or re.search(r"\byesterday\b", lower):
        iso = (ref - timedelta(days=1)).isoformat()
        return TemporalWindow(iso, iso, "yesterday", "어제" if "어제" in text else "yesterday")

    if "그제" in text or "그저께" in text:
        iso = (ref - timedelta(days=2)).isoformat()
        return TemporalWindow(iso, iso, "two_days_ago", "그제")

    if any(k in text for k in ("이번 주", "이번주", "금주")) or re.search(r"\bthis\s+week\b", lower):
        monday = ref - timedelta(days=ref.weekday())
        sunday = monday + timedelta(days=6)
        return TemporalWindow(monday.isoformat(), sunday.isoformat(), "this_week", "이번 주")

    if any(k in text for k in ("지난주", "지난 주", "전주")) or re.search(r"\blast\s+week\b", lower):
        monday = ref - timedelta(days=ref.weekday() + 7)
        sunday = monday + timedelta(days=6)
        return TemporalWindow(monday.isoformat(), sunday.isoformat(), "last_week", "지난주")

    if any(k in text for k in ("이번 달", "이번달", "금월")) or re.search(r"\bthis\s+month\b", lower):
        s, e = _month_bounds(ref.year, ref.month)
        return TemporalWindow(s.isoformat(), e.isoformat(), "this_month", "이번 달")

    if any(k in text for k in ("지난달", "지난 달", "전월")) or re.search(r"\blast\s+month\b", lower):
        prev_year = ref.year if ref.month > 1 else ref.year - 1
        prev_month = ref.month - 1 if ref.month > 1 else 12
        s, e = _month_bounds(prev_year, prev_month)
        return TemporalWindow(s.isoformat(), e.isoformat(), "last_month", "지난달")

    if any(k in text for k in ("올해", "금년")) or re.search(r"\bthis\s+year\b", lower):
        return TemporalWindow(f"{ref.year:04d}-01-01", f"{ref.year:04d}-12-31", "this_year", "올해")

    if any(k in text for k in ("작년", "지난해")) or re.search(r"\blast\s+year\b", lower):
        y = ref.year - 1
        return TemporalWindow(f"{y:04d}-01-01", f"{y:04d}-12-31", "last_year", "작년")

    # 5. Quarters & Halves
    m = _QUARTER_RE.search(text)
    if m:
        y = int(m.group(1)) if m.group(1) else ref.year
        q = int(m.group(2) or m.group(3))
        start_m = (q - 1) * 3 + 1
        end_m = start_m + 2
        s, _ = _month_bounds(y, start_m)
        _, e = _month_bounds(y, end_m)
        return TemporalWindow(s.isoformat(), e.isoformat(), f"quarter:{y:04d}-Q{q}", m.group(0))

    m = _HALF_RE.search(text)
    if m:
        y = int(m.group(1)) if m.group(1) else ref.year
        if m.group(2) == "상반기":
            return TemporalWindow(f"{y:04d}-01-01", f"{y:04d}-06-30", f"half:{y:04d}-H1", m.group(0))
        return TemporalWindow(f"{y:04d}-07-01", f"{y:04d}-12-31", f"half:{y:04d}-H2", m.group(0))

    # 6. Month-only (Korean or English)
    m = _KR_MONTH_RE.search(text)
    if m:
        mo = int(m.group(1))
        y = ref.year if mo <= ref.month else ref.year - 1
        s, e = _month_bounds(y, mo)
        return TemporalWindow(s.isoformat(), e.isoformat(), f"month:{y:04d}-{mo:02d}", m.group(0))

    m = _EN_MONTH_RE.search(text)
    if m:
        mo = _EN_MONTHS[m.group(1).casefold()]
        y = int(m.group(2)) if m.group(2) else (ref.year if mo <= ref.month else ref.year - 1)
        s, e = _month_bounds(y, mo)
        return TemporalWindow(s.isoformat(), e.isoformat(), f"month:{y:04d}-{mo:02d}", m.group(0))

    # 7. Explicit year ("2026년")
    m = _KR_YEAR_RE.search(text)
    if m:
        y = int(m.group(1))
        return TemporalWindow(f"{y:04d}-01-01", f"{y:04d}-12-31", f"year:{y:04d}", m.group(0))

    return None


def strip_temporal_text(query: str, window: TemporalWindow | None) -> str:
    """Remove the matched temporal phrase from `query` so lexical/graph arms match core topic terms."""
    if window is None or not window.matched_text:
        return query.strip()
    cleaned = query.replace(window.matched_text, " ", 1)
    cleaned = re.sub(r"\b(?:in|on|from|during|for|of)\s*$", "", cleaned.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;?.!")
    return cleaned


def temporal_proximity(
    item_date_str: str | None,
    window: TemporalWindow,
    *,
    decay_days: float = 30.0,
) -> float:
    """Compute proximity score in [0.0, 1.0] for an ISO date string relative to a TemporalWindow."""
    dt = parse_iso_date(item_date_str)
    start = parse_iso_date(window.start_date)
    end = parse_iso_date(window.end_date)
    if dt is None or start is None or end is None:
        return 0.0
    if start <= dt <= end:
        return 1.0
    gap = (start - dt).days if dt < start else (dt - end).days
    return float(math.exp(-gap / max(decay_days, 1.0)))
