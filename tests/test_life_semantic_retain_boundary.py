from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sb.cli import main
from sb.config import Config, TomlValue
from sb.mcp import build_server
from sb.ontology_bridge import hybrid_graph_recall, query_ontology_state
from sb.ontology_indexer import DEFAULT_VAULT_SOURCES, build_vault_ontology
from sb.pipeline import run_life_batch
from sb.recall_4way import _graph_arm, _temporal_candidates_from_index
from sb.semantic_onnx import build_semantic_index, query_semantic_index, semantic_index_path
from sb.temporal_query import TemporalWindow
from tests.life_test_support import json_text
from tests.mcp_test_support import call
from tests.test_hindsight_roadmap import _FakeEmbedder
from tests.test_life_contracts import NOW, payload

_SECRET = "ghp_" + "A" * 36
_LIVE_AT = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)


def _source(enabled: bool, retention_days: int) -> dict[str, TomlValue]:
    return {
        "enabled": enabled,
        "allowed_types": ["note_saved"],
        "retention_days": retention_days,
    }


def _access() -> dict[str, TomlValue]:
    return {"owner": "principal:owner", "projects": [], "policy_revision": "test-v1"}


def _life_config(root: Path, state_root: Path, *, live_enabled: bool) -> Config:
    return Config(
        raw={
            "vault_root": str(root),
            "state_root": str(state_root),
            "source_access": {
                "expired-notes": _access(),
                "disabled-notes": _access(),
            },
            "life": {
                "life_events": True,
                "life_timeline": True,
                "obsidian_view": True,
                "sources": {
                    "expired-notes": _source(True, 1),
                    "disabled-notes": _source(live_enabled, 365),
                },
            },
        }
    )


def _write_config(path: Path, *, root: Path, state_root: Path, live_enabled: bool) -> None:
    path.write_text(
        "\n".join(
            [
                f"vault_root = {json.dumps(str(root))}",
                f"state_root = {json.dumps(str(state_root))}",
                "[life]",
                "life_events = true",
                "life_timeline = true",
                "obsidian_view = true",
                "[life.sources.expired-notes]",
                "enabled = true",
                'allowed_types = ["note_saved"]',
                "retention_days = 1",
                "[life.sources.disabled-notes]",
                f"enabled = {str(live_enabled).lower()}",
                'allowed_types = ["note_saved"]',
                "retention_days = 365",
                "[source_access.expired-notes]",
                'owner = "principal:owner"',
                "projects = []",
                'policy_revision = "test-v1"',
                "[source_access.disabled-notes]",
                'owner = "principal:owner"',
                "projects = []",
                'policy_revision = "test-v1"',
                "",
            ]
        ),
        encoding="utf-8",
    )


def _commit(root: Path) -> None:
    _ = subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    _ = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "seed ordinary page",
        ],
        check=True,
        capture_output=True,
    )


def _names(root: Path, relative: str) -> list[str]:
    folder = root / relative
    if not folder.exists():
        return []
    return sorted(path.name for path in folder.iterdir())


