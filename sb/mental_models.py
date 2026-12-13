"""Top-down Mental Models / Living Pages: pre-computed standing answers refreshed in the background.

Stored at `<state_root>/mental-models.json` (`0600`) and projected as readable markdown pages under
`<state_root>/mental-models/<slug>.md` (`0600`) for zero-latency agent startup reads.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sb.observations import observations_path, query_observations
from sb.ontology_indexer import vault_generation_id
from sb.recall_4way import recall_4way
from sb.semantic_onnx import EmbedderProtocol, RerankerProtocol

_SLUG_RE: Final = re.compile(r"[^a-z0-9가-힣_-]+")

DEFAULT_MENTAL_MODELS: Final[tuple[dict[str, Any], ...]] = (
    {
        "slug": "quotes-and-customers",
        "title": "고객사 견적·발주·유지보수 현황",
        "query": "고객사 견적 발주 유지보수 단가 회신",
        "tags": ["sales", "quotes", "customers"],
    },
    {
        "slug": "second-brain-architecture",
        "title": "Second Brain 온톨로지·아키텍처·배포 결정사항",
        "query": "second-brain 온톨로지 배포 아키텍처 MCP 결정",
        "tags": ["second-brain", "architecture", "engineering"],
    },
    {
        "slug": "ecosystem-crm-price-jarvis",
        "title": "CRM(Core5)·Price·JARVIS·Doriterm 생태계 연계 현황",
        "query": "core5 crm price jarvis doriterm 연계 브로커",
        "tags": ["ecosystem", "crm", "price", "jarvis"],
    },
    {
        "slug": "open-risks-and-blockers",
        "title": "미결 리스크·차단·지연·후속조치 요약",
        "query": "지연 보류 차단 리스크 후속조치 미결 업무",
        "tags": ["risks", "blockers", "ops"],
    },
)


@dataclass(frozen=True, slots=True)
class MentalModelSpec:
    slug: str
    title: str
    query: str
    tags: tuple[str, ...] = ()


def _default_state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local/state") / "second-brain"


def mental_models_path(state_root: Path | None = None) -> Path:
    env = os.environ.get("SB_MENTAL_MODELS_PATH")
    if env:
        return Path(env).expanduser()
    root = state_root if state_root is not None else _default_state_root()
    return root / "mental-models.json"


def mental_models_markdown_dir(state_root: Path | None = None) -> Path:
    root = state_root if state_root is not None else _default_state_root()
    return root / "mental-models"


def normalize_slug(raw: str) -> str:
    cleaned = _SLUG_RE.sub("-", raw.strip().casefold()).strip("-_")
    if not cleaned:
        raise ValueError("mental model slug must not be empty")
    return cleaned[:80]


def _write_atomic_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".mm-", dir=path.parent)
    tmp_path = Path(tmp_name)
    written = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        written = True
    finally:
        if not written:
            tmp_path.unlink(missing_ok=True)


def _load_store(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"format": "sb-mental-models-v1", "models": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"format": "sb-mental-models-v1", "models": {}}
    if not isinstance(raw, dict) or not isinstance(raw.get("models"), dict):
        return {"format": "sb-mental-models-v1", "models": {}}
    return raw


def _save_store(path: Path, store: dict[str, Any]) -> None:
    _write_atomic_text(path, json.dumps(store, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def _store_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield
    finally:
        os.close(directory)


def ensure_default_mental_models(*, state_root: Path | None = None, path: Path | None = None) -> dict[str, Any]:
    target = path if path is not None else mental_models_path(state_root)
    with _store_lock(target):
        store = _load_store(target)
        models: dict[str, Any] = store["models"]
        if not models:
            for spec in DEFAULT_MENTAL_MODELS:
                slug = str(spec["slug"])
                models[slug] = {
                    "slug": slug,
                    "title": str(spec["title"]),
                    "query": str(spec["query"]),
                    "tags": list(spec["tags"]),
                    "content_markdown": "",
                    "supporting_pages": [],
                    "supporting_observations": [],
                    "relations_count": 0,
                    "refreshed_at": None,
                    "vault_generation": None,
                    "llm_synthesized": False,
                }
            _save_store(target, store)
    return store


def upsert_mental_model(
    slug: str,
    title: str,
    query: str,
    *,
    tags: list[str] | None = None,
    state_root: Path | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    norm = normalize_slug(slug)
    target = path if path is not None else mental_models_path(state_root)
    with _store_lock(target):
        store = _load_store(target)
        existing = store["models"].get(norm, {})
        entry = {
            "slug": norm,
            "title": title.strip() or norm,
            "query": query.strip(),
            "tags": list(tags) if tags is not None else list(existing.get("tags") or []),
            "content_markdown": str(existing.get("content_markdown") or ""),
            "supporting_pages": list(existing.get("supporting_pages") or []),
            "supporting_observations": list(existing.get("supporting_observations") or []),
            "relations_count": int(existing.get("relations_count") or 0),
            "refreshed_at": existing.get("refreshed_at"),
            "vault_generation": existing.get("vault_generation"),
            "llm_synthesized": bool(existing.get("llm_synthesized") or False),
        }
        store["models"][norm] = entry
        _save_store(target, store)
    return entry


def list_mental_models(
    *,
    state_root: Path | None = None,
    path: Path | None = None,
    tag: str | None = None,
) -> list[dict[str, Any]]:
    target = path if path is not None else mental_models_path(state_root)
    store = _load_store(target)
    models = store.get("models", {})
    out: list[dict[str, Any]] = []
    for slug in sorted(models):
        entry = models[slug]
        if not isinstance(entry, dict):
            continue
        if tag and tag.casefold() not in [str(t).casefold() for t in (entry.get("tags") or [])]:
            continue
        out.append(entry)
    return out


def get_mental_model(
    slug: str,
    *,
    state_root: Path | None = None,
    path: Path | None = None,
) -> dict[str, Any] | None:
    target = path if path is not None else mental_models_path(state_root)
    store = _load_store(target)
    entry = store.get("models", {}).get(normalize_slug(slug))
    return entry if isinstance(entry, dict) else None


def mental_models_summary(*, state_root: Path | None = None, path: Path | None = None) -> dict[str, Any]:
    target = path if path is not None else mental_models_path(state_root)
    if not target.is_file():
        return {"state_loaded": False, "path": str(target), "models_total": 0, "refreshed_total": 0}
    models = list_mental_models(state_root=state_root, path=target)
    refreshed = [m for m in models if m.get("refreshed_at")]
    latest = max((str(m.get("refreshed_at")) for m in refreshed), default=None)
    return {
        "state_loaded": len(models) > 0,
        "path": str(target),
        "models_total": len(models),
        "refreshed_total": len(refreshed),
        "latest_refreshed_at": latest,
        "slugs": [str(m.get("slug")) for m in models],
    }


def _render_deterministic_markdown(
    title: str,
    query: str,
    refreshed_at: str,
    generation: str,
    recall_items: list[dict[str, Any]],
    obs_items: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> str:
    lines: list[str] = [
        f"# {title}",
        "",
        f"> **Query:** `{query}`  ",
        f"> **Refreshed:** `{refreshed_at}` · **Vault Generation:** `{generation}`",
        "",
    ]

    if obs_items:
        lines.append("## 누적 관측 (Consolidated Observations)")
        lines.append("")
        for obs in obs_items[:6]:
            lines.append(
                f"- **{obs.get('subject_label')}** (`{obs.get('subject_kind')}`, "
                f"증거 {obs.get('proof_count')}건, 신뢰도 {obs.get('confidence')}): "
                f"{str(obs.get('summary') or '')[:220]}"
            )
        lines.append("")

    if recall_items:
        lines.append("## 핵심 근거 문서 (4-Way Recall)")
        lines.append("")
        for item in recall_items[:8]:
            arms = ", ".join(sorted((item.get("arms") or {}).keys()))
            upd = f" ({item['updated'][:10]})" if item.get("updated") else ""
            snippet = str(item.get("snippet") or "").replace("\n", " ")[:180]
            lines.append(f"- **`{item['page_id']}`**{upd} [{arms}]: {snippet}")
        lines.append("")

    causal_rels = [
        r
        for r in relations
        if r.get("predicate") in ("caused_by", "blocks", "follows", "decided_by", "supersedes")
    ]
    if causal_rels:
        lines.append("## 인과·차단·결정 관계 (Graph Signals)")
        lines.append("")
        for rel in causal_rels[:8]:
            lines.append(
                f"- `{rel.get('subject_label')}` —**`{rel.get('predicate')}`**→ `{rel.get('object_label')}`"
            )
        lines.append("")

    if not obs_items and not recall_items:
        lines.append("_현재 조건과 일치하는 활성 기억이 없습니다._")
        lines.append("")

    return "\n".join(lines)


def _synthesize_with_callback(
    synthesizer: Callable[[str, str], str],
    title: str,
    query: str,
    base_markdown: str,
) -> str | None:
    prompt = (
        f"다음은 Second Brain의 상시 브리핑 페이지 '{title}'(질의: {query})에 수집된 근거입니다.\n"
        "근거에 없는 사실은 절대 지어내지 말고, 핵심 현황·주요 결정사항·리스크/후속조치를 "
        "간결한 한국어 마크다운 요약(12줄 이내)으로 정리해 주세요.\n\n"
        f"{base_markdown[:3500]}"
    )
    try:
        out = synthesizer(prompt, "Evidence-grounded knowledge synthesizer.").strip()
    except (OSError, ValueError, RuntimeError):
        return None
    if not out:
        return None
    return f"{out}\n\n---\n\n{base_markdown}"


def refresh_mental_models(
    vault_root: Path | str,
    *,
    slug: str | None = None,
    state_root: Path | None = None,
    path: Path | None = None,
    markdown_dir: Path | None = None,
    ontology_state: Path | None = None,
    semantic_index: Path | None = None,
    models_dir: Path | None = None,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
    synthesizer: Callable[[str, str], str] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Refresh one or all Mental Models from 4-way recall + observations and project to markdown."""
    root = Path(vault_root).expanduser().resolve(strict=False)
    target = path if path is not None else mental_models_path(state_root)
    md_dir = markdown_dir if markdown_dir is not None else mental_models_markdown_dir(state_root)
    obs_file = observations_path(state_root)
    generation = vault_generation_id(root)
    refreshed_at = datetime.now(UTC).isoformat(timespec="seconds")

    store = ensure_default_mental_models(state_root=state_root, path=target)
    models: dict[str, Any] = store["models"]
    target_slugs = [normalize_slug(slug)] if slug else sorted(models.keys())

    updates: dict[str, dict[str, Any]] = {}
    for s in target_slugs:
        entry = models.get(s)
        if not isinstance(entry, dict):
            continue
        query = str(entry.get("query") or entry.get("title") or s)
        title = str(entry.get("title") or s)

        recall_rep = recall_4way(
            root,
            query,
            state_root=state_root,
            ontology_state=ontology_state,
            semantic_index=semantic_index,
            models_dir=models_dir,
            embedder=embedder,
            reranker=reranker,
            limit=limit,
        )
        recall_dict = recall_rep.as_dict()
        obs_dict = query_observations(query, path=obs_file, limit=6)
        obs_items = list(obs_dict.get("observations") or [])

        base_md = _render_deterministic_markdown(
            title,
            query,
            refreshed_at,
            generation,
            recall_dict["items"],
            obs_items,
            recall_dict["relations"],
        )
        final_md = base_md
        llm_used = False
        if synthesizer is not None:
            enhanced = _synthesize_with_callback(synthesizer, title, query, base_md)
            if enhanced is not None:
                final_md = enhanced
                llm_used = True

        updates[s] = {
            "content_markdown": final_md,
            "supporting_pages": [item["page_id"] for item in recall_dict["items"]],
            "supporting_observations": [str(o["id"]) for o in obs_items if o.get("id")],
            "relations_count": len(recall_dict["relations"]),
            "refreshed_at": refreshed_at,
            "vault_generation": generation,
            "llm_synthesized": llm_used,
        }

    refreshed_list: list[str] = []
    with _store_lock(target):
        latest = _load_store(target)
        latest_models = latest["models"]
        for s, update in updates.items():
            current = latest_models.get(s)
            if not isinstance(current, dict):
                continue
            original = models[s]
            if (current.get("title"), current.get("query")) != (
                original.get("title"), original.get("query")
            ):
                continue
            _write_atomic_text(md_dir / f"{s}.md", str(update["content_markdown"]))
            current.update(update)
            refreshed_list.append(s)
        if refreshed_list:
            _save_store(target, latest)
    return {
        "refreshed_at": refreshed_at,
        "vault_generation": generation,
        "refreshed_slugs": refreshed_list,
        "models_total": len(latest_models),
        "store_path": str(target),
        "markdown_dir": str(md_dir),
    }
