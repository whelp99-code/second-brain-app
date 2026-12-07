"""Supersede hides a duplicate from default search and can be reversed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from sb.cli import main
from sb.search import SearchIndex
from sb.store.ledger import Ledger
from sb.vault import init_vault
from tests.knowledge import commit_page, stamp_knowledge

TERM = "supersede-marker-1793473390"


def _vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "vault"
    _ = init_vault(root)
    body = f"---\nstatus: active\n---\n\n# Note\n{TERM}\n"
    commit_page(root, "wiki/dup.md", body)
    commit_page(root, "wiki/canon.md", body)
    stamp_knowledge(root)
    config = tmp_path / "config.toml"
    _ = config.write_text(f'vault_root = "{root}"\n', encoding="utf-8")
    monkeypatch.setenv("SB_CONFIG", str(config))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    return root


def _ids(root: Path, *, status: str | None = None) -> list[str]:
    return [hit.page_id for hit in SearchIndex(root).search(TERM, status=status)]


def test_supersede_hides_restores_and_keeps_the_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _vault(tmp_path, monkeypatch)
    before = (root / "wiki/dup.md").read_text(encoding="utf-8")
    body = before.split("\n---\n", 1)[1]

    assert (
        main(["supersede", "wiki/dup", "--by", "wiki/canon", "--reason", "duplicate reload"]) == 0
    )
    marked = (root / "wiki/dup.md").read_text(encoding="utf-8")
    assert marked.split("\n---\n", 1)[1] == body
    assert "status: superseded" in marked
    assert "superseded_by: wiki/canon" in marked
    assert "wiki/dup" not in _ids(root)
    assert "wiki/canon" in _ids(root)
    assert _ids(root, status="superseded") == ["wiki/dup"]
    with Ledger(root) as ledger:
        assert ledger.latest_page_status("wiki/dup") == (
            "supersede",
            "active",
            "wiki/canon",
            "duplicate reload",
        )

    assert main(["unsupersede", "wiki/dup"]) == 0
    restored = (root / "wiki/dup.md").read_text(encoding="utf-8")
    assert restored.split("\n---\n", 1)[1] == body
    assert "status: active" in restored
    assert "superseded_by" not in restored.split("\n---\n", 1)[0]
    assert "wiki/dup" in _ids(root)
    with Ledger(root) as ledger:
        latest = ledger.latest_page_status("wiki/dup")
        assert latest == ("unsupersede", "superseded", "wiki/canon", "duplicate reload")


def test_supersede_rejects_missing_canonical_and_same_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _vault(tmp_path, monkeypatch)
    original = (root / "wiki/dup.md").read_text(encoding="utf-8")

    assert main(["supersede", "wiki/dup", "--by", "wiki/missing", "--reason", "gone"]) == 1
    assert capsys.readouterr().err.strip() == "SUPERSEDE_CANONICAL_MISSING"
    assert main(["supersede", "wiki/dup", "--by", "wiki/dup", "--reason", "same"]) == 1
    assert capsys.readouterr().err.strip() == "SUPERSEDE_SAME_PAGE"
    assert (root / "wiki/dup.md").read_text(encoding="utf-8") == original
    assert "wiki/dup" in _ids(root)


def test_failed_git_commit_restores_page_and_rolls_back_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sb import vault
    from sb.supersede import supersede_page

    root = _vault(tmp_path, monkeypatch)
    path = root / "wiki/dup.md"
    original = path.read_bytes()
    real_git = vault._git  # pyright: ignore[reportPrivateUsage]

    def fail_commit(root: Path, *args: str) -> str:
        if args[0] == "commit":
            raise vault.GitCommandError(argv=args, stderr="simulated commit failure")
        return real_git(root, *args)

    monkeypatch.setattr(vault, "_git", fail_commit)
    with pytest.raises(ValueError, match="SUPERSEDE_COMMIT_FAILED"):
        _ = supersede_page(root, "wiki/dup", "wiki/canon", "duplicate reload")
    assert path.read_bytes() == original
    with Ledger(root) as ledger:
        assert ledger.latest_page_status("wiki/dup") is None
