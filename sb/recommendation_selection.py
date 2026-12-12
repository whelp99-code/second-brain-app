"""Source-scoped K4 selection over explicit due facts; no model or write effects."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from hashlib import sha256
from typing import Literal

from typing_extensions import TypedDict

from sb.effect_values import JsonObject
from sb.effect_write_values import model_object
from sb.life_contracts import LifeEventV1, LifeInputError
from sb.life_journal_contracts import EvidenceRef
from sb.life_values import canonical_bytes, instant, zone
from sb.obligation_contracts import (
    ObligationProposalStateV3,
    ObligationState,
    ObligationStateV2,
    ObligationStateV4,
)
from sb.source_coverage import CoverageSnapshot

POLICY_REVISION = "explicit-due-selection-v1"


class Recommendation(TypedDict, closed=True):
    recommendation_id: str
    obligation_id: str
    obligation_revision: int
    source_id: str
    reason: Literal["overdue", "due_today", "upcoming"]
    title: str
    due: JsonObject
    evidence: EvidenceRef
    source_scan_id: str
    policy_revision: str


class SelectionResult(TypedDict, closed=True):
    state: Literal["ok", "abstained", "no_data"]
    items: list[Recommendation]
    reasons: list[str]
    evaluated_at: str
    policy_revision: str


def select(
    states: Sequence[ObligationState],
    events: Sequence[LifeEventV1],
    *,
    authority_id: str,
    scopes: tuple[str, ...],
    source_ids: tuple[str, ...],
    coverage: Mapping[str, CoverageSnapshot],
    now: datetime,
    limit: int,
    horizon_days: int,
    owner_timezone: str,
) -> SelectionResult:
    if type(limit) is not int or not 0 <= limit <= 5:
        raise LifeInputError("LIFE_LIMIT_INVALID")
    if type(horizon_days) is not int or not 0 <= horizon_days <= 366:
        raise LifeInputError("LIFE_OBLIGATION_HORIZON_INVALID")
    now = instant(now.isoformat())
    owner_day = now.astimezone(zone(owner_timezone)).date().isoformat()
    origins = {(event.source_id, event.event_id): event for event in events}
    reasons: set[str] = set()
    candidates: list[tuple[float, str, Recommendation]] = []
    for state in states:
        if (
            state.authority_id != authority_id or state.source.source_id not in source_ids
            or not set(state.scopes).issubset(scopes)
        ):
            continue
        if isinstance(state, ObligationProposalStateV3):
            continue
        if state.state in {"verified_done", "dismissed", "cancelled", "deleted"}:
            continue
        if state.deferred_until is not None and instant(state.deferred_until) > now:
            continue
        if not isinstance(state, ObligationStateV2 | ObligationStateV4):
            reasons.add("due_missing")
            continue
        origin = origins.get((state.source.source_id, state.source.event_id))
        if origin is None:
            reasons.add("source_unavailable")
            continue
        if origin.scopes != state.scopes or origin.policy_revision != state.source_policy_revision:
            reasons.add("source_policy_changed")
            continue
        if origin.review_state == "disputed":
            reasons.add("source_conflicted")
            continue
        if (
            origin.review_state == "rejected"
            or origin.event_status == "cancelled"
            or origin.evidence_level == "inferred"
        ):
            reasons.add("source_ineligible")
            continue
        measured = coverage.get(origin.source_id)
        scan = None if measured is None else measured["last_scan"]
        if measured is None or scan is None:
            reasons.add("coverage_unknown")
            continue
        if (
            scan["state"] != "ok" or not measured["exhausted"]
            or scan["deferred"] or scan["retryable_errors"] or scan["permanent_errors"]
        ):
            reasons.add("coverage_incomplete")
            continue
        next_scan_at = scan.get("next_scan_at")
        finished_at = scan.get("finished_at")
        if (
            isinstance(next_scan_at, str) and instant(next_scan_at) <= now
            or isinstance(finished_at, str) and instant(origin.recorded_at) > instant(finished_at)
            or state.resolved_due.source_revision > origin.revision
        ):
            reasons.add("source_snapshot_stale")
            continue
        start_val = scan.get("coverage_start")
        end_val = scan.get("coverage_end")
        start = start_val if isinstance(start_val, str) else None
        end = end_val if isinstance(end_val, str) else None
        occurred = origin.occurred_start
        ended = origin.occurred_end or occurred
        if (
            start is not None and occurred is not None and instant(occurred) < instant(start)
            or end is not None and ended is not None and instant(ended) > instant(end)
        ):
            reasons.add("coverage_incomplete")
            continue
        due = state.resolved_due
        if due.kind == "unresolved" or due.value is None:
            reasons.add("due_unresolved")
            continue
        if due.kind == "date":
            distance = float(
                (date.fromisoformat(due.value) - now.astimezone(zone(due.original_timezone)).date()).days
            )
            today = distance == 0
        else:
            due_instant = instant(due.value)
            distance = (due_instant - now).total_seconds() / 86400
            tz = zone(due.original_timezone)
            today = due_instant.astimezone(tz).date() == now.astimezone(tz).date()
        if distance > horizon_days:
            continue
        reason: Literal["overdue", "due_today", "upcoming"] = (
            "overdue" if distance < 0 else "due_today" if today else "upcoming"
        )
        key = [authority_id, state.obligation_id, origin.event_id, reason, owner_day, POLICY_REVISION]
        row: Recommendation = {
            "recommendation_id": "recommendation:" + sha256(canonical_bytes(key)).hexdigest(),
            "obligation_id": state.obligation_id,
            "obligation_revision": state.revision,
            "source_id": origin.source_id,
            "reason": reason,
            "title": origin.title,
            "due": model_object(due),
            "evidence": {
                "event_id": origin.event_id, "revision": origin.revision,
                "raw_digest": origin.raw_digest, "source_id": origin.source_id,
                "policy_revision": origin.policy_revision,
            },
            "source_scan_id": scan["scan_id"],
            "policy_revision": POLICY_REVISION,
        }
        candidates.append((distance, state.obligation_id, row))
    items = [row for _, _, row in sorted(candidates, key=lambda item: item[:2])[:limit]]
    return {
        "state": "ok" if items else "abstained" if reasons else "no_data",
        "items": items,
        "reasons": sorted(reasons),
        "evaluated_at": now.isoformat(),
        "policy_revision": POLICY_REVISION,
    }
