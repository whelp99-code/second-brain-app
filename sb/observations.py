"""Bottom-up Observations Consolidator (evidence-backed beliefs with proof_count and revision history).

Consolidates scattered vault pages and ontology graph clusters into deduplicated, traceable
observations stored privately at `<state_root>/observations.json` (`0600`).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sb.ontology_bridge import ontology_entity_evidence, ontology_evidence_sources
from sb.ontology_indexer import build_vault_ontology
from sb.recall_intent import query_variants
from sb.search_query import group_sources

_ENTITY_BUCKETS: Final[tuple[tuple[str, str], ...]] = (
    ("Customer", "customers"),
    ("Project", "projects"),
    ("Quote", "quotes"),
    ("Document", "documents"),
    ("Message", "messages"),
    ("Actor", "actors"),
)
_PRIMARY_KINDS: Final[frozenset[str]] = frozenset({"Customer", "Project", "Quote"})


@dataclass(frozen=True, slots=True)
class ObservationRecord:
    obs_id: str
    subject_id: str
    subject_kind: str
    subject_label: str
    summary: str
    proof_count: int
    confidence: float
    status: str
    signals: tuple[str, ...]
    evidence: tuple[dict[str, str], ...]
    first_seen: str
    last_updated: str
    history: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.obs_id,
            "subject_id": self.subject_id,
            "subject_kind": self.subject_kind,
            "subject_label": self.subject_label,
            "summary": self.summary,
            "proof_count": self.proof_count,
            "confidence": round(self.confidence, 4),
            "status": self.status,
            "signals": list(self.signals),
            "evidence": list(self.evidence),
            "first_seen": self.first_seen,
            "last_updated": self.last_updated,
            "history": list(self.history),
        }


def _default_state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local/state") / "second-brain"


def observations_path(state_root: Path | None = None) -> Path:
    env = os.environ.get("SB_OBSERVATIONS_PATH")
    if env:
        return Path(env).expanduser()
    root = state_root if state_root is not None else _default_state_root()
    return root / "observations.json"


def _write_atomic_private(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".observations-", dir=path.parent)
    tmp_path = Path(tmp_name)
    written = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        written = True
    finally:
        if not written:
            tmp_path.unlink(missing_ok=True)


def _load_existing_observations(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = raw.get("observations") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return {}
    existing: dict[str, dict[str, Any]] = {}
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            existing[str(item["id"])] = item
    return existing


def _obs_id_for(subject_id: str) -> str:
    return f"obs:{hashlib.sha256(subject_id.encode('utf-8')).hexdigest()[:16]}"


def _compute_confidence(proof_count: int, latest_updated: str | None) -> float:
    base = 0.42 + 0.14 * math.log2(1 + max(proof_count, 1))
    recency = 0.06 if latest_updated and latest_updated >= "2026-01-01" else 0.0
    return min(0.98, round(base + recency, 4))


def consolidate_observations(
    vault_root: Path | str,
    *,
    ontology_state_path: Path | None = None,
    output_path: Path | None = None,
    state_root: Path | None = None,
    max_evidence_per_obs: int = 8,
    max_observations: int = 400,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Consolidate ontology graph clusters into deduplicated, evidence-backed observations."""
    built_at = datetime.now(UTC).isoformat(timespec="seconds")
    out = output_path if output_path is not None else observations_path(state_root)
    onto_file = ontology_state_path
    if onto_file is None:
        cand = (state_root if state_root is not None else _default_state_root()) / "ontology-state.json"
        if cand.is_file():
            onto_file = cand

    if onto_file is not None and onto_file.is_file():
        raw_state = json.loads(onto_file.read_text(encoding="utf-8"))
    else:
        raw_state, _ = build_vault_ontology(vault_root)

    dataset = raw_state.get("dataset") if isinstance(raw_state, dict) else {}
    if not isinstance(dataset, dict):
        dataset = {}
    generation = str(raw_state.get("vault_generation") or "unknown")

    withdrawn_raw = raw_state.get("withdrawn_source_ids")
    withdrawn = (
        {source for source in withdrawn_raw if isinstance(source, str)}
        if isinstance(withdrawn_raw, list)
        else set()
    )
    evidence_sources = ontology_evidence_sources(dataset)

    entities: dict[str, tuple[str, dict[str, Any]]] = {}
    for kind, bucket in _ENTITY_BUCKETS:
        rows = dataset.get(bucket)
        if not isinstance(rows, list):
            continue
        for item in rows:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                evidence = ontology_entity_evidence(raw_state, item["id"], item, evidence_sources)
                if evidence is not None and evidence[1] not in withdrawn:
                    entities[item["id"]] = (kind, item)

    # Build adjacency from relations
    neighbors: dict[str, list[tuple[str, str]]] = defaultdict(list)  # node -> [(predicate, other_id)]
    raw_rels = dataset.get("relations")
    if isinstance(raw_rels, list):
        for rel in raw_rels:
            if not isinstance(rel, dict):
                continue
            subj = rel.get("subject_ref")
            obj = rel.get("object_ref")
            pred = rel.get("predicate")
            source = rel.get("source_object_ref")
            evidence_id = rel.get("evidence_ref")
            if (
                isinstance(subj, str)
                and subj in entities
                and isinstance(obj, str)
                and obj in entities
                and isinstance(pred, str)
                and isinstance(source, str)
                and source not in withdrawn
                and isinstance(evidence_id, str)
                and evidence_sources.get(evidence_id) == source
            ):
                neighbors[subj].append((pred, obj))
                neighbors[obj].append((pred, subj))

    def _authoritative_status(state: dict[str, Any], item_id: str, item: dict[str, Any]) -> str:
        fact_status = state.get("fact_status") if isinstance(state, dict) else None
        meta = fact_status.get(item_id) if isinstance(fact_status, dict) else None
        if isinstance(meta, dict) and meta.get("status"):
            return str(meta["status"])
        return str(item.get("status") or "active")

    previous = _load_existing_observations(out)
    seen_obs_ids: set[str] = set()
    records: list[dict[str, Any]] = []
    created_count = 0
    strengthened_count = 0
    refined_count = 0
    weakened_count = 0

    # Select candidate subjects: primary entities (Customer, Project, Quote) or high-degree Actors
    candidates: list[tuple[int, str, str, dict[str, Any]]] = []
    for eid, (kind, item) in entities.items():
        if _authoritative_status(raw_state, eid, item) == "superseded":
            continue
        deg = len(neighbors.get(eid, ()))
        is_hub = item.get("entity_role") == "ecosystem_hub"
        if is_hub or kind in _PRIMARY_KINDS or (kind == "Actor" and deg >= 2):
            priority = (1000 if is_hub else 0) + deg * 10 + (5 if kind in ("Customer", "Quote") else 0)
            candidates.append((priority, eid, kind, item))

    candidates.sort(key=lambda row: (-row[0], row[1]))

    for _prio, subject_id, subject_kind, subject_item in candidates[:max_observations]:
        label = str(subject_item.get("label") or subject_id)
        obs_id = _obs_id_for(subject_id)
        seen_obs_ids.add(obs_id)

        evidence_by_page: dict[str, dict[str, str]] = {}
        signals: set[str] = set()
        linked_actors: list[str] = []

        # Include subject's own page if it maps to a vault page
        own_page = subject_item.get("page_id")
        if isinstance(own_page, str) and own_page:
            evidence_by_page[own_page] = {
                "page_id": own_page,
                "updated": str(subject_item.get("updated") or ""),
                "quote": str(subject_item.get("snippet") or label)[:240],
            }
        own_signals = subject_item.get("signals")
        if isinstance(own_signals, list):
            for s in own_signals:
                if isinstance(s, str):
                    signals.add(s)

        for pred, other_id in neighbors.get(subject_id, ()):
            if pred in ("caused_by", "blocks", "follows", "decided_by", "supersedes"):
                signals.add(pred)
            other = entities.get(other_id)
            if other is None:
                continue
            o_kind, o_item = other
            if _authoritative_status(raw_state, other_id, o_item) == "superseded":
                continue
            if o_kind == "Actor":
                o_label = str(o_item.get("label") or "")
                if o_label and o_label not in linked_actors and len(linked_actors) < 5:
                    linked_actors.append(o_label)
                continue
            o_page = o_item.get("page_id")
            if isinstance(o_page, str) and o_page and o_page not in evidence_by_page:
                evidence_by_page[o_page] = {
                    "page_id": o_page,
                    "updated": str(o_item.get("updated") or ""),
                    "quote": str(o_item.get("snippet") or o_item.get("label") or "")[:240],
                }

        proof_count = max(len(evidence_by_page), 1)
        ordered_evidence = sorted(
            evidence_by_page.values(),
            key=lambda e: (e["updated"], e["page_id"]),
            reverse=True,
        )[:max_evidence_per_obs]
        latest_updated = ordered_evidence[0]["updated"] if ordered_evidence else str(subject_item.get("updated") or "")
        confidence = _compute_confidence(proof_count, latest_updated)

        # Build concise factual summary without hallucination
        parts = [f"[{subject_kind}] {label} (증거 {proof_count}건"]
        if latest_updated:
            parts.append(f", 최근 갱신 {latest_updated[:10]}")
        parts.append(")")
        if signals:
            parts.append(f" · 신호: {', '.join(sorted(signals))}")
        if linked_actors:
            parts.append(f" · 관련자: {', '.join(linked_actors[:3])}")
        if ordered_evidence and ordered_evidence[0]["quote"]:
            parts.append(f" — {ordered_evidence[0]['quote'][:140]}")
        summary = "".join(parts)

        prior = previous.get(obs_id)
        if prior is None:
            first_seen = built_at
            history: list[dict[str, Any]] = [
                {
                    "timestamp": built_at,
                    "event": "created",
                    "proof_count": proof_count,
                    "note": f"initial consolidation ({proof_count} supporting pages)",
                }
            ]
            created_count += 1
        else:
            first_seen = str(prior.get("first_seen") or built_at)
            prior_hist = prior.get("history")
            history = list(prior_hist) if isinstance(prior_hist, list) else []
            prev_proof = int(prior.get("proof_count") or 0)
            prev_summary = str(prior.get("summary") or "")
            if proof_count > prev_proof:
                history.append(
                    {
                        "timestamp": built_at,
                        "event": "strengthened",
                        "proof_count": proof_count,
                        "note": f"proof_count {prev_proof} -> {proof_count}",
                    }
                )
                strengthened_count += 1
            elif proof_count < prev_proof:
                history.append(
                    {
                        "timestamp": built_at,
                        "event": "weakened",
                        "proof_count": proof_count,
                        "note": f"proof_count {prev_proof} -> {proof_count}",
                    }
                )
                weakened_count += 1
            elif summary != prev_summary:
                history.append(
                    {
                        "timestamp": built_at,
                        "event": "refined",
                        "proof_count": proof_count,
                        "note": "summary updated with newer evidence",
                    }
                )
                refined_count += 1
            history = history[-20:]

        rec = ObservationRecord(
            obs_id=obs_id,
            subject_id=subject_id,
            subject_kind=subject_kind,
            subject_label=label,
            summary=summary,
            proof_count=proof_count,
            confidence=confidence,
            status="active",
            signals=tuple(sorted(signals)),
            evidence=tuple(ordered_evidence),
            first_seen=first_seen,
            last_updated=built_at,
            history=tuple(history),
        )
        records.append(rec.as_dict())

    # Preserve previously existing observations that lost active support as weakened (no silent erase)
    for old_id, old_rec in previous.items():
        # A stale summary can still contain withdrawn evidence.
        if old_id in seen_obs_ids or withdrawn:
            continue
        hist = list(old_rec.get("history") or []) if isinstance(old_rec.get("history"), list) else []
        if old_rec.get("status") != "weakened":
            hist.append(
                {
                    "timestamp": built_at,
                    "event": "weakened",
                    "proof_count": 0,
                    "note": "no longer matched active subject cluster",
                }
            )
            weakened_count += 1
        updated_old = dict(old_rec)
        updated_old["status"] = "weakened"
        updated_old["last_updated"] = built_at
        updated_old["history"] = hist[-20:]
        records.append(updated_old)

    by_kind: dict[str, int] = {}
    for rec in records:
        if rec.get("status") == "active":
            k = str(rec.get("subject_kind") or "Other")
            by_kind[k] = by_kind.get(k, 0) + 1

    payload: dict[str, Any] = {
        "format": "sb-observations-v1",
        "built_at": built_at,
        "vault_generation": generation,
        "observations": records,
    }
    _write_atomic_private(out, payload)

    summary_dict: dict[str, Any] = {
        "built_at": built_at,
        "vault_generation": generation,
        "observations_total": len(records),
        "active_total": sum(1 for r in records if r.get("status") == "active"),
        "by_kind": by_kind,
        "created": created_count,
        "strengthened": strengthened_count,
        "refined": refined_count,
        "weakened": weakened_count,
        "output_path": str(out),
    }
    return payload, summary_dict


