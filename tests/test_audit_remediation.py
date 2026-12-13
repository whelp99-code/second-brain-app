"""Tests for deep audit remediation: fast source coverage, sealed metrics, funnel filtering, web UI/APIs."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from sb.config import Config
from sb.metrics import record_command
from sb.metrics import summary as metrics_summary
from sb.observability import _parse_tailscale_devices, collect_ops_overview
from sb.ops_diagnostics import doctor
from sb.source_coverage import coverage_by_source, record_scan_receipt
from sb.store.ledger import Ledger
from sb.vault import init_vault
from sb.web import build_server
from tests.test_source_coverage import _AT, _receipt


def test_coverage_by_source_sql_aggregation_matches_latest_and_sums(tmp_path: Path) -> None:
    with Ledger(tmp_path) as ledger:
        record_scan_receipt(
            ledger,
            _receipt(
                scan_id="scan-1",
                source_id="inbox",
                finished_at="2026-12-01T00:00:00.000Z",
                scanned=10,
                accepted=4,
                unchanged=6,
                exhausted=False,
            ),
            cursor_updated_at=_AT,
        )
        record_scan_receipt(
            ledger,
            _receipt(
                scan_id="scan-2",
                source_id="inbox",
                finished_at="2026-12-02T00:00:00.000Z",
                scanned=5,
                accepted=2,
                unchanged=3,
                exhausted=True,
                remaining_known=0,
                upstream_end_evidence="end-proof",
            ),
            cursor_updated_at=_AT,
        )

    cov = coverage_by_source(tmp_path)["inbox"]
    assert cov["scanned"] == 15
    assert cov["accepted"] == 6
    assert cov["exhausted"] is True
    assert cov["last_scan"] is not None
    assert cov["last_scan"]["scan_id"] == "scan-2"


def test_metrics_uses_state_root_when_vault_is_sealed(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    state = tmp_path / "state"
    vault.mkdir()
    record_command(vault, "legacy", 0, 5.0, state_root=state)
    (vault / "generation.json").write_text("{}", encoding="utf-8")
    os.chmod(vault, 0o500)
    try:
        assert metrics_summary(vault, state_root=state).commands == {"legacy": 1}
        record_command(vault, "status", 0, 12.5, state_root=state)
        record_command(vault, "search", 1, 25.0, state_root=state)
        result = metrics_summary(vault, state_root=state)
        assert result.total == 2
        assert result.failures == 1
        assert result.commands == {"search": 1, "status": 1}
        assert (state / "metrics.jsonl").is_file()
        assert metrics_summary(vault).commands == {"legacy": 1}
    finally:
        os.chmod(vault, 0o700)


def test_tailscale_device_filter_excludes_funnel_ingress_nodes() -> None:
    payload = {
        "Self": {"ID": "n1", "HostName": "jm-omachy", "OS": "linux", "Online": True},
        "Peer": {
            "k1": {"ID": "f1", "HostName": "funnel-ingress-node", "OS": "linux", "Online": True},
            "k2": {"ID": "f2", "HostName": "funnel-ingress-node", "OS": "linux", "Online": True},
            "k3": {"ID": "p1", "HostName": "macbook-pro", "OS": "macOS", "Online": True},
            "k4": {"ID": "p2", "HostName": "iphone171", "OS": "iOS", "Online": False},
            "k5": {"ID": "p1", "HostName": "macbook-pro", "OS": "macOS", "Online": True},
        },
    }
    devices = _parse_tailscale_devices(payload)
    assert [d["name"] for d in devices] == ["jm-omachy", "macbook-pro", "iphone171"]


@pytest.mark.parametrize("generation_rows", [None, 0, 2])
def test_ops_overview_includes_vectors_chunks_and_disk(
    tmp_path: Path, generation_rows: int | None
) -> None:
    state = tmp_path / "state"
    share = tmp_path / "share"
    state.mkdir()
    db = share / "vault" / ".sb" / "vectors.db"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE chunks (id INTEGER PRIMARY KEY)")
    if generation_rows is None:
        conn.execute("INSERT INTO chunks VALUES (1), (2), (3)")
    else:
        conn.execute("CREATE TABLE record_vectors (record_id TEXT PRIMARY KEY)")
        conn.executemany(
            "INSERT INTO record_vectors VALUES (?)", [(str(i),) for i in range(generation_rows)]
        )
    conn.commit()
    conn.close()

    overview = collect_ops_overview(state_root=state, share_root=share, probe_system=False)
    assert overview["storage"]["vectors_chunks"] == (3 if generation_rows is None else generation_rows)
    assert overview["storage"]["disk"]["total_gb"] > 0


def test_web_remediation_endpoints_and_token_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault = tmp_path / "vault"
    state = tmp_path / "state"
    vault.mkdir()
    state.mkdir()
    (vault / "generation.json").write_text("{}", encoding="utf-8")
    record_command(vault, "status", 0, 10.0, state_root=state)

    monkeypatch.setenv("SB_WEB_TOKEN", "test-secret-token")
    config = Config(raw={"vault_root": str(vault), "state_root": str(state), "share_root": str(tmp_path / "share"), "backup_root": str(tmp_path / "backups")})
    server = build_server(config, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    auth = {"Authorization": "Bearer test-secret-token"}
    try:
        # Root HTML links to /ops and remains accessible
        with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert 'href="/ops"' in html
            assert "/api/retention?summary=1" in html

        # Unauthenticated /api/* is rejected with 401
        with pytest.raises(HTTPError) as exc_info:
            urlopen(f"http://127.0.0.1:{port}/api/obligations/recurrence?rule=FREQ=DAILY", timeout=5)
        assert exc_info.value.code == 401

        # Authenticated recurrence endpoint
        req = Request(f"http://127.0.0.1:{port}/api/obligations/recurrence?rule=FREQ=DAILY;INTERVAL=2", headers=auth)
        with urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["frequency"] == "DAILY"
            assert data["interval"] == 2

        # Authenticated written answer extraction endpoint
        body = json.dumps({"kind": "date", "text": "날짜: 2026-12-13\n메모"}).encode("utf-8")
        req_ans = Request(
            f"http://127.0.0.1:{port}/api/recall/answer",
            data=body,
            headers={**auth, "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req_ans, timeout=5) as resp:
            ans = json.loads(resp.read().decode("utf-8"))
            assert ans == {"kind": "date", "value": "2026-12-13"}

        # Authenticated /api/retention?summary=1
        req_ret = Request(f"http://127.0.0.1:{port}/api/retention?summary=1", headers=auth)
        with urlopen(req_ret, timeout=5) as resp:
            ret = json.loads(resp.read().decode("utf-8"))
            assert ret["orphan_blobs"] == []
            assert "orphan_blobs_omitted" in ret

        # Authenticated /api/metrics reads from state_root for sealed vault
        req_met = Request(f"http://127.0.0.1:{port}/api/metrics", headers=auth)
        with urlopen(req_met, timeout=5) as resp:
            met = json.loads(resp.read().decode("utf-8"))
            assert met["total"] == 1
            assert met["commands"] == {"status": 1}
    finally:
        server.shutdown()
        server.server_close()


def test_doctor_checks_scheduler_assets_passes(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    init_vault(vault)
    cfg = Config(raw={"vault_root": str(vault)})
    checks = {c.name: c for c in doctor(cfg)}
    assert checks["scheduler-assets"].status == "pass"
