"""Readiness reflects verified artifacts, bounded freshness, and durable failures."""

from __future__ import annotations

import fcntl
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import cast, final, override

import pytest

import sb.backup_verification as verification_module
import sb.ops as ops_module
import sb.readiness as readiness_module
from sb.backup_verification import read_verification, verification_path, verify_backup
from sb.config import Config
from sb.effect_values import is_json_object
from sb.ops import OperationError, create_backup, restore_backup
from sb.readiness import readiness
from sb.readiness_checks import LOCK_WAIT_SECONDS, ReadinessPolicy, generation_checks, ledger_checks
from sb.request_store import RequestStore
from sb.store import DerivStatus, Run, deriv_key
from sb.store.ledger import DerivationOutput, Ledger
from tests.ops_fixture import seed_vault
from tests.test_cli import cli_with_config
from tests.test_request_store import request_identity
from tests.test_web import request, running

NOW = datetime(2030, 1, 2, 12, tzinfo=UTC)


class Clock(datetime):
    @classmethod
    @override
    def now(cls, tz: tzinfo | None = None) -> datetime:
        del tz
        return NOW


def _mark_failed_at(ledger: Ledger, key: str, stamp: str, error: str) -> None:
    instant = datetime.fromisoformat(stamp)

    class StampClock(datetime):
        @classmethod
        @override
        def now(cls, tz: tzinfo | None = None) -> datetime:
            del tz
            return instant

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sb.store.ledger.datetime", StampClock)
        ledger.mark_failed(key, error)


def _mark_done_at(ledger: Ledger, key: str, output: DerivationOutput, stamp: str) -> None:
    instant = datetime.fromisoformat(stamp)

    class StampClock(datetime):
        @classmethod
        @override
        def now(cls, tz: tzinfo | None = None) -> datetime:
            del tz
            return instant

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sb.store.ledger.datetime", StampClock)
        ledger.mark_done(key, output)


@pytest.fixture
def configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setattr(ops_module, "datetime", Clock)
    monkeypatch.setattr(verification_module, "datetime", Clock)
    monkeypatch.setattr(readiness_module, "datetime", Clock)
    root, config = seed_vault(tmp_path)
    with Ledger(root) as ledger:
        ledger.record_run(Run("ready-run", (NOW - timedelta(minutes=2)).isoformat(),
            (NOW - timedelta(minutes=1)).isoformat(), None, "ok"))
    return Config(raw={**config.raw, "backup_root": str(tmp_path / "backups"),
        "request_root": str(tmp_path / "requests"), "state_root": str(tmp_path / "state")})


def backup(config: Config) -> Path:
    archive = Path(config.backup_root) / "ready.tar.gz"
    _ = create_backup(config.vault_root, archive)
    return archive