def observations_summary(path: Path | None = None, *, state_root: Path | None = None) -> dict[str, Any]:
    target = path if path is not None else observations_path(state_root)
    if not target.is_file():
        return {"state_loaded": False, "path": str(target), "observations_total": 0}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state_loaded": False, "path": str(target), "observations_total": 0}
    items = raw.get("observations") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return {"state_loaded": False, "path": str(target), "observations_total": 0}
    by_kind: dict[str, int] = {}
    active = 0
    total_proofs = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("status") == "active":
            active += 1
            k = str(item.get("subject_kind") or "Other")
            by_kind[k] = by_kind.get(k, 0) + 1
            total_proofs += int(item.get("proof_count") or 0)
    return {
        "state_loaded": True,
        "path": str(target),
        "built_at": raw.get("built_at"),
        "vault_generation": raw.get("vault_generation"),
        "observations_total": len(items),
        "active_total": active,
        "by_kind": by_kind,
        "total_proofs": total_proofs,
    }


def query_observations(
    query: str = "",
    *,
    path: Path | None = None,
    state_root: Path | None = None,
    kind: str | None = None,
    include_weakened: bool = False,
    limit: int = 15,
) -> dict[str, Any]:
    """Query consolidated observations by keyword/intent with proof_count + confidence ranking."""
    target = path if path is not None else observations_path(state_root)
    if not target.is_file():
        return {"state_loaded": False, "query": query, "observations": []}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state_loaded": False, "query": query, "observations": []}
    items = raw.get("observations") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return {"state_loaded": False, "query": query, "observations": []}

    variants = query_variants(query) if query.strip() else ()
    matched: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if not include_weakened and item.get("status") != "active":
            continue
        if kind and str(item.get("subject_kind") or "").casefold() != kind.casefold():
            continue
        proof = int(item.get("proof_count") or 1)
        conf = float(item.get("confidence") or 0.5)
        if not variants:
            matched.append((proof * conf, item))
            continue
        hay = " ".join(
            [
                str(item.get("subject_label") or ""),
                str(item.get("summary") or ""),
                " ".join(str(s) for s in (item.get("signals") or []) if isinstance(s, str)),
                " ".join(
                    str(ev.get("quote") or "")
                    for ev in (item.get("evidence") or [])
                    if isinstance(ev, dict)
                ),
            ]
        ).casefold()
        score = 0.0
        for variant in variants:
            terms = group_sources(variant)
            if not terms:
                continue
            hits_n = sum(1 for _, term in terms if term.casefold() in hay)
            if hits_n == len(terms):
                score = max(score, 2.0)
            elif hits_n > 0:
                score = max(score, hits_n / len(terms))
        if score > 0.0:
            matched.append((score * (1.0 + math.log2(1 + proof)) * conf, item))

    matched.sort(key=lambda row: (-row[0], str(row[1].get("id") or "")))
    return {
        "state_loaded": True,
        "query": query,
        "built_at": raw.get("built_at"),
        "observations": [row[1] for row in matched[: max(limit, 1)]],
    }
