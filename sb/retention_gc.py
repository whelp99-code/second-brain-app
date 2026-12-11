"""Automated retention GC for locked production releases and GFS backup archives."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

_BACKUP_TS_RE = re.compile(r"^second-brain-(\d{8})T(\d{6})([+-]\d{4}|Z)\.tar\.gz$")


@dataclass(frozen=True, slots=True)
class ReleasePruneResult:
    kept: tuple[str, ...]
    removed: tuple[str, ...]
    pinned: tuple[str, ...]
    freed_bytes: int
    dry_run: bool


@dataclass(frozen=True, slots=True)
class BackupPruneResult:
    kept_sets: tuple[str, ...]
    removed_files: tuple[str, ...]
    freed_bytes: int
    dry_run: bool


@dataclass(frozen=True, slots=True)
class StorageSummary:
    releases_count: int
    backup_sets_count: int
    vault_generations_count: int
    releases_bytes: int
    backups_bytes: int


def _tree_bytes(path: Path) -> int:
    if path.is_symlink() or not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for item in path.rglob("*"):
        if item.is_symlink():
            continue
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total


def prune_releases(
    app_root: Path,
    *,
    keep_recent: int = 5,
    dry_run: bool = False,
) -> ReleasePruneResult:
    """Keep all symlink-pinned releases plus the newest `keep_recent` releases."""
    if keep_recent < 1:
        raise ValueError("keep_recent must be >= 1")
    releases_dir = app_root / "releases"
    if not releases_dir.is_dir():
        return ReleasePruneResult((), (), (), 0, dry_run)

    pinned: set[str] = set()
    for entry in app_root.iterdir():
        if entry.is_symlink():
            try:
                target = entry.resolve(strict=True)
            except OSError:
                continue
            if target.parent == releases_dir.resolve():
                pinned.add(target.name)

    release_dirs = sorted(
        (p for p in releases_dir.iterdir() if p.is_dir() and not p.is_symlink()),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    keep_names = pinned | {p.name for p in release_dirs[:keep_recent]}
    kept: list[str] = []
    removed: list[str] = []
    freed = 0
    for rel in release_dirs:
        if rel.name in keep_names:
            kept.append(rel.name)
            continue
        freed += _tree_bytes(rel)
        if not dry_run:
            shutil.rmtree(rel)
        removed.append(rel.name)
    return ReleasePruneResult(
        kept=tuple(sorted(kept)),
        removed=tuple(sorted(removed)),
        pinned=tuple(sorted(pinned)),
        freed_bytes=freed,
        dry_run=dry_run,
    )


def _backup_timestamp(tar_path: Path) -> datetime:
    match = _BACKUP_TS_RE.match(tar_path.name)
    if match:
        date_part, time_part, tz_part = match.groups()
        iso_tz = "+0000" if tz_part == "Z" else tz_part
        try:
            return datetime.strptime(f"{date_part}{time_part}{iso_tz}", "%Y%m%d%H%M%S%z")
        except ValueError:
            pass
    return datetime.fromtimestamp(tar_path.stat().st_mtime, tz=UTC)


def prune_backups(
    backups_dir: Path,
    *,
    keep_daily: int = 7,
    keep_weekly: int = 4,
    keep_monthly: int = 3,
    dry_run: bool = False,
) -> BackupPruneResult:
    """Apply GFS (daily/weekly/monthly) retention to `second-brain-*.tar.gz` sets."""
    if keep_daily < 1 or keep_weekly < 0 or keep_monthly < 0:
        raise ValueError("invalid retention counts")
    if not backups_dir.is_dir():
        return BackupPruneResult((), (), 0, dry_run)

    tars = sorted(
        (p for p in backups_dir.glob("second-brain-*.tar.gz") if p.is_file()),
        key=lambda p: (_backup_timestamp(p), p.name),
        reverse=True,
    )
    keep_bases: set[str] = set()
    seen_days: set[date] = set()

    seen_weeks: set[tuple[int, int]] = set()
    seen_months: set[tuple[int, int]] = set()
    for tar in tars:
        ts = _backup_timestamp(tar)
        day = ts.date()
        if len(seen_days) < keep_daily and day not in seen_days:
            seen_days.add(day)
            keep_bases.add(tar.name)
        iso = ts.isocalendar()
        week_key = (iso.year, iso.week)
        month_key = (ts.year, ts.month)
        if len(seen_weeks) < keep_weekly and week_key not in seen_weeks:
            seen_weeks.add(week_key)
            keep_bases.add(tar.name)
        if len(seen_months) < keep_monthly and month_key not in seen_months:
            seen_months.add(month_key)
            keep_bases.add(tar.name)

    removed_files: list[str] = []
    freed = 0
    for entry in sorted(backups_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file() or not entry.name.startswith("second-brain-") or ".tar.gz" not in entry.name:
            continue
        base = entry.name.split(".tar.gz", maxsplit=1)[0] + ".tar.gz"
        if base in keep_bases:
            continue
        freed += _tree_bytes(entry)
        if not dry_run:
            entry.unlink()
        removed_files.append(entry.name)

    return BackupPruneResult(
        kept_sets=tuple(sorted(keep_bases)),
        removed_files=tuple(removed_files),
        freed_bytes=freed,
        dry_run=dry_run,
    )


def storage_summary(
    state_root: Path, share_root: Path, *, backup_root: Path | None = None
) -> StorageSummary:
    """Summarize release, backup, and vault-generation storage counts and sizes."""
    releases_dir = state_root / "app" / "releases"
    backups_dir = backup_root if backup_root is not None else state_root / "backups"
    vault_gens_dir = share_root / "vault-generations"

    releases_count = (
        sum(1 for p in releases_dir.iterdir() if p.is_dir() and not p.is_symlink())
        if releases_dir.is_dir()
        else 0
    )
    backup_sets_count = (
        sum(1 for p in backups_dir.glob("second-brain-*.tar.gz") if p.is_file())
        if backups_dir.is_dir()
        else 0
    )
    vault_generations_count = (
        sum(1 for p in vault_gens_dir.iterdir() if p.is_dir() and not p.is_symlink())
        if vault_gens_dir.is_dir()
        else 0
    )
    return StorageSummary(
        releases_count=releases_count,
        backup_sets_count=backup_sets_count,
        vault_generations_count=vault_generations_count,
        releases_bytes=_tree_bytes(releases_dir) if releases_dir.is_dir() else 0,
        backups_bytes=_tree_bytes(backups_dir) if backups_dir.is_dir() else 0,
    )
