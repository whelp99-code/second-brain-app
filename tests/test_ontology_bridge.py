"""Tests for the read-only ontology hybrid recall bridge."""

from __future__ import annotations

import json
from pathlib import Path

from sb.ontology_bridge import query_ontology_state


def _write_state(path: Path, *, withdrawn: list[str] | None = None) -> Path:
    state = {
        "format": "q120-pilot-v1",
        "withdrawn_sources": withdrawn or [],
        "dataset": {
            "customers": [
                {"id": "cust-1", "label": "알파 고객사"},
                {"id": "cust-2", "label": "베타 고객사"},
            ],
            "quotes": [
                {"id": "quote-1", "label": "알파 프로젝트 견적 2026"},
            ],
            "source_versions": [
                {"id": "sv-1", "source_object_id": "so-1"},
                {"id": "sv-2", "source_object_id": "so-2"},
            ],
            "evidence": [
                {"id": "ev-1", "source_version_id": "sv-1"},
                {"id": "ev-2", "source_version_id": "sv-2"},
            ],
        },
        "fact_evidence": {
            "cust-1": ["ev-1"],
            "quote-1": ["ev-1"],
            "cust-2": ["ev-2"],
        },
    }
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return path


def test_ontology_bridge_allowlist_and_korean_intent(tmp_path: Path) -> None:
    state_path = _write_state(tmp_path / "state.json")

    empty = query_ontology_state(state_path, "알파", allowed_sources=())
    assert empty.state_loaded is True
    assert empty.ontology_hits == ()

    report = query_ontology_state(state_path, "알파의 고객사는?", allowed_sources=("so-1",))
    assert report.state_loaded is True
    assert len(report.ontology_hits) == 1
    assert report.ontology_hits[0].item_id == "cust-1"
    assert report.ontology_hits[0].source_object_ids == ("so-1",)
    assert report.ontology_hits[0].evidence_ids == ("ev-1",)


def test_ontology_bridge_withdrawal_supersedes_allowlist(tmp_path: Path) -> None:
    state_path = _write_state(tmp_path / "state.json", withdrawn=["so-1"])

    report = query_ontology_state(state_path, "알파", allowed_sources=("so-1", "so-2"))
    assert report.withdrawn_sources_filtered == 1
    assert report.ontology_hits == ()

    allowed = query_ontology_state(state_path, "베타", allowed_sources=("so-1", "so-2"))
    assert len(allowed.ontology_hits) == 1
    assert allowed.ontology_hits[0].item_id == "cust-2"


def test_ontology_bridge_missing_file(tmp_path: Path) -> None:
    report = query_ontology_state(tmp_path / "missing.json", "알파", allowed_sources=("so-1",))
    assert report.state_loaded is False
    assert report.ontology_hits == ()
