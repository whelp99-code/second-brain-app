"""K2 scan receipts and independent source coverage. No pipeline, no content."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Final, NotRequired

from pydantic import TypeAdapter
from typing_extensions import TypedDict

from sb.personal_observation import ObservationError, ScanReceiptV1, parse_scan_receipt
from sb.store import SourceCoverage
from sb.store.ledger import Ledger, LedgerCorrupt
from sb.store.life_rows import Row, integer, iter_rows, string

_RECEIPT_ROW: Final = TypeAdapter[Row](Row)
_RECEIPT_COLUMNS: tuple[str, ...] = (
    "scan_id",
    "source_id",
    "account_id",
    "started_at",
    "finished_at",
    "state",
    "checkpoint_before",
    "checkpoint_after",
    "scanned",
    "accepted",
    "unchanged",
    "filtered",
    "quarantined",
    "deferred",
    "retryable_errors",
    "permanent_errors",
    "coverage_start",
    "coverage_end",
    "next_scan_at",
    "remaining_known",
    "exhausted",
    "budget",
    "upstream_end_evidence",
)


class ScanSummary(TypedDict, closed=True):
    scan_id: str
    state: str
    finished_at: NotRequired[str]
    next_scan_at: NotRequired[str | None]
    coverage_start: NotRequired[str | None]
    coverage_end: NotRequired[str | None]
    accepted: int
    unchanged: int
    filtered: int
    quarantined: int
    deferred: int
    retryable_errors: int
    permanent_errors: int
    checkpoint_before_sha256: str | None
    checkpoint_after_sha256: str | None


class CoverageSnapshot(TypedDict, closed=True):
    captured: int
    parsed: int
    published: int
    searchable: int
    eligible: int
    recommendation_eligible: int
    accepted: int
    scanned: int
    last_state: str | None
    exhausted: bool
    last_scan: ScanSummary | None
    stage_counts_measured: bool


def checkpoint_for_receipt(checkpoint: str | None) -> str | None:
    """Preserve safe tokens and encode only legacy Markdown empty/C0 cursors."""
    if checkpoint is None or (checkpoint and all(ord(char) >= 32 for char in checkpoint)):
        return checkpoint
    from sb.connectors.markdown_vault import MarkdownVaultError, receipt_cursor

    try:
        return receipt_cursor(checkpoint)
    except MarkdownVaultError as exc:
        raise ObservationError("CHECKPOINT_INVALID") from exc


def record_scan_receipt(ledger: Ledger, receipt: ScanReceiptV1, *, cursor_updated_at: str) -> None:
    """Persist the receipt and the cursor checkpoint in one ledger transaction.

    ``ok`` does not imply ``exhausted``. A missing checkpoint cannot move the cursor.
    """
    checked = parse_scan_receipt(receipt.as_dict())
    if checked.checkpoint_after is None:
        raise ValueError("SCAN_CURSOR_REQUIRED")
    with ledger.transaction():
        ledger.set_cursor(checked.source_id, checked.checkpoint_after, cursor_updated_at)
        ledger.insert_scan_receipt(receipt_params(checked))


def set_stage_coverage(ledger: Ledger, source_id: str, coverage: SourceCoverage) -> None:
    """Store captured/parsed/published/searchable/eligible as separate facts."""
    counts = (
        coverage.captured,
        coverage.parsed,
        coverage.published,
        coverage.searchable,
        coverage.eligible,
    )
    if any(type(count) is not int or count < 0 for count in counts):
        raise ValueError("COVERAGE_COUNT_INVALID")
    ledger.set_stage_counts(source_id, *counts)


def list_scan_receipts(ledger: Ledger, source_id: str | None = None) -> tuple[ScanReceiptV1, ...]:
    return tuple(
        _receipt_from_row(_RECEIPT_ROW.validate_python(row, strict=True))
        for row in ledger.fetch_scan_receipt_rows(source_id)
    )


def assemble_coverage(
    receipts: Sequence[ScanReceiptV1],
    coverage: SourceCoverage,
    *,
    stage_counts_measured: bool = True,
) -> CoverageSnapshot:
    """Expose stage measures separately from scan accepted/exhausted."""
    last = receipts[-1] if receipts else None
    eligible = coverage.eligible
    return {
        "captured": coverage.captured,
        "parsed": coverage.parsed,
        "published": coverage.published,
        "searchable": coverage.searchable,
        "eligible": eligible,
        "recommendation_eligible": eligible,
        "accepted": sum(item.accepted for item in receipts),
        "scanned": sum(item.scanned for item in receipts),
        "last_state": None if last is None else last.state,
        "exhausted": False if last is None else last.exhausted,
        "stage_counts_measured": stage_counts_measured,
        "last_scan": None if last is None else {
            "scan_id": last.scan_id,
            "state": last.state,
            "finished_at": last.finished_at,
            "next_scan_at": last.next_scan_at,
            "coverage_start": last.coverage_start,
            "coverage_end": last.coverage_end,
            "accepted": last.accepted,
            "unchanged": last.unchanged,
            "filtered": last.filtered,
            "quarantined": last.quarantined,
            "deferred": last.deferred,
            "retryable_errors": last.retryable_errors,
            "permanent_errors": last.permanent_errors,
            "checkpoint_before_sha256": None if last.checkpoint_before is None else
                sha256(last.checkpoint_before.encode()).hexdigest(),
            "checkpoint_after_sha256": None if last.checkpoint_after is None else
                sha256(last.checkpoint_after.encode()).hexdigest(),
        },
    }


def coverage_by_source(vault_root: Path | str) -> dict[str, CoverageSnapshot]:
    """Read coverage without migrating and without returning source content."""
    path = Path(vault_root) / ".sb" / "ledger.db"
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            with iter_rows(conn, "SELECT name FROM sqlite_master WHERE type='table'") as rows:
                tables = {string(row[0]) for row in rows}
            totals, latest = (
                _load_receipt_summaries(conn) if "scan_receipt" in tables else ({}, {})
            )
            stages: Mapping[str, SourceCoverage] = (
                _load_stages(conn) if "source_stage_count" in tables else {}
            )
    except sqlite3.DatabaseError as exc:
        raise LedgerCorrupt(path=str(path), detail=str(exc)) from exc
    source_ids = sorted(set(totals) | set(latest) | set(stages))
    result: dict[str, CoverageSnapshot] = {}
    for source_id in source_ids:
        last = latest.get(source_id)
        snapshot = assemble_coverage(
            () if last is None else (last,),
            stages.get(source_id, SourceCoverage(0, 0, 0, 0, 0)),
            stage_counts_measured=source_id in stages,
        )
        if source_id in totals:
            accepted_sum, scanned_sum = totals[source_id]
            snapshot["accepted"] = accepted_sum
            snapshot["scanned"] = scanned_sum
        result[source_id] = snapshot
    return result


def empty_coverage() -> CoverageSnapshot:
    return assemble_coverage((), SourceCoverage(0, 0, 0, 0, 0), stage_counts_measured=False)


def receipt_params(receipt: ScanReceiptV1) -> tuple[str | int | None, ...]:
    payload = receipt.as_dict()
    values: list[str | int | None] = []
    for name in _RECEIPT_COLUMNS:
        value = payload[name]
        if name == "exhausted":
            values.append(1 if value else 0)
        elif value is None or isinstance(value, (str, int)):
            values.append(value)
        else:
            raise ValueError("SCAN_RECEIPT_INVALID")
    return tuple(values)


def _receipt_from_row(row: Row) -> ScanReceiptV1:
    payload: dict[str, str | int | float | bytes | bool | None] = {}
    for name, value in zip(_RECEIPT_COLUMNS, row, strict=True):
        if name == "exhausted":
            payload[name] = bool(value)
        else:
            payload[name] = value
    for name in ("checkpoint_before", "checkpoint_after"):
        checkpoint = payload[name]
        if isinstance(checkpoint, str):
            payload[name] = checkpoint_for_receipt(checkpoint)
    return parse_scan_receipt(payload)


def _load_receipt_summaries(
    conn: sqlite3.Connection,
) -> tuple[dict[str, tuple[int, int]], dict[str, ScanReceiptV1]]:
    totals: dict[str, tuple[int, int]] = {}
    with iter_rows(
        conn,
        "SELECT source_id, COALESCE(SUM(accepted), 0), COALESCE(SUM(scanned), 0) "
        + "FROM scan_receipt GROUP BY source_id",
    ) as rows:
        for row in rows:
            totals[string(row[0])] = (integer(row[1]), integer(row[2]))

    cols = ",".join(_RECEIPT_COLUMNS)
    latest_sql = (
        f"SELECT {cols} FROM ("
        f"SELECT {cols}, ROW_NUMBER() OVER ("
        "PARTITION BY source_id ORDER BY finished_at DESC, scan_id DESC"
        ") AS rn FROM scan_receipt"
        ") WHERE rn = 1"
    )
    latest: dict[str, ScanReceiptV1] = {}
    with iter_rows(conn, latest_sql) as rows:
        for row in rows:
            receipt = _receipt_from_row(row)
            latest[receipt.source_id] = receipt
    return totals, latest


def _load_stages(conn: sqlite3.Connection) -> Mapping[str, SourceCoverage]:
    with iter_rows(
        conn, "SELECT source_id, captured, parsed, published, searchable, eligible "
        + "FROM source_stage_count"
    ) as rows:
        return {
            string(row[0]): SourceCoverage(
                integer(row[1]), integer(row[2]), integer(row[3]),
                integer(row[4]), integer(row[5]),
            )
            for row in rows
        }
