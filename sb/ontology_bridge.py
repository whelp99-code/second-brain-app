"""Read-only hybrid recall bridge combining SB recall_intent, page supersede, and ontology state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sb.recall_intent import query_variants
from sb.search_query import group_sources


@dataclass(frozen=True, slots=True)
class OntologyHit:
    kind: str
    item_id: str
    label: str
    source_object_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HybridRecallReport:
    query: str
    variants: tuple[str, ...]
    ontology_hits: tuple[OntologyHit, ...]
    withdrawn_sources_filtered: int
    state_loaded: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "variants": list(self.variants),
            "state_loaded": self.state_loaded,
            "withdrawn_sources_filtered": self.withdrawn_sources_filtered,
            "ontology_hits": [
                {
                    "kind": h.kind,
                    "id": h.item_id,
                    "label": h.label,
                    "source_object_ids": list(h.source_object_ids),
                    "evidence_ids": list(h.evidence_ids),
                }
                for h in self.ontology_hits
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


def query_ontology_state(
    state_path: Path,
    query: str,
    *,
    allowed_sources: tuple[str, ...],
    limit: int = 20,
) -> HybridRecallReport:
    """Query a private #120 ontology pilot state file under an explicit source allowlist.

    Withdrawal supersedes `allowed_sources`; empty `allowed_sources` always yields no hits.
    """
    variants = query_variants(query)
    if not state_path.is_file():
        return HybridRecallReport(
            query=query,
            variants=variants,
            ontology_hits=(),
            withdrawn_sources_filtered=0,
            state_loaded=False,
        )

    raw = json.loads(state_path.read_text(encoding="utf-8"))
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

    record_sources = raw.get("record_sources")
    projected_evidence = raw.get("fact_evidence")

    hits: list[OntologyHit] = []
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
            if isinstance(record_sources, dict):
                # Pilot import state derives this pin ID from the fact ID (see query_view).
                pin_key = json.dumps([item_id, "Evidence", "pin"], ensure_ascii=False)
                evidence_id = hashlib.sha256(pin_key.encode()).hexdigest()[:32]
                owner = record_sources.get(item_id)
            elif isinstance(projected_evidence, dict):
                evidence_id = projected_evidence.get(item_id)
                owner = None
            else:
                continue
            if not isinstance(evidence_id, str):
                continue
            source_id = ev_to_so.get(evidence_id)
            if source_id is None or source_id not in effective_allow:
                continue
            if isinstance(record_sources, dict) and source_id != owner:
                continue
            if item.get("source_object_ref", source_id) != source_id:
                continue
            searchable = " ".join(str(v) for v in item.values() if isinstance(v, str))
            if _match_terms(searchable, variants):
                hits.append(
                    OntologyHit(
                        kind=kind,
                        item_id=item_id,
                        label=label,
                        source_object_ids=(source_id,),
                        evidence_ids=(evidence_id,),
                    )
                )
                if len(hits) >= max(limit, 1):
                    break
        if len(hits) >= max(limit, 1):
            break

    return HybridRecallReport(
        query=query,
        variants=variants,
        ontology_hits=tuple(hits),
        withdrawn_sources_filtered=filtered_count,
        state_loaded=True,
    )
