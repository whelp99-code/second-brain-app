"""Repo-aware coding agent auto-recall, session-start mental model injection, and defended retain hooks.

Supports Claude Code, Gemini CLI, Codex, and OmO (oh-my-openagent) without modifying or displacing
existing host hooks (Hide, Orca, etc.).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sb.memory_defense import DefenseMode, DefensePolicy, defend_text
from sb.mental_models import list_mental_models
from sb.observations import observations_path, query_observations
from sb.recall_4way import estimate_tokens, recall_4way

_TRIVIAL_PROMPTS: Final[frozenset[str]] = frozenset(
    {
        "ok",
        "okay",
        "yes",
        "no",
        "y",
        "n",
        "continue",
        "go",
        "proceed",
        "done",
        "thanks",
        "thx",
        "진행해",
        "진행해줘",
        "계속",
        "계속해",
        "응",
        "네",
        "예",
        "좋아",
        "확인",
        "ㅇㅋ",
        "고마워",
    }
)
_REPO_CLEAN_RE: Final = re.compile(r"[^a-zA-Z0-9가-힣._-]+")
_HOOK_MARKER: Final = "second-brain-agent-hook"


def _default_state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local/state") / "second-brain"


def detect_repo_bank(cwd: Path | str | None = None) -> str:
    """Derive canonical project/repo bank name from `cwd` (git root basename if inside a repo)."""
    base = Path(cwd).expanduser().resolve(strict=False) if cwd else Path.cwd()
    if base.is_dir():
        try:
            proc = subprocess.run(
                ["git", "-C", str(base), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                base = Path(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    name = _REPO_CLEAN_RE.sub("-", base.name.strip()).strip("-")
    return (name or "workspace")[:80]


def _learnings_dir(state_root: Path | None = None) -> Path:
    root = state_root if state_root is not None else _default_state_root()
    return root / "agent-learnings"


def _learnings_file(repo: str, state_root: Path | None = None) -> Path:
    safe = _REPO_CLEAN_RE.sub("-", repo.strip()).strip("-") or "workspace"
    return _learnings_dir(state_root) / f"{safe}.jsonl"


def list_agent_learnings(
    *,
    state_root: Path | None = None,
    repo: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Return recent defended session learnings for a repo (or all repos if `repo` is None)."""
    folder = _learnings_dir(state_root)
    if not folder.is_dir():
        return []
    files = [_learnings_file(repo, state_root)] if repo else sorted(folder.glob("*.jsonl"))
    rows: list[dict[str, Any]] = []
    for path in files:
        if not path.is_file():
            continue
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict):
                    rows.append(obj)
        except (OSError, ValueError):
            continue
    rows.sort(key=lambda r: str(r.get("timestamp") or ""), reverse=True)
    return rows[: max(limit, 1)]


def handle_session_start(
    vault_root: Path | str,
    *,
    state_root: Path | None = None,
    cwd: Path | str | None = None,
    session_id: str = "",
    agent: str = "claude",
    token_budget: int = 550,
) -> dict[str, Any]:
    """Zero-latency startup context from settled Mental Models, repo Observations, and past learnings."""
    _ = vault_root  # reserved for future fallback; startup path stays 0-latency state read
    repo = detect_repo_bank(cwd)
    repo_tokens = [tok.casefold() for tok in re.split(r"[-_.\s]+", repo) if len(tok) >= 2]

    lines: list[str] = [f"[Second Brain · repo={repo}]"]
    used_tokens = estimate_tokens(lines[0])
    sources: list[str] = []

    # 1. Recent defended learnings for this repo
    learnings = list_agent_learnings(state_root=state_root, repo=repo, limit=4)
    if learnings:
        header = "최근 세션 학습:"
        lines.append(header)
        used_tokens += estimate_tokens(header)
        for item in learnings:
            entry = f"- ({str(item.get('timestamp') or '')[:10]}) {str(item.get('summary') or '')[:180]}"
            cost = estimate_tokens(entry)
            if used_tokens + cost > token_budget:
                break
            lines.append(entry)
            used_tokens += cost
            sources.append(f"learning:{item.get('id', '')}")

    # 2. Matching consolidated observations for this repo
    obs_query = " ".join(repo_tokens) if repo_tokens else repo
    obs_res = query_observations(obs_query, path=observations_path(state_root), limit=4)
    obs_items = list(obs_res.get("observations") or [])
    if obs_items and used_tokens < token_budget - 40:
        header = "누적 관측(Observations):"
        lines.append(header)
        used_tokens += estimate_tokens(header)
        for obs in obs_items:
            entry = f"- [{obs.get('subject_kind')}] {obs.get('subject_label')} (증거 {obs.get('proof_count')}건): {str(obs.get('summary') or '')[:160]}"
            cost = estimate_tokens(entry)
            if used_tokens + cost > token_budget:
                break
            lines.append(entry)
            used_tokens += cost
            sources.append(str(obs.get("id") or ""))

    # 3. Matching pre-computed Mental Models (0-latency)
    models = list_mental_models(state_root=state_root)
    matched_models: list[dict[str, Any]] = []
    for m in models:
        hay = f"{m.get('slug', '')} {m.get('title', '')} {' '.join(m.get('tags') or [])}".casefold()
        if any(tok in hay for tok in repo_tokens):
            matched_models.append(m)
    if not matched_models and models:
        # Provide open-risks-and-blockers or architecture overview if repo has no dedicated model yet
        for m in models:
            if m.get("slug") in ("second-brain-architecture", "ecosystem-crm-price-jarvis"):
                matched_models.append(m)
                break
    for m in matched_models[:2]:
        if used_tokens >= token_budget - 40:
            break
        md = str(m.get("content_markdown") or "").strip()
        if not md:
            continue
        snippet_lines = [ln for ln in md.splitlines() if ln.strip() and not ln.startswith(">")][:5]
        block = f"상시 브리핑({m.get('slug')}):\n" + "\n".join(snippet_lines)[:360]
        cost = estimate_tokens(block)
        if used_tokens + cost > token_budget:
            break
        lines.append(block)
        used_tokens += cost
        sources.append(f"mental-model:{m.get('slug')}")

    context_text = "\n".join(lines) if len(lines) > 1 else ""
    hook_output: dict[str, Any] = {}
    if context_text:
        if agent == "claude":
            hook_output = {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": context_text,
                }
            }
        elif agent == "gemini":
            hook_output = {
                "hookSpecificOutput": {
                    "hookEventName": "BeforeAgent",
                    "additionalContext": context_text,
                }
            }
        else:
            hook_output = {"additionalContext": context_text}

    return {
        "event": "session-start",
        "agent": agent,
        "repo": repo,
        "session_id": session_id,
        "estimated_tokens": used_tokens,
        "sources": sources,
        "context": context_text,
        "hook_output": hook_output,
    }


