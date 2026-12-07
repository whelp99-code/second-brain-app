"""Mark one compiled page superseded without rewriting its body."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import yaml

from sb.store.ledger import Ledger
from sb.vault import PathEscapeError, Vault, page_file

SUPERSEDED: str = "superseded"
_REASON_LIMIT: int = 160


def supersede_page(root: Path, page_id: str, canonical_id: str, reason: str) -> str:
    """Mark page_id superseded by canonical_id and append one ledger event."""
    clean_reason = _reason(reason)
    target, target_path = _existing(root, page_id, "SUPERSEDE_TARGET_MISSING")
    canonical, canonical_path = _existing(root, canonical_id, "SUPERSEDE_CANONICAL_MISSING")
    if target == canonical or target_path == canonical_path:
        raise ValueError("SUPERSEDE_SAME_PAGE")
    prior = _status(target_path)
    if prior == SUPERSEDED:
        raise ValueError("SUPERSEDE_ALREADY")
    with Ledger(root) as ledger, ledger.transaction():
        ledger.record_page_status(
            page_id=target, action="supersede", prior_status=prior,
            superseded_by=canonical, reason=clean_reason,
        )
        commit = Vault(root=root).replace_page_status(
            target,
            status=SUPERSEDED,
            superseded_by=canonical,
            run_id=f"supersede {target} by {canonical}",
        )
    return commit or "unchanged"


def unsupersede_page(root: Path, page_id: str) -> str:
    """Restore the status recorded when the page was superseded."""
    target, target_path = _existing(root, page_id, "SUPERSEDE_TARGET_MISSING")
    if _status(target_path) != SUPERSEDED:
        raise ValueError("UNSUPERSEDE_NOT_MARKED")
    with Ledger(root) as ledger, ledger.transaction():
        latest = ledger.latest_page_status(target)
        if latest is None or latest[0] != "supersede":
            raise ValueError("UNSUPERSEDE_UNRECORDED")
        _action, prior_status, canonical, reason = latest
        ledger.record_page_status(
            page_id=target, action="unsupersede", prior_status=SUPERSEDED,
            superseded_by=canonical, reason=reason,
        )
        commit = Vault(root=root).replace_page_status(
            target,
            status=prior_status,
            superseded_by=None,
            run_id=f"unsupersede {target}",
        )
    return commit or "unchanged"


def _existing(root: Path, page_id: str, missing: str) -> tuple[str, Path]:
    try:
        key, path = page_file(root, page_id)
    except PathEscapeError as exc:
        raise ValueError(missing) from exc
    if path.is_symlink() or not path.is_file():
        raise ValueError(missing)
    return key, path


def _status(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    marker = "\n---\n"
    if not text.startswith("---\n") or marker not in text[4:]:
        raise ValueError("SUPERSEDE_FRONTMATTER_INVALID")
    try:
        loaded = cast(object, yaml.safe_load(text[4 : text.find(marker, 4)]))
    except yaml.YAMLError as exc:
        raise ValueError("SUPERSEDE_FRONTMATTER_INVALID") from exc
    if not isinstance(loaded, dict):
        raise ValueError("SUPERSEDE_FRONTMATTER_INVALID")  # noqa: TRY004
    status = cast(dict[str, object], loaded).get("status")
    if not isinstance(status, str) or not status.strip():
        raise ValueError("SUPERSEDE_STATUS_MISSING")
    return status


def _reason(reason: str) -> str:
    clean = reason.strip()
    if not clean or any(ord(char) < 32 for char in clean) or len(clean) > _REASON_LIMIT:
        raise ValueError("SUPERSEDE_REASON_REQUIRED")
    return clean
