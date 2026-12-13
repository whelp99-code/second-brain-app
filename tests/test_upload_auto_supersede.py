"""Same-path re-uploads with different bytes auto-supersede older compiled pages."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from sb.cli import main
from sb.config import load_config
from sb.generation_runtime_models import GenerationOperation
from sb.runtime_access import mutate_root
from sb.search import SearchIndex
from sb.uploads import accept_upload
from sb.vault import Vault, init_vault, read_page_spec

MARKER = "blro-auto-supersede-marker-202612"


def _init_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "vault"
    state = tmp_path / "state"
    for sub in ("state", "requests", "exports", "generations", "backups", "home", "xdg-config", "xdg-data", "xdg-state"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    _ = init_vault(root)
    config = tmp_path / "config.toml"
    _ = config.write_text(
        f'vault_root = "{root}"\n'
        f'state_root = "{state}"\n'
        f'request_root = "{tmp_path / "requests"}"\n'
        f'export_root = "{tmp_path / "exports"}"\n'
        f'generation_root = "{tmp_path / "generations"}"\n'
        f'backup_root = "{tmp_path / "backups"}"\n'
        f'knowledge_registry = "{state / "knowledge-registry.sqlite"}"\n'
        "\n[[source_roots]]\n"
        'id = "inbox"\n'
        'adapter = "inbox-documents"\n'
        f'path = "{root / "inbox"}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SB_CONFIG", str(config))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    monkeypatch.setenv("SB_KNOWLEDGE_REGISTRY", str(state / "knowledge-registry.sqlite"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    return root


def test_same_path_reupload_auto_supersedes_old_version_without_manual_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _init_config(tmp_path, monkeypatch)
    old_bytes = f"# BLRO Renewal Proposal\n{MARKER}\nversion: OLD-v1\namount: 14000000\n".encode()
    cand_bytes = f"# BLRO Renewal Proposal\n{MARKER}\nversion: CANDIDATE-v2\namount: 15000000\n".encode()

    old_receipt = accept_upload(
        root,
        "blro-renewal-proposal.md",
        old_bytes,
        device_id="omachy",
        relative_path="blro/blro-renewal-proposal.md",
    )
    cand_receipt = accept_upload(
        root,
        "blro-renewal-proposal.md",
        cand_bytes,
        device_id="omachy",
        relative_path="blro/blro-renewal-proposal.md",
    )

    assert main(["ingest", "--source", "inbox"]) == 0
    assert main(["compile", "--llm", "fake"]) == 0

    active_hits = SearchIndex(root).search(MARKER)
    assert len(active_hits) == 1
    canon_page = read_page_spec(root, active_hits[0].page_id.removeprefix("wiki/"))
    assert canon_page is not None
    assert canon_page.status != "superseded"
    assert any(cite.hash == hashlib.sha256(cand_bytes).hexdigest() for cite in canon_page.sources)
    assert cand_receipt.upload_id in active_hits[0].page_id

    superseded_hits = SearchIndex(root).search(MARKER, status="superseded")
    assert len(superseded_hits) == 1
    assert old_receipt.upload_id in superseded_hits[0].page_id
    old_md = (root / f"{superseded_hits[0].page_id}.md").read_text(encoding="utf-8")
    assert "status: superseded" in old_md
    assert f"superseded_by: {active_hits[0].page_id}" in old_md

    # Retry identical candidate bytes stays idempotent and creates 0 duplicates.
    retry = accept_upload(
        root,
        "blro-renewal-proposal.md",
        cand_bytes,
        device_id="omachy",
        relative_path="blro/blro-renewal-proposal.md",
    )
    assert retry.state == "already-ingested"
    assert main(["ingest", "--source", "inbox"]) == 0
    assert main(["compile", "--llm", "fake"]) == 0
    assert len(SearchIndex(root).search(MARKER)) == 1


def test_second_compile_run_auto_supersedes_previously_compiled_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _init_config(tmp_path, monkeypatch)
    v1 = f"# Quote\n{MARKER}-seq\nv1\n".encode()
    v2 = f"# Quote\n{MARKER}-seq\nv2\n".encode()

    r1 = accept_upload(root, "quote.md", v1, device_id="omachy", relative_path="deals/quote.md")
    assert main(["ingest", "--source", "inbox"]) == 0
    assert main(["compile", "--llm", "fake"]) == 0
    first_hits = SearchIndex(root).search(f"{MARKER}-seq")
    assert len(first_hits) == 1
    assert r1.upload_id in first_hits[0].page_id

    r2 = accept_upload(root, "quote.md", v2, device_id="omachy", relative_path="deals/quote.md")
    assert main(["ingest", "--source", "inbox"]) == 0
    assert main(["compile", "--llm", "fake"]) == 0

    active = SearchIndex(root).search(f"{MARKER}-seq")
    superseded = SearchIndex(root).search(f"{MARKER}-seq", status="superseded")
    assert len(active) == 1
    assert r2.upload_id in active[0].page_id
    assert len(superseded) == 1
    assert r1.upload_id in superseded[0].page_id


@pytest.mark.parametrize("legacy", [False, True])
def test_different_relative_paths_with_same_filename_do_not_auto_supersede(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    root = _init_config(tmp_path, monkeypatch)
    site_a = f"# Site A\n{MARKER}-sites\nSite A copy\n".encode()
    site_b = f"# Site B\n{MARKER}-sites\nSite B copy\n".encode()

    _ = accept_upload(root, "proposal.md", site_a, device_id="omachy", relative_path="site-a/proposal.md")
    _ = accept_upload(root, "proposal.md", site_b, device_id="omachy", relative_path="site-b/proposal.md")
    if legacy:
        for sidecar in (root / "inbox" / ".requests" / "uploads").glob("*.json"):
            sidecar.unlink()
    assert main(["ingest", "--source", "inbox"]) == 0
    assert main(["compile", "--llm", "fake"]) == 0

    active = SearchIndex(root).search(f"{MARKER}-sites")
    superseded = SearchIndex(root).search(f"{MARKER}-sites", status="superseded")
    assert len(active) == 2
    assert len(superseded) == 0


def test_cached_compile_retries_failed_supersession(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _init_config(tmp_path, monkeypatch)
    old = accept_upload(root, "quote.md", f"# Quote\n{MARKER}\nv1\n".encode())
    new = accept_upload(root, "quote.md", f"# Quote\n{MARKER}\nv2\n".encode())
    assert main(["ingest", "--source", "inbox"]) == 0

    def fail_publish(
        self: Vault, page_id: str, content: str, run_id: str, *, before_digest: str
    ) -> str:
        raise ValueError("SUPERSEDE_COMMIT_FAILED")

    with monkeypatch.context() as failure:
        failure.setattr(Vault, "publish_page_status", fail_publish)
        assert main(["compile", "--llm", "fake"]) == 1
    assert main(["compile", "--llm", "fake"]) == 0
    active = SearchIndex(root).search(MARKER)
    superseded = SearchIndex(root).search(MARKER, status="superseded")
    assert len(active) == len(superseded) == 1
    assert new.upload_id in active[0].page_id
    assert old.upload_id in superseded[0].page_id


def test_managed_generations_preserve_lineage_and_supersede_during_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _init_config(tmp_path, monkeypatch)
    config_path = tmp_path / "config.toml"
    original = config_path.read_text(encoding="utf-8")
    _ = config_path.write_text(
        f'share_root = "{tmp_path}"\n' + original, encoding="utf-8"
    )
    config = load_config(config_path)
    receipts = []
    for version in ("v1", "v2"):
        content = f"# Quote\n{MARKER}\n{version}\n".encode()
        receipt = mutate_root(
            config,
            GenerationOperation.INBOX,
            lambda staging, payload=content: accept_upload(staging, "quote.md", payload),
        )
        receipts.append(receipt)
        assert main(["ingest", "--source", "inbox"]) == 0
        assert main(["compile", "--llm", "fake"]) == 0

    assert root.is_symlink()
    active = SearchIndex(root).search(MARKER)
    superseded = SearchIndex(root).search(MARKER, status="superseded")
    assert len(active) == len(superseded) == 1
    assert receipts[1].upload_id in active[0].page_id
    assert receipts[0].upload_id in superseded[0].page_id
