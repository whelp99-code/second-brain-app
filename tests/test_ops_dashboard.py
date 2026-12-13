"""Tests for the operations & ecosystem observability endpoints and dashboard."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest

from sb.config import Config
from sb.observability import collect_ops_overview, render_ops_dashboard_html
from sb.web import build_server


def test_collect_ops_overview_reads_state_safely(tmp_path: Path) -> None:
    state = tmp_path / "state"
    share = tmp_path / "share"
    (state / "app" / "current").mkdir(parents=True)
    (state / "app" / "current" / "release-manifest.json").write_text(
        json.dumps({"release_id": "rel-abc", "source_commit": "deadbeef", "contract_profile": "task32-schema4"}),
        encoding="utf-8",
    )
    (state / "refresh-receipt.json").write_text(
        json.dumps({"receipt": {"state": "completed", "completed_at": "2026-12-12T00:00:00Z"}}),
        encoding="utf-8",
    )
    (state / "company-backlog-monitor").mkdir(parents=True)
    (state / "company-backlog-monitor" / "latest.json").write_text(
        json.dumps({"status": "STALE", "pending_count": 297, "drain_authorized": False}),
        encoding="utf-8",
    )

    overview = collect_ops_overview(state_root=state, share_root=share, probe_system=False)
    assert overview["release"]["release_id"] == "rel-abc"
    assert overview["refresh"]["state"] == "completed"
    assert overview["company_backlog"]["pending_count"] == 297
    assert overview["capabilities"]["recall_intent"] is True
    assert overview["capabilities"]["retention_gc"] is True
    assert "Second Brain" in render_ops_dashboard_html()


@pytest.mark.parametrize("sealed_count", [None, 0, 2])
def test_ops_overview_counts_vectors(tmp_path: Path, sealed_count: int | None) -> None:
    share = tmp_path / "share"
    db = share / "vault" / ".sb" / "vectors.db"
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE chunks (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO chunks VALUES (1), (2), (3)")
        if sealed_count is not None:
            conn.execute("CREATE TABLE record_vectors (record_id TEXT PRIMARY KEY)")
            conn.executemany(
                "INSERT INTO record_vectors VALUES (?)",
                [(str(index),) for index in range(sealed_count)],
            )

    overview = collect_ops_overview(state_root=tmp_path, share_root=share, probe_system=False)
    assert overview["storage"]["vectors_chunks"] == (3 if sealed_count is None else sealed_count)


def test_web_ops_endpoints_and_recall_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    state = tmp_path / "state"
    share = tmp_path / "share"
    backups = tmp_path / "custom-backups"
    receipt = tmp_path / "custom-receipt.json"
    (state / "app" / "current").mkdir(parents=True)
    (state / "app" / "current" / "release-manifest.json").write_text(
        '{"release_id": "custom-release"}', encoding="utf-8"
    )
    receipt.write_text('{"receipt": {"state": "completed"}}', encoding="utf-8")
    backups.mkdir()
    (backups / "second-brain-20261211T030000+0900.tar.gz").touch()
    (share / "vault-generations" / "current").mkdir(parents=True)
    config = Config(raw={
        "vault_root": str(vault),
        "state_root": str(state),
        "share_root": str(share),
        "backup_root": str(backups),
        "refresh_receipt_path": str(receipt),
    })
    monkeypatch.setenv("SB_WEB_TOKEN", "ops-fixture")
    headers = {"Authorization": "Bearer ops-fixture"}
    server = build_server(config, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        with urlopen(f"http://127.0.0.1:{port}/ops", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "Operations &amp; Ecosystem" in html

        overview_url = f"http://127.0.0.1:{port}/api/ops/overview?probe=0"
        with pytest.raises(HTTPError) as unauthorized:
            urlopen(overview_url, timeout=5)
        assert unauthorized.value.code == 401
        unauthorized.value.close()
        with urlopen(Request(overview_url, headers=headers), timeout=5) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["capabilities"]["ontology_bridge"] is True
            assert data["release"]["release_id"] == "custom-release"
            assert data["refresh"]["state"] == "completed"
            assert data["storage"]["backup_sets_count"] == 1
            assert data["storage"]["vault_generations_count"] == 1

        with urlopen(
            Request(
                f"http://127.0.0.1:{port}/api/recall/intent?q={quote('보고서의 일정은?')}",
                headers=headers,
            ),
            timeout=5,
        ) as resp:
            assert resp.status == 200
            intent = json.loads(resp.read().decode("utf-8"))
            assert intent["variants"] == ["보고서의 일정은?", "보고서의 일정은", "보고서 일정"]
    finally:
        server.shutdown()
        server.server_close()