def test_semantic_query_json_hides_expired_and_disabled_life_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from sb.vault import init_vault

    root = tmp_path / "vault"
    state_root = tmp_path / "state"
    _ = init_vault(root)
    state_root.mkdir()
    ingest = _life_config(root, state_root, live_enabled=True)
    _expired, expired_receipts = run_life_batch(
        ingest,
        "expired-notes",
        [
            {
                "idempotency_key": "expired-key",
                "payload": payload(source_item_id="expired-1", body="만료 견적 유지보수 생활기억"),
            }
        ],
        now=NOW,
    )
    _live, live_receipts = run_life_batch(
        ingest,
        "disabled-notes",
        [
            {
                "idempotency_key": "disabled-key",
                "payload": payload(source_item_id="disabled-1", body="비활성 견적 유지보수 생활기억"),
            }
        ],
        now=_LIVE_AT,
    )
    expired_page = "wiki/life-event-" + json_text(expired_receipts[0]["event_id"])
    disabled_page = "wiki/life-event-" + json_text(live_receipts[0]["event_id"])
    ordinary = root / "wiki" / "ordinary-quote.md"
    ordinary.write_text(
        "---\n"
        "title: 일반 견적 페이지\n"
        "status: active\n"
        "updated: 2026-12-19\n"
        "---\n"
        "일반 견적 페이지는 유지된다.\n",
        encoding="utf-8",
    )
    _commit(root)
    embedder = _FakeEmbedder()
    index_path = semantic_index_path(state_root)
    _ = build_semantic_index(root, index_path, embedder=embedder)
    indexed = {hit.page_id for hit in query_semantic_index(index_path, "견적", embedder=embedder)}
    assert {expired_page, disabled_page, "wiki/ordinary-quote"} <= indexed

    cfg = tmp_path / "config.toml"
    _write_config(cfg, root=root, state_root=state_root, live_enabled=False)
    monkeypatch.setenv("SB_CONFIG", str(cfg))
    monkeypatch.setattr("sb.semantic_onnx.load_embedder", lambda _models_dir=None: embedder)
    assert main(["semantic", "query", "견적", "--json", "--limit", "10"]) == 0
    payload_out = json.loads(capsys.readouterr().out)
    visible = {row["page_id"] for row in payload_out}
    assert "wiki/ordinary-quote" in visible
    assert expired_page not in visible
    assert disabled_page not in visible

    ranked = [hit.page_id for hit in query_semantic_index(index_path, "유지보수", embedder=embedder)]
    assert ranked[0] != "wiki/ordinary-quote"
    assert main(["semantic", "query", "유지보수", "--json", "--limit", "1"]) == 0
    assert [row["page_id"] for row in json.loads(capsys.readouterr().out)] == ["wiki/ordinary-quote"]

    (root / "wiki" / "visit-note.md").write_text("---\ntitle: 방문 기록\nstatus: active\nupdated: 2026-12-19\n---\n현장 방문 내용.\n", encoding="utf-8")
    ontology_path = state_root / "ontology-state.json"
    _ = build_vault_ontology(root, output_path=ontology_path)
    unfiltered = query_ontology_state(ontology_path, "기록", allowed_sources=DEFAULT_VAULT_SOURCES, limit=None)
    assert [hit.page_id for hit in unfiltered.ontology_hits][-1] == "wiki/visit-note"
    assert len(unfiltered.ontology_hits) == 3
    graph, _relations = _graph_arm(
        root, ontology_path, "기록", allowed_sources=DEFAULT_VAULT_SOURCES, include_superseded=False, limit=1
    )
    assert [candidate.page_id for candidate in graph] == ["wiki/visit-note"]
    _ = capsys.readouterr()
    assert main(["ontology", "query", "기록", "--vault-sources", "--json", "--limit", "1"]) == 0
    graph_report = json.loads(capsys.readouterr().out)
    assert [hit["page_id"] for hit in graph_report["ontology_hits"]] == ["wiki/visit-note"]
    hybrid = hybrid_graph_recall(
        root, "기록", state_path=ontology_path, allowed_sources=DEFAULT_VAULT_SOURCES, limit=1
    )
    assert [hit["page_id"] for hit in hybrid["ontology"]["ontology_hits"]] == ["wiki/visit-note"]

    # Retained pages carry the day the test runs, so the window has no end.
    window = TemporalWindow("2026-01-01", "9999-12-31", "", "")
    newest = _temporal_candidates_from_index(index_path, window, limit=1, include_superseded=False)[0].page_id
    remaining = _temporal_candidates_from_index(
        index_path, window, limit=1, include_superseded=False, visible=lambda page_id: page_id != newest
    )
    assert len(remaining) == 1 and remaining[0].page_id != newest


def test_agent_retain_block_writes_neither_inbox_nor_learnings(tmp_path: Path) -> None:
    from sb.vault import init_vault

    root = tmp_path / "vault"
    state_root = tmp_path / "state"
    _ = init_vault(root)
    state_root.mkdir()
    server = build_server(
        config=Config(raw={"vault_root": str(root), "state_root": str(state_root)}),
        enable_ontology=True,
    )
    inbox_before = _names(root, "inbox")
    learnings_before = _names(state_root, "agent-learnings")
    result = call(
        server,
        "sb_agent_retain",
        {
            "summary": f"blocked learning leaked={_SECRET}",
            "repo": "fixture-repo",
            "decisions": [f"do not store {_SECRET}"],
            "defense_mode": "block",
        },
    )
    assert result.is_error is True
    assert _SECRET not in result.model_dump_json()
    assert _names(root, "inbox") == inbox_before
    assert _names(state_root, "agent-learnings") == learnings_before


def test_agent_retain_redact_success_is_inbox_only(tmp_path: Path) -> None:
    from sb.vault import init_vault

    root = tmp_path / "vault"
    state_root = tmp_path / "state"
    _ = init_vault(root)
    state_root.mkdir()
    server = build_server(
        root,
        config=Config(raw={"vault_root": str(root), "state_root": str(state_root)}),
        enable_ontology=True,
    )
    assert not root.is_symlink()
    inbox_before = set(_names(root, "inbox"))
    result = call(
        server,
        "sb_agent_retain",
        {
            "summary": f"redacted learning leaked={_SECRET}",
            "repo": "fixture-repo",
            "decisions": ["keep the inbox route"],
            "defense_mode": "redact",
        },
    )
    assert result.is_error is False
    assert root.is_symlink(), "a retain must publish a successor generation like sb_remember"
    added = set(_names(root, "inbox")) - inbox_before
    assert len(added) == 1
    stored = (root / "inbox" / next(iter(added))).read_text(encoding="utf-8")
    assert _SECRET not in stored
    assert "redacted learning" in stored
    assert "keep the inbox route" in stored
    reported = result.structured_content
    assert reported is not None
    assert (reported["surface"], reported["learning_bank_updated"], reported["defense_findings"]) == ("inbox", False, 1)
    assert _names(state_root, "agent-learnings") == []