def handle_prompt_recall(
    vault_root: Path | str,
    prompt: str,
    *,
    state_root: Path | None = None,
    cwd: Path | str | None = None,
    session_id: str = "",
    agent: str = "claude",
    limit: int = 4,
    token_budget: int = 450,
) -> dict[str, Any]:
    """Fast, budget-bounded per-prompt recall skipping trivial acknowledgements."""
    cleaned = prompt.strip()
    repo = detect_repo_bank(cwd)
    if len(cleaned) < 6 or cleaned.casefold() in _TRIVIAL_PROMPTS:
        return {
            "event": "prompt-recall",
            "agent": agent,
            "repo": repo,
            "session_id": session_id,
            "skipped": True,
            "context": "",
            "hook_output": {},
        }

    report = recall_4way(
        vault_root,
        cleaned,
        state_root=state_root,
        use_reranker=False,  # keep prompt hook sub-100ms
        limit=limit,
        token_budget=token_budget,
    )
    if not report.items:
        return {
            "event": "prompt-recall",
            "agent": agent,
            "repo": repo,
            "session_id": session_id,
            "skipped": False,
            "items_count": 0,
            "context": "",
            "hook_output": {},
        }

    lines = [f"[Second Brain Auto-Recall · repo={repo}]"]
    for item in report.items:
        upd = f" ({item.updated[:10]})" if item.updated else ""
        lines.append(f"- {item.page_id}{upd}: {item.snippet[:160]}")
    context_text = "\n".join(lines)

    event_name = "UserPromptSubmit" if agent == "claude" else "BeforeAgent"
    hook_output = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "additionalContext": context_text,
        }
    }
    return {
        "event": "prompt-recall",
        "agent": agent,
        "repo": repo,
        "session_id": session_id,
        "skipped": False,
        "items_count": len(report.items),
        "estimated_tokens": report.estimated_tokens,
        "context": context_text,
        "hook_output": hook_output,
    }