def test_file_mtime_does_not_prove_backup_and_verified_file_changes_invalidate(configured: Config) -> None:
    archive = backup(configured)
    assert readiness(configured)["status"] == "degraded"
    reasons = readiness(configured)["reasons"]
    assert isinstance(reasons, list)
    assert "VERIFIED_BACKUP_UNAVAILABLE" in reasons
    receipt = verify_backup(archive)
    assert receipt.files > 0
    assert readiness(configured)["status"] == "ready"
    assert not list(archive.parent.glob(".verify-backup-*"))
    before = archive.stat()
    raw = archive.read_bytes()
    _ = archive.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    os.utime(archive, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert readiness(configured)["status"] == "degraded"
    with pytest.raises(OperationError):
        _ = verify_backup(archive)
    assert not list(archive.parent.glob(".verify-backup-*"))


@pytest.mark.parametrize("age,status,code", [
    (timedelta(hours=49), "ok", "LAST_RUN_STALE_OR_INVALID"),
    (timedelta(minutes=1), "error", "LAST_RUN_UNSUCCESSFUL"),
    (timedelta(minutes=-1), "ok", "LAST_RUN_STALE_OR_INVALID"),
])
def test_old_failed_and_future_runs_are_degraded(configured: Config, age: timedelta, status: str, code: str) -> None:
    _ = verify_backup(backup(configured))
    with Ledger(configured.vault_root) as ledger:
        ledger.record_run(Run("ready-run", (NOW - age - timedelta(minutes=1)).isoformat(),
            (NOW - age).isoformat(), None, status))
    result = readiness(configured)
    assert result["status"] == "degraded"
    reasons = result["reasons"]
    assert isinstance(reasons, list)
    assert code in reasons


def test_receipt_ages_and_future_timestamps_are_not_fresh(configured: Config) -> None:
    archive = backup(configured)
    original = verify_backup(archive)
    with pytest.raises(ValueError):
        _ = read_verification(archive, NOW + timedelta(hours=49), 48 * 3600)
    changed = original.model_copy(update={"verified_at": (NOW + timedelta(days=1)).isoformat()})
    _ = verification_path(archive).write_text(changed.model_dump_json())
    assert readiness(configured)["status"] == "degraded"


def test_new_bad_backup_is_not_hidden_by_previous_valid_backup(configured: Config) -> None:
    archive = backup(configured)
    _ = verify_backup(archive)
    damaged = archive.parent / "newer.tar.gz"
    _ = damaged.write_bytes(b"damaged new backup")
    os.utime(damaged, ns=(archive.stat().st_mtime_ns + 1, archive.stat().st_mtime_ns + 1))
    result = readiness(configured)
    assert result["status"] == "degraded"
    assert result["last_verified_backup"] == archive.name
    reasons = result["reasons"]
    assert isinstance(reasons, list)
    assert "LATEST_BACKUP_UNVERIFIED" in reasons


def test_verified_backup_of_another_vault_does_not_make_this_vault_ready(configured: Config, tmp_path: Path) -> None:
    other, _ = seed_vault(tmp_path / "other")
    archive = Path(configured.backup_root) / "wrong-vault.tar.gz"
    _ = create_backup(other, archive)
    _ = verify_backup(archive)
    report = readiness(configured)
    assert report["status"] == "degraded"
    reasons = report["reasons"]
    assert isinstance(reasons, list)
    assert "VERIFIED_BACKUP_UNAVAILABLE" in reasons
    assert report["backup_error"] == "BACKUP_ORIGIN_MISMATCH"


def test_managed_backup_keeps_provider_origin(configured: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del configured
    from sb.generation_runtime import GenerationMutationService
    from sb.runtime_backup import backup_runtime, verify_runtime_backup
    from tests.test_runtime_reliability import managed

    config = managed(tmp_path / "managed")
    service = GenerationMutationService.from_config(config)
    try:
        _ = service.remember("기억 백업 검증", "backup", NOW)
        archive = tmp_path / "managed.tar.gz"
        _ = backup_runtime(config, archive)
        original_restore = restore_backup
        observed_lock: list[bool] = []

        def check_lock(archive_path: Path, destination: Path) -> ops_module.RestoreResult:
            with closing(sqlite3.connect(Path(config.request_root) / "journal.db", timeout=0)) as contender:
                _ = contender.execute("BEGIN IMMEDIATE")
                contender.rollback()
            descriptor = os.open(Path(config.state_root) / "generation-writer.lock", os.O_RDWR)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(descriptor)
            observed_lock.append(True)
            return original_restore(archive_path, destination)

        monkeypatch.setattr(verification_module, "restore_backup", check_lock)
        receipt = verify_runtime_backup(config, archive)
        assert observed_lock == [True]
        assert receipt.origin == f"provider:{config.provider_instance_id}"
        assert read_verification(archive, NOW, 48*3600, expected_origin=receipt.origin) == receipt
        assert receipt.generation is not None
        newer = receipt.generation.model_copy(update={"tombstone_sequence": 1})
        observed_lock.clear()
        with pytest.raises(OperationError, match="BACKUP_TOMBSTONE_OR_PROVIDER_MISMATCH"):
            _ = verify_backup(archive, expected_generation=newer)
        assert observed_lock == []  # Reject before creating any restored plaintext.
        with pytest.raises(ValueError, match="BACKUP_TOMBSTONE_OR_PROVIDER_MISMATCH"):
            _ = read_verification(archive, NOW, 48*3600, expected_generation=newer)
    finally:
        service.close()


@pytest.mark.parametrize("state", ["pending", "processing", "failed", "expired", "reapproval_required"])
def test_stalled_or_failed_request_degrades_readiness(configured: Config, state: str) -> None:
    _ = verify_backup(backup(configured))
    with closing(RequestStore(Path(configured.request_root))) as store:
        _ = store.accept(request_identity(), {"state": "pending"}, NOW - timedelta(minutes=16))
        _ = store.db.execute("UPDATE requests SET state=?", (state,))
    result = readiness(configured)
    assert result["status"] == "degraded"
    expected = "REQUESTS_STALLED" if state in {"pending", "processing"} else "RECENT_REQUEST_FAILURES"
    reasons = result["reasons"]
    assert isinstance(reasons, list)
    assert expected in reasons


def test_historical_request_failure_remains_counted_but_does_not_block(configured: Config) -> None:
    _ = verify_backup(backup(configured))
    with closing(RequestStore(Path(configured.request_root))) as store:
        _ = store.accept(request_identity(), {"state": "pending"}, NOW - timedelta(days=3))
        _ = store.db.execute("UPDATE requests SET state='failed'")
    result = readiness(configured)
    assert result["status"] == "ready"
    assert result["requests"] == {"failed": 1} and result["recent_failed_requests"] == 0


def test_historical_llm_timeout_reconciliation_updates_live_readiness(configured: Config) -> None:
    _ = verify_backup(backup(configured))
    failed_key = deriv_key(("note-a",), "brief", "p", "m")
    done_key = deriv_key(("note-b",), "brief", "p", "m")
    with Ledger(configured.vault_root) as ledger:
        ledger.ensure_derivation(failed_key, "brief", "run-old")
        ledger.mark_running(failed_key, "run-old")
        _mark_failed_at(
            ledger,
            failed_key,
            "2026-10-03T00:00:00.000Z",
            "LLM unavailable after 2 attempts: timeout after 120s",
        )
        ledger.ensure_derivation(done_key, "brief", "run-new")
        ledger.mark_running(done_key, "run-new")
        _mark_done_at(
            ledger,
            done_key,
            DerivationOutput(output_hash="out", output_path="daily/2026-10-05.md"),
            "2026-10-05T00:00:00.000Z",
        )

    with running(configured) as url:
        before_code, before_body = request(url + "/ready")
        before = cast(dict[str, object], before_body)
        assert before_code == 503
        assert "DERIVATIONS_FAILED" in cast(list[str], before["reasons"])

        with Ledger(configured.vault_root) as ledger:
            closed = ledger.supersede_historical_brief_failures()
            failed = ledger.get_derivation(failed_key)
        assert closed == 1
        assert failed is not None
        assert failed.status == DerivStatus.SUPERSEDED.value
        assert failed.error == "LLM unavailable after 2 attempts: timeout after 120s"

        after_code, after_body = request(url + "/ready")
        after = cast(dict[str, object], after_body)
        assert after_code == 200
        assert after["status"] == "ready"
        assert after["failed_derivations"] == 0


def test_corrupt_journal_and_unreadable_backup_are_degraded(configured: Config) -> None:
    archive = backup(configured)
    _ = verify_backup(archive)
    request_root = Path(configured.request_root)
    request_root.mkdir()
    _ = (request_root / "journal.db").write_bytes(b"not a SQLite database")
    result = readiness(configured)
    reasons = result["reasons"]
    assert isinstance(reasons, list)
    assert "REQUEST_JOURNAL_UNREADABLE" in reasons
    assert (request_root / "journal.db").read_bytes() == b"not a SQLite database"
    verification_path(archive).unlink()
    verification_path(archive).symlink_to(archive)
    assert readiness(configured)["status"] == "degraded"


def test_missing_managed_control_journals_are_not_created(configured: Config) -> None:
    config = Config(raw={**configured.raw, "share_root": str(Path(configured.vault_root).parent)})
    result = readiness(config)
    assert result["status"] == "degraded"
    reasons = result["reasons"]
    assert isinstance(reasons, list)
    assert "REQUEST_JOURNAL_UNREADABLE" in reasons
    assert "GENERATION_JOURNAL_UNREADABLE" in reasons
    assert not Path(config.request_root).exists() and not Path(config.state_root).exists()


def test_cli_backup_verifies_and_verify_existing_archive(configured: Config, tmp_path: Path) -> None:
    archive = Path(configured.backup_root) / "cli.tar.gz"
    code, output, error = cli_with_config(tmp_path, Path(configured.vault_root), ["backup", str(archive)])
    assert code == 0, error
    assert '"verification"' in output
    verification_path(archive).unlink()
    code, output, error = cli_with_config(tmp_path, Path(configured.vault_root), ["verify-backup", str(archive)])
    assert code == 0 and "isolated-vault-restore-v1" in output, error
    assert readiness(configured)["status"] == "ready"


def test_http_health_is_live_while_readiness_tracks_verified_backup(configured: Config) -> None:
    archive = backup(configured)
    with running(configured) as url:
        assert request(url + "/health")[0] == 200
        assert request(url + "/ready")[0] == 503
        _ = verify_backup(archive)
        code, result = request(url + "/ready")
        assert code == 200
        assert is_json_object(result)
        assert result["status"] == "ready"


def test_generation_cleanup_and_invalid_policy(configured: Config) -> None:
    from sb.readiness_checks import ReadinessPolicy, generation_checks

    journal = Path(configured.state_root) / "generation-journal.db"
    journal.parent.mkdir()
    connection = sqlite3.connect(journal)
    try:
        _ = connection.execute("CREATE TABLE activations(phase TEXT,updated_at TEXT)")
        _ = connection.execute("INSERT INTO activations VALUES('disposing',?)", ((NOW-timedelta(hours=1)).isoformat(),))
        connection.commit()
    finally:
        connection.close()
    assert generation_checks(journal, NOW, ReadinessPolicy())["generation_cleanup"] is False
    invalid = Config(raw={**configured.raw, "readiness": {"max_run_age_hours": True}})
    assert readiness(invalid)["reasons"] == ["READINESS_POLICY_INVALID"]


def test_corrupt_run_payload_still_returns_json_degraded(configured: Config) -> None:
    _ = verify_backup(backup(configured))
    with closing(sqlite3.connect(Path(configured.vault_root) / ".sb" / "ledger.db")) as connection:
        _ = connection.execute("UPDATE run SET git_commit=?", (b"invalid blob",))
        connection.commit()
    with running(configured) as url:
        code, report = request(url + "/ready")
        assert code == 503
        assert is_json_object(report)
        reasons = report["reasons"]
        assert isinstance(reasons, list)
        assert "VAULT_UNREADABLE" in reasons


@final
class PausedTime:
    """Replaces `time` in the wait loop: a pause moves the clock and runs the next step instead of sleeping."""

    def __init__(self, on_pause: Callable[[PausedTime], None] = lambda _clock: None) -> None:
        self.now = 0.0
        self.pauses = 0
        self.on_pause = on_pause

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.pauses += 1
        self.on_pause(self)


@pytest.fixture
def served(tmp_path: Path) -> Config:
    from sb.generation_runtime import GenerationMutationService
    from tests.test_runtime_reliability import managed

    config = managed(tmp_path)
    service = GenerationMutationService.from_config(config)
    try:
        _ = service.remember("synthetic note", "synthetic", NOW)
    finally:
        service.close()
    return config


def _hold(config: Config, name: str) -> Callable[[], None]:
    """Take a writer's lock and return its release."""
    if name == "generation_lock":
        descriptor = os.open(Path(config.state_root) / "generation.lock", os.O_RDWR | os.O_CLOEXEC)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        return lambda: os.close(descriptor)
    writer = sqlite3.connect(_journal(config, name), isolation_level=None)
    _ = writer.execute("BEGIN EXCLUSIVE")
    return writer.close


def _journal(config: Config, name: str) -> Path:
    return (Path(config.request_root) / "journal.db" if name == "request_journal"
        else Path(config.state_root) / "generation-journal.db")


def _report(config: Config, monkeypatch: pytest.MonkeyPatch, clock: PausedTime) -> tuple[dict[str, bool], list[str]]:
    monkeypatch.setattr("sb.readiness_checks.time", clock)
    result = readiness(config, now=NOW)
    return cast(dict[str, bool], result["checks"]), cast(list[str], result["reasons"])


LOCKS = {
    "request_journal": "REQUEST_JOURNAL_LOCK_TIMEOUT",
    "generation_journal": "GENERATION_JOURNAL_LOCK_TIMEOUT",
    "generation_lock": "VAULT_LOCK_TIMEOUT",
}


@pytest.mark.parametrize("name", LOCKS)
def test_ready_waits_for_a_lock_already_held_and_then_answers(
    served: Config, monkeypatch: pytest.MonkeyPatch, name: str,
) -> None:
    release = _hold(served, name)

    def release_on_third_pause(clock: PausedTime) -> None:
        if clock.pauses == 3:
            release()

    clock = PausedTime(release_on_third_pause)
    checks, reasons = _report(served, monkeypatch, clock)
    assert clock.pauses == 3
    assert checks["request_journal"] and checks["generation_journal"] and checks["readable"]
    assert not [reason for reason in reasons if "LOCK_TIMEOUT" in reason or "UNREADABLE" in reason]


@pytest.mark.parametrize("name,reason", LOCKS.items())
def test_ready_gives_up_on_a_held_lock_without_calling_it_damage(
    served: Config, monkeypatch: pytest.MonkeyPatch, name: str, reason: str,
) -> None:
    release = _hold(served, name)
    try:
        clock = PausedTime()
        checks, reasons = _report(served, monkeypatch, clock)
    finally:
        release()
    assert clock.now == pytest.approx(LOCK_WAIT_SECONDS)
    assert checks["readable"] is False
    assert reason in reasons
    assert "VAULT_LOCK_TIMEOUT" in reasons
    assert not [item for item in reasons if "UNREADABLE" in item]


def test_ready_spends_one_budget_across_all_locks(served: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    release_journal = _hold(served, "generation_journal")
    release_lock: list[Callable[[], None]] = []

    def swap_locks_after_three_seconds(clock: PausedTime) -> None:
        if clock.now >= 3 and not release_lock:
            release_journal()
            release_lock.append(_hold(served, "generation_lock"))

    clock = PausedTime(swap_locks_after_three_seconds)
    checks, reasons = _report(served, monkeypatch, clock)
    release_lock[0]()
    assert checks["generation_journal"] is True
    assert "VAULT_LOCK_TIMEOUT" in reasons
    assert clock.now == pytest.approx(LOCK_WAIT_SECONDS)


@pytest.mark.parametrize("name,reason", [
    ("request_journal", "REQUEST_JOURNAL_UNREADABLE"), ("generation_journal", "GENERATION_JOURNAL_UNREADABLE"),
])
def test_ready_reports_a_damaged_journal_at_once(
    served: Config, monkeypatch: pytest.MonkeyPatch, name: str, reason: str,
) -> None:
    _ = _journal(served, name).write_bytes(b"not a SQLite database")
    clock = PausedTime()
    checks, reasons = _report(served, monkeypatch, clock)
    assert clock.pauses == 0
    assert checks["readable"] is False
    assert reason in reasons
    assert "VAULT_UNREADABLE" in reasons
    assert not [item for item in reasons if "LOCK_TIMEOUT" in item]


def test_damage_in_one_journal_is_not_hidden_by_a_lock_on_the_other(
    served: Config, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = _journal(served, "request_journal").write_bytes(b"not a SQLite database")
    release = _hold(served, "generation_journal")
    try:
        _, reasons = _report(served, monkeypatch, PausedTime())
    finally:
        release()
    assert {"REQUEST_JOURNAL_UNREADABLE", "GENERATION_JOURNAL_LOCK_TIMEOUT", "VAULT_UNREADABLE"} <= set(reasons)
    assert "VAULT_LOCK_TIMEOUT" not in reasons


def test_ready_keeps_writers_out_without_writing_to_the_request_journal(
    served: Config, monkeypatch: pytest.MonkeyPatch,
) -> None:
    releases: list[Callable[[], None]] = []
    writer_refused: list[bool] = []

    def then_lock_requests(db: Path, now: datetime, policy: ReadinessPolicy) -> dict[str, bool]:
        flags = generation_checks(db, now, policy)
        releases.append(_hold(served, "request_journal"))
        return flags

    def while_pinned(root: Path, now: datetime, policy: ReadinessPolicy, max_attempts: int) -> object:
        descriptor = os.open(Path(served.state_root) / "generation.lock", os.O_RDWR | os.O_CLOEXEC)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            writer_refused.append(True)
        finally:
            os.close(descriptor)
        return ledger_checks(root, now, policy, max_attempts)

    monkeypatch.setattr("sb.readiness.generation_checks", then_lock_requests)
    monkeypatch.setattr("sb.readiness.ledger_checks", while_pinned)
    clock = PausedTime()
    checks, _ = _report(served, monkeypatch, clock)
    releases[0]()
    assert checks["readable"] is True
    assert writer_refused == [True]
    assert clock.pauses == 0


def test_other_reads_keep_their_own_waits(served: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    from sb import generations
    from sb.runtime_access import read_root

    operations: list[int] = []
    timeouts: list[int] = []
    flock = fcntl.flock
    active = generations.GenerationStore.active

    def recorded_flock(descriptor: int, operation: int) -> None:
        operations.append(operation)
        flock(descriptor, operation)

    def recorded_active(store: generations.GenerationStore) -> generations.Generation:
        assert store.requests is not None
        for connection in (store.journal, store.requests.db):
            timeouts.append(cast(tuple[int], connection.execute("PRAGMA busy_timeout").fetchone())[0])
        return active(store)

    monkeypatch.setattr("sb.generations.fcntl.flock", recorded_flock)
    monkeypatch.setattr(generations.GenerationStore, "active", recorded_active)
    with read_root(served) as root:
        assert root.is_dir()
    assert operations == [fcntl.LOCK_SH, fcntl.LOCK_UN]
    assert timeouts == [30_000, 30_000]
