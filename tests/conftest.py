from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

import sb.config as sb_config


@pytest.fixture(autouse=True)
def secure_test_umask(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Create every test-owned filesystem fixture with owner-only defaults."""
    state_home = tmp_path / "xdg-state"
    state_root = state_home / "second-brain"
    monkeypatch.setenv("SB_CONFIG", str(tmp_path / "absent-config.toml"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    monkeypatch.setattr(sb_config, "DEFAULT_STATE_ROOT", str(state_root))
    monkeypatch.setattr(sb_config, "DEFAULT_REQUEST_ROOT", str(state_root / "requests"))
    monkeypatch.setattr(sb_config, "DEFAULT_EXPORT_ROOT", str(state_root / "exports"))
    monkeypatch.setattr(sb_config, "DEFAULT_BACKUP_ROOT", str(state_root / "backups"))
    previous = os.umask(0o077)
    profile = os.environ.get("SB_MCP_CONTRACT_PROFILE")
    os.environ["SB_MCP_CONTRACT_PROFILE"] = "task30-schema3"
    try:
        yield
    finally:
        _ = os.umask(previous)
        if profile is None:
            _ = os.environ.pop("SB_MCP_CONTRACT_PROFILE", None)
        else:
            os.environ["SB_MCP_CONTRACT_PROFILE"] = profile
