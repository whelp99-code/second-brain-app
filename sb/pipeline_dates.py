"""Pure path, date, source-change, and citation helpers extracted from sb.pipeline."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from sb.store.cas import ContentAddressedStore
from sb.store.ledger import Ledger


def _dest(page_id: str) -> Path:
    return (
        Path(f"{page_id}.md")
        if page_id.startswith(("conflicts/", "daily/", "wiki/"))
        else Path("wiki") / f"{page_id}.md"
    )


def _as_date(stamp: str) -> date | None:
    try:
        normalized = stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone().date()


def _metadata_date(value: str | None) -> date | None:
    if value is None or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _calendar_day(token: str) -> date | None:
    """Parse a calendar day. Invalid dates and broken offsets are absent, not errors."""
    if len(token) == 10:
        try:
            return date.fromisoformat(token)
        except ValueError:
            return None
    normalized = token[:-1] + "+00:00" if token.endswith("Z") else token
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.date()


def _source_changed(ledger: Ledger, sources: tuple[tuple[str, str], ...]) -> bool:
    items = ledger.list_source_items()
    for origin, digest in sources:
        source_id, _sep, uri = origin.partition(":")
        if any(
            row.content_hash != digest
            for row in items
            if row.source_id == source_id and row.source_uri == uri
        ):
            return True
    return False


def _cite_line(source_id: str, source_uri: str, digest: str, text: str) -> str:
    return f"origin={source_id}:{source_uri} hash={digest} [^{digest[:8]}] text={text}"


def _blob_line(cas: ContentAddressedStore, digest: str, fallback: str) -> str:
    if not cas.exists(digest):
        return fallback
    lines = cas.get(digest).decode("utf-8", errors="replace").splitlines()
    return lines[0].strip() if lines and lines[0].strip() else fallback
