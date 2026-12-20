"""Read-only hybrid recall bridge combining SB recall_intent, page/fact supersede, and ontology graph."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, partial
from pathlib import Path
from typing import Any

from sb.recall_intent import query_variants
from sb.search_query import group_sources
from sb.temporal_query import TemporalWindow, temporal_proximity


@dataclass(frozen=True, slots=True)
class OntologyHit:
    kind: str
    item_id: str
    label: str
    source_object_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    status: str = "active"
    superseded_by: str | None = None
    page_id: str | None = None
    updated: str | None = None
    snippet: str = ""


@dataclass(frozen=True, slots=True)
class OntologyRelationHit:
    relation_id: str
    subject_id: str
    subject_label: str
    predicate: str
    object_id: str
    object_label: str
    source_object_id: str
    evidence_id: str | None = None


@dataclass(frozen=True, slots=True)
class HybridRecallReport:
    query: str
    variants: tuple[str, ...]
    ontology_hits: tuple[OntologyHit, ...]
    withdrawn_sources_filtered: int
    state_loaded: bool
    relations: tuple[OntologyRelationHit, ...] = ()
    superseded_filtered: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "variants": list(self.variants),
            "state_loaded": self.state_loaded,
            "withdrawn_sources_filtered": self.withdrawn_sources_filtered,
            "superseded_filtered": self.superseded_filtered,
            "ontology_hits": [
                {
                    "kind": h.kind,
                    "id": h.item_id,
                    "label": h.label,
                    "status": h.status,
                    "superseded_by": h.superseded_by,
                    "page_id": h.page_id,
                    "updated": h.updated,
                    "source_object_ids": list(h.source_object_ids),
                    "evidence_ids": list(h.evidence_ids),
                }
                for h in self.ontology_hits
            ],
            "relations": [
                {
                    "id": r.relation_id,
                    "subject_id": r.subject_id,
                    "subject_label": r.subject_label,
                    "predicate": r.predicate,
                    "object_id": r.object_id,
                    "object_label": r.object_label,
                    "source_object_id": r.source_object_id,
                    "evidence_id": r.evidence_id,
                }
                for r in self.relations
            ],
        }


_ENTITY_BUCKETS: tuple[tuple[str, str], ...] = (
    ("Customer", "customers"),
    ("Project", "projects"),
    ("Quote", "quotes"),
    ("Document", "documents"),
    ("Message", "messages"),
    ("Actor", "actors"),
)


def _match_terms(text: str, variants: tuple[str, ...]) -> bool:
    hay = text.casefold()
    for variant in variants:
        terms = group_sources(variant)
        if terms and all(term.casefold() in hay for _, term in terms):
            return True
    return False


def ontology_state_summary(state_path: Path) -> dict[str, Any]:
    """Return content-free aggregate stats for a built ontology state file."""
    if not state_path.is_file():
        return {"state_loaded": False, "path": str(state_path)}
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state_loaded": False, "path": str(state_path)}
    if not isinstance(raw, dict):
        return {"state_loaded": False, "path": str(state_path)}
    dataset = raw.get("dataset")
    if not isinstance(dataset, dict):
        return {"state_loaded": False, "path": str(state_path)}
    by_kind: dict[str, int] = {}
    for kind, bucket in _ENTITY_BUCKETS:
        items = dataset.get(bucket)
        by_kind[kind] = len(items) if isinstance(items, list) else 0
    rels = dataset.get("relations")
    rel_by_pred: dict[str, int] = {}
    if isinstance(rels, list):
        for r in rels:
            if isinstance(r, dict) and isinstance(r.get("predicate"), str):
                p = str(r["predicate"])
                rel_by_pred[p] = rel_by_pred.get(p, 0) + 1
    sources = dataset.get("source_objects")
    fact_status = raw.get("fact_status")
    superseded = 0
    if isinstance(fact_status, dict):
        superseded = sum(
            1 for v in fact_status.values() if isinstance(v, dict) and v.get("status") == "superseded"
        )
    return {
        "state_loaded": True,
        "path": str(state_path),
        "built_at": raw.get("built_at"),
        "vault_generation": raw.get("vault_generation"),
        "entities_total": sum(by_kind.values()),
        "by_kind": by_kind,
        "relations_total": len(rels) if isinstance(rels, list) else 0,
        "relations_by_predicate": rel_by_pred,
        "superseded_count": superseded,
        "sources": [
            str(s.get("id"))
            for s in (sources if isinstance(sources, list) else [])
            if isinstance(s, dict) and isinstance(s.get("id"), str)
        ],
    }


def ontology_evidence_sources(dataset: dict[str, Any]) -> dict[str, str]:
    # Map evidence_id -> source_object_id via source_versions
    sv_to_so: dict[str, str] = {}
    source_versions = dataset.get("source_versions")
    if isinstance(source_versions, list):
        for sv in source_versions:
            if isinstance(sv, dict):
                sv_id = sv.get("id")
                so_id = sv.get("source_object_ref")
                if isinstance(sv_id, str) and isinstance(so_id, str):
                    sv_to_so[sv_id] = so_id

    ev_to_so: dict[str, str] = {}
    evidence_rows = dataset.get("evidence")
    if isinstance(evidence_rows, list):
        for ev in evidence_rows:
            if isinstance(ev, dict):
                ev_id = ev.get("id")
                sv_id = ev.get("source_version_ref")
                if isinstance(ev_id, str) and isinstance(sv_id, str) and sv_id in sv_to_so:
                    ev_to_so[ev_id] = sv_to_so[sv_id]

    return ev_to_so


def ontology_entity_evidence(
    state: dict[str, Any],
    item_id: str,
    item: dict[str, Any],
    evidence_sources: dict[str, str],
) -> tuple[str, str] | None:
    record_sources = state.get("record_sources")
    projected_evidence = state.get("fact_evidence")
    if isinstance(record_sources, dict):
        pin_key = json.dumps([item_id, "Evidence", "pin"], ensure_ascii=False)
        evidence_id = hashlib.sha256(pin_key.encode()).hexdigest()[:32]
    elif isinstance(projected_evidence, dict):
        evidence_id = projected_evidence.get(item_id)
    else:
        return None
    if not isinstance(evidence_id, str):
        return None
    source_id = evidence_sources.get(evidence_id)
    if source_id is None or item.get("source_object_ref", source_id) != source_id:
        return None
    if isinstance(record_sources, dict) and source_id != record_sources.get(item_id):
        return None
    return evidence_id, source_id


def query_ontology_state(
    state_path: Path,
    query: str,
    *,
    allowed_sources: tuple[str, ...],
    include_superseded: bool = False,
    limit: int | None = 20,
    max_relations: int = 40,
    hops: int = 1,
    temporal_window: TemporalWindow | None = None,
    visible: Callable[[str], bool] | None = None,
) -> HybridRecallReport:
    """Query a private #120/vault ontology state file under an explicit source allowlist.

    Withdrawal supersedes `allowed_sources`; empty `allowed_sources` always yields no hits.
    Superseded facts are excluded by default unless `include_superseded=True`.
    Pages `visible` rejects yield neither hits nor relations and do not use up a limit.
    """
    variants = query_variants(query) if temporal_window is None else ()
    if not state_path.is_file():
        return HybridRecallReport(
            query=query,
            variants=variants,
            ontology_hits=(),
            withdrawn_sources_filtered=0,
            state_loaded=False,
        )

    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if not isinstance(raw, dict):
        return HybridRecallReport(
            query=query,
            variants=variants,
            ontology_hits=(),
            withdrawn_sources_filtered=0,
            state_loaded=False,
        )

    withdrawn_raw = raw.get("withdrawn_source_ids")
    withdrawn: set[str] = (
        {str(x) for x in withdrawn_raw if isinstance(x, str)}
        if isinstance(withdrawn_raw, list)
        else set()
    )
    effective_allow = {s for s in allowed_sources if s not in withdrawn}
    filtered_count = sum(1 for s in allowed_sources if s in withdrawn)

    if not effective_allow:
        return HybridRecallReport(
            query=query,
            variants=variants,
            ontology_hits=(),
            withdrawn_sources_filtered=filtered_count,
            state_loaded=True,
        )

    dataset = raw.get("dataset")
    if not isinstance(dataset, dict):
        return HybridRecallReport(
            query=query,
            variants=variants,
            ontology_hits=(),
            withdrawn_sources_filtered=filtered_count,
            state_loaded=True,
        )

    ev_to_so = ontology_evidence_sources(dataset)
    fact_status_map = raw.get("fact_status")
    status_by_id: dict[str, dict[str, Any]] = (
        fact_status_map if isinstance(fact_status_map, dict) else {}
    )

    shown = cache(visible) if visible is not None else None
    page_by_id: dict[str, str] = {}
    label_by_id: dict[str, str] = {}
    allowed_entity_ids: set[str] = set()
    hits: list[OntologyHit] = []
    superseded_filtered = 0

    for kind, bucket in _ENTITY_BUCKETS:
        items = dataset.get(bucket)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            label = item.get("label")
            if not isinstance(item_id, str) or not isinstance(label, str):
                continue
            evidence = ontology_entity_evidence(raw, item_id, item, ev_to_so)
            if evidence is None:
                continue
            evidence_id, source_id = evidence
            if source_id not in effective_allow:
                continue

            allowed_entity_ids.add(item_id)
            label_by_id[item_id] = label

            st_meta = status_by_id.get(item_id, {})
            item_status = str(st_meta.get("status") or item.get("status") or "active")
            superseded_by_raw = st_meta.get("superseded_by") or item.get("superseded_by")
            superseded_by = str(superseded_by_raw) if isinstance(superseded_by_raw, str) else None
            page_id_raw = item.get("page_id")
            page_id = str(page_id_raw) if isinstance(page_id_raw, str) else None
            if page_id is not None:
                page_by_id[item_id] = page_id
            updated_raw = st_meta.get("updated") or item.get("updated")
            updated = str(updated_raw) if isinstance(updated_raw, str) else None

            if limit is not None and len(hits) >= max(limit, 1):
                continue

            if temporal_window is None:
                searchable = " ".join(str(v) for v in item.values() if isinstance(v, str))
                matches = _match_terms(searchable, variants)
            else:
                matches = (
                    kind != "Actor"
                    and page_id is not None
                    and temporal_proximity(updated, temporal_window) >= 0.75
                )
            if matches:
                if shown is not None and page_id is not None and not shown(page_id):
                    continue
                if item_status == "superseded" and not include_superseded:
                    superseded_filtered += 1
                    continue
                hits.append(
                    OntologyHit(
                        kind=kind,
                        item_id=item_id,
                        label=label,
                        source_object_ids=(source_id,),
                        evidence_ids=(evidence_id,),
                        status=item_status,
                        superseded_by=superseded_by,
                        page_id=page_id,
                        updated=updated,
                        snippet=str(item.get("snippet") or ""),
                    )
                )

    # Traverse 1-hop or 2-hop relations touching matched entities (under same allowlist & withdrawal guard)
    frontier: set[str] = {h.item_id for h in hits}
    rel_hits: list[OntologyRelationHit] = []
    seen_rel_ids: set[str] = set()
    raw_relations = dataset.get("relations")
    eff_hops = max(1, min(hops, 2))
    if frontier and isinstance(raw_relations, list):
        for _hop in range(eff_hops):
            next_frontier: set[str] = set()
            for rel in raw_relations:
                if len(rel_hits) >= max(max_relations, 0):
                    break
                if not isinstance(rel, dict):
                    continue
                subj = rel.get("subject_ref")
                obj = rel.get("object_ref")
                pred = rel.get("predicate")
                rel_id = rel.get("id")
                rel_src = rel.get("source_object_ref")
                if (
                    not isinstance(subj, str)
                    or not isinstance(obj, str)
                    or not isinstance(pred, str)
                    or not isinstance(rel_id, str)
                    or not isinstance(rel_src, str)
                ):
                    continue
                if rel_id in seen_rel_ids or rel_src not in effective_allow:
                    continue
                if subj not in allowed_entity_ids or obj not in allowed_entity_ids:
                    continue
                if subj not in frontier and obj not in frontier:
                    continue
                if shown is not None and not all(shown(page_by_id[end]) for end in (subj, obj) if end in page_by_id):
                    continue
                seen_rel_ids.add(rel_id)
                next_frontier.add(subj)
                next_frontier.add(obj)
                ev_ref = rel.get("evidence_ref")
                rel_hits.append(
                    OntologyRelationHit(
                        relation_id=rel_id,
                        subject_id=subj,
                        subject_label=label_by_id.get(subj, subj),
                        predicate=pred,
                        object_id=obj,
                        object_label=label_by_id.get(obj, obj),
                        source_object_id=rel_src,
                        evidence_id=str(ev_ref) if isinstance(ev_ref, str) else None,
                    )
                )
            frontier = next_frontier - frontier
            if not frontier or len(rel_hits) >= max(max_relations, 0):
                break

    return HybridRecallReport(
        query=query,
        variants=variants,
        ontology_hits=tuple(hits),
        withdrawn_sources_filtered=filtered_count,
        state_loaded=True,
        relations=tuple(rel_hits),
        superseded_filtered=superseded_filtered,
    )


def hybrid_graph_recall(
    vault_root: Path | str,
    query: str,
    *,
    state_path: Path | None = None,
    allowed_sources: tuple[str, ...] = (),
    include_superseded: bool = False,
    limit: int = 10,
) -> dict[str, Any]:
    """Run unified vault FTS search + recall_intent fallback + ontology graph traversal."""
    from sb.search import SearchIndex, _life_hit_allowed

    root = Path(vault_root)
    variants = query_variants(query)
    index = SearchIndex(root, hybrid=False)
    status_filter = None if include_superseded else "active"
    vault_hits = index.search(query, max(limit, 1), status=status_filter)
    matched_variant = query
    if not vault_hits and len(variants) > 1:
        for variant in variants[1:]:
            candidate = index.search(variant, max(limit, 1), status=status_filter)
            if candidate:
                vault_hits = candidate
                matched_variant = variant
                break

    ontology_payload: dict[str, Any]
    if state_path is not None and state_path.is_file():
        report = query_ontology_state(
            state_path,
            query,
            allowed_sources=allowed_sources,
            include_superseded=include_superseded,
            limit=max(limit, 1),
            visible=partial(_life_hit_allowed, root),
        )
        ontology_payload = report.as_dict()
    else:
        ontology_payload = {
            "query": query,
            "variants": list(variants),
            "state_loaded": False,
            "withdrawn_sources_filtered": 0,
            "superseded_filtered": 0,
            "ontology_hits": [],
            "relations": [],
        }

    return {
        "query": query,
        "matched_variant": matched_variant,
        "variants": list(variants),
        "include_superseded": include_superseded,
        "vault_hits": [h.as_dict() for h in vault_hits],
        "ontology": ontology_payload,
    }
