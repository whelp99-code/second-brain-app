import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

import pytest

from sb.life_values import _entities
from scripts.ontology_pilot.importer import (
    ImportError_,
    import_package,
    native_input,
    query_view,
    validate_dataset,
    visible,
    withdraw,
)
from scripts.ontology_pilot.native_relation_adapter import OntologyDataset


def pin_for(raw: str, source: str = "source-1") -> dict[str, Any]:
    return {
        "event_id": "evt-1",
        "revision": 1,
        "raw_digest": hashlib.sha256(raw.encode()).hexdigest(),
        "source_id": source,
        "policy_revision": "policy-1",
    }


def package(
    raw: str, facts=None, relations=None, source="source-1", native="native-a", **overrides
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "source_system": "synthetic",
        "tenant_id": "tenant-test",
        "repository_id": "repo-test",
        "native_id": native,
        "source_object_kind": "graph_snapshot",
        "observed_at": "2026-11-07T00:00:00Z",
        "bytes": raw,
        "bytes_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "evidence_pin": pin_for(raw, source),
        "facts": facts or [],
        "relations": relations or [],
    }
    body.update(overrides)
    return body


def facts() -> list[dict[str, Any]]:
    return [
        {
            "class_name": "Actor",
            "local_key": "a",
            "native_entity_locator": "$.actor.id",
            "native_kind_locator": "$.actor.kind",
            "fields": {"label": "synthetic-actor", "actor_kind": "human"},
            "locators": {"label": "$.actor.label", "actor_kind": "$.actor.actor_kind"},
        },
        {
            "class_name": "Project",
            "local_key": "p",
            "native_entity_locator": "$.project.id",
            "native_kind_locator": "$.project.kind",
            "fields": {"label": "synthetic-project", "project_kind": "delivery"},
            "locators": {"label": "$.project.label", "project_kind": "$.project.project_kind"},
        },
    ]


def raw():
    return json.dumps(
        {
            "actor": {
                "label": "synthetic-actor",
                "actor_kind": "human",
                "id": "person-1",
                "kind": "person",
            },
            "project": {
                "label": "synthetic-project",
                "project_kind": "delivery",
                "id": "project-1",
                "kind": "project",
            },
        },
        separators=(",", ":"),
    )


def journal(source: str, kind: str = "works_on") -> dict[str, Any]:
    return {
        "items": [
            {
                "object_id": f"journal-{source}",
                "kind": "relation",
                "revision": 1,
                "body": {
                    "from_id": "person-1",
                    "to_id": "project-1",
                    "relation_kind": kind,
                    "evidence_level": "user_asserted",
                    "state": "asserted",
                },
                "scopes": ["scope-1"],
                "source_ids": [source],
                "evidence": [pin_for(raw(), source)],
                "recorded_at": "2026-11-07T00:00:00Z",
            }
        ],
        "complete_snapshot": True,
    }


