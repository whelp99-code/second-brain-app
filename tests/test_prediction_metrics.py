"""Independent paired-error arithmetic and null/provenance contracts."""

import json
from typing import Literal, assert_never

import pytest

from sb.effect_values import JsonObject, JsonValue
from sb.life_journal_contracts import JournalRow
from sb.life_predictions import metrics
from tests.life_test_support import json_object, json_rows, json_text


def row(kind: str, identity: str, body: JsonObject) -> JournalRow:
    return {
        "object_id": identity, "kind": kind, "revision": 1, "body": body,
        "scopes": ["principal:owner"], "source_ids": ["test-notes"], "evidence": [],
        "recorded_at": "2026-09-26T06:00:00+00:00",
    }


def prediction(
    identity: str, recent: float, median: float, interval: list[float] | None,
) -> JournalRow:
    bounds: JsonValue = None if interval is None else [value for value in interval]
    return row("prediction", identity, {
        "state": "issued", "event_type": "task_completed", "target_id": "target-" + identity,
        "target_start": "2026-09-26T04:00:00+00:00",
        "target_end": "2026-09-26T07:00:00+00:00",
        "rule_version": "duration-median-v1", "sample_count": 50,
        "estimate_minutes": median, "baseline_recent_minutes": recent,
        "baseline_median_minutes": median, "empirical_interval_minutes": bounds,
        "interval_is_calibrated": False,
    })


def actual(identity: str, value: float, estimate: float, recent: float) -> JournalRow:
    return row("actual", "actual-" + identity, {
        "state": "scored", "prediction_id": identity, "actual_event_id": "event-" + identity,
        "actual_minutes": value, "signed_error_minutes": value - estimate,
        "absolute_error_minutes": abs(value - estimate),
        "recent_baseline_absolute_error": abs(value - recent),
    })


def test_paired_report_distinguishes_bias_mae_baselines_and_interval_denominator() -> None:
    predictions = [
        prediction("p1", 20, 25, [10, 25]),
        prediction("p2", 80, 40, [35, 60]),
        prediction("p3", 60, 30, [10, 40]),
        prediction("p4", 50, 30, None),
    ]
    actuals = [
        actual("p1", 25, 25, 20), actual("p2", 35, 40, 80),
        actual("p3", 70, 30, 60), actual("p4", 35, 30, 50),
    ]

    result = metrics(actuals, predictions=predictions)

    assert result["count"] == 4
    assert result["signed_bias_minutes"] == 10
    assert result["mae_minutes"] == 12.5
    assert result["recent_baseline_mae_minutes"] == 18.75
    assert result["median_baseline_mae_minutes"] == 12.5
    assert result["paired_baseline_count"] == 4
    assert result["interval_count"] == 3
    assert result["interval_included_count"] == 2
    assert result["interval_inclusion_rate"] == pytest.approx(2 / 3)
    assert result["interval_is_calibrated"] is False
    assert result["generalization_claimed"] is False
    assert result["statistical_sufficiency_claimed"] is False


def test_unpaired_prediction_cannot_enter_count_or_reported_identity() -> None:
    visible = prediction("visible", 20, 25, [10, 25])
    actuals = [
        actual("visible", 25, 25, 20),
        actual("withheld", 70, 30, 60),
    ]

    result = metrics(actuals, predictions=[visible])

    assert result["count"] == 1
    assert result["signed_bias_minutes"] == 0
    assert "withheld" not in json.dumps(result)
    assert json_rows(result["cohorts"])[0]["prediction_ids"] == ["visible"]


def test_distinct_target_populations_keep_their_paired_cohort_provenance() -> None:
    task = prediction("task", 20, 25, [10, 25])
    trip = prediction("trip", 80, 40, [35, 60])
    trip["body"]["event_type"] = "location_trip"
    trip["body"]["target_end"] = "2026-09-26T08:00:00+00:00"

    result = metrics(
        [actual("task", 25, 25, 20), actual("trip", 35, 40, 80)],
        predictions=[task, trip],
    )

    cohorts = json_rows(result["cohorts"])
    assert result["cohort_count"] == 2
    assert {json_text(c["event_type"]) for c in cohorts} == {"task_completed", "location_trip"}
    assert cohorts[0]["prediction_ids"] == ["trip"]
    assert json_object(cohorts[0]["target_window"])["end"] == "2026-09-26T08:00:00+00:00"
    assert cohorts[0]["signed_bias_minutes"] == -5
    assert cohorts[1]["prediction_ids"] == ["task"]
    assert cohorts[1]["signed_bias_minutes"] == 0


@pytest.mark.parametrize(
    ("actual_state", "prediction_state", "insufficient"),
    [("unscored", "issued", 0), ("ineligible", "issued", 0),
     ("unscored", "insufficient_data", 1)],
)
def test_non_scored_states_remain_null_and_distinct(
    actual_state: Literal["unscored", "ineligible"],
    prediction_state: Literal["issued", "insufficient_data"],
    insufficient: int,
) -> None:
    frozen = prediction("p", 20, 25, [10, 25])
    frozen["body"]["state"] = prediction_state
    match prediction_state:
        case "insufficient_data":
            frozen["body"].update({
                "estimate_minutes": None, "baseline_recent_minutes": None,
                "baseline_median_minutes": None, "empirical_interval_minutes": None,
            })
        case "issued":
            pass
        case _:
            assert_never(prediction_state)
    unscored = row("actual", "actual-p", {
        "state": actual_state, "prediction_id": "p", "actual_event_id": "event-p",
        "actual_minutes": None, "signed_error_minutes": None, "absolute_error_minutes": None,
        "recent_baseline_absolute_error": None,
    })

    result = metrics([unscored], predictions=[frozen])

    assert result["state"] == "unscored"
    assert result["count"] == 0
    assert result["mae_minutes"] is None
    assert result["signed_bias_minutes"] is None
    assert result["recent_baseline_mae_minutes"] is None
    assert result["median_baseline_mae_minutes"] is None
    assert result["interval_inclusion_rate"] is None
    assert json_object(result["state_counts"])[actual_state] == 1
    assert result["insufficient_data_count"] == insufficient


def test_missing_issued_intervals_do_not_become_zero_accuracy() -> None:
    result = metrics(
        [actual("p", 35, 30, 50)], predictions=[prediction("p", 50, 30, None)],
    )

    assert result["count"] == 1
    assert result["mae_minutes"] == 5
    assert result["interval_count"] == 0
    assert result["interval_included_count"] == 0
    assert result["interval_inclusion_rate"] is None
