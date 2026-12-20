"""4-way parallel recall (BM25 + ONNX Semantic + Ontology Graph + Temporal) with RRF, rerank, and token budget."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from functools import partial
from itertools import islice
from pathlib import Path
from typing import Any, Final

from sb.ontology_bridge import query_ontology_state
from sb.ontology_indexer import DEFAULT_VAULT_SOURCES
from sb.recall_intent import query_variants
from sb.search import SearchIndex, _life_hit_allowed
from sb.semantic_onnx import (
    EmbedderProtocol,
    RerankerProtocol,
    SemanticOnnxUnavailable,
    default_models_dir,
    load_reranker,
    query_semantic_index,
    semantic_index_path,
)
from sb.temporal_query import (
    TemporalWindow,
    extract_temporal_window,
    strip_temporal_text,
    temporal_proximity,
)

RRF_K: Final = 60
_ARM_WEIGHTS: Final[dict[str, float]] = {
    "bm25": 1.0,
    "semantic": 1.15,
    "graph": 0.90,
    "temporal": 0.85,
}


@dataclass(frozen=True, slots=True)
class ArmCandidate:
    page_id: str
    title: str
    snippet: str
    updated: str | None
    status: str
    arm_score: float
    entity_kind: str | None = None
    entity_id: str | None = None


@dataclass(frozen=True, slots=True)
class Recall4Item:
    page_id: str
    title: str
    snippet: str
    updated: str | None
    status: str
    rrf_score: float
    rerank_score: float | None
    final_score: float
    arms: dict[str, float]
    entity_kind: str | None = None
    entity_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "page_id": self.page_id,
            "title": self.title,
            "snippet": self.snippet,
            "updated": self.updated,
            "status": self.status,
            "rrf_score": round(self.rrf_score, 6),
            "rerank_score": round(self.rerank_score, 6) if self.rerank_score is not None else None,
            "final_score": round(self.final_score, 6),
            "arms": {k: round(v, 6) for k, v in self.arms.items()},
            "entity_kind": self.entity_kind,
            "entity_id": self.entity_id,
        }


@dataclass(frozen=True, slots=True)
class Recall4Report:
    query: str
    matched_variant: str
    variants: tuple[str, ...]
    temporal_window: TemporalWindow | None
    arm_counts: dict[str, int]
    reranker_used: bool
    token_budget: int | None
    estimated_tokens: int
    items: tuple[Recall4Item, ...]
    relations: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "matched_variant": self.matched_variant,
            "variants": list(self.variants),
            "temporal_window": self.temporal_window.as_dict() if self.temporal_window else None,
            "arm_counts": dict(self.arm_counts),
            "reranker_used": self.reranker_used,
            "token_budget": self.token_budget,
            "estimated_tokens": self.estimated_tokens,
            "items": [item.as_dict() for item in self.items],
            "relations": list(self.relations),
        }


def estimate_tokens(text: str) -> int:
    """Conservative token estimator for mixed Korean/English text."""
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    return max(1, math.ceil(non_ascii / 1.8 + ascii_chars / 3.8))


def fuse_4way_arms(
    arms: dict[str, Sequence[ArmCandidate]],
    *,
    cap_per_arm: int = 30,
    k: int = RRF_K,
) -> list[Recall4Item]:
    """Fuse multiple retrieval arms via capped weighted RRF while preserving all arm scores."""
    scores: dict[str, float] = {}
    arm_scores: dict[str, dict[str, float]] = {}
    merged: dict[str, ArmCandidate] = {}

    for arm_name, candidates in arms.items():
        weight = _ARM_WEIGHTS.get(arm_name, 1.0)
        capped = candidates[:cap_per_arm] if cap_per_arm > 0 else candidates
        seen_in_arm: set[str] = set()
        rank = 0
        for cand in capped:
            if not cand.page_id or cand.page_id in seen_in_arm:
                continue
            seen_in_arm.add(cand.page_id)
            rank += 1
            scores[cand.page_id] = scores.get(cand.page_id, 0.0) + weight / (k + rank)
            per_doc = arm_scores.setdefault(cand.page_id, {})
            per_doc[arm_name] = cand.arm_score
            existing = merged.get(cand.page_id)
            if existing is None:
                merged[cand.page_id] = cand
            else:
                merged[cand.page_id] = replace(
                    existing,
                    title=existing.title if existing.title != existing.page_id else cand.title,
                    snippet=existing.snippet if len(existing.snippet) >= len(cand.snippet) else cand.snippet,
                    updated=existing.updated or cand.updated,
                    entity_kind=existing.entity_kind or cand.entity_kind,
                    entity_id=existing.entity_id or cand.entity_id,
                )

    ordered = sorted(scores, key=lambda pid: (-scores[pid], pid))
    items: list[Recall4Item] = []
    for pid in ordered:
        c = merged[pid]
        rrf = scores[pid]
        items.append(
            Recall4Item(
                page_id=c.page_id,
                title=c.title,
                snippet=c.snippet,
                updated=c.updated,
                status=c.status,
                rrf_score=rrf,
                rerank_score=None,
                final_score=rrf,
                arms=arm_scores[pid],
                entity_kind=c.entity_kind,
                entity_id=c.entity_id,
            )
        )
    return items


def trim_to_token_budget(
    items: Sequence[Recall4Item],
    token_budget: int | None,
) -> tuple[tuple[Recall4Item, ...], int]:
    """Keep top items fitting within `token_budget`, always preserving at least 1 item if non-empty."""
    if not items:
        return (), 0
    kept: list[Recall4Item] = []
    used = 0
    for item in items:
        cost = estimate_tokens(f"{item.page_id} {item.title}\n{item.snippet}") + 12
        if token_budget is not None and token_budget > 0 and kept and used + cost > token_budget:
            break
        kept.append(item)
        used += cost
    return tuple(kept), used


def _temporal_candidates_from_index(
    idx_path: Path,
    window: TemporalWindow,
    *,
    limit: int,
    include_superseded: bool,
    visible: Callable[[str], bool] | None = None,
) -> list[ArmCandidate]:
    if not idx_path.is_file():
        return []
    clauses = ["updated IS NOT NULL", "updated >= ?", "updated <= ?"]
    params: list[Any] = [window.start_date, window.end_date + "\uffff"]
    if not include_superseded:
        clauses.append("status != 'superseded'")
    where = " AND ".join(clauses)
    try:
        with closing(sqlite3.connect(f"file:{idx_path.resolve()}?mode=ro", uri=True)) as conn:
            cursor = conn.execute(
                f"SELECT page_id, title, updated, status, snippet FROM page_vectors "
                f"WHERE {where} ORDER BY updated DESC",
                params,
            )
            rows = list(islice((r for r in cursor if visible is None or visible(str(r[0]))), max(limit, 1)))
    except (OSError, sqlite3.Error):
        return []
    out: list[ArmCandidate] = []
    for r in rows:
        updated = str(r[2]) if r[2] is not None else None
        prox = temporal_proximity(updated, window)
        out.append(
            ArmCandidate(
                page_id=str(r[0]),
                title=str(r[1]),
                snippet=str(r[4]),
                updated=updated,
                status=str(r[3]),
                arm_score=prox,
            )
        )
    return out


def _temporal_candidates_from_ontology(
    state_path: Path,
    window: TemporalWindow,
    *,
    limit: int,
    include_superseded: bool,
    allowed_sources: tuple[str, ...],
    visible: Callable[[str], bool],
) -> list[ArmCandidate]:
    report = query_ontology_state(
        state_path,
        "",
        allowed_sources=allowed_sources,
        include_superseded=include_superseded,
        limit=None,
        max_relations=0,
        temporal_window=window,
    )
    candidates = [
        ArmCandidate(
            page_id=hit.page_id,
            title=hit.label,
            snippet=hit.snippet,
            updated=hit.updated,
            status=hit.status,
            arm_score=temporal_proximity(hit.updated, window),
            entity_kind=hit.kind,
            entity_id=hit.item_id,
        )
        for hit in report.ontology_hits
        if hit.page_id is not None and visible(hit.page_id)
    ]
    candidates.sort(key=lambda item: (item.arm_score, item.updated or ""), reverse=True)
    return candidates[:max(limit, 1)]


def _authoritative_status(raw: dict[str, Any], item_id: str, item: dict[str, Any]) -> str:
    fact_status = raw.get("fact_status") if isinstance(raw, dict) else None
    meta = fact_status.get(item_id) if isinstance(fact_status, dict) else None
    if isinstance(meta, dict) and meta.get("status"):
        return str(meta["status"])
    return str(item.get("status") or "active")


def _graph_arm(
    root: Path,
    state_path: Path | None,
    query: str,
    *,
    allowed_sources: tuple[str, ...],
    include_superseded: bool,
    limit: int,
) -> tuple[list[ArmCandidate], list[dict[str, Any]]]:
    if state_path is None or not state_path.is_file():
        return [], []
    report = query_ontology_state(
        state_path,
        query,
        allowed_sources=allowed_sources,
        include_superseded=include_superseded,
        limit=max(limit, 1),
        max_relations=max(limit * 3, 40),
    )
    candidates: list[ArmCandidate] = []
    seen_pages: set[str] = set()
    for rank, hit in enumerate(report.ontology_hits):
        if hit.page_id and hit.page_id not in seen_pages and _life_hit_allowed(root, hit.page_id):
            seen_pages.add(hit.page_id)
            candidates.append(
                ArmCandidate(
                    page_id=hit.page_id,
                    title=hit.label,
                    snippet=hit.label,
                    updated=hit.updated,
                    status=hit.status,
                    arm_score=1.0 / (1.0 + 0.05 * rank),
                    entity_kind=hit.kind,
                    entity_id=hit.item_id,
                )
            )

    # Expand 1-hop linked neighbor entities back into candidate pages
    rel_dicts: list[dict[str, Any]] = []
    if report.relations:
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        dataset = raw.get("dataset") if isinstance(raw, dict) else {}
        by_id: dict[str, tuple[str, dict[str, Any]]] = {}
        if isinstance(dataset, dict):
            for kind, bucket in (
                ("Customer", "customers"),
                ("Project", "projects"),
                ("Quote", "quotes"),
                ("Document", "documents"),
                ("Message", "messages"),
            ):
                rows = dataset.get(bucket)
                if isinstance(rows, list):
                    for r in rows:
                        if isinstance(r, dict) and isinstance(r.get("id"), str):
                            by_id[str(r["id"])] = (kind, r)
        hidden_ids = {
            entity_id
            for entity_id, (_, item) in by_id.items()
            if isinstance(page_id := item.get("page_id"), str)
            and not _life_hit_allowed(root, page_id)
        }
        for rel, rel_dict in zip(report.relations, report.as_dict()["relations"], strict=True):
            if rel.subject_id in hidden_ids or rel.object_id in hidden_ids:
                continue
            rel_dicts.append(rel_dict)
            if len(candidates) >= limit:
                continue
            for neighbor_id in (rel.subject_id, rel.object_id):
                entry = by_id.get(neighbor_id)
                if entry is None:
                    continue
                n_kind, n_item = entry
                n_pid = n_item.get("page_id")
                if not isinstance(n_pid, str) or n_pid in seen_pages:
                    continue
                n_status = _authoritative_status(raw, neighbor_id, n_item)
                if n_status == "superseded" and not include_superseded:
                    continue
                seen_pages.add(n_pid)
                candidates.append(
                    ArmCandidate(
                        page_id=n_pid,
                        title=str(n_item.get("label") or n_pid),
                        snippet=str(n_item.get("snippet") or n_item.get("label") or ""),
                        updated=str(n_item.get("updated")) if isinstance(n_item.get("updated"), str) else None,
                        status=n_status,
                        arm_score=0.65,
                        entity_kind=n_kind,
                        entity_id=neighbor_id,
                    )
                )
                if len(candidates) >= limit:
                    break

    return candidates, rel_dicts


def recall_4way(
    vault_root: Path | str,
    query: str,
    *,
    state_root: Path | None = None,
    ontology_state: Path | None = None,
    semantic_index: Path | None = None,
    models_dir: Path | None = None,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
    use_reranker: bool = True,
    allowed_sources: tuple[str, ...] = DEFAULT_VAULT_SOURCES,
    include_superseded: bool = False,
    limit: int = 10,
    token_budget: int | None = None,
    reference_date: date | None = None,
) -> Recall4Report:
    """Execute 4-way recall (BM25, ONNX Semantic, Ontology Graph, Temporal) with RRF & optional rerank."""
    root = Path(vault_root)
    eff_limit = max(limit, 1)
    cap_per_arm = max(eff_limit * 3, 25)
    visible = partial(_life_hit_allowed, root)
    variants = query_variants(query)
    window = extract_temporal_window(query, reference_date=reference_date)
    content_query = strip_temporal_text(query, window) or query
    bm25_candidates_q: list[str] = [query]
    if content_query != query:
        bm25_candidates_q.append(content_query)
    for v in query_variants(content_query):
        if v not in bm25_candidates_q:
            bm25_candidates_q.append(v)
    for v in variants:
        if v not in bm25_candidates_q:
            bm25_candidates_q.append(v)

    # Arm 1: BM25 / FTS5 lexical search + de-temporalized & recall_intent fallback
    index = SearchIndex(root, hybrid=False)
    status_filter = None if include_superseded else "active"
    bm25_hits = index.search(bm25_candidates_q[0], cap_per_arm, status=status_filter)
    matched_variant = bm25_candidates_q[0]
    if not bm25_hits:
        for variant in bm25_candidates_q[1:]:
            candidate = index.search(variant, cap_per_arm, status=status_filter)
            if candidate:
                bm25_hits = candidate
                matched_variant = variant
                break
    if not bm25_hits:
        for variant in bm25_candidates_q:
            candidate = index.search(variant, cap_per_arm, status=status_filter, scope="reference")
            if candidate:
                bm25_hits = candidate
                matched_variant = variant
                break
    bm25_arm = [
        ArmCandidate(
            page_id=h.page_id,
            title=h.section or h.page_id,
            snippet=h.snippet,
            updated=None,
            status="active",
            arm_score=float(h.score),
        )
        for h in bm25_hits
    ]

    # Arm 2: ONNX semantic bi-encoder (hs-embed-1)
    sem_path = semantic_index if semantic_index is not None else semantic_index_path(state_root)
    m_dir = models_dir if models_dir is not None else default_models_dir(state_root)
    semantic_arm: list[ArmCandidate] = []
    if sem_path.is_file():
        try:
            sem_hits = query_semantic_index(
                sem_path,
                query,
                embedder=embedder,
                models_dir=m_dir,
                limit=cap_per_arm,
                include_superseded=include_superseded,
                visible=visible,
            )
            semantic_arm = [
                ArmCandidate(
                    page_id=h.page_id,
                    title=h.title,
                    snippet=h.snippet,
                    updated=h.updated,
                    status=h.status,
                    arm_score=h.score,
                )
                for h in sem_hits
            ]
        except (SemanticOnnxUnavailable, OSError, ValueError):
            semantic_arm = []

    # Arm 3: Ontology graph + 1-hop expansion
    onto_path = ontology_state
    if onto_path is None and state_root is not None:
        cand_onto = state_root / "ontology-state.json"
        if cand_onto.is_file():
            onto_path = cand_onto
    graph_arm, relations = _graph_arm(
        root,
        onto_path,
        content_query,
        allowed_sources=allowed_sources,
        include_superseded=include_superseded,
        limit=cap_per_arm,
    )

    # Arm 4: Temporal arm (only when query mentions a date/time window)
    temporal_arm: list[ArmCandidate] = []
    if window is not None:
        temporal_arm = _temporal_candidates_from_index(
            sem_path, window, limit=cap_per_arm, include_superseded=include_superseded, visible=visible
        )
        if not temporal_arm and onto_path is not None:
            temporal_arm = _temporal_candidates_from_ontology(
                onto_path,
                window,
                limit=cap_per_arm,
                include_superseded=include_superseded,
                allowed_sources=allowed_sources,
                visible=visible,
            )

    arms_map: dict[str, Sequence[ArmCandidate]] = {
        "bm25": bm25_arm,
        "semantic": semantic_arm,
        "graph": graph_arm,
        "temporal": temporal_arm,
    }
    fused = fuse_4way_arms(arms_map, cap_per_arm=cap_per_arm)

    # Optional cross-encoder reranking (hs-rerank-1)
    reranker_used = False
    active_reranker: RerankerProtocol | None = None
    if use_reranker and fused:
        active_reranker = reranker if reranker is not None else load_reranker(m_dir)
    if active_reranker is not None and fused:
        pool_size = min(len(fused), max(eff_limit * 3, 20))
        pool = fused[:pool_size]
        tail = fused[pool_size:]
        try:
            rr_scores = active_reranker.score(
                query,
                [f"{item.title}\n{item.snippet}" for item in pool],
            )
        except (SemanticOnnxUnavailable, OSError, ValueError):
            rr_scores = []
        if len(rr_scores) == len(pool):
            reranker_used = True
            max_rrf = max((item.rrf_score for item in pool), default=1.0) or 1.0
            rescored: list[Recall4Item] = []
            for item, rr_val in zip(pool, rr_scores, strict=True):
                norm_rrf = item.rrf_score / max_rrf
                temp_boost = (
                    0.10 * temporal_proximity(item.updated, window)
                    if window is not None
                    else 0.0
                )
                blended = 0.65 * float(rr_val) + 0.35 * norm_rrf + temp_boost
                rescored.append(
                    replace(
                        item,
                        rerank_score=float(rr_val),
                        final_score=blended,
                    )
                )
            rescored.sort(key=lambda x: (-x.final_score, x.page_id))
            fused = rescored + tail

    trimmed, est_tokens = trim_to_token_budget(fused[:eff_limit], token_budget)

    return Recall4Report(
        query=query,
        matched_variant=matched_variant,
        variants=variants,
        temporal_window=window,
        arm_counts={name: len(cands) for name, cands in arms_map.items()},
        reranker_used=reranker_used,
        token_budget=token_budget,
        estimated_tokens=est_tokens,
        items=trimmed,
        relations=tuple(relations),
    )
