"""Mark one compiled page superseded without rewriting its body."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path
from typing import cast

import yaml

from sb.store.ledger import Ledger, PendingPageStatus
from sb.vault import PathEscapeError, Vault, page_file

SUPERSEDED: str = "superseded"
_REASON_LIMIT: int = 160


def supersede_page(
    root: Path,
    page_id: str,
    canonical_id: str,
    reason: str,
    *,
    ledger: Ledger | None = None,
) -> str:
    """Mark page_id superseded by canonical_id and append one ledger event."""
    clean_reason = _reason(reason)
    target, target_path = _existing(root, page_id, "SUPERSEDE_TARGET_MISSING")

    def _run(active_ledger: Ledger) -> str:
        recovered = _recover(root, active_ledger, target, target_path)
        canonical, canonical_path = _existing(root, canonical_id, "SUPERSEDE_CANONICAL_MISSING")
        if recovered is not None and recovered[:3] == ("supersede", canonical, clean_reason):
            return recovered[3]
        if target == canonical or target_path == canonical_path:
            raise ValueError("SUPERSEDE_SAME_PAGE")
        before = target_path.read_bytes().decode("utf-8")
        prior, after = _rewrite(before, SUPERSEDED, canonical)
        if prior == SUPERSEDED:
            raise ValueError("SUPERSEDE_ALREADY")
        return _change(root, active_ledger, target, before, after, "supersede", prior,
                       canonical, clean_reason)

    if ledger is not None:
        return _run(ledger)
    with Ledger(root) as opened:
        return _run(opened)


def unsupersede_page(root: Path, page_id: str) -> str:
    """Restore the status recorded when the page was superseded."""
    target, target_path = _existing(root, page_id, "SUPERSEDE_TARGET_MISSING")
    with Ledger(root) as ledger:
        recovered = _recover(root, ledger, target, target_path)
        if recovered is not None and recovered[0] == "unsupersede":
            return recovered[3]
        before = target_path.read_bytes().decode("utf-8")
        fields, _body = _frontmatter(before)
        if fields["status"] != SUPERSEDED:
            raise ValueError("UNSUPERSEDE_NOT_MARKED")
        latest = ledger.latest_page_status(target)
        if latest is None or latest[0] != "supersede":
            raise ValueError("UNSUPERSEDE_UNRECORDED")
        _action, prior_status, canonical, reason = latest
        _, after = _rewrite(before, prior_status, None)
        return _change(root, ledger, target, before, after, "unsupersede", SUPERSEDED,
                       canonical, reason)


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _change(
    root: Path, ledger: Ledger, target: str, before: str, after: str,
    action: str, prior: str, canonical: str | None, reason: str,
) -> str:
    # Commit the intent before replacing the worktree file or publishing Git.
    pending = (action, prior, canonical, reason, _digest(before), _digest(after))
    ledger.stage_page_status(target, pending)
    return _publish(root, ledger, target, after, pending)


def _recover(
    root: Path, ledger: Ledger, target: str, path: Path,
) -> tuple[str, str | None, str, str] | None:
    pending = ledger.pending_page_status(target)
    if pending is None:
        return None
    action, _, canonical, reason, before, after = pending
    content = path.read_bytes().decode("utf-8")
    current = _digest(content)
    if current == before:
        # The rewrite never took effect, or Git failed and the file was restored.
        ledger.clear_pending_page_status(target)
        return None
    if current != after:
        raise ValueError("SUPERSEDE_RECOVERY_CONFLICT")
    commit = _publish(root, ledger, target, content, pending)
    return action, canonical, reason, commit


def _publish(
    root: Path, ledger: Ledger, target: str, content: str,
    pending: PendingPageStatus,
) -> str:
    action, prior, canonical, reason, before, after = pending
    with ledger.transaction():
        knowledge = ledger.knowledge_for(target, before)
        if knowledge is not None:
            ledger.bind_knowledge(replace(knowledge, content_digest=after))
        access = ledger.page_access_for(target, before)
        if access is not None:
            ledger.bind_page_access(target, after, access)
        run_id = f"supersede {target} by {canonical}" if action == "supersede" else f"unsupersede {target}"
        commit = Vault(root=root).publish_page_status(target, content, run_id, before_digest=before)
        ledger.record_page_status(
            page_id=target, action=action, prior_status=prior,
            superseded_by=canonical, reason=reason,
        )
        ledger.clear_pending_page_status(target)
    return commit


def _existing(root: Path, page_id: str, missing: str) -> tuple[str, Path]:
    try:
        key, path = page_file(root, page_id)
    except PathEscapeError as exc:
        raise ValueError(missing) from exc
    if path.is_symlink() or not path.is_file():
        raise ValueError(missing)
    return key, path


def _frontmatter(text: str) -> tuple[dict[str, object], str]:
    marker = "\n---\n"
    end = text.find(marker, 4)
    if not text.startswith("---\n") or end < 0:
        raise ValueError("SUPERSEDE_FRONTMATTER_INVALID")
    try:
        loaded = cast(object, yaml.safe_load(text[4:end]))
    except yaml.YAMLError as exc:
        raise ValueError("SUPERSEDE_FRONTMATTER_INVALID") from exc
    if not isinstance(loaded, dict):
        raise ValueError("SUPERSEDE_FRONTMATTER_INVALID")  # noqa: TRY004
    fields = cast(dict[str, object], loaded)
    status = fields.get("status")
    if not isinstance(status, str) or not status.strip():
        raise ValueError("SUPERSEDE_STATUS_MISSING")
    return fields, text[end + len(marker) :]


def _rewrite(text: str, status: str, canonical: str | None) -> tuple[str, str]:
    fields, body = _frontmatter(text)
    prior = cast(str, fields["status"])
    fields["status"] = status
    if canonical is None:
        _ = fields.pop("superseded_by", None)
    else:
        fields["superseded_by"] = canonical
    dumped = yaml.safe_dump(fields, sort_keys=False, allow_unicode=True)
    return prior, f"---\n{dumped}---\n{body}"


def _reason(reason: str) -> str:
    clean = reason.strip()
    if not clean or any(ord(char) < 32 for char in clean) or len(clean) > _REASON_LIMIT:
        raise ValueError("SUPERSEDE_REASON_REQUIRED")
    return clean
