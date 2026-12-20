"""Bounded stdio MCP server with additive Task 29/Task 30 compatibility modes.
# noqa: SIZE_OK -- one tool registration and shared read-pin boundary
"""

from __future__ import annotations

import argparse
import base64
import itertools
import json
import os
import sqlite3
import sys
from collections.abc import Callable, Generator, Mapping
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final, Literal, TypedDict, cast, override

import anyio
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import TypeAdapter

from sb.access_claims import (
    AccessContext,
    access_claim_binding,
    access_request_digest,
    verify_access_claim,
)
from sb.cancellation_result import CancellationResultError
from sb.cancellation_status import CancellationStatusError, read_cancellation_status
from sb.cancellation_submission import CancellationSubmissionError, submit_correction_cancellation
from sb.config import Config, load_config
from sb.contract_digest import TASK32_CONTRACT_DIGEST
from sb.contracts import MemoryWriteResultV1
from sb.correction_cancellation_models import CorrectionCancellationIntentV1
from sb.delegations import DelegationRejected, MemoryReadFenceV1, verify_read_fence
from sb.effect_values import (
    JsonObject,
    JsonValue,
    digest,
    is_json_object,
    parse_instant,
    strict_loads,
)
from sb.effect_write_models import (
    MemoryEffectWriteAcceptedV2,
    MemoryEffectWriteErrorV2,
    MemoryEffectWriteRequestV2,
)
from sb.effect_write_values import model_object
from sb.erasure import ErasureError, ReingressGate
from sb.export_status import sign_export_status
from sb.exports import ExportPublisher
from sb.generation_changes import ChangeRow, generation_recent_changes
from sb.generation_reads import generation_read_binding
from sb.generation_runtime import GenerationMutationService
from sb.generations import GenerationManifestV1, GenerationStore
from sb.inbox import (
    InboxModeRestoreError,
    RememberRejected,
    observe_remember,
    promote_published,
    remember_request_id,
    write_inbox,
)
from sb.legacy_search_values import SearchHitDict as LegacySearchHitDict
from sb.mcp_remember_models import MemoryRememberWriteRequest
from sb.mcp_write_models import (
    MemoryWriteRequest,
    MemoryWriteRequestModel,
    MemoryWriteResultModel,
)
from sb.memory_access import MemoryAccessError, classified_page, require_scope
from sb.memory_records import (
    MemoryRecordError,
    find_record,
    records_for_page,
    target_for_record,
)
from sb.memory_search import merge_semantic_records
from sb.page_access_projection import page_access_projection
from sb.page_ids import git_rel
from sb.page_metadata import scalar_frontmatter as _frontmatter
from sb.pipeline import RunOutcome, run_all
from sb.provider_lifecycle import ProviderLifecycle
from sb.public_page import public_frontmatter
from sb.remember_contracts import MemoryWriteResultV3
from sb.request_store import RequestStore
from sb.scoped_read_policy import current_scoped_policy, scoped_policy
from sb.scoped_search import search_scoped_records
from sb.search import SearchHitDict, SearchIndex, committed_text, git_run
from sb.search_errors import SearchQueryError
from sb.search_filters import SearchFilters
from sb.search_query import LexicalQuery
from sb.source_access import SourceAccess
from sb.targets import GenerationIdentityV1, MemoryTargetSelectorV1, resolve_memory_target
from sb.task30_barriers import Task30BarrierSink, UnixBarrierSink
from sb.vault import PathEscapeError
from sb.vault_owner import require_vault_owner
from sb.write_delivery import (
    NOTHING_WRITTEN,
    WRITE_OUTCOME_UNKNOWN,
    WRITTEN_WITH_FOLLOWUP_ERROR,
    classify_delivery,
    followup_fields,
    not_written_fields,
    unknown_fields,
)
from sb.write_request_values import WriteRequestRejected
from sb.write_requests import accept_memory_write_request

__all__ = ("RememberRejected", "write_inbox")

type ToolResult = dict[str, object]
type ToolPayload = Mapping[str, object]

K5_TOOLS: Final = (
    "sb_generation_status",
    "sb_open_conflicts",
    "sb_read_page",
    "sb_recent_changes",
    "sb_remember",
    "sb_request_status",
    "sb_resolve_memory_target",
    "sb_search",
    "sb_write_request",
)
TASK30_TOOLS: Final = K5_TOOLS
LEGACY_TOOLS: Final = (
    "sb_open_conflicts",
    "sb_read_page",
    "sb_recent_changes",
    "sb_remember",
    "sb_search",
    "sb_write_request",
)
_CHANGES: Final = {"A": "added", "M": "modified", "D": "deleted"}
_CONTRACT_PROFILE_ENV: Final = "SB_MCP_CONTRACT_PROFILE"
_PERSONAL_MEMORY_PROFILE: Final = "personal-memory-v1"
_PERSONAL_MEMORY_UNSUPPORTED: Final = "PERSONAL_MEMORY_PROFILE_UNSUPPORTED"
_TASK30_PROFILE: Final = "task30-schema3"
_TASK32_PROFILE: Final = "task32-schema4"
_REMEMBER_PROFILE: Final = "remember-schema5"
_CANCELLATION_SUBMIT_PROFILE: Final = "cancellation-submit-schema7"
_CANCELLATION_SUBMIT_CONTRACT_DIGEST: Final = "d137a7a7b0e4a577abef04d6ecb2768630e9912cd24b8f270c320cb45d60165d"
_CANCELLATION_PROFILE: Final = "cancellation-schema6"
_CANCELLATION_CONTRACT_DIGEST: Final = "8be1ca195f60cb73f05c989d3d5f3e62053020988ccd8bb028cd4d8b442063b4"
_REMEMBER_CONTRACT_DIGEST: Final = "78def950055c108a11790ea9d2f6f7729d1084114b09e89fef6a735e04e65d5e"
_TASK32_CONTRACT_DIGEST: Final = TASK32_CONTRACT_DIGEST


class ContractProfileError(RuntimeError):
    code: str

    def __init__(self) -> None:
        self.code = "SECOND_BRAIN_CONTRACT_PROFILE_INVALID"
        super().__init__(self.code)


@dataclass(slots=True)
class PageNotFoundError(Exception):
    page_id: str

    @override
    def __str__(self) -> str:
        return f"page not found: {self.page_id}"


@dataclass(frozen=True, slots=True)
class PageRead:
    frontmatter: dict[str, str]
    body: str

    def as_dict(self) -> dict[str, dict[str, str] | str]:
        return {"frontmatter": self.frontmatter, "body": self.body}


@dataclass(frozen=True, slots=True)
class ConflictRow:
    conflict_id: str
    page_id: str
    summary: str

    def as_dict(self) -> dict[str, str]:
        return {
            "conflict_id": self.conflict_id,
            "page_id": self.page_id,
            "summary": self.summary,
        }


class RunOutcomeDict(TypedDict):
    run_id: str
    status: str
    pages: int
    conflicts: int
    errors: int
    exit_code: int
    git_commit: str | None
    already_running: bool
    written: int


def _run_outcome(outcome: RunOutcome) -> RunOutcomeDict:
    return {
        "run_id": outcome.run_id,
        "status": outcome.status,
        "pages": outcome.pages,
        "conflicts": outcome.conflicts,
        "errors": outcome.errors,
        "exit_code": outcome.exit_code,
        "git_commit": outcome.git_commit,
        "already_running": outcome.already_running,
        "written": outcome.written,
    }


def read_page(root: Path, page_id: str) -> PageRead:
    """Read a committed wiki/daily/conflicts page. Rejects path escape."""
    rel = git_rel(page_id)
    text = committed_text(root, rel)
    if text is None:
        raise PageNotFoundError(page_id=page_id)
    if rel.startswith("wiki/life-event-"):
        from sb.life_visibility import allowed
        if not allowed(root, page_id, raw=text):
            raise PageNotFoundError(page_id=page_id)
    block, body = _split_md(text)
    return PageRead(frontmatter=_frontmatter(block), body=body)


def recent_changes(root: Path, days: int = 7, *, journal_path: Path | None = None) -> tuple[ChangeRow, ...]:
    """Committed page deltas; MCP supplies its activation journal for sealed roots."""
    if journal_path is not None and (root / "generation.json").exists():
        return generation_recent_changes(root, journal_path, days)
    """Committed wiki/daily/conflicts name-status rows since `days` ago."""
    raw = git_run(
        root,
        "log",
        f"--since={max(days, 0)} days ago",
        "--name-status",
        "--pretty=format:%ad",
        "--date=short",
    )
    if raw is None or raw == "":
        return ()
    rows: list[ChangeRow] = []
    date = ""
    for line in raw.splitlines():
        if line == "":
            continue
        if "\t" not in line:
            date = line.strip()
            continue
        code, _, path = line.partition("\t")
        change = _CHANGES.get(code.strip())
        if change is None or not path.endswith(".md"):
            continue
        if not path.startswith(("wiki/", "daily/", "conflicts/")):
            continue
        rows.append(ChangeRow(page_id=path[:-3], change=change, date=date))
    return tuple(rows)


