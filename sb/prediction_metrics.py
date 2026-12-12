"""Paired duration report from existing authorized prediction and actual heads."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from statistics import fmean
from typing import Final, Literal, assert_never

from pydantic import TypeAdapter, ValidationError

from sb.life_contracts import LifeInputError
from sb.life_fields import number, string
from sb.life_journal_contracts import JournalRow
from sb.life_json import LifePayload
from sb.life_values import canonical_bytes, instant

type ActualState = Literal["scored", "unscored", "ineligible"]
type Window = Literal["development", "holdout"]
_REASONS: Final[dict[Window, tuple[str, ...]]] = {
    "development": ("straddling", "late_after_freeze", "overlap"),
    "holdout": ("post_freeze_input", "overlap", "training_overlap", "rule_unfrozen"),
}
_STATE: Final = TypeAdapter[ActualState](ActualState)
_INTERVAL: Final = TypeAdapter[tuple[float, float] | None](tuple[float, float] | None)


@dataclass(frozen=True, slots=True)
class _Sample:
    prediction_id: str
    actual_id: str
    actual_event_id: str
    target_id: str | None
    cohort: tuple[str, str, str, str] | None
    absolute_error: float
    signed_error: float
    recent_error: float
    median_error: float | None
    included: bool | None


def _mean(values: Sequence[float]) -> float | None:
    return fmean(values) if values else None


def _summary(samples: Sequence[_Sample]) -> LifePayload:
    count = len(samples)
    median = [s.median_error for s in samples if s.median_error is not None]
    intervals = [s.included for s in samples if s.included is not None]
    included = sum(intervals)
    return {
        "state": "measured" if count else "unscored",
        "count": count,
        "mae_minutes": _mean([s.absolute_error for s in samples]),
        "signed_bias_minutes": _mean([s.signed_error for s in samples]),
        "recent_baseline_mae_minutes": _mean([s.recent_error for s in samples]),
        "median_baseline_mae_minutes": _mean(median) if len(median) == count else None,
        "paired_baseline_count": count if len(median) == count else 0,
        "interval_count": len(intervals),
        "interval_included_count": included,
        "interval_inclusion_rate": included / len(intervals) if intervals else None,
        "interval_is_calibrated": False,
        "generalization_claimed": False,
        "statistical_sufficiency_claimed": False,
    }


def metrics(
    rows: Sequence[JournalRow], *, predictions: Sequence[JournalRow] | None = None,
) -> LifePayload:
    """Aggregate current authorized heads; optional pairing preserves the old pure helper."""
    by_id = {} if predictions is None else {r["object_id"]: r for r in predictions}
    samples: list[_Sample] = []
    states: dict[str, int] = {"scored": 0, "unscored": 0, "ineligible": 0}
    insufficient = 0
    for row in rows:
        body = row["body"]
        prediction_id = string(body["prediction_id"])
        prediction = by_id.get(prediction_id)
        if predictions is not None and prediction is None:
            continue
        try:
            state = _STATE.validate_python(body["state"], strict=True)
        except ValidationError as exc:
            raise LifeInputError("LIFE_RECORD_CORRUPT") from exc
        states[state] += 1
        match state:
            case "unscored" | "ineligible":
                insufficient += int(
                    state == "unscored"
                    and prediction is not None
                    and prediction["body"]["state"] == "insufficient_data"
                )
                continue
            case "scored":
                pass
            case _:
                assert_never(state)
        recent = number(body["recent_baseline_absolute_error"])
        median_error = None
        included = None
        cohort = None
        target_id = None
        if prediction is not None:
            frozen = prediction["body"]
            actual = number(body["actual_minutes"])
            recent = abs(actual - number(frozen["baseline_recent_minutes"]))
            median_error = abs(actual - number(frozen["baseline_median_minutes"]))
            try:
                interval = _INTERVAL.validate_json(
                    canonical_bytes(frozen.get("empirical_interval_minutes")), strict=True,
                )
            except ValidationError as exc:
                raise LifeInputError("LIFE_RECORD_CORRUPT") from exc
            included = None if interval is None else interval[0] <= actual <= interval[1]
            cohort = (
                string(frozen["event_type"]), string(frozen["target_start"]),
                string(frozen["target_end"]), string(frozen["rule_version"]),
            )
            target_id = string(frozen["target_id"])
        samples.append(_Sample(
            prediction_id, row["object_id"], string(body["actual_event_id"]), target_id, cohort,
            number(body["absolute_error_minutes"]), number(body["signed_error_minutes"]),
            recent, median_error, included,
        ))
    grouped: dict[tuple[str, str, str, str], list[_Sample]] = {}
    for sample in samples:
        if sample.cohort is not None:
            grouped.setdefault(sample.cohort, []).append(sample)
    cohorts: list[LifePayload] = []
    for (event_type, start, end, rule), members in sorted(grouped.items()):
        cohorts.append({
            **_summary(members),
            "event_type": event_type,
            "target_window": {"start": start, "end": end},
            "rule_version": rule,
            "prediction_ids": sorted({s.prediction_id for s in members}),
            "actual_ids": sorted({s.actual_id for s in members}),
            "actual_event_ids": sorted({s.actual_event_id for s in members}),
            "target_ids": sorted({s.target_id for s in members if s.target_id is not None}),
        })
    return {
        **_summary(samples),
        "state_counts": states,
        "insufficient_data_count": insufficient,
        "cohort_count": len(cohorts),
        "cohorts": cohorts,
    }


@dataclass(frozen=True, slots=True)
class _Pair:
    window: Window
    actual: JournalRow
    prediction: JournalRow
    target_id: str
    actual_event_id: str
    rule_version: str
    reasons: frozenset[str]


def _window(name: Window, pairs: Sequence[_Pair]) -> LifePayload:
    members = [p for p in pairs if p.window == name]
    included = [p for p in members if not p.reasons]
    examined = metrics([p.actual for p in members], predictions=[p.prediction for p in members])
    return {
        "examined_pairs": len(members),
        "unique_targets": len({p.target_id for p in members}),
        "original_state_counts": examined["state_counts"],
        "original_insufficient_data_count": examined["insufficient_data_count"],
        "exclusion_reason_counts": {
            reason: sum(reason in p.reasons for p in members) for reason in _REASONS[name]
        },
        "included_pairs": len(included),
        "rule_versions": sorted({p.rule_version for p in members}),
        "metrics": metrics(
            [p.actual for p in included], predictions=[p.prediction for p in included],
        ),
    }


def temporal_partition(
    rows: Sequence[JournalRow], predictions: Mapping[str, JournalRow], split: datetime,
) -> LifePayload:
    """temporal-partition-v1 over authorized actual heads paired in one read snapshot.

    Identity intersections are taken before any exclusion so a late or straddling row cannot
    hide a cross-window overlap. Every applicable reason is kept; reason counts overlap.
    """
    paired = [(row, predictions[string(row["body"]["prediction_id"])]) for row in rows]
    sides: list[Window] = [
        "development" if instant(p["body"]["issued_at"]) < split else "holdout"
        for _, p in paired
    ]
    targets: dict[Window, set[str]] = {"development": set(), "holdout": set()}
    events: dict[Window, set[str]] = {"development": set(), "holdout": set()}
    for (row, prediction), side in zip(paired, sides, strict=True):
        targets[side].add(string(prediction["body"]["target_id"]))
        events[side].add(string(row["body"]["actual_event_id"]))
    pairs: list[_Pair] = []
    for (row, prediction), side in zip(paired, sides, strict=True):
        frozen = prediction["body"]
        target, event = string(frozen["target_id"]), string(row["body"]["actual_event_id"])
        other: Window = "holdout" if side == "development" else "development"
        reasons: set[str] = set()
        if target in targets[other] or event in events[other]:
            reasons.add("overlap")
        match side:
            case "development":
                if instant(frozen["target_end"]) > split:
                    reasons.add("straddling")
                if instant(row["recorded_at"]) >= split:
                    reasons.add("late_after_freeze")
            case "holdout":
                if instant(frozen["input_cutoff_at"]) > split:
                    reasons.add("post_freeze_input")
                if {ref["event_id"] for ref in prediction["evidence"]} & events["holdout"]:
                    reasons.add("training_overlap")
            case _:
                assert_never(side)
        pairs.append(_Pair(
            side, row, prediction, target, event, string(frozen["rule_version"]),
            frozenset(reasons),
        ))
    frozen_rules = {p.rule_version for p in pairs if p.window == "development" and not p.reasons}
    pairs = [
        _Pair(p.window, p.actual, p.prediction, p.target_id, p.actual_event_id, p.rule_version,
              p.reasons | {"rule_unfrozen"})
        if p.window == "holdout" and p.rule_version not in frozen_rules else p
        for p in pairs
    ]
    return {
        "contract": "temporal-partition-v1",
        "holdout_from": split.isoformat(),
        "split_clock": "prediction.issued_at",
        "population": "authorized_actual_heads",
        "population_limit": (
            "predictions without an authorized actual head are outside this read and are not "
            + "counted as missing results"
        ),
        "evaluation": "current_head_retrospective_mechanics",
        "claims": {
            "independent_gold": False, "quality_claimed": False,
            "statistical_sufficiency_claimed": False, "activation_authorized": False,
            "preregistered_split_proven": False, "independent_rule_freeze_proven": False,
        },
        "development": _window("development", pairs),
        "holdout": _window("holdout", pairs),
        "pairs": [
            {
                "window": p.window, "prediction_id": p.prediction["object_id"],
                "actual_id": p.actual["object_id"], "target_id": p.target_id,
                "actual_event_id": p.actual_event_id, "rule_version": p.rule_version,
                "reasons": sorted(p.reasons),
            }
            for p in pairs
        ],
    }