def handle_session_retain(
    summary: str,
    *,
    state_root: Path | None = None,
    cwd: Path | str | None = None,
    repo: str | None = None,
    session_id: str = "",
    agent: str = "claude",
    decisions: list[str] | None = None,
    defense_mode: DefenseMode = "redact",
    include_pii: bool = False,
) -> dict[str, Any]:
    """Apply Memory Defense and persist concise repo-scoped session learnings."""
    bank = repo.strip() if repo and repo.strip() else detect_repo_bank(cwd)
    policy = DefensePolicy(mode=defense_mode, include_pii=include_pii)
    cleaned_summary, defense_res = defend_text(summary.strip(), policy=policy)
    cleaned_decisions: list[str] = []
    for dec in decisions or []:
        if dec.strip():
            safe_dec, _ = defend_text(dec.strip(), policy=policy)
            cleaned_decisions.append(safe_dec)

    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    rec_id = hashlib.sha256(f"{bank}\0{session_id}\0{cleaned_summary}".encode()).hexdigest()[:16]
    record: dict[str, Any] = {
        "id": f"learn:{rec_id}",
        "timestamp": timestamp,
        "repo": bank,
        "agent": agent,
        "session_id": session_id,
        "summary": cleaned_summary[:1200],
        "decisions": cleaned_decisions[:10],
        "defense_findings": len(defense_res.findings),
        "defense_rules": sorted(defense_res.counts_by_rule.keys()),
    }

    target = _learnings_file(bank, state_root)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)

    return {
        "stored": True,
        "path": str(target),
        "record": record,
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        bak = path.with_name(f"{path.name}.bak-sb-hooks")
        if not bak.exists():
            shutil.copy2(path, bak)
    fd, tmp_name = tempfile.mkstemp(prefix=".sb-hook-cfg-", dir=path.parent)
    tmp_path = Path(tmp_name)
    written = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        written = True
    finally:
        if not written:
            tmp_path.unlink(missing_ok=True)


def _has_sb_hook(entries: list[Any]) -> bool:
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        inner = entry.get("hooks")
        if isinstance(inner, list):
            for h in inner:
                if isinstance(h, dict) and _HOOK_MARKER in str(h.get("command") or ""):
                    return True
    return False


def install_agent_hooks(
    *,
    sb_bin: str = "/home/jm/.local/bin/sb",
    home_dir: Path | None = None,
    targets: tuple[str, ...] = ("claude", "gemini", "omo"),
    apply: bool = False,
) -> dict[str, Any]:
    """Safely wire non-destructive Second Brain startup recall hooks for Claude, Gemini, and OmO."""
    home = home_dir if home_dir is not None else Path.home()
    plan: dict[str, dict[str, Any]] = {}

    claude_cmd = (
        f"SB_HOOK_ID={_HOOK_MARKER}; if [ -x '{sb_bin}' ]; then exec '{sb_bin}' agent-hook "
        f"session-start --agent claude --stdin-json; else printf '{{}}\\n'; fi"
    )
    gemini_cmd = (
        f"SB_HOOK_ID={_HOOK_MARKER}; if [ -x '{sb_bin}' ]; then exec '{sb_bin}' agent-hook "
        f"session-start --agent gemini --stdin-json; else printf '{{}}\\n'; fi"
    )
    omo_cmd = (
        f"SB_HOOK_ID={_HOOK_MARKER}; if [ -x '{sb_bin}' ]; then exec '{sb_bin}' agent-hook "
        f"session-start --agent omo --stdin-json; else printf '{{}}\\n'; fi"
    )

    if "claude" in targets:
        cfg_path = home / ".claude" / "settings.json"
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            hooks = data.setdefault("hooks", {})
            ss = hooks.setdefault("SessionStart", [])
            already = isinstance(ss, list) and _has_sb_hook(ss)
            if not already and isinstance(ss, list):
                ss.append({"hooks": [{"type": "command", "command": claude_cmd, "timeout": 5}]})
                if apply:
                    _atomic_write_json(cfg_path, data)
            plan["claude"] = {
                "path": str(cfg_path),
                "status": "already_installed" if already else ("installed" if apply else "would_install"),
            }
        else:
            plan["claude"] = {"path": str(cfg_path), "status": "skipped_missing_config"}

    if "gemini" in targets:
        cfg_path = home / ".gemini" / "settings.json"
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            hooks = data.setdefault("hooks", {})
            ba = hooks.setdefault("BeforeAgent", [])
            already = isinstance(ba, list) and _has_sb_hook(ba)
            if not already and isinstance(ba, list):
                ba.append({"hooks": [{"type": "command", "command": gemini_cmd, "timeout": 5000}]})
                if apply:
                    _atomic_write_json(cfg_path, data)
            plan["gemini"] = {
                "path": str(cfg_path),
                "status": "already_installed" if already else ("installed" if apply else "would_install"),
            }
        else:
            plan["gemini"] = {"path": str(cfg_path), "status": "skipped_missing_config"}

    if "omo" in targets:
        omo_root = home / ".omo"
        hook_file = omo_root / "agent" / "hooks.json"
        data = json.loads(hook_file.read_text(encoding="utf-8")) if hook_file.is_file() else {}
        hooks = data.setdefault("hooks", {}) if isinstance(data, dict) else None
        ss = hooks.setdefault("SessionStart", []) if isinstance(hooks, dict) else None
        if not omo_root.is_dir():
            plan["omo"] = {"path": str(hook_file), "status": "skipped_missing_dir"}
        elif not isinstance(ss, list):
            plan["omo"] = {"path": str(hook_file), "status": "skipped_unexpected_config"}
        else:
            already = _has_sb_hook(ss)
            if not already:
                ss.append({"hooks": [{"type": "command", "command": omo_cmd, "timeout": 5}]})
                if apply:
                    _atomic_write_json(hook_file, data)
            # Earlier installs wrote ~/.omo/hooks, which OmO reads as a project hook folder when it starts in the home directory.
            legacy_dir = omo_root / "hooks"
            if apply and legacy_dir.is_dir():
                (legacy_dir / "second-brain-hooks.json").unlink(missing_ok=True)
                if not any(legacy_dir.iterdir()):
                    legacy_dir.rmdir()
            plan["omo"] = {
                "path": str(hook_file),
                "status": "already_installed" if already else ("installed" if apply else "would_install"),
            }

    return {"apply": apply, "targets": plan}