def open_conflicts(root: Path) -> tuple[ConflictRow, ...]:
    """List committed `conflicts/*.md` as K5 conflict rows."""
    raw = git_run(root, "ls-tree", "-r", "--name-only", "HEAD", "--", "conflicts")
    if raw is None:
        return ()
    rows: list[ConflictRow] = []
    for rel in raw.splitlines():
        if not rel.endswith(".md") or not rel.startswith("conflicts/"):
            continue
        text = committed_text(root, rel)
        if text is None:
            continue
        block, _body = _split_md(text)
        if _frontmatter(block).get("status") == "resolved":
            continue
        stem = Path(rel).stem
        rows.append(
            ConflictRow(conflict_id=stem, page_id=_conflict_page(stem), summary=_summary(text))
        )
    return tuple(rows)


def _not_written_error(
    raw: JsonObject, is_effect: bool, code: str, *, cause: str | None = None
) -> str:
    """Strict JSON tool error for a write that published no request file."""
    raw_id = raw.get("request_id")
    request_id = raw_id if isinstance(raw_id, str) and raw_id.startswith("memeff:req:v2:") else None
    fields = not_written_fields(cause=code if cause is None else cause)
    if is_effect:
        error = MemoryEffectWriteErrorV2(
            schema_version=2,
            kind="error",
            code=code,
            retryable=False,
            request_id=request_id,
        ).model_dump(mode="json")
        error.update(fields)
        if code == NOTHING_WRITTEN:
            error["kind"] = "not_written"
    else:
        error = {
            "schema_version": 3 if raw.get("schema_version") == 3 else 1,
            "kind": "not_written" if code == NOTHING_WRITTEN else "error",
            "code": code,
            "retryable": False,
            **fields,
        }
    return json.dumps(error, sort_keys=True, separators=(",", ":"))


def _followup_error(
    raw: JsonObject, is_effect: bool, path: str, request_id: str, cause: str
) -> str:
    """Strict JSON for a write whose durable file is already in the vault."""
    fields = followup_fields(cause=cause, path=path, request_id=request_id)
    if is_effect:
        error = MemoryEffectWriteErrorV2(
            schema_version=2,
            kind="error",
            code=WRITTEN_WITH_FOLLOWUP_ERROR,
            retryable=False,
            request_id=request_id if request_id.startswith("memeff:req:v2:") else None,
        ).model_dump(mode="json")
        error.update(fields)
        error["kind"] = "written_with_followup_error"
        error["code"] = WRITTEN_WITH_FOLLOWUP_ERROR
    else:
        error = {
            "schema_version": 3 if raw.get("schema_version") == 3 else 1,
            "kind": "written_with_followup_error",
            "code": WRITTEN_WITH_FOLLOWUP_ERROR,
            **fields,
        }
    return json.dumps(error, sort_keys=True, separators=(",", ":"))


def _unknown_error(raw: JsonObject, is_effect: bool, cause: str) -> str:
    fields = unknown_fields(cause=cause)
    raw_id = raw.get("request_id")
    request_id = raw_id if isinstance(raw_id, str) else None
    error = {
        "schema_version": 2 if is_effect else 3 if raw.get("schema_version") == 3 else 1,
        "kind": "unknown",
        "code": WRITE_OUTCOME_UNKNOWN,
        **fields,
    }
    if request_id is not None:
        error["request_id"] = request_id
    return json.dumps(error, sort_keys=True, separators=(",", ":"))


def _write_failure(
    raw: JsonObject,
    is_effect: bool,
    code: str,
    *,
    cause: str | None,
    request_root: Path,
    vault_root: Path,
) -> str:
    lookup = classify_delivery(
        request_root, vault_root, raw.get("request_id"), raw.get("schema_version")
    )
    reported = code if cause is None else cause
    if lookup.evidence == "present" and lookup.path is not None and lookup.request_id is not None:
        return _followup_error(raw, is_effect, lookup.path, lookup.request_id, reported)
    if lookup.evidence == "unknown":
        return _unknown_error(raw, is_effect, reported)
    return _not_written_error(raw, is_effect, code, cause=cause)


