"""Tests for the read-only ontology hybrid recall bridge."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sb.ontology_bridge import query_ontology_state
from scripts.ontology_pilot.importer import import_package, query_view, withdraw
from tests.test_ontology_pilot import facts, package, raw


@pytest.mark.parametrize("projected", [False, True])
def test_ontology_bridge_uses_pilot_provenance(tmp_path: Path, projected: bool) -> None:
    pilot = import_package(package(raw(), facts()))
    source_id = pilot["dataset"]["source_objects"][0]["id"]
    view = query_view(pilot, {source_id})
    project_id = view["dataset"]["projects"][0]["id"]
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(view if projected else pilot), encoding="utf-8")

    empty = query_ontology_state(state_path, "synthetic-project", allowed_sources=())
    assert empty.state_loaded is True
    assert empty.ontology_hits == ()
    assert not query_ontology_state(
        state_path, "synthetic-project", allowed_sources=("other-source",)
    ).ontology_hits

    report = query_ontology_state(state_path, "synthetic-project", allowed_sources=(source_id,))
    assert report.state_loaded is True
    assert len(report.ontology_hits) == 1
    assert report.ontology_hits[0].item_id == project_id
    assert report.ontology_hits[0].source_object_ids == (source_id,)
    assert report.ontology_hits[0].evidence_ids == (view["fact_evidence"][project_id],)


def test_ontology_bridge_withdrawal_supersedes_allowlist(tmp_path: Path) -> None:
    pilot = import_package(package(raw(), facts()))
    source_id = pilot["dataset"]["source_objects"][0]["id"]
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(withdraw(pilot, source_id)), encoding="utf-8")

    report = query_ontology_state(state_path, "synthetic-project", allowed_sources=(source_id,))
    assert report.withdrawn_sources_filtered == 1
    assert report.ontology_hits == ()


def test_ontology_bridge_missing_file(tmp_path: Path) -> None:
    report = query_ontology_state(tmp_path / "missing.json", "알파", allowed_sources=("so-1",))
    assert report.state_loaded is False
    assert report.ontology_hits == ()


@pytest.mark.parametrize(
    ("label", "query", "matches"),
    [
        ("alpha unrelated beta", '"alpha beta"', False),
        ("alpha unrelated beta", "alpha beta", True),
        ("alpha beta", '"alpha beta"', True),
        ('alpha "beta"', r'"alpha \"beta\""', True),
    ],
)
def test_ontology_bridge_preserves_quoted_groups(
    tmp_path: Path, label: str, query: str, matches: bool
) -> None:
    payload = json.loads(raw())
    payload["project"]["label"] = label
    rows = facts()
    rows[1]["fields"]["label"] = label
    pilot = import_package(package(json.dumps(payload), rows))
    source_id = pilot["dataset"]["source_objects"][0]["id"]
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(pilot), encoding="utf-8")

    report = query_ontology_state(state_path, query, allowed_sources=(source_id,))
    assert [hit.label for hit in report.ontology_hits] == ([label] if matches else [])
