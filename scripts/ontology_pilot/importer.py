"""Nonproduction importer for the #120 retained-source profile.

Structural checks use the pinned YAML and semantic-gate generated OntologyDataset.
That model is not a 37-class acceptance result and does not evaluate permission.
Native output must pass the pinned adapter and EntityRef parser.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from sb.life_values import _entities, instant

from . import native_relation_adapter

ROOT = Path(__file__).resolve().parent
SCHEMA_SHA256 = "7ee050e3296aa7eaa9e02defd1352b13fb39edaf0cbc47a46ab450d3ec4a3123"
GENERATED_PATH = ROOT / "generated.py"
GENERATED_SHA256 = "8a055c7cd235c70c116dde193f202807886e84703b3b6d4b4e60eaaeb71b80d9"
STATE_FORMAT = "q120-pilot-v1"
DATASET_KEYS = (
    "customers",
    "sites",
    "assets",
    "products",
    "projects",
    "quotes",
    "documents",
    "messages",
    "tasks",
    "incidents",
    "decisions",
    "actors",
    "source_objects",
    "source_versions",
    "evidence",
    "claims",
    "cases",
    "entity_mappings",
    "aliases",
    "relations",
    "quote_lines",
    "field_authorities",
    "knowledge_items",
    "action_types",
    "action_executions",
    "sb_entity_refs",
    "sb_life_events",
    "sb_relation_journal",
    "sb_text_decisions",
    "sb_source_policies",
)
CLASS_KEY = {
    "Customer": "customers",
    "Project": "projects",
    "Quote": "quotes",
    "Document": "documents",
    "Message": "messages",
    "Actor": "actors",
    "SourceObject": "source_objects",
    "SourceVersion": "source_versions",
    "Evidence": "evidence",
    "QualifiedRelation": "relations",
}
PIN_FIELDS = ("event_id", "revision", "raw_digest", "source_id", "policy_revision")
FACT_FIELDS = {
    "Actor": ("label", "actor_kind"),
    "Customer": ("label",),
    "Project": ("label", "project_kind"),
    "Quote": ("label", "quote_direction", "quote_state", "validity_state"),
    "Document": ("label", "document_role"),
    "Message": ("label", "message_kind"),
}


class ImportError_(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@cache
def generated():
    raw = GENERATED_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != GENERATED_SHA256:
        raise ImportError_("GENERATED_MODEL_UNAVAILABLE")
    schema = (ROOT / "schema" / "ontology-sb-first-draft.yaml").read_bytes()
    if hashlib.sha256(schema).hexdigest() != SCHEMA_SHA256:
        raise ImportError_("SCHEMA_PIN_MISMATCH")
    spec = importlib.util.spec_from_file_location("ontology_generated_r5", GENERATED_PATH)
    if spec is None or spec.loader is None:
        raise ImportError_("GENERATED_MODEL_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.version != "0.2.0-draft":
        raise ImportError_("GENERATED_MODEL_UNAVAILABLE")
    return module


def _record(
    class_name: str, item_id: str, label: str, recorded_at: str, **fields: object
) -> dict[str, Any]:
    return {
        "id": item_id,
        "class_name": class_name,
        "label": label,
        "record_state": "draft",
        "recorded_at": recorded_at,
        "access_review": "unverified",
        **fields,
    }


def _project(model_name: str, item: Mapping[str, Any]) -> dict[str, Any]:
    allowed = set(getattr(generated(), model_name).model_fields)
    return {key: value for key, value in item.items() if key in allowed and value is not None}


def _native_id(payload: Mapping[str, Any], locator: object) -> str | None:
    if locator is None:
        return None
    value = _at(payload, locator)
    if type(value) is not str or not value:
        raise ImportError_("NATIVE_ID_NOT_IN_SOURCE")
    return value


def _native_kind(payload: Mapping[str, Any], locator: object) -> str | None:
    if locator is None:
        return None
    value = _at(payload, locator)
    if type(value) is not str or not value:
        raise ImportError_("NATIVE_KIND_NOT_IN_SOURCE")
    return value


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ImportError_("DUPLICATE_JSON_FIELD")
        result[key] = value
    return result


def import_package(
    package: Mapping[str, Any], prior: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    raw = package.get("bytes")
    if type(raw) is not str:
        raise ImportError_("SOURCE_BYTES_REQUIRED")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if package.get("bytes_sha256") != digest:
        raise ImportError_("DIGEST_MISMATCH")
    try:
        source_json = json.loads(raw, object_pairs_hook=_unique_fields)
    except json.JSONDecodeError as exc:
        raise ImportError_("SOURCE_JSON_INVALID") from exc
    if type(source_json) is not dict:
        raise ImportError_("SOURCE_JSON_INVALID")
    pin = _pin(package, digest)
    if package.get("source_object_kind") != "graph_snapshot":
        raise ImportError_("SOURCE_KIND_UNSUPPORTED")
    source = _source(package)
    version = _version(source, digest, package, pin, source_json)
    facts = _facts(package, source_json, source["id"], version["id"])
    if pin is None and (
        package.get("native_read") is not None
        or any(fact["native_entity_id"] is not None for fact in facts)
    ):
        raise ImportError_("NATIVE_PIN_REQUIRED")
    relations, journal, entity_rows, entity_links = _relations(package, facts, pin)
    incoming = _empty()
    if prior is not None:
        _validate_prior(prior)
    record_sources = {} if prior is None else dict(prior.get("record_sources", {}))
    incoming["source_objects"].append(_project("SourceObject", source))
    incoming["source_versions"].append(_project("SourceVersion", version))
    record_sources[version["id"]] = source["id"]
    for fact in facts:
        stored = _project(str(fact["class_name"]), fact)
        incoming[CLASS_KEY[str(fact["class_name"])]].append(stored)
        evidence = _evidence(fact, version["id"], pin)
        incoming["evidence"].append(_project("Evidence", evidence))
        record_sources[fact["id"]] = source["id"]
        record_sources[evidence["id"]] = source["id"]
    for relation in relations:
        incoming["relations"].append(_project("QualifiedRelation", relation))
        record_sources[relation["id"]] = source["id"]
    incoming["sb_relation_journal"].extend(
        _project("SBRelationJournalProjection", row) for row in journal
    )
    incoming["sb_entity_refs"].extend(entity_rows)
    journal_sources = [] if prior is None else list(prior.get("journal_sources", []))
    for row in journal:
        link = {
            "object_id": row["object_id"],
            "revision": row["revision"],
            "source_object_id": source["id"],
        }
        if link not in journal_sources:
            journal_sources.append(link)
    base = _empty() if prior is None else _copy_dataset(prior["dataset"])
    for old_source in base["source_objects"]:
        if old_source["id"] == source["id"]:
            # SourceObject records the earliest observation. Each capture keeps its own timestamp.
            stamp = min(
                old_source["recorded_at"],
                source["recorded_at"],
                key=lambda value: (instant(value), value),
            )
            old_source["recorded_at"] = stamp
            incoming["source_objects"][0]["recorded_at"] = stamp
    merged = _merge(base, incoming)
    result = {
        "format": STATE_FORMAT,
        "dataset": merged,
        "omissions": _omissions(merged),
        "schema_sha256": SCHEMA_SHA256,
        "generated_sha256": GENERATED_SHA256,
        "generated_version": "0.2.0-draft",
        "withdrawn_source_ids": []
        if prior is None
        else list(prior.get("withdrawn_source_ids", [])),
        "record_sources": record_sources,
        "entity_sources": _dedupe(
            ([] if prior is None else list(prior.get("entity_sources", [])))
            + entity_rows_with_source(entity_links, source["id"])
        ),
        "journal_sources": journal_sources,
    }

    _validate_prior(result)
    return result


def entity_rows_with_source(rows: list[dict[str, Any]], source_id: str) -> list[dict[str, Any]]:
    return [{**row, "source_object_id": source_id} for row in rows]


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    kept = []
    for row in rows:
        key = json.dumps(row, sort_keys=True)
        if key not in seen:
            seen.add(key)
            kept.append(row)
    return kept


def _check_refs(dataset: Mapping[str, Any]) -> None:
    ids = {
        item["id"]
        for rows in dataset.values()
        if type(rows) is list
        for item in rows
        if type(item) is dict and type(item.get("id")) is str
    }
    sources = {item["id"] for item in dataset["source_objects"]}
    versions = {item["id"] for item in dataset["source_versions"]}
    evidence = {item["id"] for item in dataset["evidence"]}
    for item in dataset["source_versions"]:
        if item.get("source_object_ref") not in sources:
            raise ImportError_("BROKEN_REFERENCE")
    for item in dataset["evidence"]:
        if item.get("source_version_ref") not in versions:
            raise ImportError_("BROKEN_REFERENCE")
    for item in dataset["messages"]:
        if item.get("source_object_ref") not in sources:
            raise ImportError_("BROKEN_REFERENCE")
    for item in dataset["relations"]:
        refs = item.get("evidence_refs", [])
        if (
            item.get("subject_ref") not in ids
            or item.get("object_ref") not in ids
            or type(refs) is not list
            or any(ref not in evidence for ref in refs)
        ):
            raise ImportError_("BROKEN_REFERENCE")


def _check_consistency(dataset: Mapping[str, Any]) -> None:
    for key in DATASET_KEYS:
        seen: set[str] = set()
        for item in dataset[key]:
            item_id = _merge_key(key, item)
            if item_id in seen:
                raise ImportError_("DUPLICATE_CONFLICT")
            seen.add(item_id)
    versions = {item["id"]: item for item in dataset["source_versions"]}
    for version in versions.values():
        digest = version.get("content_hash")
        if (
            type(digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or version.get("hash_algorithm") != "sha256"
            or version.get("hash_scope") != "source_bytes"
        ):
            raise ImportError_("DIGEST_MISMATCH")
    for item in dataset["evidence"]:
        version = versions.get(item.get("source_version_ref"))
        pin = item.get("sb_evidence_ref")
        version_pin = None if version is None else version.get("sb_evidence_ref")
        evidence_pin = _pin_identity(pin)
        version_identity = _pin_identity(version_pin)
        if version is not None and pin is None and version_pin is None:
            continue
        if version is None or evidence_pin is None or version_identity is None:
            raise ImportError_("PIN_CONFLICT")
        if type(pin) is not dict or type(version_pin) is not dict:
            raise ImportError_("DIGEST_MISMATCH")
        if (
            pin.get("raw_digest") != version.get("content_hash")
            or version_pin.get("raw_digest") != version.get("content_hash")
        ):
            raise ImportError_("DIGEST_MISMATCH")
        if evidence_pin != version_identity:
            raise ImportError_("PIN_CONFLICT")


def _pin_identity(pin: object) -> tuple[object, ...] | None:
    if type(pin) is not dict or any(name not in pin for name in PIN_FIELDS):
        return None
    return tuple(pin[name] for name in PIN_FIELDS)


def _validate_prior(prior: Mapping[str, Any]) -> None:
    required = (
        "dataset",
        "record_sources",
        "entity_sources",
        "journal_sources",
        "withdrawn_source_ids",
    )
    if (
        any(key not in prior for key in required)
        or prior.get("format") != STATE_FORMAT
        or prior.get("schema_sha256") != SCHEMA_SHA256
        or prior.get("generated_sha256") != GENERATED_SHA256
    ):
        raise ImportError_("PRIOR_SHAPE_UNSUPPORTED")
    if (
        type(prior["record_sources"]) is not dict
        or type(prior["entity_sources"]) is not list
        or type(prior["journal_sources"]) is not list
        or type(prior["withdrawn_source_ids"]) is not list
    ):
        raise ImportError_("PRIOR_SHAPE_UNSUPPORTED")
    if not isinstance(prior["dataset"], dict):
        raise ImportError_("PRIOR_SHAPE_UNSUPPORTED")
    dataset = validate_dataset(prior["dataset"])
    supported = {*CLASS_KEY.values(), "sb_entity_refs", "sb_relation_journal"}
    if any(rows for key, rows in dataset.items() if key not in supported):
        raise ImportError_("PRIOR_SHAPE_UNSUPPORTED")
    source_ids = {row["id"] for row in dataset["source_objects"]}
    if any(
        type(item) is not str or item not in source_ids for item in prior["withdrawn_source_ids"]
    ):
        raise ImportError_("PRIOR_LINKAGE_INVALID")
    _validate_linkage(
        dataset, prior["record_sources"], prior["journal_sources"], prior["entity_sources"]
    )


def _validate_linkage(
    dataset: Mapping[str, Any],
    record_sources: Mapping[str, Any],
    journal_sources: list[object],
    entity_sources: list[object],
) -> None:
    sources = {item["id"] for item in dataset["source_objects"]}
    versions = {item["id"]: item for item in dataset["source_versions"]}
    evidence = {item["id"]: item for item in dataset["evidence"]}
    side_keys = {
        "source_objects",
        "sb_entity_refs",
        "sb_relation_journal",
        "sb_life_events",
        "sb_text_decisions",
        "sb_source_policies",
    }
    for key in DATASET_KEYS:
        if key in side_keys:
            continue
        for item in dataset[key]:
            if item.get("id") not in record_sources or record_sources[item["id"]] not in sources:
                raise ImportError_("PRIOR_LINKAGE_INVALID")
    for item in dataset["source_versions"]:
        if record_sources[item["id"]] != item.get("source_object_ref"):
            raise ImportError_("PRIOR_LINKAGE_INVALID")
    for version in versions.values():
        digest = version.get("content_hash")
        if (
            type(digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or version.get("hash_algorithm") != "sha256"
            or version.get("hash_scope") != "source_bytes"
        ):
            raise ImportError_("DIGEST_MISMATCH")
    for item in dataset["evidence"]:
        version = versions.get(item.get("source_version_ref"))
        if version is None or record_sources[item["id"]] != version.get("source_object_ref"):
            raise ImportError_("PRIOR_LINKAGE_INVALID")
    for key in DATASET_KEYS:
        if key in side_keys or key in {"source_versions", "evidence", "relations"}:
            continue
        for item in dataset[key]:
            matched = evidence.get(_stable(item["id"], "Evidence", "pin"))
            if matched is None or record_sources[item["id"]] != record_sources.get(matched["id"]):
                raise ImportError_("PRIOR_LINKAGE_INVALID")
    for item in dataset["relations"]:
        owner = record_sources[item["id"]]
        refs = [*item.get("evidence_refs", []), item["subject_ref"], item["object_ref"]]
        if not item.get("evidence_refs") or any(record_sources.get(ref) != owner for ref in refs):
            raise ImportError_("PRIOR_LINKAGE_INVALID")
    owner_pins: dict[object, set[tuple[object, ...]]] = {}
    for version in dataset["source_versions"]:
        identity = _pin_identity(version.get("sb_evidence_ref"))
        if identity is None:
            observed = version["observed_at"]
            key = json.dumps(["local", version["content_hash"], observed])
            if (
                version.get("version_basis") != "unresolved"
                or version.get("sb_evidence_ref") is not None
                or version["id"] != _stable(version["source_object_ref"], "SourceVersion", key)
            ):
                raise ImportError_("PRIOR_LINKAGE_INVALID")
            continue
        owner_pins.setdefault(version.get("source_object_ref"), set()).add(identity)
    links: dict[tuple[object, object], set[object]] = {}
    for link in journal_sources:
        if type(link) is not dict or link.get("source_object_id") not in sources:
            raise ImportError_("PRIOR_LINKAGE_INVALID")
        links.setdefault((link.get("object_id"), link.get("revision")), set()).add(
            link.get("source_object_id")
        )
    for row in dataset["sb_relation_journal"]:
        declared = links.get((row.get("object_id"), row.get("revision")), set())
        evidence_pins = row.get("evidence")
        if (
            type(evidence_pins) is not list
            or len(evidence_pins) != 1
            or _pin_identity(evidence_pins[0]) is None
        ):
            raise ImportError_("JOURNAL_PIN_UNSUPPORTED")
        identity = _pin_identity(evidence_pins[0])
        if not declared or any(identity not in owner_pins.get(owner, set()) for owner in declared):
            raise ImportError_("PRIOR_LINKAGE_INVALID")
    facts_by_id = {
        item["id"]: item
        for key in DATASET_KEYS
        if key not in side_keys and key not in {"source_versions", "evidence", "relations"}
        for item in dataset[key]
    }
    linked_entities = set()
    for row in entity_sources:
        if type(row) is not dict:
            raise ImportError_("PRIOR_LINKAGE_INVALID")
        fact_id = row.get("fact_id")
        owner = row.get("source_object_id")
        if type(fact_id) is not str:
            raise ImportError_("PRIOR_LINKAGE_INVALID")
        fact = facts_by_id.get(fact_id)
        matched = evidence.get(_stable(fact_id, "Evidence", "pin"))
        binding = _locator_native(None if matched is None else matched.get("locator"))
        if (
            owner not in sources
            or type(fact) is not dict
            or fact.get("label") != row.get("label")
            or record_sources.get(fact_id) != owner
            or matched is None
            or record_sources.get(matched["id"]) != owner
            or _pin_identity(matched.get("sb_evidence_ref")) is None
            or binding != (row.get("entity_id"), row.get("kind"))
        ):
            raise ImportError_("PRIOR_LINKAGE_INVALID")
        linked_entities.add((row.get("entity_id"), row.get("kind"), row.get("label")))
    for item in dataset["sb_entity_refs"]:
        if (item.get("entity_id"), item.get("kind"), item.get("label")) not in linked_entities:
            raise ImportError_("PRIOR_LINKAGE_INVALID")


def validate_dataset(dataset: Mapping[str, Any]) -> dict[str, Any]:
    if set(dataset) != set(DATASET_KEYS) or any(
        type(dataset[key]) is not list for key in DATASET_KEYS
    ):
        raise ImportError_("DATASET_SHAPE_INVALID")
    try:
        generated().OntologyDataset.model_validate(dataset)
    except ImportError_:
        raise
    except Exception as exc:
        raise ImportError_("SCHEMA_MODEL_INVALID") from exc
    _check_refs(dataset)
    _check_consistency(dataset)
    return dict(dataset)


def _reject_unsupported_journal_pins(result: Mapping[str, Any]) -> None:
    withdrawn = set(result.get("withdrawn_source_ids", []))
    owners = {}
    for link in result.get("journal_sources", []):
        if type(link) is dict and link.get("source_object_id") not in withdrawn:
            owners.setdefault((link.get("object_id"), link.get("revision")), set()).add(
                link.get("source_object_id")
            )
    for row in result["dataset"]["sb_relation_journal"]:
        if not owners.get((row.get("object_id"), row.get("revision"))):
            continue
        evidence_pins = row.get("evidence")
        if (
            type(evidence_pins) is not list
            or len(evidence_pins) != 1
            or _pin_identity(evidence_pins[0]) is None
        ):
            raise ImportError_("JOURNAL_PIN_UNSUPPORTED")


def native_input(result: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unsupported_journal_pins(result)
    shown = visible(result)
    entities = [
        {"entity_id": item["entity_id"], "kind": item["kind"], "label": item["label"]}
        for item in shown["sb_entity_refs"]
    ]
    providers = {item["entity_id"] for item in entities}
    journal = []
    for row in shown["sb_relation_journal"]:
        if row["body"]["from_id"] not in providers or row["body"]["to_id"] not in providers:
            raise ImportError_("NATIVE_ENDPOINT_INCOMPLETE")
        journal.append(_native_row(row))
    try:
        _entities(entities)
        native_relation_adapter.OntologyDataset.from_native_read(
            {"items": journal, "complete_snapshot": True}
        )
    except Exception as exc:
        code = getattr(exc, "code", None) or str(exc)
        raise ImportError_(str(code)) from exc
    return {"entities": entities, "relations": journal}


def _native_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        name: row[name]
        for name in (
            "object_id",
            "kind",
            "revision",
            "body",
            "scopes",
            "source_ids",
            "evidence",
            "recorded_at",
        )
    }


def visible(result: Mapping[str, Any]) -> dict[str, Any]:
    dataset = _copy_dataset(result["dataset"])
    withdrawn = set(result.get("withdrawn_source_ids", []))
    hidden_ids = {
        item_id
        for item_id, source_id in result.get("record_sources", {}).items()
        if source_id in withdrawn
    }
    hidden_versions = {
        item["id"] for item in dataset["source_versions"] if item["source_object_ref"] in withdrawn
    }
    dataset["source_objects"] = [
        item for item in dataset["source_objects"] if item["id"] not in withdrawn
    ]
    dataset["source_versions"] = [
        item for item in dataset["source_versions"] if item["id"] not in hidden_versions
    ]
    for key in DATASET_KEYS:
        if key in {"source_objects", "source_versions", "sb_entity_refs", "sb_relation_journal"}:
            continue
        dataset[key] = [
            item
            for item in dataset[key]
            if item.get("id") not in hidden_ids
            and item.get("source_version_ref") not in hidden_versions
            and item.get("source_object_ref") not in withdrawn
        ]
    record_sources = result.get("record_sources", {})
    kept = {
        (item.get("entity_id"), item.get("kind"))
        for item in result.get("entity_sources", [])
        if _entity_link_proven(dataset, record_sources, item, withdrawn)
    }
    dataset["sb_entity_refs"] = [
        item
        for item in dataset["sb_entity_refs"]
        if (item.get("entity_id"), item.get("kind")) in kept
    ]
    linked = {}
    for link in result.get("journal_sources", []):
        linked.setdefault((link.get("object_id"), link.get("revision")), set()).add(
            link.get("source_object_id")
        )
    owner_pins = {}
    for version in dataset["source_versions"]:
        identity = _pin_identity(version.get("sb_evidence_ref"))
        if identity is not None:
            owner_pins.setdefault(version.get("source_object_ref"), set()).add(identity)
    dataset["sb_relation_journal"] = [
        item
        for item in dataset["sb_relation_journal"]
        if type(item.get("evidence")) is list
        and len(item["evidence"]) == 1
        and any(
            owner not in withdrawn
            and _pin_identity(item["evidence"][0]) in owner_pins.get(owner, set())
            for owner in linked.get((item.get("object_id"), item.get("revision")), set())
        )
    ]
    return dataset


def query_view(result: Mapping[str, Any], allowed_source_ids: set[str]) -> dict[str, Any]:
    """Return the projected records and their provenance within an explicit local scope."""
    _validate_prior(result)
    source_ids = {row["id"] for row in result["dataset"]["source_objects"]}
    scoped = {
        **result,
        "withdrawn_source_ids": sorted(
            set(result["withdrawn_source_ids"]) | (source_ids - allowed_source_ids)
        ),
    }
    dataset = visible(scoped)
    fact_evidence = {
        row["id"]: _stable(row["id"], "Evidence", "pin")
        for class_name in FACT_FIELDS
        for row in dataset[CLASS_KEY[class_name]]
    }
    return {"dataset": dataset, "fact_evidence": fact_evidence}


def withdraw(result: Mapping[str, Any], source_id: str) -> dict[str, Any]:
    if source_id not in {item["id"] for item in result["dataset"]["source_objects"]} | set(
        result.get("withdrawn_source_ids", [])
    ):
        raise ImportError_("SOURCE_NOT_FOUND")
    return {
        **result,
        "dataset": _copy_dataset(result["dataset"]),
        "withdrawn_source_ids": sorted(set(result.get("withdrawn_source_ids", [])) | {source_id}),
    }


def _pin(package: Mapping[str, Any], digest: str) -> dict[str, Any] | None:
    if "evidence_pin" not in package and "policy_revision" not in package:
        return None
    raw = package.get("evidence_pin")
    if type(raw) is not dict or set(PIN_FIELDS) - set(raw):
        raise ImportError_("PIN_FIELD_MISSING")
    pin = {name: raw[name] for name in PIN_FIELDS}
    if (
        any(
            type(pin[name]) is not str or not pin[name] for name in PIN_FIELDS if name != "revision"
        )
        or type(pin["revision"]) is not int
        or isinstance(pin["revision"], bool)
        or pin["revision"] < 1
    ):
        raise ImportError_("PIN_FIELD_MISSING")
    if pin["raw_digest"] != digest:
        raise ImportError_("DIGEST_MISMATCH")
    if "policy_revision" in package and package["policy_revision"] != pin["policy_revision"]:
        raise ImportError_("PIN_CONFLICT")
    return pin


def _source(package: Mapping[str, Any]) -> dict[str, Any]:
    kind = package.get("source_object_kind")
    fields = ("source_system", "tenant_id", "repository_id", "native_id")
    values = {name: package.get(name) for name in fields}
    if any(type(value) is not str or not value for value in values.values()):
        raise ImportError_("SOURCE_IDENTITY_INVALID")
    identity = json.dumps([values[name] for name in fields], ensure_ascii=False)
    return _record(
        "SourceObject",
        _stable(identity, "SourceObject", "self"),
        str(values["native_id"]),
        package["observed_at"]
        if type(package.get("observed_at")) is str
        else "1970-01-01T00:00:00Z",
        **values,
        source_object_kind=kind,
    )


def _version(
    source: Mapping[str, Any],
    digest: str,
    package: Mapping[str, Any],
    pin: Mapping[str, Any] | None,
    source_json: Mapping[str, Any],
) -> dict[str, Any]:
    observed = package.get("observed_at")
    if type(observed) is not str or not observed:
        raise ImportError_("OBSERVED_AT_REQUIRED")
    modified_locator = package.get("source_modified_at_locator")
    modified = _at(source_json, modified_locator) if modified_locator is not None else None
    try:
        instant(observed)
        if modified_locator is not None:
            if type(modified) is not str:
                raise ValueError("OBSERVED_AT_INVALID")
            instant(modified)
    except ValueError as exc:
        raise ImportError_("OBSERVED_AT_INVALID") from exc
    version_key = (
        ["local", digest, observed]
        if pin is None
        else [pin["source_id"], pin["event_id"], pin["revision"]]
    )
    return _record(
        "SourceVersion",
        _stable(
            source["id"],
            "SourceVersion",
            json.dumps(version_key),
        ),
        digest,
        observed,
        source_object_ref=source["id"],
        content_hash=digest,
        hash_algorithm="sha256",
        hash_scope="source_bytes",
        sb_evidence_ref=None if pin is None else dict(pin),
        capture_event_id=None if pin is None else pin["event_id"],
        source_modified_at=modified,
        observed_at=observed,
        version_basis="unresolved" if pin is None else "capture_hash",
        source_role=package.get("source_role", "unknown"),
    )


def _facts(
    package: Mapping[str, Any],
    source_json: Mapping[str, Any],
    source_id: str,
    version_id: str,
) -> list[dict[str, Any]]:
    raw = package.get("facts", [])
    if type(raw) is not list:
        raise ImportError_("FACTS_INVALID")
    facts = []
    seen: set[str] = set()
    for item in raw:
        if type(item) is not dict:
            raise ImportError_("FACT_INVALID")
        class_name = item.get("class_name")
        local_key = item.get("local_key")
        fields = item.get("fields")
        locators = item.get("locators")
        if (
            type(class_name) is not str
            or class_name not in FACT_FIELDS
            or type(local_key) is not str
            or not local_key
            or type(fields) is not dict
            or type(locators) is not dict
        ):
            raise ImportError_("FACT_INVALID")
        if local_key in seen:
            raise ImportError_("LOCAL_KEY_CONFLICT")
        seen.add(local_key)
        preserved = set(FACT_FIELDS[str(class_name)])
        allowed = set(getattr(generated(), str(class_name)).model_fields)
        if set(fields) - allowed or set(fields) != preserved:
            raise ImportError_("FACT_FIELD_UNSUPPORTED")
        if set(locators) != preserved:
            raise ImportError_("LOCATOR_UNCHECKED")
        id_locator = item.get("native_entity_locator")
        kind_locator = item.get("native_kind_locator")
        if (id_locator is None) != (kind_locator is None):
            raise ImportError_("NATIVE_ENDPOINT_INCOMPLETE")
        for name in FACT_FIELDS[str(class_name)]:
            locator = locators[name]
            value = _at(source_json, locator)
            # Graph messages carry an Internet Message-ID instead of a kind field.
            if (
                class_name == "Message"
                and name == "message_kind"
                and locator == "$.internetMessageId"
                and type(value) is str
                and re.fullmatch(r"<[^<>\s]+@[^<>\s]+>", value)
                and isinstance(source_json.get("@odata.context"), str)
                and source_json["@odata.context"].startswith("https://graph.microsoft.com/")
            ):
                value = "email"
            if fields[name] != value:
                raise ImportError_("FACT_NOT_IN_SOURCE")
        native_id = _native_id(source_json, id_locator)
        native_kind = _native_kind(source_json, kind_locator)
        checked = {name: locators[name] for name in sorted(preserved)}
        extra = {"source_object_ref": source_id} if "source_object_ref" in allowed else {}
        facts.append(
            _record(
                str(class_name),
                _stable(version_id, str(class_name), local_key),
                fields["label"],
                package["observed_at"],
                identity_state="unresolved",
                local_key=local_key,
                locators=checked,
                native_entity_id=native_id,
                native_entity_kind=native_kind,
                native_entity_locator=id_locator,
                native_kind_locator=kind_locator,
                **extra,
                **{name: fields[name] for name in FACT_FIELDS[str(class_name)] if name != "label"},
            )
        )
    return facts


def _relations(
    package: Mapping[str, Any], facts: list[dict[str, Any]], pin: Mapping[str, Any] | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    raw = package.get("relations", [])
    if type(raw) is not list:
        raise ImportError_("RELATIONS_INVALID")
    by_key = {item["local_key"]: item for item in facts}
    journal = _journal(package)
    logical = []
    native = []
    entities = []
    entity_links = []
    seen_entities: dict[tuple[str, str], str] = {}
    for fact in facts:
        native_id = fact.get("native_entity_id")
        native_kind = fact.get("native_entity_kind")
        if type(native_id) is str and type(native_kind) is str:
            _require_native_entity(native_id, native_kind, str(fact["label"]))
            key = (native_id, native_kind)
            if key in seen_entities and seen_entities[key] != fact["label"]:
                raise ImportError_("NATIVE_ENTITY_CONFLICT")
            entity_links.append(
                {
                    "entity_id": native_id,
                    "kind": native_kind,
                    "label": fact["label"],
                    "fact_id": fact["id"],
                }
            )
            if key not in seen_entities:
                seen_entities[key] = str(fact["label"])
                entities.append(
                    {"entity_id": native_id, "kind": native_kind, "label": fact["label"]}
                )
    for item in raw:
        if type(item) is not dict:
            raise ImportError_("RELATION_INVALID")
        subject_key = item.get("subject_key")
        object_key = item.get("object_key")
        if type(subject_key) is not str or type(object_key) is not str:
            raise ImportError_("BROKEN_REFERENCE")
        subject = by_key.get(subject_key)
        obj = by_key.get(object_key)
        if subject is None or obj is None:
            raise ImportError_("BROKEN_REFERENCE")
        representation = item.get("representation")
        note = item.get("mapping_note")
        if representation == "existing_sb_journal":
            allowed_relation = {
                "subject_key",
                "object_key",
                "representation",
                "mapping_note",
                "relation_kind",
            }
        elif representation == "unmapped_business_intent":
            allowed_relation = {
                "subject_key",
                "object_key",
                "representation",
                "mapping_note",
                "logical_intent",
                "role",
            }
        else:
            allowed_relation = set()
        if set(item) - allowed_relation:
            raise ImportError_("RELATION_FIELD_UNSUPPORTED")
        if (
            representation not in ("existing_sb_journal", "unmapped_business_intent")
            or type(note) is not str
            or not note
        ):
            raise ImportError_("RELATION_FIELD_INVALID")
        if representation == "existing_sb_journal":
            if pin is None:
                raise ImportError_("NATIVE_PIN_REQUIRED")
            if (
                type(subject.get("native_entity_id")) is not str
                or type(subject.get("native_entity_kind")) is not str
                or type(obj.get("native_entity_id")) is not str
                or type(obj.get("native_entity_kind")) is not str
            ):
                raise ImportError_("NATIVE_ENDPOINT_INCOMPLETE")
            matched = [
                dict(row)
                for row in journal
                if row["body"]["from_id"] == subject.get("native_entity_id")
                and row["body"]["to_id"] == obj.get("native_entity_id")
                and row["body"]["relation_kind"] == item.get("relation_kind")
                and row["evidence"] == [dict(pin)]
            ]
            if not matched:
                raise ImportError_("NATIVE_JOURNAL_UNVERIFIED")
            native.extend(matched)
        else:
            intent = item.get("logical_intent")
            if type(intent) is not str or not intent:
                raise ImportError_("RELATION_INTENT_REQUIRED")
            evidence_id = _stable(subject["id"], "Evidence", "pin")
            role = item.get("role")
            logical.append(
                _record(
                    "QualifiedRelation",
                    _stable(
                        subject["id"], "QualifiedRelation", json.dumps([obj["id"], intent, role])
                    ),
                    note,
                    package["observed_at"],
                    subject_ref=subject["id"],
                    object_ref=obj["id"],
                    representation=representation,
                    mapping_note=note,
                    logical_intent=intent,
                    role=role,
                    evidence_refs=[evidence_id],
                    observed_at=package["observed_at"],
                    validity_state="unknown",
                    review_state="unresolved",
                )
            )
    return logical, native, entities, entity_links


def _journal(package: Mapping[str, Any]) -> list[dict[str, Any]]:
    response = package.get("native_read")
    if response is None:
        return []
    try:
        projected = native_relation_adapter.OntologyDataset.from_native_read(response).as_dict()[
            "sb_relation_journal"
        ]
    except Exception as exc:
        raise ImportError_("NATIVE_JOURNAL_UNVERIFIED") from exc
    if type(projected) is not list:
        raise ImportError_("NATIVE_JOURNAL_UNVERIFIED")
    rows = [_project("SBRelationJournalProjection", row) for row in projected]
    for row in rows:
        evidence_pins = row.get("evidence")
        if (
            type(evidence_pins) is not list
            or len(evidence_pins) != 1
            or _pin_identity(evidence_pins[0]) is None
        ):
            raise ImportError_("JOURNAL_PIN_UNSUPPORTED")
    return rows


def _evidence(
    fact: Mapping[str, Any], version_id: str, pin: Mapping[str, Any] | None
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "fields": {name: fact["locators"][name] for name in sorted(fact["locators"])}
    }
    if type(fact.get("native_entity_id")) is str and type(fact.get("native_entity_kind")) is str:
        document["native"] = {
            "entity_id": fact["native_entity_id"],
            "kind": fact["native_entity_kind"],
            "entity_id_locator": fact["native_entity_locator"],
            "kind_locator": fact["native_kind_locator"],
        }
    locator = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return {
        "id": _stable(fact["id"], "Evidence", "pin"),
        "class_name": "Evidence",
        "label": fact["local_key"],
        "record_state": "draft",
        "recorded_at": fact["recorded_at"],
        "access_review": "unverified",
        "source_version_ref": version_id,
        "locator": locator,
        "evidence_kind": "source_locator",
        "evidence_state": "source_checked",
        "sb_evidence_ref": None if pin is None else dict(pin),
    }


def _locator_native(locator: object) -> tuple[str, str] | None:
    if type(locator) is not str:
        raise ImportError_("LOCATOR_ENCODING_INVALID")
    try:
        document = json.loads(locator)
    except json.JSONDecodeError as exc:
        raise ImportError_("LOCATOR_ENCODING_INVALID") from exc
    if (
        type(document) is not dict
        or type(document.get("fields")) is not dict
        or set(document) - {"fields", "native"}
    ):
        raise ImportError_("LOCATOR_ENCODING_INVALID")
    native = document.get("native")
    if native is None:
        return None
    if (
        type(native) is not dict
        or set(native) != {"entity_id", "kind", "entity_id_locator", "kind_locator"}
        or any(type(value) is not str for value in native.values())
    ):
        raise ImportError_("LOCATOR_ENCODING_INVALID")
    return native["entity_id"], native["kind"]


def _require_native_entity(entity_id: str, kind: str, label: str) -> None:
    try:
        _entities([{"entity_id": entity_id, "kind": kind, "label": label}])
    except ImportError_:
        raise
    except Exception as exc:
        code = getattr(exc, "code", None) or str(exc)
        raise ImportError_(str(code)) from exc


def _entity_link_proven(
    dataset: Mapping[str, Any],
    record_sources: Mapping[str, Any],
    item: Mapping[str, Any],
    withdrawn: set[object],
) -> bool:
    fact_id = item.get("fact_id")
    if type(fact_id) is not str:
        return False
    owner = record_sources.get(fact_id)
    if owner != item.get("source_object_id") or owner in withdrawn:
        return False
    evidence_id = _stable(fact_id, "Evidence", "pin")
    matched = next((row for row in dataset["evidence"] if row.get("id") == evidence_id), None)
    if matched is None or record_sources.get(evidence_id) != owner:
        return False
    return _locator_native(matched.get("locator")) == (item.get("entity_id"), item.get("kind"))


def _at(payload: Mapping[str, Any], path: object) -> object:
    if type(path) is not str or not path.startswith("$."):
        raise ImportError_("FACT_NOT_IN_SOURCE")
    current: object = payload
    for part in path[2:].split("."):
        if type(current) is not dict or part not in current:
            raise ImportError_("FACT_NOT_IN_SOURCE")
        current = current[part]
    return current


def _merge_key(key: str, item: Mapping[str, Any]) -> str:
    if key == "sb_relation_journal":
        return f"{item['object_id']}:{item['revision']}"
    if key == "sb_entity_refs":
        return f"{item['entity_id']}|{item['kind']}"
    return str(item["id"])


def _merge(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    for key in DATASET_KEYS:
        current = {_merge_key(key, item): item for item in base[key]}
        for item in incoming[key]:
            item_id = _merge_key(key, item)
            prior = current.get(item_id)
            if prior is None:
                current[item_id] = item
            elif prior != item:
                raise ImportError_("DUPLICATE_CONFLICT")
        base[key] = [current[item_id] for item_id in sorted(current)]
    return base


def _omissions(dataset: Mapping[str, Any]) -> list[str]:
    present = {name for name, key in CLASS_KEY.items() if dataset[key]}
    return [name for name in CLASS_KEY if name not in present]


def _empty() -> dict[str, Any]:
    return {key: [] for key in DATASET_KEYS}


def _copy_dataset(dataset: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(dataset))


def _stable(source_key: str, class_name: str, local_key: str) -> str:
    return hashlib.sha256(
        json.dumps([source_key, class_name, local_key], ensure_ascii=False).encode()
    ).hexdigest()[:32]
