"""Tests for the operations & ecosystem observability endpoints and dashboard."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.request import urlopen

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


def test_web_ops_endpoints_and_recall_intent(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    config = Config(raw={"vault_root": str(vault)})
    server = build_server(config, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        with urlopen(f"http://127.0.0.1:{port}/ops", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "Operations &amp; Ecosystem" in html

        with urlopen(f"http://127.0.0.1:{port}/api/ops/overview?probe=0", timeout=5) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["capabilities"]["ontology_bridge"] is True
            assert "storage" in data

        with urlopen(
            f"http://127.0.0.1:{port}/api/recall/intent?q=%EB%B3%B4%EA%B3%A0%EC%84%9C%EC%9D%98%20%EC%9D%BC%EC%A0%95%EC%9D%80%3F",
            timeout=5,
        ) as resp:
            assert resp.status == 200
            intent = json.loads(resp.read().decode("utf-8"))
            assert intent["variants"] == ["보고서의 일정은?", "보고서의 일정은", "보고서 일정"]
    finally:
        server.shutdown()
        server.server_close()
