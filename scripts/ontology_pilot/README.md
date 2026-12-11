# #120 nonproduction ontology importer

Run this module from the repository root against local copies of authorized
retained inputs. It reads only the named files and writes JSON to stdout. Use
separate working files for input and output. Keep import state private because
it retains provenance and revision history for withdrawn sources.

```sh
uv run --frozen python -m scripts.ontology_pilot import manifest.json snapshot.json > state.json
uv run --frozen python -m scripts.ontology_pilot import next-manifest.json next-snapshot.json --prior state.json > next-state.json
uv run --frozen python -m scripts.ontology_pilot query next-state.json --allow-source "$source_object_id"
uv run --frozen python -m scripts.ontology_pilot withdraw next-state.json "$source_object_id" > withdrawn.json
```

The manifest supplies `source_object_kind: "graph_snapshot"`, `source_system`,
`tenant_id`, `repository_id`, `native_id`, an offset-aware `observed_at`,
`bytes_sha256`, and `evidence_pin` with `event_id`, `revision`, `raw_digest`,
`source_id`, and `policy_revision`. The source file supplies exact UTF-8 JSON
bytes. When supplied, `source_modified_at_locator` points into the snapshot and
preserves the provider timestamp separately from the observation time.

Each fact supplies `class_name`, a unique `local_key`, `fields`, and one
snapshot locator per field. Use `$.object.field` for locators. Native entity bindings also require both `native_entity_locator`
and `native_kind_locator`. A relation references two local fact keys. An
`unmapped_business_intent` stays unresolved. An `existing_sb_journal`
relation requires matching native endpoints and a matching single evidence
pin in a supplied `native_read` export. Test fixtures in
`tests/test_ontology_pilot.py` exercise both representations.

Each source object groups captures by evidence source, event, and revision.
Replaying an identical capture is stable. Incompatible data at the same key
is rejected. Distinct captures keep their own facts, relations, timestamps,
digests and evidence so the query can show differing observations without
choosing an authoritative value. Native identity collisions remain explicit
errors. The query returns a `fact_evidence` index for fact → Evidence →
SourceVersion → SourceObject traversal. Repeat `--allow-source` for each
allowed SourceObject ID. An empty allowlist produces an empty projection.
Withdrawal supersedes the allowlist and survives later imports.

The generated model and YAML are byte-for-byte copies from the independently
reviewed r11 archive (SHA-256
`2e5b26506a4eea8c643e7ba4b84e1d2d9421d9a6746f0a568d2b872335f476ca`).
The adapter uses the checkout's existing native validation and reads only
supplied exports. This pilot uses a new revision identity format. Start from
retained input files when coming from r11. The local allowlist is supplied by
the operator and does not evaluate live authorization. MIME handling, actual
source intake and authorization, and operational acceptance remain outside
the tested profile.