def build_server(
    vault_root: Path | str | None = None,
    request_root: Path | str | None = None,
    *,
    task30: bool | None = None,
    contract_schema: Literal[3, 4, 5, 6, 7] | None = None,
    barrier_sink: Task30BarrierSink | None = None,
    config: Config | None = None,
    enable_ontology: bool | None = None,
) -> MCPServer:
    """Build a stdio server in legacy V1 or proof-bound Task 30 mode.

    Explicit test roots select Task 30 unless overridden. Runtime activation requires
    configured JARVIS public keys; a keyless genesis provider remains byte-compatible
    with the frozen Task 29 six-tool client.
    """
    desktop = config is not None
    config = load_config() if config is None else config
    require_vault_owner(Path(config.vault_root if vault_root is None else vault_root))
    if os.environ.get(_CONTRACT_PROFILE_ENV) == _PERSONAL_MEMORY_PROFILE:
        if any(value is not None for value in (vault_root, request_root, task30, contract_schema)):
            raise ContractProfileError
        return _personal_memory_server(config)
    if os.environ.get(_CONTRACT_PROFILE_ENV) == "scoped-request-status-v1":
        from sb.scoped_status_mcp import build_scoped_status_server
        if any(value is not None for value in (vault_root, request_root, task30, contract_schema)):
            raise ContractProfileError
        return build_scoped_status_server(config)
    if os.environ.get(_CONTRACT_PROFILE_ENV) == "scoped-request-write-v1":
        from sb.scoped_write_mcp import build_scoped_write_server
        if any(value is not None for value in (vault_root, request_root, task30, contract_schema)):
            raise ContractProfileError
        return build_scoped_write_server(config, barrier_sink=barrier_sink)
    root = Path(os.path.abspath(config.vault_root if vault_root is None else vault_root))
    requests = Path(
        config.request_root
        if request_root is None and vault_root is None
        else (root.parent / ".requests" if request_root is None else request_root)
    )
    runtime_state_root = Path(config.state_root) if vault_root is None else root.parent / ".task30-state"
    runtime_export_root = Path(config.export_root) if vault_root is None else root.parent / ".exports"
    runtime_config = Config(
        raw={
            **dict(config.raw),
            "vault_root": str(root),
            "request_root": str(requests),
            "state_root": str(runtime_state_root),
            "share_root": str(Path(config.share_root) if vault_root is None else root.parent),
            "export_root": str(runtime_export_root),
            "provider_instance_id": config.provider_instance_id,
            "provider_release_sha": config.provider_release_sha,
        }
    )
    initial_scoped_policy = scoped_policy(config) if config.raw.get("mcp_scoped_read") is not None else None
    from sb.runtime_identity import runtime_identity

    identity = runtime_identity(config)
    server = MCPServer("second-brain", description=json.dumps({
        key: identity[key] for key in ("source_commit", "wheel_sha", "contract_profile_digest", "process_entrypoint")
    }))
    public_keys: dict[str, Ed25519PublicKey] | None = None
    configured_keys = config.jarvis_public_keys
    if configured_keys:
        try:
            from sb.revoked_keys import RevocationStoreError, effective_revoked_key_ids
            try:
                revoked = effective_revoked_key_ids(Path(config.state_root), config.revoked_jarvis_signing_key_ids)
            except RevocationStoreError:
                revoked = frozenset(config.revoked_jarvis_signing_key_ids)
                public_keys = None
            else:
                public_keys = {
                    key_id: Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(encoded + "=="))
                    for key_id, encoded in configured_keys.items()
                    if key_id not in revoked
                }
        except ValueError:
            public_keys = None

    provider_private_key: Ed25519PrivateKey | None = None
    if config.provider_private_key is not None:
        try:
            provider_private_key = Ed25519PrivateKey.from_private_bytes(
                base64.urlsafe_b64decode(config.provider_private_key + "==")
            )
        except ValueError:
            provider_private_key = None

    result_public_keys: dict[str, Ed25519PublicKey] = {}
    try:
        result_public_keys = {
            key_id: Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(encoded + "=="))
            for key_id, encoded in config.provider_result_public_keys.items()
            if key_id not in config.revoked_provider_result_key_ids
        }
    except ValueError:
        result_public_keys = {}

    external_public_keys: dict[str, Ed25519PublicKey] | None = None
    configured_external_keys = config.external_erasure_public_keys
    if configured_external_keys:
        try:
            external_public_keys = {
                key_id: Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(encoded + "=="))
                for key_id, encoded in configured_external_keys.items()
            }
        except ValueError:
            external_public_keys = None

    if desktop:
        task30_enabled = False
        contract_schema_version = 3
    elif contract_schema is not None:
        task30_enabled = True
        contract_schema_version = contract_schema
    elif task30 is not None:
        task30_enabled = task30
        contract_schema_version = 3
    elif vault_root is not None:
        task30_enabled = True
        contract_schema_version = 3
    else:
        profile = os.environ.get(_CONTRACT_PROFILE_ENV)
        if profile is None:
            task30_enabled = False
            contract_schema_version = 3
        elif profile in {"scoped-record-read-v1", "scoped-record-read-v2", "scoped-record-read-v3", "scoped-record-read-v4", "scoped-record-read-v5"}:
            if initial_scoped_policy is None:
                raise ContractProfileError
            task30_enabled = False
            contract_schema_version = 4
        elif profile == _TASK30_PROFILE:
            task30_enabled = True
            contract_schema_version = 3
        elif profile == _TASK32_PROFILE:
            task30_enabled = True
            contract_schema_version = 4
        elif profile == _REMEMBER_PROFILE:
            task30_enabled = True
            contract_schema_version = 5
        elif profile == _CANCELLATION_SUBMIT_PROFILE:
            task30_enabled = True
            contract_schema_version = 7
        elif profile == _CANCELLATION_PROFILE:
            task30_enabled = True
            contract_schema_version = 6
        else:
            raise ContractProfileError
    generation_store: GenerationStore | None = None
    if root.is_symlink():
        generation_store = GenerationStore(
            Path(runtime_config.state_root),
            Path(runtime_config.share_root),
            provider_instance_id=config.provider_instance_id,
            provider_release_sha=config.provider_release_sha,
        )
    lease_sequence = itertools.count(1)

    def legacy_generation_identity(current_root: Path) -> GenerationIdentityV1:
        manifest_path = current_root / "generation.json"
        if manifest_path.is_file():
            try:
                value = strict_loads(manifest_path.read_bytes(), 65_536)
                if is_json_object(value):
                    manifest = TypeAdapter(GenerationManifestV1).validate_python(value)
                    return GenerationIdentityV1(
                        manifest.provider_instance_id,
                        manifest.generation_id,
                        manifest.generation_digest,
                        manifest.head,
                        manifest.tree,
                    )
            except (OSError, TypeError, ValueError):
                manifest_path = current_root / "__invalid_generation__"
        head = (git_run(current_root, "rev-parse", "HEAD") or "0" * 40).strip()
        tree = (git_run(current_root, "rev-parse", "HEAD^{tree}") or "0" * 40).strip()
        manifest_digest = digest("generation", {"head": head, "tree": tree})
        return GenerationIdentityV1(
            config.provider_instance_id,
            "sbgen:v1:" + manifest_digest[7:],
            manifest_digest,
            head,
            tree,
        )

    def maintain(now: datetime, *, read_only: bool = False) -> None:
        if vault_root is None:
            mutations = GenerationMutationService.from_config(runtime_config, maintenance_only=read_only)
            try:
                _ = mutations.maintain_if_idle(now) if read_only else mutations.maintain(now)
            finally:
                mutations.close()
            return
        store = RequestStore(requests, maintenance_only=read_only or initial_scoped_policy is not None)
        try:
            publisher = ExportPublisher(
                runtime_export_root,
                config.provider_release_sha,
                store.exports,
            )
            _ = ProviderLifecycle(publisher).maintain(now)
        finally:
            store.close()

    @contextmanager
    def pin_generation() -> Generator[tuple[Path, GenerationIdentityV1], None, None]:
        maintain(datetime.now(UTC), read_only=True)
        if generation_store is None:
            yield root, legacy_generation_identity(root)
            return
        lease_id = f"mcp:{os.getpid()}:{next(lease_sequence)}"
        with generation_store.pin() as pin:
            journal = RequestStore(requests, maintenance_only=True)
            journal.register_reader(lease_id, pin.generation.generation_id, os.getpid(), datetime.now(UTC))
            try:
                manifest = pin.generation.manifest
                yield pin.generation.root, GenerationIdentityV1(
                    manifest.provider_instance_id,
                    manifest.generation_id,
                    manifest.generation_digest,
                    manifest.head,
                    manifest.tree,
                )
            finally:
                journal.release_reader(lease_id)
                journal.close()

    def high_water() -> tuple[int, str]:
        store = RequestStore(requests, maintenance_only=True)
        try:
            return store.tombstone_high_water()
        finally:
            store.close()

    def require_read_fence(
        value: dict[str, JsonValue] | None,
        purpose: Literal["memory_read", "memory_status", "memory_resolve"],
        operation: Literal["read", "status", "resolve"],
        current_high_water: tuple[int, str],
    ) -> MemoryReadFenceV1 | None:
        """Admit the call, and hand back the caller identity the fence proved."""
        sequence, set_root = current_high_water
        if sequence == 0 and value is None:
            return None
        if public_keys is None or value is None:
            raise ToolError("TOMBSTONE_FENCE_REQUIRED")
        try:
            fence = verify_read_fence(
                value,
                public_keys,
                config.provider_instance_id,
                datetime.now(UTC),
                sequence,
                set_root,
            )
        except DelegationRejected as exc:
            raise ToolError(str(exc)) from exc
        if fence.purpose != purpose or fence.operation != operation:
            raise ToolError("TOMBSTONE_FENCE_REQUIRED")
        return fence

    def write_authorization(fence: MemoryReadFenceV1 | None) -> str | None:
        """Whether the caller may submit a write - decided without performing one.

        Read off the same authorized-key map and durable revocation store that
        `sb_write_request` verifies a delegation against, so the answer cannot
        promise an admission the write path would refuse.

        A provider with no `[jarvis_public_keys]` surface reports nothing: there
        is no JARVIS identity to answer for, and silence keeps the frozen
        schema-4 response - and the contract digest taken over it - unchanged.
        """
        if not configured_keys:
            return None
        if public_keys is None:
            # Declared but unusable key material, or a revocation store that
            # refused: no caller can be authorized, this one included.
            return "disabled"
        caller = config.jarvis_signing_key_id if fence is None else fence.signing_key_id
        return "authorized" if caller is not None and caller in public_keys else "unauthorized"

    def require_active_high_water(generation: GenerationIdentityV1, current: tuple[int, str]) -> None:
        if generation_store is None:
            return
        manifest = generation_store.active().manifest
        if (manifest.tombstone_sequence, manifest.tombstone_set_root) != current:
            raise ToolError("TOMBSTONE_SET_STALE")
        if manifest.generation_id != generation.generation_id:
            raise ToolError("GENERATION_SPLIT_BRAIN")

    def bind_read(
        payload: ToolPayload,
        generation: GenerationIdentityV1,
        current: tuple[int, str],
    ) -> ToolResult:
        if generation_store is None and contract_schema_version == 3:
            return dict(payload)
        return cast(ToolResult, {
            **payload,
            **generation_read_binding(generation, current).as_dict(),
        })

    def query_plan(query: str) -> LexicalQuery:
        try:
            return LexicalQuery.parse(query)
        except SearchQueryError as exc:
            raise ToolError(str(exc)) from exc

    def sb_search(
        query: str,
        limit: int = 10,
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Search the pinned compiled wiki, daily briefs, and conflict pages."""
        parsed = query_plan(query)
        with pin_generation() as (current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_read", "read", current)
            require_active_high_water(generation, current)
            if limit <= 0 or not query.strip():
                return bind_read({"results": []}, generation, current)
            index = SearchIndex(vault_root=current_root, hybrid=config.search_hybrid,
                                registry_path=Path(config.knowledge_registry) if "knowledge_registry" in config.raw else None,
                                min_similarity=config.search_min_similarity)
            results: list[ToolResult] = []
            seen_records: set[str] = set()
            seen_pages: set[str] = set()
            with closing(index.iter_lexical_hits(query, scope="reference")) as hits:
                for hit in hits:
                    row: ToolResult = {
                        "page_id": hit.page_id,
                        "section": hit.section,
                        "snippet": hit.snippet,
                        "score": hit.score,
                    }
                    if contract_schema_version >= 4:
                        if hit.page_id in seen_pages:
                            continue
                        seen_pages.add(hit.page_id)
                        records = records_for_page(current_root, hit.page_id, generation)
                        for record in sorted(records, key=lambda record: parsed.record_priority(record.record_text)):
                            if record.record_id in seen_records or not parsed.matches_record(record.record_text):
                                continue
                            seen_records.add(record.record_id)
                            results.append({**row, "snippet": record.record_text[:400],
                                            "record_id": record.record_id, "record_digest": record.record_digest})
                            if len(results) >= limit:
                                break
                    else:
                        results.append(row)
                    if len(results) >= limit:
                        break
            if contract_schema_version >= 4:
                results = merge_semantic_records(
                    results, index.semantic_hits(query, limit, filters=SearchFilters(scope="reference")),
                    current_root, generation, limit)
            return bind_read({"results": results[:limit]}, generation, current)

    def sb_read_page(
        id: str,
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Read one committed page from exactly one pinned generation."""
        with pin_generation() as (current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_read", "read", current)
            require_active_high_water(generation, current)
            try:
                page = read_page(current_root, id)
                payload: ToolResult = {"frontmatter": public_frontmatter(page.frontmatter, id), "body": page.body}
                if contract_schema_version >= 4:
                    payload = {**payload, "records": [
                        record.as_dict() for record in records_for_page(current_root, id, generation)
                    ]}
            except (PathEscapeError, PageNotFoundError, MemoryRecordError) as exc:
                raise ToolError(str(exc)) from exc
            return bind_read(payload, generation, current)

    def sb_recent_changes(
        days: int = 7,
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """List committed changes from exactly one pinned generation."""
        with pin_generation() as (current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_read", "read", current)
            require_active_high_water(generation, current)
            payload = {"changes": [row.as_dict() for row in recent_changes(
                current_root, days, journal_path=Path(runtime_config.state_root) / "generation-journal.db")]}
            return bind_read(payload, generation, current)

    def sb_open_conflicts(
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """List unresolved conflicts from exactly one pinned generation."""
        with pin_generation() as (current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_read", "read", current)
            require_active_high_water(generation, current)
            conflicts: list[ToolResult] = []
            for row in open_conflicts(current_root):
                value: ToolResult = {
                    "conflict_id": row.conflict_id,
                    "page_id": row.page_id,
                    "summary": row.summary,
                }
                if contract_schema_version >= 4:
                    records = records_for_page(
                        current_root, f"conflicts/{row.conflict_id}", generation
                    )
                    value = {**value, "records": [record.as_dict() for record in records]}
                conflicts.append(value)
            return bind_read({"conflicts": conflicts}, generation, current)

    def sb_remember(
        content: str, title: str | None = None, request_id: str | None = None,
    ) -> dict[str, str]:
        """Record content in the legacy inbox for next-run compatibility."""
        maintain(datetime.now(UTC))
        if not task30_enabled and high_water()[0] != 0:
            raise ToolError("TOMBSTONE_FENCE_REQUIRED")
        if task30_enabled:
            reingress = ReingressGate(runtime_state_root / "reingress.db")
            try:
                reingress.check_content(content.encode("utf-8"))
            except ErasureError as exc:
                raise ToolError(str(exc)) from exc
            finally:
                reingress.close()
        def remember_json(payload: dict[str, object]) -> ToolError:
            return ToolError(json.dumps(payload, sort_keys=True, separators=(",", ":")))

        def written_payload(path: str, cause: str, generation_id: str | None) -> ToolError:
            body: dict[str, object] = {
                "cause": cause,
                "code": WRITTEN_WITH_FOLLOWUP_ERROR,
                "delivery": "written",
                "inbox_path": path,
                "kind": "written_with_followup_error",
                "path": path,
                "retry": "The note is already in the active generation. Do not treat this as not delivered.",
                "retryable": True,
                "written": True,
            }
            if generation_id is not None:
                body["generation_id"] = generation_id
            return remember_json(body)

        def unknown_payload(cause: str) -> ToolError:
            return remember_json({
                "cause": cause,
                "code": WRITE_OUTCOME_UNKNOWN,
                "delivery": "unknown",
                "kind": "unknown",
                "retry": "Retry the same request. Do not treat this as not delivered.",
                "retryable": True,
                "written": None,
            })

        def remember_failure(exc: BaseException) -> ToolError:
            cause = type(exc.__cause__).__name__ if exc.__cause__ is not None else type(exc).__name__
            if isinstance(exc, RememberRejected):
                return ToolError(str(exc))
            state, path = observe_remember(root, content, title, identity)
            if isinstance(exc, InboxModeRestoreError):
                saved = path
                if saved is None and exc.saved is not None:
                    try:
                        saved = exc.saved.resolve().relative_to(root.resolve()).as_posix()
                    except (OSError, ValueError):
                        saved = None
                if state == "present" and saved is not None:
                    return remember_json({
                        "cause": "InboxModeRestoreError",
                        "code": "INBOX_MODE_RESTORE_FAILED",
                        "delivery": "written",
                        "path": saved,
                        "retry": "Restore the inbox directory mode, then retry the same request.",
                        "retryable": True,
                        "written": True,
                    })
                return remember_json({
                    "cause": "InboxModeRestoreError",
                    "code": "INBOX_MODE_RESTORE_FAILED",
                    "delivery": "unknown",
                    "retry": "Restore the inbox directory mode, then retry the same request.",
                    "retryable": True,
                    "written": None,
                })
            if state == "unknown" or state == "conflict":
                return unknown_payload(cause)
            if state == "present" and path is not None:
                return written_payload(path, cause, None)
            return remember_json({
                "cause": type(exc).__name__,
                "code": NOTHING_WRITTEN,
                "delivery": "not_written",
                "kind": "not_written",
                "retryable": False,
                "written": False,
            })

        try:
            identity = "" if request_id is None else remember_request_id(request_id)
        except RememberRejected as exc:
            raise ToolError(str(exc)) from exc
        published_id = None if request_id is None else identity
        if vault_root is not None and not root.is_symlink() and root.name != "vault":
            try:
                return {"inbox_path": write_inbox(root, content, title, published_id).as_posix()}
            except RememberRejected as exc:
                raise ToolError(str(exc)) from exc
            except Exception as exc:
                raise remember_failure(exc) from exc
        mutations = GenerationMutationService.from_config(runtime_config)
        try:
            rel = mutations.remember(content, title, datetime.now(UTC), published_id)
            rel = promote_published(root, rel, title)
        except RememberRejected as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:
            raise remember_failure(exc) from exc
        finally:
            mutations.close()
        return {"inbox_path": rel.as_posix()}

    def sb_generation_status(
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Return active generation and permanent tombstone high-water without content."""
        with pin_generation() as (_current_root, generation):
            current = high_water()
            # The frozen schema-4 readiness call bootstraps with read_fence=null.
            # This global metadata discloses no records or request proofs. Content
            # reads still need a current fence; supplied fences are always verified.
            fence = (None if contract_schema_version == 4 and read_fence is None else
                     require_read_fence(read_fence, "memory_status", "status", current))
            sequence, set_root = current
            pointer_health = "healthy"
            if generation_store is not None:
                manifest = generation_store.active().manifest
                if (manifest.tombstone_sequence, manifest.tombstone_set_root) != current:
                    pointer_health = "tombstone_stale"
            status: ToolResult = {
                "schema_version": 1,
                "provider_instance_id": generation.provider_instance_id,
                "provider_release_sha": config.provider_release_sha,
                "generation_id": generation.generation_id,
                "generation_manifest_digest": generation.generation_manifest_digest,
                "vault_head": generation.vault_head,
                "vault_tree": generation.vault_tree,
                "tombstone_sequence": sequence,
                "tombstone_set_root": set_root,
                "pointer_health": pointer_health,
                "journal_health": "healthy",
                "features": ["memory_effect_write_v2"],
            }
            if contract_schema_version >= 4:
                status.update({
                    "contract_schema_version": contract_schema_version,
                    "contract_digest": _contract_digest(),
                    "features": ["memory_effect_write_v2", "memory_record_identity_v1"]
                    + (["memory_remember_v3"] if contract_schema_version >= 5 else [])
                    + (["memory_cancellation_status_v1"] if contract_schema_version >= 6 else [])
                    + (["memory_cancellation_submit_v1"] if contract_schema_version == 7 else []),
                })
                authorization = write_authorization(fence)
                if authorization is not None:
                    status["write_authorization"] = authorization
            return status

    def sb_request_status(
        request_id: str,
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Return metadata-only global request status and a proof only after proved."""
        with pin_generation() as (_current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_status", "status", current)
            store = RequestStore(requests, maintenance_only=True)
            try:
                status = store.get(request_id)
                observations = store.observations(request_id)
                export_lifecycle = store.exports.get(request_id)
            finally:
                store.close()
            if status is None:
                return bind_read(
                    {"schema_version": 1, "request_id": request_id, "state": "not_found"},
                    generation,
                    current,
                )
            result: ToolResult = {
                "schema_version": 1,
                "request_id": request_id,
                "request_digest": status.identity.request_digest,
                "envelope_digest": status.identity.envelope_digest,
                "idempotency_key": status.identity.idempotency_key,
                "lane_id": status.identity.lane_id,
                "operation": status.identity.operation,
                "state": status.state,
                "phase": status.phase,
                "fence": status.fence,
                "tombstone_sequence": status.identity.tombstone_sequence,
                "tombstone_set_root": status.identity.tombstone_set_root,
                "status_digest": status.status_digest,
            }
            if status.state == "proved" and status.proof_json is not None:
                result["proof"] = json.loads(status.proof_json)
                if observations is not None:
                    result["observations"] = model_object(observations)
            if (
                contract_schema_version >= 4
                and status.identity.operation == "export"
                and export_lifecycle is not None
            ):
                # A concurrent writer can defer physical expiry cleanup. Do not
                # sign stale availability, or invent completed physical disposal.
                if export_lifecycle.state == "available" and parse_instant(export_lifecycle.expires_at) <= datetime.now(UTC):
                    raise ToolError("EXPORT_EXPIRED")
                key_id = config.provider_signing_key_id
                if (
                    key_id is None
                    or provider_private_key is None
                    or status.identity.scope_digest is None
                ):
                    raise ToolError("EFFECT_TARGET_INVALID")
                result["export_status"] = sign_export_status(
                    export_lifecycle,
                    status.identity.scope_digest,
                    key_id,
                    provider_private_key,
                ).as_dict()
            return bind_read(result, generation, current)

    def sb_cancellation_status(
        intent_id: str,
        intent_digest: str,
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Read an exact cancellation result with current status authority and public keys."""
        try:
            return dict(read_cancellation_status(
                requests / "journal.db", intent_id, intent_digest,
                provider_instance_id=config.provider_instance_id, now=datetime.now(UTC),
                read_fence=read_fence, reader_keys=public_keys or {},
                provider_keys=result_public_keys,
                revoked_provider_key_ids=config.revoked_provider_result_key_ids,
            ))
        except (CancellationStatusError, CancellationResultError, DelegationRejected) as exc:
            raise ToolError(str(exc)) from exc

    def sb_submit_cancellation(
        intent: CorrectionCancellationIntentV1,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Accept an authenticated unsent correction cancellation as suppression_pending."""
        try:
            return dict(submit_correction_cancellation(model_object(intent), config=runtime_config,
                load_authority=load_config, clock=lambda: datetime.now(UTC)))
        except (CancellationSubmissionError, ValueError, RuntimeError) as exc:
            # Only bounded machine codes reach the external caller, never paths or raw JSON.
            code = str(exc)
            if not code or len(code) > 96 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789" for c in code):
                code = "CANCELLATION_SUBMISSION_FAILED"
            raise ToolError(code) from exc
        except (OSError, sqlite3.Error) as exc:
            raise ToolError("CANCELLATION_SUBMISSION_FAILED") from exc

    def _contract_digest() -> str:
        filename = "second-brain-mcp-v3.json.sha256" if contract_schema_version == 5 else "second-brain-mcp-v1.json.sha256"
        expected = _REMEMBER_CONTRACT_DIGEST if contract_schema_version == 5 else _TASK32_CONTRACT_DIGEST
        if contract_schema_version == 6:
            filename, expected = "second-brain-mcp-v4.json.sha256", _CANCELLATION_CONTRACT_DIGEST
        if contract_schema_version == 7:
            filename, expected = "second-brain-mcp-v5.json.sha256", _CANCELLATION_SUBMIT_CONTRACT_DIGEST
        sidecar = Path(__file__).resolve().parent.parent / "contracts" / filename
        try:
            value = sidecar.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return expected
        except OSError as exc:
            raise ToolError("SECOND_BRAIN_CONTRACT_MISMATCH") from exc
        if value != expected:
            raise ToolError("SECOND_BRAIN_CONTRACT_MISMATCH")
        return value

    def sb_resolve_memory_target(
        page_id: str,
        exact_record: str,
        source_identity_full: str,
        sensitivity: str = "personal",
        source_owner_class: str = "provider_owned",
        source_owner_id: str = "provider",
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Resolve one exact citation under one shared generation pin."""
        with pin_generation() as (current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_resolve", "resolve", current)
            require_active_high_water(generation, current)
            if sensitivity not in {"public", "personal", "sensitive", "restricted"}:
                raise ToolError("EFFECT_TARGET_INVALID")
            if source_owner_class not in {"provider_owned", "external_read_only"}:
                raise ToolError("EFFECT_TARGET_INVALID")
            selector = MemoryTargetSelectorV1(
                page_id=page_id,
                exact_record=exact_record,
                source_identity_full=source_identity_full,
                sensitivity=cast(
                    Literal["public", "personal", "sensitive", "restricted"], sensitivity
                ),
                source_owner_class=cast(
                    Literal["provider_owned", "external_read_only"], source_owner_class
                ),
                source_owner_id=source_owner_id,
            )
            try:
                target = resolve_memory_target(
                    current_root,
                    generation,
                    selector,
                    owner_digest_key=b"second-brain-owner-fixture",
                    subject_digest_key=b"second-brain-subject-fixture",
                    now=datetime.now(UTC),
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            return cast(ToolResult, target.as_dict())

    def sb_resolve_memory_record(
        record_id: str,
        record_digest: str,
        generation_id: str,
        generation_manifest_digest: str,
        read_fence: dict[str, JsonValue] | None = None,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Resolve only a schema-4 record identity under its exact generation pin."""
        with pin_generation() as (current_root, generation):
            current = high_water()
            require_read_fence(read_fence, "memory_resolve", "resolve", current)
            require_active_high_water(generation, current)
            if (generation.generation_id != generation_id
                    or generation.generation_manifest_digest != generation_manifest_digest):
                raise ToolError("MEMORY_GENERATION_CHANGED")
            try:
                page_id, record = find_record(
                    current_root, generation, (record_id, record_digest)
                )
                target = target_for_record(
                    current_root, generation, (page_id, record, datetime.now(UTC))
                )
            except MemoryRecordError as exc:
                raise ToolError(str(exc)) from exc
            return cast(ToolResult, target.as_dict())

    def accept_request(raw: JsonObject, is_effect: bool) -> ToolResult:
        maintain(datetime.now(UTC))

        def accept() -> MemoryEffectWriteAcceptedV2 | MemoryWriteResultV1 | MemoryWriteResultV3:
            return accept_memory_write_request(
                root,
                requests,
                raw,
                datetime.now(UTC),
                public_keys=public_keys,
                provider_instance_id=config.provider_instance_id,
                revoked_delegations=config.revoked_delegation_ids,
                external_public_keys=external_public_keys,
                barrier_sink=barrier_sink,
                generation_pin=pin_generation() if is_effect else None,
            )

        try:
            result = accept()
        except WriteRequestRejected as exc:
            raise ToolError(
                _write_failure(
                    raw, is_effect, exc.code, cause=None, request_root=requests, vault_root=root
                )
            ) from exc
        except Exception as exc:
            raise ToolError(
                _write_failure(
                    raw,
                    is_effect,
                    NOTHING_WRITTEN,
                    cause=type(exc).__name__,
                    request_root=requests,
                    vault_root=root,
                )
            ) from exc
        if isinstance(result, MemoryEffectWriteAcceptedV2):
            return cast(ToolResult, result.model_dump(mode="json"))
        return cast(ToolResult, asdict(result))

    def sb_write_request(
        request: MemoryWriteRequest,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Accept the exact closed V1/V2 request union into the stable queue."""
        raw = cast(JsonObject, request.model_dump(mode="json"))
        return accept_request(raw, isinstance(request, MemoryEffectWriteRequestV2))

    def sb_write_remember_request(
        request: MemoryRememberWriteRequest,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Accept closed V1/V2 requests or explicit plain-text-v1 remember V3."""
        raw = cast(JsonObject, request.model_dump(mode="json"))
        return accept_request(raw, isinstance(request, MemoryEffectWriteRequestV2))

    sb_write_remember_request.__name__ = "sb_write_request"

    def require_legacy_genesis() -> None:
        if high_water()[0] != 0:
            raise ToolError("TOMBSTONE_FENCE_REQUIRED")

    @contextmanager
    def pin_local_search() -> Generator[Path, None, None]:
        """Pin one local search/read without accepting a caller fence.

        Legacy Task29 remains keyless. Desktop still rejects an unsealed vault
        or a restored stale snapshot. Check again before returning so a journal
        change cannot leak collected hits. Signed/scoped profiles retain their
        separate caller-authentication fences.
        """
        with pin_generation() as (current_root, generation):
            current = high_water()
            if generation_store is None:
                require_legacy_genesis()
            else:
                require_active_high_water(generation, current)
            yield current_root
            if high_water() != current:
                raise ToolError("TOMBSTONE_SET_STALE")
            require_active_high_water(generation, current)

    def legacy_search(query: str, limit: int = 10) -> dict[str, list[LegacySearchHitDict]]:
        """Search the compiled wiki, daily briefs, and conflict pages for `query`.

        Use this to answer questions about what the user has recorded before.
        Returns ranked sections with a snippet and the `page_id` to pass to
        `sb_read_page`.
        """
        _ = query_plan(query)
        with pin_local_search() as current_root:
            hits = SearchIndex(vault_root=current_root, hybrid=config.search_hybrid,
                               registry_path=Path(config.knowledge_registry) if "knowledge_registry" in config.raw else None,
                                min_similarity=config.search_min_similarity).search(query, limit, scope="reference")
            return {"results": [{"page_id": hit.page_id, "section": hit.section,
                "snippet": hit.snippet, "score": hit.score} for hit in hits]}

    def legacy_read_page(id: str) -> dict[str, dict[str, str] | str]:
        """Read one committed page whole, with its citation frontmatter.

        `id` is a `page_id` from `sb_search`, `sb_recent_changes`, or
        `sb_open_conflicts` (`daily/2026-08-26`, `conflicts/<slug>`, or a bare
        wiki id). Read the page before quoting it; snippets are truncated.
        """
        with pin_generation() as (current_root, _generation):
            require_legacy_genesis()
            try:
                page = read_page(current_root, id)
            except (PathEscapeError, PageNotFoundError) as exc:
                raise ToolError(str(exc)) from exc
            return page.as_dict()

    def legacy_recent_changes(days: int = 7) -> dict[str, list[dict[str, str]]]:
        """List pages added, modified, or deleted in the last `days` days.

        Use this for "what changed" or "what have I been working on" questions,
        or to find the newest page before reading it.
        """
        with pin_generation() as (current_root, _generation):
            require_legacy_genesis()
            return {"changes": [row.as_dict() for row in recent_changes(
                current_root, days, journal_path=Path(runtime_config.state_root) / "generation-journal.db")]}

    def legacy_open_conflicts() -> dict[str, list[dict[str, str]]]:
        """List unresolved contradictions between recorded sources.

        Each row names the conflicted `page_id`. Check this before stating a
        fact from the wiki as settled.
        """
        with pin_generation() as (current_root, _generation):
            require_legacy_genesis()
            return {"conflicts": [row.as_dict() for row in open_conflicts(current_root)]}

    def legacy_remember(
        content: str, title: str | None = None, request_id: str | None = None,
    ) -> dict[str, str]:
        """Record `content` as a note for the second brain to absorb.

        This is the only write. Use it whenever the user says to remember,
        note, or record something, including personal details. The note lands
        in the vault inbox and is picked up by the next ingest run; it does not
        appear in search immediately. Pass the same request_id to retry.
        """
        return sb_remember(content, title, request_id)

    def legacy_write_request(request: MemoryWriteRequestModel) -> MemoryWriteResultModel:
        """Accept one closed JARVIS memory request into the pending inbox queue."""
        require_legacy_genesis()
        raw = cast(JsonObject, request.model_dump(mode="json"))
        return MemoryWriteResultModel.model_validate(accept_request(raw, False))

    def desktop_search(query: str, limit: int = 10, scope: Literal["active", "candidate", "reference"] = "reference") -> dict[str, list[SearchHitDict]]:
        """Search cited knowledge, distinguishing verified and reference results."""
        _ = query_plan(query)
        with pin_local_search() as current_root:
            return {"results": [hit.as_dict() for hit in SearchIndex(current_root, hybrid=config.search_hybrid,
                registry_path=Path(config.knowledge_registry) if "knowledge_registry" in config.raw else None,
                                min_similarity=config.search_min_similarity).search(query, limit, scope=scope)]}

    def sb_run() -> RunOutcomeDict:
        """Immediately process explicit capture using the single writer pipeline."""
        return _run_outcome(run_all(runtime_config, runtime_config.configured_source_ids))

    if initial_scoped_policy is not None:
        if generation_store is None or not public_keys:
            raise ValueError("MEMORY_SCOPED_CONFIG_INVALID")

        scoped_v5 = os.environ.get(_CONTRACT_PROFILE_ENV) == "scoped-record-read-v5"
        scoped_v4 = scoped_v5 or os.environ.get(_CONTRACT_PROFILE_ENV) == "scoped-record-read-v4"
        scoped_v3 = scoped_v4 or os.environ.get(_CONTRACT_PROFILE_ENV) == "scoped-record-read-v3"
        scoped_v2 = scoped_v3 or os.environ.get(_CONTRACT_PROFILE_ENV) == "scoped-record-read-v2"
        if initial_scoped_policy.identity[2] is None and not scoped_v2:
            raise ValueError("MEMORY_SCOPED_CONFIG_INVALID")

        def scoped_request(method: str, arguments: JsonObject, read_fence: dict[str, JsonValue],
            access_claim: dict[str, JsonValue], reader: Callable[[Path, GenerationIdentityV1, SourceAccess], dict[str, object]],
        ) -> dict[str, object]:
            try:
                with pin_generation() as (current_root, generation):
                    current = high_water()
                    policy = current_scoped_policy(config, initial_scoped_policy)
                    context = AccessContext(config.provider_instance_id, *policy.identity,
                        "memory_status" if method in {"sb_generation_status", "sb_request_status"} else "memory_read", access_request_digest(method, arguments), *current)
                    scope = verify_access_claim(access_claim, read_fence, policy.public_keys(), context, datetime.now(UTC))
                    require_active_high_water(generation, current)
                    payload = reader(current_root, generation, scope)
                    if current_scoped_policy(config, initial_scoped_policy) != policy or high_water() != current:
                        raise MemoryAccessError("MEMORY_ACCESS_UNAVAILABLE")
                    require_active_high_water(generation, current)
                    _ = verify_access_claim(access_claim, read_fence, policy.public_keys(), context, datetime.now(UTC))
                    return {"profile": "scoped-record-read-v5" if scoped_v5 else "scoped-record-read-v4" if scoped_v4 else "scoped-record-read-v3" if scoped_v3 else "scoped-record-read-v2" if scoped_v2 else "scoped-record-read-v1", "request_digest": context.request_digest,
                        "access_claim_digest": access_claim_binding(access_claim), **payload,
                        **generation_read_binding(generation, current).as_dict()}
            except (ValueError, OSError, PathEscapeError) as exc:
                raise ToolError("MEMORY_SCOPED_READ_DENIED") from exc

        def scoped_read_page(id: str, read_fence: dict[str, JsonValue], access_claim: dict[str, JsonValue]) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Read classified records under an exact signed request and pinned session scope."""
            def read(current_root: Path, generation: GenerationIdentityV1, scope: SourceAccess) -> dict[str, object]:
                page = classified_page(current_root, id, generation)
                require_scope(page, scope)
                if (page.tombstone_sequence, page.tombstone_set_root) != high_water():
                    raise MemoryAccessError("MEMORY_ACCESS_UNAVAILABLE")
                return {"page_id": page.page_id, "content_digest": page.content_digest,
                        "records": [record.as_dict() for record in page.records],
                        **({"page_access": page_access_projection(page)} if scoped_v3 else {})}
            return scoped_request("sb_read_page", {"id": id}, read_fence, access_claim, read)

        def scoped_search(query: str, read_fence: dict[str, JsonValue], access_claim: dict[str, JsonValue], limit: int = 10) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Search only classified records in the signed project scope; limit 1 to 50."""
            return scoped_request("sb_search", {"query": query, "limit": limit}, read_fence, access_claim,
                lambda root, generation, scope: {"results": search_scoped_records(root, generation, scope, query, limit)})

        def scoped_generation_status(read_fence: dict[str, JsonValue], access_claim: dict[str, JsonValue]) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Return authorized active generation health without page content."""
            return scoped_request("sb_generation_status", {}, read_fence, access_claim,
                lambda root, generation, scope: {"schema_version": 1, "pointer_health": "healthy", "journal_health": "healthy"})

        def scoped_request_status(request: dict[str, JsonValue], read_fence: dict[str, JsonValue], access_claim: dict[str, JsonValue]) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Read historical request metadata under current signed scope; no renewed write authority."""
            from sb.scoped_request_status import read_scoped_request_status
            def read(_root: Path, _generation: GenerationIdentityV1, scope: SourceAccess) -> dict[str, object]:
                store = RequestStore(requests, maintenance_only=True)
                try:
                    return {"request_status": read_scoped_request_status(store, request,
                        expected_provider=config.provider_instance_id, clock=lambda: datetime.now(UTC),
                        resolve_scope=lambda _at: scope, include_acceptance=scoped_v5)}
                finally:
                    store.close()
            return scoped_request("sb_request_status", {"request": request}, read_fence, access_claim, read)

        if scoped_v2:
            _ = server.tool(name="sb_generation_status")(scoped_generation_status)
        if scoped_v4:
            _ = server.tool(name="sb_request_status")(scoped_request_status)
        _ = server.tool(name="sb_read_page")(scoped_read_page)
        _ = server.tool(name="sb_search")(scoped_search)
        return server

    if desktop:
        _ = server.tool(name="sb_run")(sb_run)
    _ = server.tool(name="sb_search")(desktop_search if desktop else sb_search if task30_enabled else legacy_search)
    _ = server.tool(name="sb_read_page")(sb_read_page if task30_enabled else legacy_read_page)
    _ = server.tool(name="sb_recent_changes")(
        sb_recent_changes if task30_enabled else legacy_recent_changes
    )
    _ = server.tool(name="sb_open_conflicts")(
        sb_open_conflicts if task30_enabled else legacy_open_conflicts
    )
    _ = server.tool(name="sb_remember")(sb_remember if task30_enabled else legacy_remember)
    _ = server.tool(name="sb_write_request")(
        sb_write_remember_request if contract_schema_version >= 5 else sb_write_request if task30_enabled else legacy_write_request
    )
    if task30_enabled:
        _ = server.tool(name="sb_generation_status")(sb_generation_status)
        _ = server.tool(name="sb_request_status")(sb_request_status)
        if contract_schema_version >= 6:
            _ = server.tool(name="sb_cancellation_status")(sb_cancellation_status)
        if contract_schema_version == 7:
            _ = server.tool(name="sb_submit_cancellation")(sb_submit_cancellation)
        resolver = sb_resolve_memory_record if contract_schema_version >= 4 else sb_resolve_memory_target
        _ = server.tool(name="sb_resolve_memory_target")(resolver)
    ontology_enabled = (
        enable_ontology
        if enable_ontology is not None
        else os.environ.get("SB_MCP_ONTOLOGY") == "1"
    )
    if ontology_enabled:
        def sb_ontology_query(
            query: str,
            allow_sources: list[str] | None = None,
            scope: str = "vault",
            include_superseded: bool = False,
            limit: int = 15,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Read-only ontology entity & 1-hop relation query with fact-level supersede filtering."""
            from sb.ecosystem_context import ontology_state_path
            from sb.ontology_bridge import query_ontology_state
            from sb.ontology_indexer import DEFAULT_VAULT_SOURCES
            from sb.search import _life_hit_allowed

            sources = [s for s in (allow_sources or []) if isinstance(s, str) and s]
            if scope == "vault" and not sources:
                sources = list(DEFAULT_VAULT_SOURCES)
            state_path = ontology_state_path(state_root=Path(config.state_root))
            if state_path is None:
                return {"query": query, "state_loaded": False, "ontology_hits": [], "relations": []}
            return query_ontology_state(
                state_path,
                query,
                allowed_sources=tuple(sources),
                include_superseded=include_superseded,
                limit=max(min(limit, 50), 1),
                visible=lambda page_id: _life_hit_allowed(Path(config.vault_root), page_id),
            ).as_dict()

        def sb_hybrid_recall(
            query: str,
            allow_sources: list[str] | None = None,
            scope: str = "vault",
            include_superseded: bool = False,
            limit: int = 10,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Read-only hybrid vault FTS + recall_intent + ontology graph recall."""
            from sb.ecosystem_context import ontology_state_path
            from sb.ontology_bridge import hybrid_graph_recall
            from sb.ontology_indexer import DEFAULT_VAULT_SOURCES
            from sb.runtime_access import read_root

            sources = [s for s in (allow_sources or []) if isinstance(s, str) and s]
            if scope == "vault" and not sources:
                sources = list(DEFAULT_VAULT_SOURCES)
            state_path = ontology_state_path(state_root=Path(config.state_root))
            with read_root(config) as pinned:
                return hybrid_graph_recall(
                    pinned,
                    query,
                    state_path=state_path,
                    allowed_sources=tuple(sources),
                    include_superseded=include_superseded,
                    limit=max(min(limit, 50), 1),
                )

        def sb_recall4(
            query: str,
            limit: int = 10,
            token_budget: int | None = None,
            use_reranker: bool = True,
            include_superseded: bool = False,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """4-way parallel recall (BM25 + ONNX semantic + ontology graph + temporal) with RRF & reranking."""
            from sb.ecosystem_context import ontology_state_path
            from sb.recall_4way import recall_4way
            from sb.runtime_access import read_root

            state_root = Path(config.state_root)
            with read_root(config) as pinned:
                return recall_4way(
                    pinned,
                    query,
                    state_root=state_root,
                    ontology_state=ontology_state_path(state_root=state_root),
                    use_reranker=use_reranker,
                    include_superseded=include_superseded,
                    limit=max(min(limit, 50), 1),
                    token_budget=token_budget,
                ).as_dict()

        def sb_reflect(
            query: str,
            limit: int = 8,
            token_budget: int = 2500,
            use_reranker: bool = True,
            include_superseded: bool = False,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Multi-step reflection combining 4-way recall, observations, mental models, and causal chains."""
            from sb.ecosystem_context import ontology_state_path
            from sb.reflect import reflect_memory
            from sb.runtime_access import read_root

            state_root = Path(config.state_root)
            with read_root(config) as pinned:
                return reflect_memory(
                    pinned,
                    query,
                    state_root=state_root,
                    ontology_state=ontology_state_path(state_root=state_root),
                    use_reranker=use_reranker,
                    include_superseded=include_superseded,
                    limit=max(min(limit, 30), 1),
                    token_budget=max(min(token_budget, 12000), 200),
                ).as_dict()

        def sb_observations(
            query: str = "",
            kind: str | None = None,
            limit: int = 10,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Query consolidated evidence-backed observations with proof_count and revision history."""
            from sb.observations import query_observations

            return query_observations(
                query,
                state_root=Path(config.state_root),
                kind=kind,
                limit=max(min(limit, 50), 1),
            )

        def sb_mental_models(
            slug: str | None = None,
            tag: str | None = None,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Read pre-computed standing Mental Models / Living Pages with zero retrieval latency."""
            from sb.mental_models import get_mental_model, list_mental_models

            state_root = Path(config.state_root)
            if slug:
                entry = get_mental_model(slug, state_root=state_root)
                return {"found": entry is not None, "model": entry}
            models = list_mental_models(state_root=state_root, tag=tag)
            return {
                "total": len(models),
                "models": [
                    {
                        "slug": m.get("slug"),
                        "title": m.get("title"),
                        "tags": m.get("tags"),
                        "refreshed_at": m.get("refreshed_at"),
                        "supporting_pages": len(m.get("supporting_pages") or []),
                    }
                    for m in models
                ],
            }

        def sb_agent_retain(
            summary: str,
            repo: str | None = None,
            decisions: list[str] | None = None,
            defense_mode: str = "redact",
            include_pii: bool = False,
        ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
            """Queue a Memory-Defense-protected coding agent learning in the vault inbox.

            The repository learning bank that session start reads is not updated; `sb agent retain` writes that one.
            """
            from sb.memory_defense import DefenseMode, DefensePolicy, defend_text

            mode: DefenseMode = "block" if defense_mode == "block" else "redact"
            policy = DefensePolicy(mode=mode, include_pii=include_pii)
            cleaned, defense = defend_text(summary.strip(), policy=policy)
            findings = len(defense.findings)
            decision_lines: list[str] = []
            for decision in decisions or []:
                if decision.strip():
                    safe, checked = defend_text(decision.strip(), policy=policy)
                    findings += len(checked.findings)
                    decision_lines.append(safe)
            body = cleaned if not decision_lines else f"{cleaned}\n\n" + "\n".join(decision_lines)
            title = f"agent retain {repo.strip()}" if repo and repo.strip() else "agent retain"
            remembered = sb_remember(body, title)
            return {
                "queued": True,
                "surface": "inbox",
                **remembered,
                "learning_bank_updated": False,
                "defense_mode": defense.mode,
                "defense_findings": findings,
            }

        _ = server.tool(name="sb_ontology_query")(sb_ontology_query)
        _ = server.tool(name="sb_hybrid_recall")(sb_hybrid_recall)
        _ = server.tool(name="sb_recall4")(sb_recall4)
        _ = server.tool(name="sb_reflect")(sb_reflect)
        _ = server.tool(name="sb_observations")(sb_observations)
        _ = server.tool(name="sb_mental_models")(sb_mental_models)
        _ = server.tool(name="sb_agent_retain")(sb_agent_retain)
    return server



def _personal_memory_server(config: Config) -> MCPServer:
    """sb_recall only. Obligation tools stay on personal-memory-v2."""
    from sb.life_config import LifeInputError, settings

    try:
        enabled = "contextual_recall" in settings(config).flags
    except LifeInputError:
        enabled = False
    if not enabled:
        raise RuntimeError(_PERSONAL_MEMORY_UNSUPPORTED)
    server = MCPServer("second-brain", description=_PERSONAL_MEMORY_PROFILE)

    def sb_recall(
        query: str,
        namespace: str = "personal",
        source_ids: list[str] | None = None,
        time_range: dict[str, str] | None = None,
        limit: int = 5,
    ) -> Annotated[dict[str, object], "# noqa: OBJECT_OK"]:
        """Read-only personal recall. Does not open a company database."""
        return _sb_recall(config, query, namespace, source_ids, time_range, limit)

    _ = server.tool(name="sb_recall")(sb_recall)
    return server


def _sb_recall(
    config: Config,
    query: str,
    namespace: str,
    source_ids: list[str] | None,
    time_range: dict[str, str] | None,
    limit: int,
) -> dict[str, object]:
    from sb.life_api_reads import recall_request
    from sb.life_config import LifeInputError, policies
    from sb.life_http import LifeActor
    from sb.source_coverage import coverage_by_source

    if type(limit) is not int or not 1 <= limit <= 20:
        raise ToolError("RECALL_LIMIT_INVALID")
    if not isinstance(query, str) or not query.strip() or len(query.encode()) > 4096:
        raise ToolError("RECALL_QUERY_INVALID")
    if not isinstance(namespace, str) or not namespace:
        raise ToolError("RECALL_NAMESPACE_INVALID")
    binding = {
        "profile": _PERSONAL_MEMORY_PROFILE,
        "provider_instance_id": config.provider_instance_id,
    }
    if namespace != "personal":
        return _recall_body("unavailable", ["NAMESPACE_UNAVAILABLE"], binding, None, ())
    try:
        available = policies(config)
    except LifeInputError as exc:
        return _recall_body("unavailable", [exc.code], binding, None, ())
    selected = tuple(available) if source_ids is None else tuple(source_ids)
    if source_ids is not None and (
        not selected or any(not isinstance(item, str) or item not in available for item in selected)
    ):
        raise ToolError("LIFE_SOURCE_NOT_ALLOWED")
    scopes = tuple(sorted({scope for name in selected for scope in available[name].scopes}))
    actor = LifeActor(selected, scopes, client=False)
    root = Path(config.vault_root)
    revisions = tuple(sorted({available[name].policy_revision for name in selected}))
    policy_revision = revisions[0] if len(revisions) == 1 else None
    if not (root / ".sb" / "ledger.db").is_file():
        return _recall_body(
            "unavailable", ["LIFE_NOT_INITIALIZED"], binding, policy_revision, selected
        )
    rows = coverage_by_source(root)
    last_states: list[str] = []
    incomplete = False
    source_unavailable = False
    for name in selected:
        row = rows.get(name)
        state = None if row is None else row.get("last_state")
        last_states.append("missing" if not isinstance(state, str) else state)
        if state == "unavailable":
            source_unavailable = True
        elif row is None or row.get("exhausted") is not True or state != "ok":
            incomplete = True
    if source_unavailable:
        return _recall_body(
            "unavailable", ["SOURCE_UNAVAILABLE"], binding, policy_revision, selected, last_states
        )
    if incomplete:
        return _recall_body(
            "coverage_incomplete",
            ["COVERAGE_INCOMPLETE"],
            binding,
            policy_revision,
            selected,
            last_states,
        )
    data: JsonObject = {"query": query, "limit": limit, "trigger": "explicit_question"}
    end = None if time_range is None else time_range.get("end")
    if isinstance(end, str) and "T" in end:
        data["as_of"] = end
    try:
        raw = recall_request(config, root, actor, data, now=datetime.now(UTC))
    except LifeInputError as exc:
        if exc.code == "LIFE_WORKSET_TOO_LARGE":
            return _recall_body(
                "coverage_incomplete",
                [exc.code],
                binding,
                policy_revision,
                selected,
                last_states,
            )
        if exc.code in {
            "LIFE_QUERY_INVALID",
            "LIFE_LIMIT_INVALID",
            "LIFE_AS_OF_INVALID",
            "LIFE_UNKNOWN_FIELD",
            "LIFE_TRIGGER_INVALID",
        }:
            raise ToolError(exc.code) from None
        return _recall_body("unavailable", [exc.code], binding, policy_revision, selected, last_states)
    hits = raw.get("hits")
    if not isinstance(hits, list):
        return _recall_body(
            "unavailable", ["RECALL_SHAPE_INVALID"], binding, policy_revision, selected, last_states
        )
    mapped = [_evidence_ref(hit) if isinstance(hit, dict) else None for hit in hits]
    if any(ref is None for ref in mapped):
        return _recall_body(
            "ambiguous", ["EVIDENCE_INCOMPLETE"], binding, policy_revision, selected, last_states
        )
    refs = tuple(ref for ref in mapped if ref is not None)
    if not refs:
        return _recall_body("not_found", ["NO_MATCH"], binding, policy_revision, selected, last_states)
    if len(refs) > 1:
        titles = tuple(
            hit["title"] for hit in hits if isinstance(hit, dict) and isinstance(hit.get("title"), str)
        )
        return _recall_body(
            "ambiguous",
            ["MULTIPLE_MATCHES"],
            binding,
            policy_revision,
            selected,
            last_states,
            refs,
            titles[1:],
        )
    text = hits[0].get("text") if isinstance(hits[0], dict) else None
    if not isinstance(text, str) or not text:
        return _recall_body("ambiguous", ["ANSWER_WITHOUT_TEXT"], binding, policy_revision, selected, last_states, refs)
    return _recall_body(
        "answered", [], binding, policy_revision, selected, last_states, refs, answer=text
    )


def _evidence_ref(hit: Mapping[str, object]) -> dict[str, object] | None:
    evidence = hit.get("evidence")
    revision = hit.get("revision")
    event_id = hit.get("event_id")
    if not isinstance(evidence, dict) or not isinstance(event_id, str) or type(revision) is not int:
        return None
    digest = evidence.get("raw_digest")
    span = hit.get("occurred_start") or hit.get("recorded_at")
    if not isinstance(digest, str) or not isinstance(span, str) or not span:
        return None
    return {
        "observation_id": event_id,
        "full_source_hash": digest,
        "exact_locator": f"{event_id}#{revision}",
        "byte_or_time_span": span,
        "namespace": "personal",
        "revision": revision,
    }


def _recall_body(
    state: str,
    reasons: list[str],
    binding: dict[str, str],
    policy_revision: str | None,
    sources: tuple[str, ...],
    last_states: list[str] | None = None,
    refs: tuple[dict[str, object] | None, ...] = (),
    alternatives: tuple[str, ...] = (),
    answer: str | None = None,
) -> dict[str, object]:
    clean = tuple(ref for ref in refs if ref is not None)
    return {
        "schema_version": 1,
        "state": state,
        "answer": answer,
        "evidence_refs": list(clean),
        "alternatives": list(alternatives),
        "coverage": {
            "exhausted": state in {"answered", "ambiguous", "not_found"},
            "last_states": [] if last_states is None else last_states,
            "sources": list(sources),
        },
        "generation_binding": binding,
        "policy_revision": policy_revision,
        "model_revision": None,
        "uncertainty_reasons": reasons,
    }



def main() -> None:
    """Run the MCP server on stdio."""
    parser = argparse.ArgumentParser(prog="python -m sb.mcp")
    _ = parser.add_argument("--test-control-socket")
    arguments = parser.parse_args(sys.argv[1:])
    control_value = vars(arguments).get("test_control_socket")
    control = control_value if isinstance(control_value, str) else None
    sink = None if control is None else UnixBarrierSink(Path(control))
    if sink is not None:
        sink.await_trigger("mcp")
    try:
        anyio.run(build_server(barrier_sink=sink).run_stdio_async)
    finally:
        if sink is not None:
            sink.close()


def _split_md(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        return "", text
    rest = text[3:].lstrip("\n")
    end = rest.find("\n---")
    if end < 0:
        return "", text
    return rest[:end], rest[end + 4 :].lstrip("\n")


def _conflict_page(stem: str) -> str:
    if len(stem) >= 11 and stem[4] == "-" and stem[7] == "-" and stem[10] == "-":
        return stem[11:]
    return stem


def _summary(text: str) -> str:
    _, body = _split_md(text)
    for line in body.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped[:120]
    return ""


if __name__ == "__main__":
    main()
