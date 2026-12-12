"""Scan receipts share the cursor transaction; coverage stages stay independent."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from sb.connectors.markdown_vault import decode_source_cursor
from sb.life_values import instant, parse_event
from sb.obligation_contracts import (
    ObligationCriterionV1,
    ObligationSourceV1,
    ObligationStateV2,
)
from sb.obligation_time import DateDueV1, resolve_due
from sb.personal_observation import ScanReceiptV1, parse_scan_receipt
from sb.recommendation_selection import select
from sb.source_coverage import (
    assemble_coverage,
    coverage_by_source,
    list_scan_receipts,
    receipt_params,
    record_scan_receipt,
    set_stage_coverage,
)
from sb.store import SourceCoverage
from sb.store.ledger import Ledger
from tests.test_life_contracts import NOW, payload, policy

_AT = "2026-09-28T00:00:00.000Z"


def _receipt(**changes: object) -> ScanReceiptV1:
    payload: dict[str, object] = {
        "scan_id": "scan-1",
        "source_id": "mail",
        "account_id": "synthetic-account",
        "started_at": "2026-09-23T00:00:00.000Z",
        "finished_at": "2026-09-23T00:01:00.000Z",
        "state": "ok",
        "checkpoint_before": "cursor-1",
        "checkpoint_after": "cursor-2",
        "scanned": 0,
        "accepted": 0,
        "unchanged": 0,
        "filtered": 0,
        "quarantined": 0,
        "deferred": 0,
        "retryable_errors": 0,
        "permanent_errors": 0,
        "coverage_start": None,
        "coverage_end": None,
        "next_scan_at": None,
        "remaining_known": None,
        "exhausted": False,
        "budget": 100,
        "upstream_end_evidence": None,
    }
    payload.update(changes)
    return parse_scan_receipt(payload)


def test_scan_receipt_recorded_in_same_transaction_as_cursor(tmp_path: Path) -> None:
    receipt = _receipt()
    with Ledger(tmp_path) as ledger:
        with pytest.raises(RuntimeError, match="abort"), ledger.transaction():
            record_scan_receipt(ledger, receipt, cursor_updated_at=_AT)
            raise RuntimeError("abort")
        assert ledger.get_cursor("mail") is None
        assert list_scan_receipts(ledger, "mail") == ()
        record_scan_receipt(ledger, receipt, cursor_updated_at=_AT)
        assert ledger.get_cursor("mail") == "cursor-2"
        assert list_scan_receipts(ledger, "mail") == (receipt,)


def test_scan_without_stage_measurement_is_not_measured_zero(tmp_path: Path) -> None:
    receipt = _receipt(scanned=2, accepted=2)
    with Ledger(tmp_path) as ledger:
        record_scan_receipt(ledger, receipt, cursor_updated_at=_AT)

    view = coverage_by_source(tmp_path)["mail"]

    assert view["accepted"] == 2
    assert view["stage_counts_measured"] is False


def test_unchanged_scan_creates_ok_receipt_with_zero_accepted(tmp_path: Path) -> None:
    receipt = _receipt(scanned=4, accepted=0, unchanged=4, state="ok", exhausted=False)
    with Ledger(tmp_path) as ledger:
        record_scan_receipt(ledger, receipt, cursor_updated_at=_AT)
        stored = list_scan_receipts(ledger, "mail")
    assert stored == (receipt,)
    assert stored[0].state == "ok"
    assert stored[0].accepted == 0
    assert stored[0].unchanged == 4
    assert stored[0].exhausted is False


def test_ok_and_exhausted_are_independent(tmp_path: Path) -> None:
    ok_only = _receipt(scan_id="scan-ok", state="ok", exhausted=False, remaining_known=3)
    exhausted = _receipt(
        scan_id="scan-end",
        source_id="files",
        state="ok",
        exhausted=True,
        remaining_known=0,
        upstream_end_evidence="scan-proof:continuation-end",
        checkpoint_before="end-1",
        checkpoint_after="end-2",
    )
    with Ledger(tmp_path) as ledger:
        record_scan_receipt(ledger, ok_only, cursor_updated_at=_AT)
        record_scan_receipt(ledger, exhausted, cursor_updated_at=_AT)
        stored_ok = list_scan_receipts(ledger, "mail")[0]
        stored_end = list_scan_receipts(ledger, "files")[0]
    assert stored_ok.state == "ok" and stored_ok.exhausted is False
    assert stored_end.state == "ok" and stored_end.exhausted is True
    assert stored_ok.exhausted is not stored_end.exhausted


def test_partial_cap_disabled_failed_states_and_count_sums(tmp_path: Path) -> None:
    partial = _receipt(
        scan_id="scan-partial",
        state="partial",
        scanned=2,
        accepted=1,
        deferred=1,
        budget=2,
        remaining_known=5,
        exhausted=False,
    )
    disabled = _receipt(
        scan_id="scan-disabled",
        source_id="disabled-source",
        state="disabled",
        checkpoint_before="held",
        checkpoint_after="held",
        scanned=0,
        accepted=0,
        budget=None,
        exhausted=False,
    )
    failed = _receipt(
        scan_id="scan-failed",
        source_id="failed-source",
        state="failed",
        scanned=3,
        accepted=1,
        permanent_errors=2,
        exhausted=False,
        checkpoint_before="fail-1",
        checkpoint_after="fail-2",
    )
    with Ledger(tmp_path) as ledger:
        for item in (partial, disabled, failed):
            record_scan_receipt(ledger, item, cursor_updated_at=_AT)
        stored = {row.scan_id: row for row in list_scan_receipts(ledger)}
    assert stored["scan-partial"].state == "partial"
    assert stored["scan-partial"].budget == stored["scan-partial"].scanned
    assert stored["scan-disabled"].state == "disabled"
    assert stored["scan-disabled"].scanned == 0
    assert stored["scan-failed"].state == "failed"
    for row in stored.values():
        assert (
            row.accepted
            + row.unchanged
            + row.filtered
            + row.quarantined
            + row.deferred
            + row.retryable_errors
            + row.permanent_errors
            == row.scanned
        )
    assert stored["scan-partial"].exhausted is False
    assert stored["scan-disabled"].exhausted is False
    assert stored["scan-failed"].exhausted is False


def test_coverage_exposes_captured_parsed_published_searchable_eligible_separately(
    tmp_path: Path,
) -> None:
    receipt = _receipt(scanned=9, accepted=9, unchanged=0)
    stages = SourceCoverage(captured=4, parsed=3, published=2, searchable=1, eligible=0)
    with Ledger(tmp_path) as ledger:
        record_scan_receipt(ledger, receipt, cursor_updated_at=_AT)
        set_stage_coverage(ledger, "mail", stages)
        view = assemble_coverage(list_scan_receipts(ledger, "mail"), stages)
    assert view["captured"] == 4
    assert view["parsed"] == 3
    assert view["published"] == 2
    assert view["searchable"] == 1
    assert view["eligible"] == 0
    assert view["recommendation_eligible"] == 0
    assert view["accepted"] == 9
    distinct = {
        view["captured"],
        view["parsed"],
        view["published"],
        view["searchable"],
        view["eligible"],
        view["accepted"],
    }
    assert len(distinct) == 6


@pytest.mark.parametrize("path", [None, "tab\tand\nnewline.md"])
def test_legacy_receipts_are_read_without_mutating_stored_checkpoints(
    tmp_path: Path, path: str | None,
) -> None:
    legacy = "" if path is None else f"{len(path)}:{path}5:token"
    row = list(receipt_params(_receipt()))
    row[6] = row[7] = legacy
    with Ledger(tmp_path) as ledger:
        ledger.insert_scan_receipt(tuple(row))
        ledger.set_cursor("mail", legacy, _AT)
        before = ledger.fetch_scan_receipt_rows("mail")
        stored = list_scan_receipts(ledger, "mail")[0]
        assert stored.checkpoint_before == stored.checkpoint_after
        checkpoint = stored.checkpoint_after
        assert checkpoint and all(ord(char) >= 32 for char in checkpoint)
        assert decode_source_cursor(checkpoint) == ({} if path is None else {path: "token"})
        assert ledger.fetch_scan_receipt_rows("mail") == before
        assert ledger.get_cursor("mail") == legacy
    assert coverage_by_source(tmp_path)["mail"]["last_state"] == "ok"


@pytest.mark.parametrize(
    ("next_scan_at", "finished_at", "coverage_start", "coverage_end", "review_state", "reason"),
    [
        (None, "03:01", "00:00", "03:01", "unreviewed", None),
        ("04:00", "03:01", "00:00", "03:01", "unreviewed", "source_snapshot_stale"),
        (None, "02:59", "00:00", "02:59", "unreviewed", "source_snapshot_stale"),
        (None, "03:01", "00:01", "03:01", "unreviewed", "coverage_incomplete"),
        (None, "03:01", "00:00", "00:00", "unreviewed", "coverage_incomplete"),
        (None, "03:01", "00:00", "03:01", "rejected", "source_ineligible"),
    ],
)
def test_recommendation_checks_persisted_scan_and_source_review(
    tmp_path: Path,
    next_scan_at: str | None,
    finished_at: str,
    coverage_start: str,
    coverage_end: str,
    review_state: str,
    reason: str | None,
) -> None:
    def timestamp(clock: str) -> str:
        return f"2026-09-26T{clock}:00.000Z"

    receipt = _receipt(
        started_at=timestamp("00:00"),
        finished_at=timestamp(finished_at),
        next_scan_at=None if next_scan_at is None else timestamp(next_scan_at),
        coverage_start=timestamp(coverage_start),
        coverage_end=timestamp(coverage_end),
        exhausted=True,
        remaining_known=0,
        upstream_end_evidence="scan-proof:continuation-end",
    )
    with Ledger(tmp_path) as ledger:
        record_scan_receipt(ledger, receipt, cursor_updated_at=_AT)

    source = parse_event(
        payload(occurred_end=timestamp("00:01")), policy(source_id="mail"), recorded_at=NOW
    )
    due = DateDueV1(kind="date", value="2026-09-26", timezone="UTC", original_text="2026-09-26")
    state = ObligationStateV2(
        schema_version=2,
        authority_id="owner",
        obligation_id="obligation-1",
        source=ObligationSourceV1(source_id=source.source_id, event_id=source.event_id),
        scopes=source.scopes,
        source_policy_revision=source.policy_revision,
        criterion=ObligationCriterionV1(kind="confirmed_source_status", event_status="occurred"),
        state="open",
        revision=1,
        event_sequence=1,
        last_event_id="created-1",
        last_actor_id="owner",
        deferred_until=None,
        verified_source_revision=None,
        verified_source_digest=None,
        due=due,
        resolved_due=resolve_due(due, source),
    )

    result = select(
        [state],
        [replace(source, review_state=review_state)],
        authority_id=state.authority_id,
        scopes=source.scopes,
        source_ids=(source.source_id,),
        coverage=coverage_by_source(tmp_path),
        now=instant(timestamp("04:00")),
        limit=1,
        horizon_days=1,
        owner_timezone="UTC",
    )

    if reason is None:
        assert result["state"] == "ok"
        assert len(result["items"]) == 1
    else:
        assert result["state"] == "abstained"
        assert result["items"] == []
        assert result["reasons"] == [reason]
