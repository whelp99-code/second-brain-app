"""Non-operational projection of one authorized native relation read.

This is not a database importer and does not open a ledger. Callers must pass
the response already produced by the permission and currency checks in
``sb.life_http.read_endpoint`` for ``/api/life/v1/relations``.
The existing relation reader returns at most 1000 rows and does not report a
total count or truncation flag. A response that reaches that count is held
even when ``complete_snapshot`` is true.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import NoReturn

ENVELOPE_KEYS = frozenset(
    {
        "object_id",
        "kind",
        "revision",
        "body",
        "scopes",
        "source_ids",
        "evidence",
        "recorded_at",
    }
)
BODY_REQUIRED = frozenset({"from_id", "to_id", "relation_kind", "evidence_level", "state"})
BODY_OPTIONAL = frozenset({"valid_from", "valid_until"})
EVIDENCE_KEYS = frozenset({"event_id", "revision", "raw_digest", "source_id", "policy_revision"})
_HEX = frozenset("0123456789abcdef")
# Existing relation list uses limit=1000 and returns no remainder count.
NATIVE_RELATION_LIST_LIMIT = 1000


class AdapterError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class OntologyDataset:
    """Container that holds native relation projections and nothing else."""

    def __init__(self, projections: tuple[dict[str, object], ...]) -> None:
        self.sb_relation_journal = projections

    def as_dict(self) -> dict[str, object]:
        return {"sb_relation_journal": [dict(item) for item in self.sb_relation_journal]}

    @classmethod
    def from_authorized_reads(cls, *reads: Mapping[str, object]) -> OntologyDataset:
        if len(reads) != 1:
            _fail("SOURCE_SCOPE_MERGE_REFUSED")
        return cls.from_native_read(reads[0])

    @classmethod
    def from_native_read(cls, response: object) -> OntologyDataset:
        if not isinstance(response, Mapping) or _database_shape(response):
            _fail("UNAUTHORIZED_SHAPE")
        if set(response) != {"items", "complete_snapshot"}:
            _fail("NATIVE_READ_INVALID")
        if response["complete_snapshot"] is not True:
            _fail("NATIVE_READ_INCOMPLETE")
        items = response["items"]
        if type(items) is not list:
            _fail("NATIVE_READ_INVALID")
        if len(items) >= NATIVE_RELATION_LIST_LIMIT:
            _fail("NATIVE_READ_LIMIT_HOLD")
        projections = tuple(_projection(item) for item in items)
        if projections:
            scopes = projections[0]["scopes"]
            sources = projections[0]["source_ids"]
            if any(row["scopes"] != scopes or row["source_ids"] != sources for row in projections):
                _fail("SOURCE_SCOPE_BOUNDARY")
        return cls(projections)


def _database_shape(response: Mapping[str, object]) -> bool:
    if set(response) & {"tables", "life_workflow_objects", "body_json", "refs_json", "ledger_db"}:
        return True
    items = response.get("items")
    if type(items) is not list:
        return False
    return any(type(row) is dict and bool(set(row) & {"body_json", "refs_json"}) for row in items)


def _projection(item: object) -> dict[str, object]:
    if type(item) is not dict:
        _fail("RELATION_FIELD_INVALID")
    if "logical_intent" in item:
        _fail("LOGICAL_INTENT_REJECTED")
    if not ENVELOPE_KEYS <= set(item):
        _fail("RELATION_FIELD_MISSING")
    if set(item) != ENVELOPE_KEYS:
        _fail("RELATION_FIELD_INVALID")
    if item["kind"] != "relation":
        _fail("RELATION_FIELD_INVALID")
    return {
        "object_id": _text(item["object_id"]),
        "kind": "relation",
        "revision": _revision(item["revision"]),
        "body": _body(item["body"]),
        "scopes": _names(item["scopes"]),
        "source_ids": _names(item["source_ids"]),
        "evidence": _evidence(item["evidence"]),
        "recorded_at": _require_instant(item["recorded_at"]),
    }


def _body(value: object) -> dict[str, object]:
    if type(value) is not dict:
        _fail("RELATION_FIELD_INVALID")
    if "logical_intent" in value:
        _fail("LOGICAL_INTENT_REJECTED")
    if not BODY_REQUIRED <= set(value):
        _fail("RELATION_FIELD_MISSING")
    if not set(value) <= BODY_REQUIRED | BODY_OPTIONAL:
        _fail("RELATION_FIELD_INVALID")
    kind = _relation_kind(value["relation_kind"])
    level, state = _level_state(value["evidence_level"], value["state"])
    body: dict[str, object] = {
        "from_id": _text(value["from_id"]),
        "to_id": _text(value["to_id"]),
        "relation_kind": kind,
        "evidence_level": level,
        "state": state,
    }
    for key in ("valid_from", "valid_until"):
        if key in value:
            body[key] = _optional_instant(value[key])
    start = body.get("valid_from")
    end = body.get("valid_until")
    if type(start) is str and type(end) is str and _parsed_instant(start) >= _parsed_instant(end):
        _fail("RELATION_FIELD_INVALID")
    return body


_EXPECTED_KINDS = frozenset(
    {
        "participated_in",
        "works_on",
        "located_at",
        "supports",
        "contradicts",
        "supersedes",
    }
)
_LEVEL_STATE = {"user_asserted": "asserted", "inferred": "candidate"}


def _relation_kind(value: object) -> str:
    kind = _text(value)
    from sb.life_contracts import RELATION_KINDS

    if RELATION_KINDS != _EXPECTED_KINDS or kind not in RELATION_KINDS:
        _fail("RELATION_FIELD_INVALID")
    return kind


def _level_state(level: object, state: object) -> tuple[str, str]:
    if type(level) is not str or type(state) is not str or _LEVEL_STATE.get(level) != state:
        _fail("RELATION_FIELD_INVALID")
    return level, state


def _optional_instant(value: object) -> str | None:
    if value is None:
        return None
    return _require_instant(value)


def _require_instant(value: object) -> str:
    if type(value) is not str:
        _fail("RELATION_FIELD_INVALID")
    _ = _parsed_instant(value)
    return value


def _parsed_instant(value: str) -> datetime:
    from sb.life_contracts import LifeInputError
    from sb.life_values import instant

    try:
        return instant(value)
    except LifeInputError as exc:
        raise AdapterError("RELATION_FIELD_INVALID") from exc


def _evidence(value: object) -> list[dict[str, object]]:
    if type(value) is not list or not value:
        _fail("RELATION_FIELD_INVALID")
    refs: list[dict[str, object]] = []
    for item in value:
        if type(item) is not dict:
            _fail("RELATION_FIELD_INVALID")
        if "logical_intent" in item:
            _fail("LOGICAL_INTENT_REJECTED")
        if not EVIDENCE_KEYS <= set(item):
            _fail("RELATION_FIELD_MISSING")
        if set(item) != EVIDENCE_KEYS:
            _fail("RELATION_FIELD_INVALID")
        digest = item["raw_digest"]
        if type(digest) is not str or len(digest) != 64 or any(char not in _HEX for char in digest):
            _fail("RELATION_FIELD_INVALID")
        refs.append(
            {
                "event_id": _text(item["event_id"]),
                "revision": _revision(item["revision"]),
                "raw_digest": digest,
                "source_id": _text(item["source_id"]),
                "policy_revision": _text(item["policy_revision"]),
            }
        )
    return refs


def _names(value: object) -> list[str]:
    if type(value) is not list or not value:
        _fail("RELATION_FIELD_INVALID")
    return [_text(item) for item in value]


def _text(value: object) -> str:
    if type(value) is not str or not value:
        _fail("RELATION_FIELD_INVALID")
    return value


def _revision(value: object) -> int:
    if type(value) is not int or isinstance(value, bool) or value < 1:
        _fail("RELATION_FIELD_INVALID")
    return value


def _fail(code: str) -> NoReturn:
    raise AdapterError(code)
