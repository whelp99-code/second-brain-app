"""Pure genesis, registry pin, and receipt digest helpers extracted from sb.company_db_freshness."""

from __future__ import annotations

from sb.company_db_freshness_hash import (
    genesis_intent_root,
    genesis_stream_root,
    prefixed_digest,
)
from sb.company_db_freshness_models import (
    FreshnessRegistry,
    GenesisEntry,
    GenesisInventory,
    RegistryScopePin,
)
from sb.company_freshness_anchor import AnchorRejected
from sb.company_freshness_models import (
    Checkpoint,
    FreshnessScope,
    StoreHeads,
    StoreProgress,
)
from sb.effect_values import JsonObject


def _pin(registry: FreshnessRegistry, scope: FreshnessScope) -> RegistryScopePin:
    pins = [pin for pin in registry.scopes if _scope_matches(pin, scope)]
    if len(pins) != 1:
        raise AnchorRejected("COMPANY_FRESHNESS_REQUIRED")
    return pins[0]


def _scope_matches(pin: RegistryScopePin, scope: FreshnessScope) -> bool:
    return (
        pin.provider_instance_id == scope.provider_instance_id
        and pin.workspace_id == scope.workspace_id
    )


def _genesis_checkpoint(
    scope: FreshnessScope,
    approval_policy_version: int,
    approval_binding_digest: str,
    inventory: GenesisInventory,
) -> Checkpoint:
    jarvis = _genesis_store(
        inventory.jarvis_receipts,
        inventory.jarvis_terminals,
        inventory.jarvis_deletions,
        scope,
        "jarvis",
    )
    second = _genesis_store(
        inventory.second_brain_receipts,
        inventory.second_brain_terminals,
        inventory.second_brain_deletions,
        scope,
        "second_brain",
    )
    revocation = _entry_root(scope, "registry", "revocation", inventory.revocations)
    stores_json: JsonObject = {"jarvis": _store_json(jarvis), "second_brain": _store_json(second)}
    intent = genesis_intent_root(
        scope,
        operational_epoch=1,
        approval_policy_version=approval_policy_version,
        approval_binding_digest=approval_binding_digest,
        revocation_sequence=len(inventory.revocations),
        revocation_root=revocation,
        stores=stores_json,
    )
    return Checkpoint(
        operational_epoch=1,
        approval_policy_version=approval_policy_version,
        approval_binding_digest=approval_binding_digest,
        revocation_sequence=len(inventory.revocations),
        revocation_root=revocation,
        stores=StoreHeads(jarvis=jarvis, second_brain=second),
        intent_sequence=0,
        intent_root=intent,
    )


def _genesis_store(
    receipts: list[GenesisEntry],
    terminals: list[GenesisEntry],
    deletions: list[GenesisEntry],
    scope: FreshnessScope,
    store: str,
) -> StoreProgress:
    return StoreProgress(
        receipt_sequence=len(receipts),
        receipt_root=_entry_root(scope, store, "receipt", receipts),
        terminal_sequence=len(terminals),
        terminal_root=_entry_root(scope, store, "terminal", terminals),
        deletion_sequence=len(deletions),
        deletion_root=_entry_root(scope, store, "deletion", deletions),
    )


def _entry_root(scope: FreshnessScope, store: str, stream: str, entries: list[GenesisEntry]) -> str:
    ordered = sorted(entries, key=lambda item: item.source_record_id)
    listed: list[JsonObject] = []
    for item in ordered:
        listed.append(
            {
                "source_record_id": item.source_record_id,
                "source_digest": item.source_digest,
                "original_at": item.original_at,
                "metadata": item.metadata,
            },
        )
    return genesis_stream_root(scope, store, stream, listed)


def _store_json(store: StoreProgress) -> JsonObject:
    return store.model_dump(mode="json")


def preview_genesis_checkpoint(
    scope: FreshnessScope,
    *,
    approval_policy_version: int,
    approval_binding_digest: str,
    inventory: GenesisInventory,
) -> Checkpoint:
    return _genesis_checkpoint(
        scope,
        approval_policy_version,
        approval_binding_digest,
        inventory,
    )


def auto_receipt_digest(body: JsonObject) -> str:
    return prefixed_digest(b"second-brain/company-auto-policy-receipt/v1\0", body)


def _original_at(item: JsonObject, created_at: str) -> str:
    metadata = item.get("metadata")
    if isinstance(metadata, dict):
        original = metadata.get("original_at")
        if isinstance(original, str):
            return original
    return created_at
