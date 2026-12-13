"""Read-only Vault -> Ontology Knowledge Graph builder (q120-pilot-v1 compatible)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

SOURCE_VAULT_WIKI = "so:vault:wiki"
SOURCE_VAULT_DAILY = "so:vault:daily"
DEFAULT_VAULT_SOURCES: tuple[str, ...] = (SOURCE_VAULT_WIKI, SOURCE_VAULT_DAILY)

_HEX64_PREFIX_RE = re.compile(r"^[0-9a-f]{64}[-_]")
_FOOTNOTE_RE = re.compile(r"\[\^[^\]]+\]")
_H1_RE = re.compile(r"(?m)^#\s+(.+?)\s*$")
_WIKI_REF_RE = re.compile(r"\b((?:wiki|daily)/[A-Za-z0-9가-힣._/-]{3,200})\b")
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]{2,160})(?:[|#][^\]]*)?\]\]")
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]{2,64}@[A-Za-z0-9.-]{2,128}\.[A-Za-z]{2,16})\b")

_BUCKET_BY_KIND: dict[str, str] = {
    "Customer": "customers",
    "Project": "projects",
    "Quote": "quotes",
    "Document": "documents",
    "Message": "messages",
    "Actor": "actors",
}

_KIND_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Quote", ("견적", "단가", "발주", "매입", "계약", "quote", "pricing", "invoice", "세금계산서")),
    (
        "Project",
        (
            "프로젝트",
            "구축",
            "도입",
            "유지보수",
            "migration",
            "rollout",
            "project",
            "second-brain",
            "core5",
            "jarvis",
            "doriterm",
        ),
    ),
    ("Customer", ("고객사", "고객", "법인", "파트너", "customer", "client", "account")),
    ("Message", ("메일", "발송", "회신", "카톡", "slack", "통화", "message", "mail", "thread")),
)

# Line-level causal, blocker, follow-up, and decision cues (Korean + English)
_PREDICATE_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("caused_by", ("원인", "때문에", "인해", "기인", "caused by", "due to", "root cause", "because of")),
    ("blocks", ("차단", "보류", "대기", "지연", "막힘", "blocking", "blocker")),
    ("follows", ("후속", "다음 단계", "후속조치", "예정", "follow-up", "followup", "next step", "follows")),
    ("decided_by", ("결정", "확정", "승인", "합의", "채택", "decided", "approved", "agreed")),
)

# Known domain/ecosystem hubs preserved in native script to anchor cross-page clusters
_ECOSYSTEM_HUBS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Project", "Second Brain", ("second-brain", "세컨드브레인", "sb-2.0", "sb2")),
    ("Project", "JARVIS", ("jarvis", "자비스")),
    ("Project", "Core5 CRM", ("core5", "crm")),
    ("Project", "Price Platform", ("price-api", "단가표", "가격정책", "price platform")),
    ("Project", "Doriterm", ("doriterm", "도라텀", "doriface")),
)


@dataclass(frozen=True, slots=True)
class OntologyBuildSummary:
    built_at: str
    vault_generation: str
    entities_total: int
    by_kind: dict[str, int]
    relations_total: int
    relations_by_predicate: dict[str, int]
    superseded_count: int
    source_object_ids: tuple[str, ...]
    output_path: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "built_at": self.built_at,
            "vault_generation": self.vault_generation,
            "entities_total": self.entities_total,
            "by_kind": dict(self.by_kind),
            "relations_total": self.relations_total,
            "relations_by_predicate": dict(self.relations_by_predicate),
            "superseded_count": self.superseded_count,
            "source_object_ids": list(self.source_object_ids),
            "output_path": self.output_path,
        }


def _short_hash(parts: list[str]) -> str:
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    header_raw = text[3:end].strip()
    body = text[end + 4 :].lstrip("\r\n")
    try:
        parsed = yaml.safe_load(header_raw)
    except yaml.YAMLError:
        return {}, body
    return (parsed if isinstance(parsed, dict) else {}), body


def clean_label(raw_title: str, body: str, fallback: str) -> str:
    title = _FOOTNOTE_RE.sub("", raw_title).strip()
    if not title or _HEX64_PREFIX_RE.match(title):
        h1 = _H1_RE.search(body)
        if h1:
            heading = _FOOTNOTE_RE.sub("", h1.group(1)).strip()
            if heading:
                return heading[:240]
        if title:
            stripped = _HEX64_PREFIX_RE.sub("", title).strip()
            if stripped:
                return stripped[:240]
    return (title or fallback)[:240]


def _classify_kind(label: str, page_id: str) -> str:
    hay = f"{label} {page_id}".casefold()
    for kind, keywords in _KIND_RULES:
        if any(kw in hay for kw in keywords):
            return kind
    return "Document"


def vault_generation_id(vault_root: Path) -> str:
    gen_file = vault_root / "generation.json"
    if gen_file.is_file():
        try:
            data = json.loads(gen_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("generation_id"), str):
                return str(data["generation_id"])
        except (OSError, ValueError):
            pass
    return f"mutable:{vault_root.resolve().name}"


# Backwards-compatible private aliases
_split_frontmatter = split_frontmatter
_clean_label = clean_label
_vault_generation_id = vault_generation_id


def _detect_line_predicate(line: str, default: str = "references") -> str:
    lower = line.casefold()
    for pred, cues in _PREDICATE_CUES:
        if any(cue in lower for cue in cues):
            return pred
    return default


def _detect_body_predicates(body: str) -> tuple[str, ...]:
    lower = body[:2400].casefold()
    found: list[str] = []
    for pred, cues in _PREDICATE_CUES:
        if any(cue in lower for cue in cues):
            found.append(pred)
    return tuple(found)


def _write_atomic_private(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".ontology-state-", dir=path.parent)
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


def build_vault_ontology(
    vault_root: Path | str,
    *,
    output_path: Path | None = None,
    max_actors_per_page: int = 8,
    max_refs_per_page: int = 12,
    max_hub_links_per_page: int = 4,
) -> tuple[dict[str, Any], OntologyBuildSummary]:
    """Build a q120-pilot-v1 compatible knowledge graph with causal/workflow edges from a read-only SB vault."""
    root = Path(vault_root).expanduser().resolve(strict=False)
    built_at = datetime.now(UTC).isoformat(timespec="seconds")
    generation = vault_generation_id(root)

    sv_wiki = f"sv:wiki:{_short_hash([generation, 'wiki'])[:12]}"
    sv_daily = f"sv:daily:{_short_hash([generation, 'daily'])[:12]}"

    source_objects = [
        {"id": SOURCE_VAULT_WIKI, "source_system": "second-brain", "kind": "vault_wiki"},
        {"id": SOURCE_VAULT_DAILY, "source_system": "second-brain", "kind": "vault_daily"},
    ]
    source_versions = [
        {
            "id": sv_wiki,
            "source_object_ref": SOURCE_VAULT_WIKI,
            "generation": generation,
            "observed_at": built_at,
        },
        {
            "id": sv_daily,
            "source_object_ref": SOURCE_VAULT_DAILY,
            "generation": generation,
            "observed_at": built_at,
        },
    ]

    buckets: dict[str, list[dict[str, Any]]] = {b: [] for b in _BUCKET_BY_KIND.values()}
    evidence_rows: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    fact_evidence: dict[str, str] = {}
    fact_status: dict[str, dict[str, Any]] = {}
    by_kind_counts: dict[str, int] = {k: 0 for k in _BUCKET_BY_KIND}
    relations_by_predicate: dict[str, int] = {}

    # Seed canonical ecosystem hub nodes only when referenced by at least one page
    hub_ids: dict[str, tuple[str, str, tuple[str, ...]]] = {}
    hub_created: set[str] = set()
    for h_kind, h_label, h_keywords in _ECOSYSTEM_HUBS:
        hid = f"{h_kind.lower()}:hub:{_short_hash([h_label])[:12]}"
        hub_ids[hid] = (h_kind, h_label, h_keywords)

    page_to_entity: dict[str, str] = {}
    pending_refs: list[tuple[str, str, str, str, list[tuple[str, str]]]] = []
    pending_supersedes: list[tuple[str, str, str, str]] = []
    actors_by_email: dict[str, str] = {}
    seen_relations: set[tuple[str, str, str]] = set()
    superseded_count = 0

    def _add_relation(
        subj: str,
        predicate: str,
        obj: str,
        ev_id: str,
        source_ref: str,
    ) -> None:
        if subj == obj:
            return
        rel_key = (subj, predicate, obj)
        if rel_key in seen_relations:
            return
        seen_relations.add(rel_key)
        relations_by_predicate[predicate] = relations_by_predicate.get(predicate, 0) + 1
        relations.append(
            {
                "id": f"rel:{_short_hash(list(rel_key))[:16]}",
                "subject_ref": subj,
                "predicate": predicate,
                "object_ref": obj,
                "evidence_ref": ev_id,
                "source_object_ref": source_ref,
            }
        )

    def _ensure_hub(hid: str, page_id: str, content_hash: str, updated: str | None, source_ref: str, sv_ref: str) -> None:
        if hid in hub_created:
            return
        hub_created.add(hid)
        h_kind, h_label, _ = hub_ids[hid]
        hub_ev = f"ev:{_short_hash([hid, sv_ref])[:20]}"
        buckets[_BUCKET_BY_KIND[h_kind]].append(
            {
                "id": hid,
                "label": h_label,
                "entity_role": "ecosystem_hub",
                "status": "active",
                "updated": updated,
                "source_object_ref": source_ref,
            }
        )
        by_kind_counts[h_kind] += 1
        evidence_rows.append(
            {
                "id": hub_ev,
                "source_version_ref": sv_ref,
                "page_id": page_id,
                "content_hash": content_hash,
                "updated": updated,
            }
        )
        fact_evidence[hid] = hub_ev
        fact_status[hid] = {"status": "active", "superseded_by": None, "updated": updated}

    scan_dirs: tuple[tuple[Path, str, str, str], ...] = (
        (root / "wiki", "wiki", SOURCE_VAULT_WIKI, sv_wiki),
        (root / "daily", "daily", SOURCE_VAULT_DAILY, sv_daily),
    )

    # Track high-signal Customer / Quote entities for title-mention cross-linking
    named_targets: list[tuple[str, str, str]] = []  # (folded_name, entity_id, kind)
    page_bodies_for_mentions: list[tuple[str, str, str, str, str]] = []  # (entity_id, ev_id, src, text_folded, body_head)

    for folder, prefix, source_ref, sv_ref in scan_dirs:
        if not folder.is_dir():
            continue
        for md_path in sorted(folder.rglob("*.md")):
            rel = md_path.relative_to(root).as_posix()
            if "/_proposed/" in f"/{rel}":
                continue
            page_id = rel.removesuffix(".md")
            try:
                raw_text = md_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            fm, body = split_frontmatter(raw_text)
            raw_title = str(fm.get("title") or "")
            label = clean_label(raw_title, body, page_id)
            kind = "Document" if prefix == "daily" else _classify_kind(label, page_id)
            status_raw = str(fm.get("status") or "active").strip().lower()
            superseded_by_raw = fm.get("superseded_by")
            superseded_by = (
                str(superseded_by_raw).strip().removesuffix(".md")
                if isinstance(superseded_by_raw, str) and superseded_by_raw.strip()
                else None
            )
            if status_raw == "superseded" or superseded_by is not None:
                status_raw = "superseded"
                superseded_count += 1
            updated = str(fm.get("updated") or "")[:32] or None

            content_hash = ""
            sources_fm = fm.get("sources")
            if isinstance(sources_fm, list) and sources_fm:
                first_src = sources_fm[0]
                if isinstance(first_src, dict) and isinstance(first_src.get("hash"), str):
                    content_hash = first_src["hash"]
            if not content_hash:
                content_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()

            entity_id = f"{kind.lower()}:{_short_hash([page_id])[:16]}"
            ev_id = f"ev:{_short_hash([entity_id, content_hash])[:20]}"
            snippet = _FOOTNOTE_RE.sub("", body[:320]).strip().replace("\n", " ")
            body_preds = _detect_body_predicates(body)

            item: dict[str, Any] = {
                "id": entity_id,
                "label": label,
                "page_id": page_id,
                "status": status_raw,
                "updated": updated,
                "snippet": snippet,
                "source_object_ref": source_ref,
            }
            if body_preds:
                item["signals"] = list(body_preds)
            if superseded_by is not None:
                item["superseded_by"] = superseded_by

            buckets[_BUCKET_BY_KIND[kind]].append(item)
            by_kind_counts[kind] += 1
            page_to_entity[page_id] = entity_id
            page_to_entity[page_id.removeprefix("wiki/")] = entity_id

            if kind in ("Customer", "Quote") and status_raw == "active" and 4 <= len(label) <= 48:
                named_targets.append((label.casefold(), entity_id, kind))

            evidence_rows.append(
                {
                    "id": ev_id,
                    "source_version_ref": sv_ref,
                    "page_id": page_id,
                    "content_hash": content_hash,
                    "updated": updated,
                }
            )
            fact_evidence[entity_id] = ev_id
            fact_status[entity_id] = {
                "status": status_raw,
                "superseded_by": superseded_by,
                "updated": updated,
            }

            if superseded_by is not None:
                pending_supersedes.append((entity_id, superseded_by, ev_id, source_ref))

            # Collect cross-page references WITH line-context causal/workflow predicate classification
            refs: list[tuple[str, str]] = []
            seen_targets: set[str] = set()
            for line in body.splitlines():
                if len(refs) >= max_refs_per_page:
                    break
                if re.search(r"\b(?:blocked\s+by|waiting\s+on)\b", line, re.IGNORECASE):
                    line_pred = "blocked_by"
                else:
                    line_pred = _detect_line_predicate(line)
                for m in _WIKI_REF_RE.finditer(line):
                    target = m.group(1).removesuffix(".md").rstrip(".,;:`'\")")
                    if target != page_id and target not in seen_targets:
                        seen_targets.add(target)
                        refs.append((target, line_pred))
                        if len(refs) >= max_refs_per_page:
                            break
                if len(refs) < max_refs_per_page:
                    for m in _WIKILINK_RE.finditer(line):
                        target = m.group(1).strip().removesuffix(".md")
                        if target != page_id and target not in seen_targets:
                            seen_targets.add(target)
                            refs.append((target, line_pred))
                            if len(refs) >= max_refs_per_page:
                                break
            if refs:
                pending_refs.append((entity_id, page_id, ev_id, source_ref, refs))

            # Link active pages to canonical ecosystem hubs with causal/workflow predicate when present
            head_folded = f"{label}\n{body[:1200]}".casefold()
            hub_links = 0
            for hid, (_hk, _hl, keywords) in hub_ids.items():
                if any(kw in head_folded for kw in keywords):
                    _ensure_hub(hid, page_id, content_hash, updated, source_ref, sv_ref)
                    hub_pred = body_preds[0] if body_preds else "belongs_to"
                    _add_relation(entity_id, hub_pred, hid, ev_id, source_ref)
                    hub_links += 1
                    if hub_links >= max_hub_links_per_page:
                        break

            # Keep active non-hub pages for Customer/Quote mention linking (bounded)
            if status_raw == "active" and len(page_bodies_for_mentions) < 4000:
                page_bodies_for_mentions.append((entity_id, ev_id, source_ref, head_folded, body[:1200]))

            # Extract deduplicated email Actors + decision/involvement edge
            emails_seen = 0
            for line in body.splitlines():
                if emails_seen >= max_actors_per_page:
                    break
                actor_pred = _detect_line_predicate(line, default="involves_actor")
                if actor_pred not in ("decided_by", "involves_actor"):
                    actor_pred = "involves_actor"
                for m in _EMAIL_RE.finditer(line):
                    email = m.group(1).lower()
                    if email.endswith((".png", ".jpg", ".md")):
                        continue
                    actor_id = actors_by_email.get(email)
                    if actor_id is None:
                        actor_id = f"actor:{_short_hash([email])[:16]}"
                        actors_by_email[email] = actor_id
                        actor_ev = f"ev:{_short_hash([actor_id, sv_ref])[:20]}"
                        buckets["actors"].append(
                            {
                                "id": actor_id,
                                "label": email,
                                "actor_kind": "email",
                                "status": "active",
                                "source_object_ref": source_ref,
                            }
                        )
                        by_kind_counts["Actor"] += 1
                        evidence_rows.append(
                            {
                                "id": actor_ev,
                                "source_version_ref": sv_ref,
                                "page_id": page_id,
                                "content_hash": content_hash,
                                "updated": updated,
                            }
                        )
                        fact_evidence[actor_id] = actor_ev
                        fact_status[actor_id] = {"status": "active", "superseded_by": None, "updated": updated}
                    _add_relation(entity_id, actor_pred, actor_id, ev_id, source_ref)
                    emails_seen += 1
                    if emails_seen >= max_actors_per_page:
                        break

    # Second pass: resolve cross-page (including causal/workflow predicates) & supersede edges
    for entity_id, _page_id, ev_id, source_ref, refs in pending_refs:
        for target, pred in refs:
            target_id = page_to_entity.get(target) or page_to_entity.get(f"wiki/{target}")
            if target_id is None or target_id == entity_id:
                continue
            if pred == "blocked_by":
                _add_relation(target_id, "blocks", entity_id, ev_id, source_ref)
            else:
                _add_relation(entity_id, pred, target_id, ev_id, source_ref)

    for superseded_id, canonical_page, ev_id, source_ref in pending_supersedes:
        canonical_id = page_to_entity.get(canonical_page) or page_to_entity.get(f"wiki/{canonical_page}")
        if canonical_id is None or canonical_id == superseded_id:
            continue
        _add_relation(canonical_id, "supersedes", superseded_id, ev_id, source_ref)

    # Third pass: high-signal Customer / Quote label mention linking (capped to stay fast & clean)
    if named_targets:
        unique_targets = list({tid: (lbl, kind) for lbl, tid, kind in named_targets}.items())[:64]
        for entity_id, ev_id, source_ref, head_folded, body_head in page_bodies_for_mentions:
            matches = 0
            for target_id, (lbl_folded, _kind) in unique_targets:
                if target_id == entity_id:
                    continue
                if lbl_folded in head_folded:
                    pred = _detect_line_predicate(body_head, default="references")
                    _add_relation(entity_id, pred, target_id, ev_id, source_ref)
                    matches += 1
                    if matches >= 3:
                        break

    state: dict[str, Any] = {
        "format": "q120-pilot-v1",
        "built_at": built_at,
        "vault_generation": generation,
        "withdrawn_source_ids": [],
        "dataset": {
            "source_objects": source_objects,
            "source_versions": source_versions,
            "evidence": evidence_rows,
            "relations": relations,
            **buckets,
        },
        "fact_evidence": fact_evidence,
        "fact_status": fact_status,
    }

    if output_path is not None:
        _write_atomic_private(output_path, state)

    summary = OntologyBuildSummary(
        built_at=built_at,
        vault_generation=generation,
        entities_total=sum(by_kind_counts.values()),
        by_kind=by_kind_counts,
        relations_total=len(relations),
        relations_by_predicate=relations_by_predicate,
        superseded_count=superseded_count,
        source_object_ids=DEFAULT_VAULT_SOURCES,
        output_path=str(output_path) if output_path is not None else None,
    )
    return state, summary