class R5(unittest.TestCase):
    def test_native_round_trip_uses_adapter_and_entity_ref(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        loaded = import_package(
            package(raw(), facts(), [relation], native_read=journal("source-1"))
        )
        emitted = native_input(loaded)
        self.assertEqual(
            set(emitted["relations"][0]),
            {
                "object_id",
                "kind",
                "revision",
                "body",
                "scopes",
                "source_ids",
                "evidence",
                "recorded_at",
            },
        )
        self.assertNotIn("id", loaded["dataset"]["sb_relation_journal"][0])
        self.assertEqual(
            emitted["entities"],
            [
                {"entity_id": "person-1", "kind": "person", "label": "synthetic-actor"},
                {"entity_id": "project-1", "kind": "project", "label": "synthetic-project"},
            ],
        )
        self.assertEqual(len(_entities(emitted["entities"])), 2)
        self.assertEqual(
            len(
                OntologyDataset.from_native_read(
                    {"items": emitted["relations"], "complete_snapshot": True}
                ).sb_relation_journal
            ),
            1,
        )

    def test_withdrawn_source_relation_does_not_return_with_same_endpoint(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        first = import_package(package(raw(), facts(), [relation], native_read=journal("source-1")))
        hidden = withdraw(first, first["dataset"]["source_objects"][0]["id"])
        self.assertEqual(visible(hidden)["sb_relation_journal"], [])
        self.assertEqual(visible(hidden)["actors"], [])
        other = package(
            raw(),
            facts(),
            [relation],
            source="source-2",
            native="native-b",
            native_read=journal("source-2"),
        )
        merged = import_package(other, hidden)
        emitted = native_input(merged)
        self.assertEqual(
            {row["evidence"][0]["source_id"] for row in emitted["relations"]}, {"source-2"}
        )

    def test_generated_model_is_the_structural_gate(self):
        loaded = import_package(package(raw(), facts()))
        self.assertEqual(loaded["generated_version"], "0.2.0-draft")
        self.assertEqual(loaded["dataset"]["actors"][0]["record_state"], "draft")
        self.assertEqual(loaded["dataset"]["actors"][0]["access_review"], "unverified")
        self.assertNotIn("business_meaning", loaded["dataset"]["actors"][0])
        bad = json.loads(json.dumps(loaded["dataset"]))
        bad["actors"][0]["record_state"] = "active"
        with self.assertRaises(ImportError_) as caught:
            validate_dataset(bad)
        self.assertEqual(caught.exception.code, "SCHEMA_MODEL_INVALID")
        relations = [
            {
                "subject_key": "a",
                "object_key": "p",
                "representation": "unmapped_business_intent",
                "logical_intent": "organization_operates_site",
                "mapping_note": "same",
            },
            {
                "subject_key": "a",
                "object_key": "p",
                "representation": "unmapped_business_intent",
                "logical_intent": "organization_owns_asset",
                "mapping_note": "same",
            },
        ]
        result = import_package(package(raw(), facts(), relations))
        self.assertEqual(
            {item["logical_intent"] for item in result["dataset"]["relations"]},
            {"organization_operates_site", "organization_owns_asset"},
        )
        self.assertEqual(result["dataset"]["relations"][0]["validity_state"], "unknown")

    def test_prior_rejections_remain(self):
        with self.assertRaises(ImportError_) as missing:
            import_package(
                package(
                    "{}",
                    facts(),
                    bytes_sha256=hashlib.sha256(b"{}").hexdigest(),
                    evidence_pin=pin_for("{}"),
                )
            )
        self.assertEqual(missing.exception.code, "FACT_NOT_IN_SOURCE")
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        with self.assertRaises(ImportError_) as wrong:
            import_package(
                package(raw(), facts(), [relation], native_read=journal("source-1", "supports"))
            )
        self.assertEqual(wrong.exception.code, "NATIVE_JOURNAL_UNVERIFIED")

    def test_unchecked_locator_is_rejected(self):
        extra = facts()
        extra[0]["locators"] = {"unused": "$.MISSING", **extra[0]["locators"]}
        with self.assertRaises(ImportError_) as caught:
            import_package(package(raw(), extra))
        self.assertEqual(caught.exception.code, "LOCATOR_UNCHECKED")

    def test_shared_pin_withdraw_keeps_other_source_journal(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        first = import_package(
            package(raw(), facts(), [relation], native="native-a", native_read=journal("source-1"))
        )
        other = journal("source-1")
        other["items"][0]["object_id"] = "journal-b"
        second = import_package(
            package(raw(), facts(), [relation], native="native-b", native_read=other), first
        )
        hidden = withdraw(second, first["dataset"]["source_objects"][0]["id"])
        shown = visible(hidden)
        self.assertEqual(len(shown["source_objects"]), 1)
        self.assertEqual(len(shown["sb_relation_journal"]), 1)
        self.assertEqual(shown["sb_relation_journal"][0]["object_id"], "journal-b")

    def test_broken_prior_reference_is_rejected(self):
        loaded = import_package(package(raw(), facts()))
        broken = json.loads(json.dumps(loaded))
        broken["dataset"]["evidence"][0]["source_version_ref"] = "MISSING"
        with self.assertRaises(ImportError_) as caught:
            import_package(package(raw(), facts()), broken)
        self.assertEqual(caught.exception.code, "BROKEN_REFERENCE")

    def test_quote_and_message_required_fields_load(self):
        body = {
            "quote": {
                "label": "q",
                "quote_direction": "customer_offer",
                "quote_state": "draft",
                "validity_state": "unknown",
            },
            "message": {"label": "m", "message_kind": "email"},
        }
        text = json.dumps(body, separators=(",", ":"))
        rows = [
            {
                "class_name": "Quote",
                "local_key": "q",
                "fields": body["quote"],
                "locators": {name: f"$.quote.{name}" for name in body["quote"]},
            },
            {
                "class_name": "Message",
                "local_key": "m",
                "fields": body["message"],
                "locators": {name: f"$.message.{name}" for name in body["message"]},
            },
        ]
        loaded = import_package(package(text, rows))
        self.assertEqual(loaded["dataset"]["quotes"][0]["validity_state"], "unknown")
        self.assertEqual(
            loaded["dataset"]["messages"][0]["source_object_ref"],
            loaded["dataset"]["source_objects"][0]["id"],
        )

    def test_reimport_does_not_accumulate_or_depend_on_locator_order(self):
        loaded = import_package(package(raw(), facts()))
        again = import_package(package(raw(), facts()), loaded)
        self.assertEqual(len(again["entity_sources"]), len(loaded["entity_sources"]))
        flipped = facts()
        flipped[0]["locators"] = dict(reversed(list(flipped[0]["locators"].items())))
        repeated = import_package(package(raw(), flipped), loaded)
        self.assertEqual(
            repeated["dataset"]["evidence"][0]["locator"],
            loaded["dataset"]["evidence"][0]["locator"],
        )

    def test_unstored_meaning_and_distinct_roles(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "unmapped_business_intent",
            "logical_intent": "organization_operates_site",
            "business_meaning": "dropped",
            "mapping_note": "same",
        }
        with self.assertRaises(ImportError_) as caught:
            import_package(package(raw(), facts(), [relation]))
        self.assertEqual(caught.exception.code, "RELATION_FIELD_UNSUPPORTED")
        roles = [
            {
                "subject_key": "a",
                "object_key": "p",
                "representation": "unmapped_business_intent",
                "logical_intent": "organization_operates_site",
                "role": "owner",
                "mapping_note": "same",
            },
            {
                "subject_key": "a",
                "object_key": "p",
                "representation": "unmapped_business_intent",
                "logical_intent": "organization_operates_site",
                "role": "operator",
                "mapping_note": "same",
            },
        ]
        loaded = import_package(package(raw(), facts(), roles))
        self.assertEqual(
            {item["role"] for item in loaded["dataset"]["relations"]}, {"owner", "operator"}
        )

    def test_prior_without_journal_linkage_is_rejected(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        first = import_package(package(raw(), facts(), [relation], native_read=journal("source-1")))
        hidden = withdraw(first, first["dataset"]["source_objects"][0]["id"])
        unsupported = json.loads(json.dumps(hidden))
        unsupported.pop("journal_sources")
        with self.assertRaises(ImportError_) as missing:
            import_package(
                package(
                    raw(), facts(), [relation], native="native-b", native_read=journal("source-1")
                ),
                unsupported,
            )
        self.assertEqual(missing.exception.code, "PRIOR_SHAPE_UNSUPPORTED")
        broken = json.loads(json.dumps(hidden))
        broken["journal_sources"][0]["source_object_id"] = "MISSING"
        with self.assertRaises(ImportError_) as owner:
            import_package(
                package(
                    raw(), facts(), [relation], native="native-b", native_read=journal("source-1")
                ),
                broken,
            )
        self.assertEqual(owner.exception.code, "PRIOR_LINKAGE_INVALID")
        self.assertEqual(visible(hidden)["sb_relation_journal"], [])

    def test_prior_digest_and_duplicate_identity_are_rejected(self):
        loaded = import_package(package(raw(), facts()))
        digest = json.loads(json.dumps(loaded))
        digest["dataset"]["evidence"][0]["sb_evidence_ref"]["raw_digest"] = "0" * 64
        with self.assertRaises(ImportError_) as mismatched:
            import_package(package(raw(), facts()), digest)
        self.assertEqual(mismatched.exception.code, "DIGEST_MISMATCH")
        duplicate = json.loads(json.dumps(loaded))
        extra = json.loads(json.dumps(duplicate["dataset"]["actors"][0]))
        extra["label"] = "other-label"
        duplicate["dataset"]["actors"].append(extra)
        with self.assertRaises(ImportError_) as conflict:
            import_package(package(raw(), facts()), duplicate)
        self.assertEqual(conflict.exception.code, "DUPLICATE_CONFLICT")

    def test_unpreserved_fields_are_rejected_by_representation(self):
        body = {
            "label": "q",
            "quote_direction": "customer_offer",
            "quote_state": "draft",
            "validity_state": "unknown",
            "version_label": "r2",
            "scope_description": "held",
        }
        text = json.dumps({"quote": body}, separators=(",", ":"))
        row = {
            "class_name": "Quote",
            "local_key": "q",
            "fields": body,
            "locators": {name: f"$.quote.{name}" for name in body},
        }
        with self.assertRaises(ImportError_) as extra:
            import_package(package(text, [row]))
        self.assertEqual(extra.exception.code, "FACT_FIELD_UNSUPPORTED")
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "role": "owner",
            "logical_intent": "organization_owns_asset",
            "mapping_note": "verified",
        }
        with self.assertRaises(ImportError_) as native:
            import_package(package(raw(), facts(), [relation], native_read=journal("source-1")))
        self.assertEqual(native.exception.code, "RELATION_FIELD_UNSUPPORTED")

    def test_missing_native_kind_is_not_silently_dropped(self):
        rows = facts()
        rows[0].pop("native_kind_locator")
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        with self.assertRaises(ImportError_) as caught:
            import_package(package(raw(), rows, [relation], native_read=journal("source-1")))
        self.assertEqual(caught.exception.code, "NATIVE_ENDPOINT_INCOMPLETE")
        loaded = import_package(
            package(raw(), facts(), [relation], native_read=journal("source-1"))
        )
        tampered = json.loads(json.dumps(loaded))
        tampered["dataset"]["sb_entity_refs"] = []
        tampered["entity_sources"] = []
        with self.assertRaises(ImportError_) as output:
            native_input(tampered)
        self.assertEqual(output.exception.code, "NATIVE_ENDPOINT_INCOMPLETE")

    def test_missing_or_wrong_source_link_is_rejected(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        first = import_package(package(raw(), facts(), [relation], native_read=journal("source-1")))
        missing = json.loads(json.dumps(first))
        del missing["record_sources"][missing["dataset"]["actors"][0]["id"]]
        with self.assertRaises(ImportError_) as caught:
            import_package(
                package(
                    raw(), facts(), [relation], native="native-b", native_read=journal("source-1")
                ),
                missing,
            )
        self.assertEqual(caught.exception.code, "PRIOR_LINKAGE_INVALID")
        pin_b = pin_for(raw(), "source-2")
        pin_b["event_id"] = "evt-2"
        other = journal("source-2")
        other["items"][0]["object_id"] = "journal-b"
        other["items"][0]["evidence"] = [pin_b]
        second = import_package(
            package(
                raw(),
                facts(),
                [relation],
                source="source-2",
                native="native-b",
                evidence_pin=pin_b,
                native_read=other,
            ),
            first,
        )
        source_a = first["dataset"]["source_objects"][0]["id"]
        source_b = next(
            item["id"] for item in second["dataset"]["source_objects"] if item["id"] != source_a
        )
        crossed = json.loads(json.dumps(second))
        for link in crossed["journal_sources"]:
            if link["object_id"] == "journal-source-1":
                link["source_object_id"] = source_b
        with self.assertRaises(ImportError_) as wrong:
            import_package(
                package(
                    raw(), facts(), [relation], native="native-c", native_read=journal("source-1")
                ),
                crossed,
            )
        self.assertEqual(wrong.exception.code, "PRIOR_LINKAGE_INVALID")
        hidden = withdraw(crossed, source_a)
        shown = native_input(hidden)
        self.assertEqual({row["object_id"] for row in shown["relations"]}, {"journal-b"})

    def test_pin_fields_must_match(self):
        loaded = import_package(package(raw(), facts()))
        changes = {
            "event_id": "evt-other",
            "revision": 9,
            "source_id": "source-other",
            "policy_revision": "policy-other",
        }
        for name, value in changes.items():
            broken = json.loads(json.dumps(loaded))
            broken["dataset"]["evidence"][0]["sb_evidence_ref"][name] = value
            with self.assertRaises(ImportError_) as caught:
                import_package(package(raw(), facts()), broken)
            self.assertEqual(caught.exception.code, "PIN_CONFLICT")
        version = json.loads(json.dumps(loaded))
        version["dataset"]["source_versions"][0]["sb_evidence_ref"]["policy_revision"] = (
            "policy-other"
        )
        with self.assertRaises(ImportError_) as caught:
            import_package(package(raw(), facts()), version)
        self.assertEqual(caught.exception.code, "PIN_CONFLICT")

    def test_native_entity_label_conflict_is_rejected(self):
        body = {
            "actor": {
                "label": "synthetic-actor",
                "actor_kind": "human",
                "id": "person-1",
                "kind": "person",
            },
            "actor2": {
                "label": "other-actor",
                "actor_kind": "human",
                "id": "person-1",
                "kind": "person",
            },
            "project": {
                "label": "synthetic-project",
                "project_kind": "delivery",
                "id": "project-1",
                "kind": "project",
            },
        }
        text = json.dumps(body, separators=(",", ":"))
        rows = facts() + [
            {
                "class_name": "Actor",
                "local_key": "a2",
                "native_entity_locator": "$.actor2.id",
                "native_kind_locator": "$.actor2.kind",
                "fields": {"label": "other-actor", "actor_kind": "human"},
                "locators": {"label": "$.actor2.label", "actor_kind": "$.actor2.actor_kind"},
            }
        ]
        with self.assertRaises(ImportError_) as caught:
            import_package(package(text, rows))
        self.assertEqual(caught.exception.code, "NATIVE_ENTITY_CONFLICT")
        with self.assertRaises(ImportError_) as reversed_rows:
            import_package(package(text, list(reversed(rows))))
        self.assertEqual(reversed_rows.exception.code, "NATIVE_ENTITY_CONFLICT")

    def test_entity_owner_must_match_fact_source(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        first = import_package(package(raw(), facts(), [relation], native_read=journal("source-1")))
        empty = "{}"
        pin_b = pin_for(empty, "source-2")
        pin_b["event_id"] = "evt-2"
        second = import_package(
            package(empty, [], source="source-2", native="native-b", evidence_pin=pin_b), first
        )
        source_b = next(
            item["id"]
            for item in second["dataset"]["source_objects"]
            if item["id"] != first["dataset"]["source_objects"][0]["id"]
        )
        moved = json.loads(json.dumps(second))
        for row in moved["entity_sources"]:
            row["source_object_id"] = source_b
        with self.assertRaises(ImportError_) as caught:
            import_package(
                package(empty, [], source="source-2", native="native-b", evidence_pin=pin_b), moved
            )
        self.assertEqual(caught.exception.code, "PRIOR_LINKAGE_INVALID")
        hidden = withdraw(moved, first["dataset"]["source_objects"][0]["id"])
        shown = native_input(hidden)
        self.assertEqual(shown["entities"], [])
        self.assertEqual(visible(hidden)["actors"], [])

    def test_every_journal_pin_must_match_one_owner(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        loaded = import_package(
            package(raw(), facts(), [relation], native_read=journal("source-1"))
        )
        extra = json.loads(json.dumps(loaded))
        extra["dataset"]["sb_relation_journal"][0]["evidence"].append(
            {
                "event_id": "unregistered-event",
                "revision": 1,
                "raw_digest": "0" * 64,
                "source_id": "source-x",
                "policy_revision": "policy-x",
            }
        )
        with self.assertRaises(ImportError_) as prior:
            import_package(
                package(
                    raw(), facts(), [relation], native="native-b", native_read=journal("source-1")
                ),
                extra,
            )
        self.assertEqual(prior.exception.code, "JOURNAL_PIN_UNSUPPORTED")
        with self.assertRaises(ImportError_) as output:
            native_input(extra)
        self.assertEqual(output.exception.code, "JOURNAL_PIN_UNSUPPORTED")
        multi = journal("source-1")
        multi["items"][0]["evidence"].append(
            {
                "event_id": "unregistered-event",
                "revision": 1,
                "raw_digest": "0" * 64,
                "source_id": "source-x",
                "policy_revision": "policy-x",
            }
        )
        with self.assertRaises(ImportError_) as fresh:
            import_package(package(raw(), facts(), [relation], native_read=multi))
        self.assertEqual(fresh.exception.code, "JOURNAL_PIN_UNSUPPORTED")

    def test_same_label_fact_cannot_prove_another_native_id(self):
        relation = {
            "subject_key": "a",
            "object_key": "p",
            "representation": "existing_sb_journal",
            "relation_kind": "works_on",
            "mapping_note": "verified",
        }
        first = import_package(package(raw(), facts(), [relation], native_read=journal("source-1")))
        unlabeled = facts()
        for row in unlabeled:
            row.pop("native_entity_locator", None)
            row.pop("native_kind_locator", None)
        pin_b = pin_for(raw(), "source-2")
        pin_b["event_id"] = "evt-2"
        second = import_package(
            package(raw(), unlabeled, source="source-2", native="native-b", evidence_pin=pin_b),
            first,
        )
        source_a = first["dataset"]["source_objects"][0]["id"]
        source_b = next(
            item["id"] for item in second["dataset"]["source_objects"] if item["id"] != source_a
        )
        moved = json.loads(json.dumps(second))
        facts_b = {
            "Actor": next(
                item["id"]
                for item in moved["dataset"]["actors"]
                if moved["record_sources"][item["id"]] == source_b
            ),
            "Project": next(
                item["id"]
                for item in moved["dataset"]["projects"]
                if moved["record_sources"][item["id"]] == source_b
            ),
        }
        for row in moved["entity_sources"]:
            if row["source_object_id"] == source_a:
                row["source_object_id"] = source_b
                row["fact_id"] = facts_b["Actor" if row["kind"] == "person" else "Project"]
        with self.assertRaises(ImportError_) as caught:
            import_package(
                package(raw(), unlabeled, source="source-2", native="native-b", evidence_pin=pin_b),
                moved,
            )
        self.assertEqual(caught.exception.code, "PRIOR_LINKAGE_INVALID")
        self.assertEqual(native_input(withdraw(moved, source_a))["entities"], [])
        other = {
            "actor": {
                "label": "synthetic-actor",
                "actor_kind": "human",
                "id": "person-2",
                "kind": "person",
            },
            "project": {
                "label": "synthetic-project",
                "project_kind": "delivery",
                "id": "project-2",
                "kind": "project",
            },
        }
        text = json.dumps(other, separators=(",", ":"))
        rows = [
            {
                "class_name": "Actor",
                "local_key": "a",
                "native_entity_locator": "$.actor.id",
                "native_kind_locator": "$.actor.kind",
                "fields": {"label": "synthetic-actor", "actor_kind": "human"},
                "locators": {"label": "$.actor.label", "actor_kind": "$.actor.actor_kind"},
            },
            {
                "class_name": "Project",
                "local_key": "p",
                "native_entity_locator": "$.project.id",
                "native_kind_locator": "$.project.kind",
                "fields": {"label": "synthetic-project", "project_kind": "delivery"},
                "locators": {"label": "$.project.label", "project_kind": "$.project.project_kind"},
            },
        ]
        pin_c = pin_for(text, "source-3")
        pin_c["event_id"] = "evt-3"
        third = import_package(
            package(text, rows, source="source-3", native="native-c", evidence_pin=pin_c), first
        )
        source_c = next(
            item["id"] for item in third["dataset"]["source_objects"] if item["id"] != source_a
        )
        crossed = json.loads(json.dumps(third))
        facts_c = {
            "Actor": next(
                item["id"]
                for item in crossed["dataset"]["actors"]
                if crossed["record_sources"][item["id"]] == source_c
            ),
            "Project": next(
                item["id"]
                for item in crossed["dataset"]["projects"]
                if crossed["record_sources"][item["id"]] == source_c
            ),
        }
        for row in crossed["entity_sources"]:
            if row["source_object_id"] == source_a:
                row["source_object_id"] = source_c
                row["fact_id"] = facts_c["Actor" if row["kind"] == "person" else "Project"]
        with self.assertRaises(ImportError_) as wrong:
            import_package(
                package(text, rows, source="source-3", native="native-c", evidence_pin=pin_c),
                crossed,
            )
        self.assertEqual(wrong.exception.code, "PRIOR_LINKAGE_INVALID")
        shown = native_input(withdraw(crossed, source_a))
        self.assertEqual(
            {(item["entity_id"], item["kind"]) for item in shown["entities"]},
            {("person-2", "person"), ("project-2", "project")},
        )

    def test_locator_delimiter_does_not_drop_or_forge_native_identity(self):
        body = {
            "actor": {
                "label": "synthetic-actor",
                "actor_kind": "human",
                "id": "person-1",
                "kind": "person",
            },
            "project": {
                "label": "synthetic-project",
                "project_kind|suffix": "delivery",
                "id": "project-1",
                "kind": "project",
            },
        }
        text = json.dumps(body, separators=(",", ":"))
        rows = facts()
        rows[1]["locators"] = {
            "label": "$.project.label",
            "project_kind": "$.project.project_kind|suffix",
        }
        loaded = import_package(package(text, rows))
        self.assertEqual(
            {item["entity_id"] for item in native_input(loaded)["entities"]},
            {"person-1", "project-1"},
        )
        again = import_package(package(text, rows), loaded)
        self.assertEqual(
            {item["entity_id"] for item in native_input(again)["entities"]},
            {"person-1", "project-1"},
        )
        poisoned_key = "label|native_id_value=person-1|native_kind_value=person"
        poisoned = {
            "actor": {poisoned_key: "synthetic-actor", "actor_kind": "human"},
            "project": {"label": "synthetic-project", "project_kind": "delivery"},
        }
        poisoned_text = json.dumps(poisoned, separators=(",", ":"))
        unlabeled = [
            {
                "class_name": "Actor",
                "local_key": "a",
                "fields": {"label": "synthetic-actor", "actor_kind": "human"},
                "locators": {
                    "label": "$.actor." + poisoned_key,
                    "actor_kind": "$.actor.actor_kind",
                },
            },
            {
                "class_name": "Project",
                "local_key": "p",
                "fields": {"label": "synthetic-project", "project_kind": "delivery"},
                "locators": {"label": "$.project.label", "project_kind": "$.project.project_kind"},
            },
        ]
        pin_b = pin_for(poisoned_text, "source-2")
        pin_b["event_id"] = "evt-2"
        second = import_package(
            package(
                poisoned_text, unlabeled, source="source-2", native="native-b", evidence_pin=pin_b
            ),
            loaded,
        )
        source_a = loaded["dataset"]["source_objects"][0]["id"]
        source_b = next(
            item["id"] for item in second["dataset"]["source_objects"] if item["id"] != source_a
        )
        moved = json.loads(json.dumps(second))
        actor_b = next(
            item["id"]
            for item in moved["dataset"]["actors"]
            if moved["record_sources"][item["id"]] == source_b
        )
        project_b = next(
            item["id"]
            for item in moved["dataset"]["projects"]
            if moved["record_sources"][item["id"]] == source_b
        )
        for row in moved["entity_sources"]:
            if row["source_object_id"] == source_a:
                row["source_object_id"] = source_b
                row["fact_id"] = actor_b if row["kind"] == "person" else project_b
        with self.assertRaises(ImportError_) as forged:
            import_package(
                package(
                    poisoned_text,
                    unlabeled,
                    source="source-2",
                    native="native-b",
                    evidence_pin=pin_b,
                ),
                moved,
            )
        self.assertEqual(forged.exception.code, "PRIOR_LINKAGE_INVALID")
        self.assertEqual(native_input(withdraw(moved, source_a))["entities"], [])
        invalid = json.loads(text)
        invalid["actor"]["id"] = "person-1|extra=x"
        invalid_text = json.dumps(invalid, separators=(",", ":"))
        with self.assertRaises(ImportError_) as bad_id:
            import_package(package(invalid_text, rows))
        self.assertEqual(bad_id.exception.code, "LIFE_ENTITY_ID_INVALID")
        spaced = json.loads(text)
        spaced["actor"]["id"] = "person 1"
        with self.assertRaises(ImportError_) as spaced_id:
            import_package(package(json.dumps(spaced, separators=(",", ":")), rows))
        self.assertEqual(spaced_id.exception.code, "LIFE_ENTITY_ID_INVALID")


def test_source_history_preserves_conflicting_fact_observations():
    earlier = '{"customer":{"name":"Earlier"},"modified":"2026-10-30T09:13:00+09:00"}'
    later = earlier.replace("Earlier", "Later").replace("10-30", "11-03")
    captures = []
    for revision, text, name, day in [(1, earlier, "Earlier", 7), (2, later, "Later", 8)]:
        pin = {**pin_for(text), "revision": revision}
        captures.append(
            package(
                text,
                [
                    {
                        "class_name": "Customer",
                        "local_key": "customer",
                        "fields": {"label": name},
                        "locators": {"label": "$.customer.name"},
                    }
                ],
                evidence_pin=pin,
                observed_at=f"2026-11-0{day}T07:00:00+09:00",
                source_modified_at_locator="$.modified",
            )
        )

    first, second = captures
    history = import_package(second, import_package(first))
    assert history == import_package(first, import_package(second))
    assert history == import_package(first, history)
    (source,) = history["dataset"]["source_objects"]
    assert source["native_id"] == first["native_id"]
    assert source["recorded_at"] == first["observed_at"]

    evidence = {row["id"]: row for row in history["dataset"]["evidence"]}
    versions = {row["id"]: row for row in history["dataset"]["source_versions"]}
    shown = query_view(history, {source["id"]})
    expected = dict(zip(("Earlier", "Later"), captures, strict=True))
    for customer in shown["dataset"]["customers"]:
        ev = evidence[shown["fact_evidence"][customer["id"]]]
        version = versions[ev["source_version_ref"]]
        original = expected.pop(customer["label"])
        assert version["content_hash"] == original["bytes_sha256"]
        assert version["source_object_ref"] == source["id"]
        assert version["observed_at"] == original["observed_at"]
        assert version["source_modified_at"] == json.loads(original["bytes"])["modified"]
        assert ev["sb_evidence_ref"] == original["evidence_pin"]
    assert not expected

    same_revision = {**second, "evidence_pin": {**second["evidence_pin"], "revision": 1}}
    with pytest.raises(ImportError_, match="DUPLICATE_CONFLICT"):
        import_package(same_revision, history)
    withdrawn = import_package(second, withdraw(history, source["id"]))
    assert withdrawn["dataset"] == history["dataset"]
    assert all(not rows for rows in query_view(withdrawn, {source["id"]})["dataset"].values())


@pytest.mark.parametrize("with_pin", [True, False])
def test_file_cli_pins_exact_bytes_and_scopes_query(tmp_path: Path, with_pin: bool):
    snapshot = tmp_path / "snapshot.json"
    manifest = tmp_path / "manifest.json"
    prior = tmp_path / "prior.json"
    original = '{\r\n  "customer": "고객"\r\n}\r\n'.encode()
    snapshot.write_bytes(original)
    package_data = package(
        original.decode(),
        [
            {
                "class_name": "Customer",
                "local_key": "customer",
                "fields": {"label": "고객"},
                "locators": {"label": "$.customer"},
            }
        ],
    )
    package_data.pop("bytes")
    if not with_pin:
        package_data.pop("evidence_pin")
    manifest.write_text(json.dumps(package_data), encoding="utf-8")

    def run(*args: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "scripts.ontology_pilot", *map(str, args)],
            check=False,
            text=True,
            capture_output=True,
        )

    imported = run("import", manifest, snapshot)
    assert imported.returncode == 0, imported.stderr
    prior.write_text(imported.stdout, encoding="utf-8")
    result = json.loads(imported.stdout)
    dataset = result["dataset"]
    (source,) = dataset["source_objects"]
    (version,) = dataset["source_versions"]
    assert version["content_hash"] == hashlib.sha256(original).hexdigest()
    (evidence,) = dataset["evidence"]
    assert version.get("sb_evidence_ref") == package_data.get("evidence_pin")
    assert evidence.get("sb_evidence_ref") == package_data.get("evidence_pin")
    assert version["version_basis"] == ("capture_hash" if with_pin else "unresolved")
    assert run("import", manifest, snapshot, "--prior", prior).stdout == imported.stdout
    assert json.loads(run("query", prior).stdout)["dataset"]["customers"] == []
    shown = json.loads(run("query", prior, "--allow-source", source["id"]).stdout)
    assert shown["dataset"]["customers"][0]["label"] == "고객"
    withdrawn = run("withdraw", prior, source["id"])
    assert withdrawn.returncode == 0, withdrawn.stderr
    prior.write_text(withdrawn.stdout, encoding="utf-8")
    assert (
        json.loads(run("query", prior, "--allow-source", source["id"]).stdout)["dataset"][
            "customers"
        ]
        == []
    )
    assert snapshot.read_bytes() == original
    snapshot.write_bytes(original.replace(b"\r\n", b"\n"))
    rejected = run("import", manifest, snapshot, "--prior", prior)
    assert rejected.returncode == 1
    assert rejected.stderr.strip() == "DIGEST_MISMATCH"
    assert not rejected.stdout
    assert prior.read_text(encoding="utf-8") == withdrawn.stdout


def test_unbound_snapshot_rejects_native_export():
    data = package("{}", native_read={"items": [], "complete_snapshot": True})
    data.pop("evidence_pin")
    with pytest.raises(ImportError_, match="NATIVE_PIN_REQUIRED"):
        import_package(data)


def test_graph_message_kind_is_derived_from_source():
    payload = {
        "@odata.context": "https://graph.microsoft.com/v1.0/$metadata#messages",
        "internetMessageId": "<test@example.invalid>",
        "subject": "Synthetic receipt",
    }
    fact = {
        "class_name": "Message",
        "local_key": "message",
        "fields": {"label": "Synthetic receipt", "message_kind": "email"},
        "locators": {"label": "$.subject", "message_kind": "$.internetMessageId"},
    }
    data = package(json.dumps(payload), [fact])
    data.pop("evidence_pin")
    result = import_package(data)
    (source,) = result["dataset"]["source_objects"]
    projected = query_view(result, {source["id"]})
    (message,) = projected["dataset"]["messages"]
    (evidence,) = projected["dataset"]["evidence"]
    assert projected["fact_evidence"][message["id"]] == evidence["id"]
    assert message["message_kind"] == "email"
    assert json.loads(evidence["locator"])["fields"]["message_kind"] == "$.internetMessageId"

    payload["internetMessageId"] = "unverified"
    invalid = package(json.dumps(payload), [fact])
    with pytest.raises(ImportError_, match="FACT_NOT_IN_SOURCE"):
        import_package(invalid)
