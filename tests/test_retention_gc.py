"""Tests for automated release retention and GFS backup pruning."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sb.retention_gc import prune_backups, prune_releases, storage_summary


def test_prune_releases_keeps_pinned_and_recent(tmp_path: Path) -> None:
    app_root = tmp_path / "app"
    releases = app_root / "releases"
    releases.mkdir(parents=True)

    for idx in range(8):
        rel = releases / f"rel-{idx:02d}"
        rel.mkdir()
        (rel / "payload.bin").write_bytes(b"x" * 100)
        os.utime(rel, (1_700_000_000 + idx * 10, 1_700_000_000 + idx * 10))

    # Pin the oldest release as rollback and newest as current
    (app_root / "current").symlink_to(releases / "rel-07")
    (app_root / "current.rollback").symlink_to(releases / "rel-00")

    dry = prune_releases(app_root, keep_recent=3, dry_run=True)
    assert dry.dry_run is True
    assert set(dry.pinned) == {"rel-00", "rel-07"}
    assert set(dry.kept) == {"rel-00", "rel-05", "rel-06", "rel-07"}
    assert set(dry.removed) == {"rel-01", "rel-02", "rel-03", "rel-04"}
    assert dry.freed_bytes == 400
    assert (releases / "rel-01").exists()

    applied = prune_releases(app_root, keep_recent=3, dry_run=False)
    assert applied.dry_run is False
    assert set(applied.removed) == {"rel-01", "rel-02", "rel-03", "rel-04"}
    assert not (releases / "rel-01").exists()
    assert (releases / "rel-00").exists()
    assert (releases / "rel-07").exists()


def test_prune_backups_gfs_retention(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()

    # Include same-day retries alongside backups spanning weeks and months.
    stamps = [
        "20261001T030000+0900",
        "20261015T030000+0900",
        "20261101T030000+0900",
        "20261115T030000+0900",
        "20261201T030000+0900",
        "20261205T030000+0900",
        "20261208T030000+0900",
        "20261209T030000+0900",
        "20261210T030000+0900",
        "20261211T010000+0900",
        "20261211T020000+0900",
        "20261211T030000+0900",
    ]
    for s in stamps:
        base = f"second-brain-{s}.tar.gz"
        (backups / base).write_bytes(b"a" * 50)
        (backups / f"{base}.sha256").write_text("abc\n", encoding="utf-8")
        (backups / f"{base}.verified.json").write_text("{}\n", encoding="utf-8")
    (backups / "unrelated.txt").write_text("keep", encoding="utf-8")

    result = prune_backups(backups, keep_daily=3, keep_weekly=2, keep_monthly=2, dry_run=False)
    assert "second-brain-20261211T030000+0900.tar.gz" in result.kept_sets
    assert "second-brain-20261210T030000+0900.tar.gz" in result.kept_sets
    assert "second-brain-20261209T030000+0900.tar.gz" in result.kept_sets
    assert "second-brain-20261211T020000+0900.tar.gz" not in result.kept_sets
    assert not (backups / "second-brain-20261211T020000+0900.tar.gz.sha256").exists()
    # November monthly kept, October pruned
    assert "second-brain-20261115T030000+0900.tar.gz" in result.kept_sets
    assert "second-brain-20261001T030000+0900.tar.gz" not in result.kept_sets
    assert (backups / "unrelated.txt").exists()
    assert len(result.removed_files) > 0


def test_storage_summary_and_validation(tmp_path: Path) -> None:
    state = tmp_path / "state"
    share = tmp_path / "share"
    (state / "app" / "releases" / "r1").mkdir(parents=True)
    (state / "app" / "releases" / "r1" / "f").write_bytes(b"12345")
    (state / "backups").mkdir(parents=True)
    (state / "backups" / "second-brain-20261211T030000+0900.tar.gz").write_bytes(b"123")
    (share / "vault-generations" / "g1").mkdir(parents=True)

    summary = storage_summary(state, share)
    assert summary.releases_count == 1
    assert summary.backup_sets_count == 1
    assert summary.vault_generations_count == 1
    assert summary.releases_bytes == 5
    assert summary.backups_bytes == 3

    with pytest.raises(ValueError):
        prune_releases(state / "app", keep_recent=0)
    with pytest.raises(ValueError):
        prune_backups(state / "backups", keep_daily=0)
