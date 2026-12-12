"""Tests for phase-2 advancement: storage GC CLI, ecosystem/ontology APIs, obligations, and refactored helpers."""

from __future__ import annotations

import json
import os
import threading
from datetime import date
from pathlib import Path
from urllib.request import urlopen

import pytest

from sb import company_db_freshness, pipeline
from sb.cli import main as cli_main
from sb.company_freshness_helpers import auto_receipt_digest
from sb.config import Config
from sb.ecosystem_context import collect_ecosystem_context
from sb.obligation_recurrence_rule import Frequency, parse_rule
from sb.pipeline_dates import _calendar_day, _dest
from sb.web import build_server
from scripts.ontology_pilot.importer import import_package
from tests.test_ontology_pilot import facts, package, raw


def test_cli_gc_storage_dry_run_and_apply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    state = tmp_path / "state"
    backups = state / "backups"
    releases = state / "app" / "releases"
    releases.mkdir(parents=True)
    backups.mkdir(parents=True)
    for idx in range(7):
        rel = releases / f"r{idx:02d}"
        rel.mkdir()
        (rel / "x.bin").write_bytes(b"1" * 10)
        os.utime(rel, (1_700_000_000 + idx * 10, 1_700_000_000 + idx * 10))
    (state / "app" / "current").symlink_to(releases / "r06")

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'vault_root = "{tmp_path / "vault"}"\n'
        f'state_root = "{state}"\n'
        f'backup_root = "{backups}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SB_CONFIG", str(cfg))

    rc = cli_main(["gc", "--storage", "--json"])
    assert rc == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"] is True
    assert set(dry["releases"]["removed"]) == {"r00", "r01"}
    assert (releases / "r00").exists()

    rc2 = cli_main(["gc", "--storage", "--apply", "--json"])
    assert rc2 == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["dry_run"] is False
    assert not (releases / "r00").exists()
    assert (releases / "r06").exists()


def test_web_ecosystem_context_and_ontology_query(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    pilot = import_package(package(raw(), facts()))
    source_id = pilot["dataset"]["source_objects"][0]["id"]
    ont_state = tmp_path / "ont.json"
    ont_state.write_text(json.dumps(pilot, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("SB_ONTOLOGY_STATE_PATH", str(ont_state))

    config = Config(raw={"vault_root": str(vault), "state_root": str(tmp_path / "state"), "share_root": str(tmp_path / "share"), "backup_root": str(tmp_path / "backups")})
    server = build_server(config, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/ecosystem/context?probe=0", timeout=5) as resp:
            assert resp.status == 200
            eco = json.loads(resp.read().decode("utf-8"))
            assert eco["ontology"]["configured"] is True
            assert eco["ontology"]["state_present"] is True
            assert eco["capabilities"]["obligations_core"] is True
            assert eco["capabilities"]["ecosystem_context"] is True

        with urlopen(
            f"http://127.0.0.1:{port}/api/ontology/query?q=synthetic-project&allow_source={source_id}",
            timeout=5,
        ) as resp:
            assert resp.status == 200
            ont = json.loads(resp.read().decode("utf-8"))
            assert ont["state_loaded"] is True
            assert len(ont["ontology_hits"]) == 1
    finally:
        server.shutdown()
        server.server_close()


def test_obligations_recurrence_and_monolith_reexports(tmp_path: Path) -> None:
    rule = parse_rule("FREQ=DAILY;INTERVAL=2")
    assert rule.frequency is Frequency.DAILY
    assert rule.matches(date(2026, 12, 1), date(2026, 12, 3)) is True
    assert rule.matches(date(2026, 12, 1), date(2026, 12, 2)) is False

    assert pipeline._dest("sample") == _dest("sample")
    assert pipeline._calendar_day("2026-12-13") == _calendar_day("2026-12-13")
    assert company_db_freshness.auto_receipt_digest({"k": "v"}) == auto_receipt_digest({"k": "v"})
    ctx = collect_ecosystem_context(state_root=tmp_path, share_root=tmp_path, probe_system=False)
    assert "domains" in ctx
