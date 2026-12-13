"""argparse CLI for the second-brain pipeline. Thin: parse, dispatch, print."""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from time import monotonic
from typing import Final

from pydantic import TypeAdapter

from sb.cli_cancellation import apply_cancellation
from sb.cli_requests import apply_requests_once
from sb.config import ConfigValueError, load_config
from sb.effect_values import JsonObject, JsonValue
from sb.generation_runtime import GenerationMutationService, GenerationOperation
from sb.generations import GenerationError
from sb.governance import GovernanceError, collect_orphans, retention_report, source_status
from sb.inbox import RememberRejected, promote_published
from sb.metrics import record_command
from sb.metrics import summary as metrics_summary
from sb.ops import (
    OperationError,
    migrate_status,
    restore_backup,
    retry_failed,
    status_snapshot,
)
from sb.ops import (
    doctor as run_doctor,
)
from sb.pipeline import read_status, run_all, run_brief, run_compile, run_ingest
from sb.postcompact_hook import PostCompactHookError, confirm_delivery, handle_postcompact
from sb.refresh_receipt import RefreshReceiptError, publish_refresh_receipt
from sb.runtime_access import mutate_root, read_config
from sb.search import SearchIndex
from sb.search_errors import GenerationIndexError, SearchQueryError
from sb.store.ledger import rebuild_from_vault
from sb.vault import Vault, VaultLintError, init_vault
from sb.vault_owner import VaultOwnerMismatch, require_vault_owner

_ARG_VALUE: Final = TypeAdapter[JsonValue](JsonValue)


class Command(StrEnum):
    LIFE = "life"
    INIT = "init"
    IDENTITY = "identity"
    INGEST = "ingest"
    COMPILE = "compile"
    BRIEF = "brief"
    RUN = "run"
    STATUS = "status"
    ROLLBACK = "rollback"
    DOCTOR = "doctor"
    MCP = "mcp"
    SEARCH = "search"
    REMEMBER = "remember"
    RETRY = "retry"
    BACKUP = "backup"
    VERIFY_BACKUP = "verify-backup"
    RESTORE = "restore"
    MIGRATE = "migrate"
    RESOLVE = "resolve"
    SUPERSEDE = "supersede"
    UNSUPERSEDE = "unsupersede"
    WEB = "web"
    SOURCES = "sources"
    RETENTION = "retention"
    GC = "gc"
    METRICS = "metrics"
    ONTOLOGY = "ontology"
    SEMANTIC = "semantic"
    RECALL4 = "recall4"
    DEFENSE = "defense"
    OBSERVATIONS = "observations"
    MENTAL_MODELS = "mental-models"
    REFLECT = "reflect"
    AGENT_HOOK = "agent-hook"
    APPLY_CANCELLATION = "apply-cancellation"
    APPLY_REQUESTS = "apply-requests"
    MAINTAIN = "maintain"
    POSTCOMPACT_HOOK = "postcompact-hook"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sb")
    sub = parser.add_subparsers(dest="command")
    from sb.life_cli import configure_parser

    configure_parser(sub.add_parser(Command.LIFE.value, help="개인 생활기록·질문·브리핑·복구"))
    _ = sub.add_parser(Command.INIT.value)
    _ = sub.add_parser(Command.IDENTITY.value)
    ingest = sub.add_parser(Command.INGEST.value)
    _ = ingest.add_argument("--source")
    _ = ingest.add_argument(
        "--limit",
        type=int,
        help="maximum source items attempted; the configured unit budget also applies",
    )
    compile_cmd = sub.add_parser(Command.COMPILE.value)
    _ = compile_cmd.add_argument("--llm")
    _ = compile_cmd.add_argument("--dry-run", action="store_true")
    _ = compile_cmd.add_argument("--state-report", action="store_true")
    brief = sub.add_parser(Command.BRIEF.value)
    _ = brief.add_argument("--llm")
    _ = sub.add_parser(Command.RUN.value)
    status = sub.add_parser(Command.STATUS.value)
    _ = status.add_argument("--json", action="store_true")
    rollback = sub.add_parser(Command.ROLLBACK.value)
    _ = rollback.add_argument("run_id")
    doctor = sub.add_parser(Command.DOCTOR.value)
    _ = doctor.add_argument("--rebuild-ledger", action="store_true")
    _ = doctor.add_argument("--json", action="store_true")
    _ = sub.add_parser(Command.MCP.value)
    search_cmd = sub.add_parser(Command.SEARCH.value)
    _ = search_cmd.add_argument("query")
    _ = search_cmd.add_argument("--limit", type=int)
    _ = search_cmd.add_argument("--json", action="store_true")
    _ = search_cmd.add_argument(
        "--kind",
        action="append",
        choices=("wiki", "daily", "conflicts"),
    )
    _ = search_cmd.add_argument("--status")
    _ = search_cmd.add_argument("--updated-from")
    _ = search_cmd.add_argument("--updated-to")
    _ = search_cmd.add_argument(
        "--scope",
        choices=("active", "candidate", "reference"),
        default=None,
    )
    remember = sub.add_parser(Command.REMEMBER.value)
    _ = remember.add_argument("content")
    _ = remember.add_argument("--title")
    _ = remember.add_argument("--request-id")
    cancellation = sub.add_parser(Command.APPLY_CANCELLATION.value)
    _ = cancellation.add_argument("--intent-id", required=True)
    apply_requests = sub.add_parser(Command.APPLY_REQUESTS.value)
    _ = apply_requests.add_argument("--once", action="store_true")
    _ = apply_requests.add_argument("--test-control-socket")
    maintain = sub.add_parser(Command.MAINTAIN.value)
    _ = sub.add_parser(Command.POSTCOMPACT_HOOK.value)
    _ = maintain.add_argument("--once", action="store_true")
    _ = maintain.add_argument(
        "--restore-workspace", help="explicit private restore workspace to clean"
    )
    retry = sub.add_parser(Command.RETRY.value)
    _ = retry.add_argument("--stage", choices=("compile", "conflict", "brief"))
    _ = retry.add_argument("--limit", type=int)
    backup = sub.add_parser(Command.BACKUP.value)
    _ = backup.add_argument("destination", nargs="?")
    verification = sub.add_parser(Command.VERIFY_BACKUP.value)
    _ = verification.add_argument("archive")
    restore = sub.add_parser(Command.RESTORE.value)
    _ = restore.add_argument("archive")
    _ = restore.add_argument("--to")
    _ = restore.add_argument("--force", action="store_true")
    migrate = sub.add_parser(Command.MIGRATE.value)
    group = migrate.add_mutually_exclusive_group()
    _ = group.add_argument("--check", action="store_true")
    _ = group.add_argument("--apply", action="store_true")
    resolve = sub.add_parser(Command.RESOLVE.value)
    _ = resolve.add_argument("conflict_id")
    _ = resolve.add_argument(
        "--decision",
        required=True,
        choices=("keep-left", "keep-right", "note"),
    )
    _ = resolve.add_argument("--note", default="")
    supersede = sub.add_parser(Command.SUPERSEDE.value)
    _ = supersede.add_argument("page_id")
    _ = supersede.add_argument("--by", required=True)
    _ = supersede.add_argument("--reason", required=True)
    unsupersede = sub.add_parser(Command.UNSUPERSEDE.value)
    _ = unsupersede.add_argument("page_id")
    web = sub.add_parser(Command.WEB.value)
    _ = web.add_argument("--host", default="127.0.0.1")
    _ = web.add_argument("--port", type=int, default=8765)
    sources = sub.add_parser(Command.SOURCES.value)
    _ = sources.add_argument("--json", action="store_true")
    retention = sub.add_parser(Command.RETENTION.value)
    _ = retention.add_argument("--json", action="store_true")
    gc = sub.add_parser(Command.GC.value)
    _ = gc.add_argument("--apply", action="store_true")
    _ = gc.add_argument("--confirm", action="store_true")
    _ = gc.add_argument("--storage", action="store_true", help="prune old releases and GFS backups")
    _ = gc.add_argument("--json", action="store_true")
    metrics = sub.add_parser(Command.METRICS.value)
    _ = metrics.add_argument("--limit", type=int, default=1000)
    _ = metrics.add_argument("--json", action="store_true")
    ontology = sub.add_parser(Command.ONTOLOGY.value, help="build, inspect, or query the vault ontology graph")
    ont_sub = ontology.add_subparsers(dest="ontology_action", required=True)
    ont_build = ont_sub.add_parser("build")
    _ = ont_build.add_argument("--output")
    _ = ont_build.add_argument("--json", action="store_true")
    ont_stats = ont_sub.add_parser("stats")
    _ = ont_stats.add_argument("--state")
    _ = ont_stats.add_argument("--json", action="store_true")
    ont_query = ont_sub.add_parser("query")
    _ = ont_query.add_argument("query")
    _ = ont_query.add_argument("--state")
    _ = ont_query.add_argument("--allow-source", action="append", default=[])
    _ = ont_query.add_argument("--vault-sources", action="store_true")
    _ = ont_query.add_argument("--include-superseded", action="store_true")
    _ = ont_query.add_argument("--hops", type=int, default=1)
    _ = ont_query.add_argument("--limit", type=int, default=15)
    _ = ont_query.add_argument("--json", action="store_true")

    sem = sub.add_parser(Command.SEMANTIC.value, help="lightweight ONNX semantic embeddings & reranker")
    sem_sub = sem.add_subparsers(dest="semantic_action", required=True)
    sem_warm = sem_sub.add_parser("warmup")
    _ = sem_warm.add_argument("--no-reranker", action="store_true")
    _ = sem_warm.add_argument("--json", action="store_true")
    sem_build = sem_sub.add_parser("build")
    _ = sem_build.add_argument("--batch-size", type=int, default=32)
    _ = sem_build.add_argument("--max-pages", type=int)
    _ = sem_build.add_argument("--json", action="store_true")
    sem_stats = sem_sub.add_parser("stats")
    _ = sem_stats.add_argument("--json", action="store_true")
    sem_query = sem_sub.add_parser("query")
    _ = sem_query.add_argument("query")
    _ = sem_query.add_argument("--limit", type=int, default=10)
    _ = sem_query.add_argument("--include-superseded", action="store_true")
    _ = sem_query.add_argument("--json", action="store_true")

    r4 = sub.add_parser(Command.RECALL4.value, help="4-way parallel recall (BM25 + Semantic + Graph + Temporal)")
    _ = r4.add_argument("query")
    _ = r4.add_argument("--limit", type=int, default=10)
    _ = r4.add_argument("--token-budget", type=int)
    _ = r4.add_argument("--no-rerank", action="store_true")
    _ = r4.add_argument("--include-superseded", action="store_true")
    _ = r4.add_argument("--json", action="store_true")

    defense = sub.add_parser(Command.DEFENSE.value, help="Memory Defense secret & PII scanner")
    def_sub = defense.add_subparsers(dest="defense_action", required=True)
    def_scan = def_sub.add_parser("scan")
    _ = def_scan.add_argument("text", nargs="?")
    _ = def_scan.add_argument("--file")
    _ = def_scan.add_argument("--mode", choices=("redact", "block"), default="redact")
    _ = def_scan.add_argument("--include-pii", action="store_true")
    _ = def_scan.add_argument("--json", action="store_true")
    def_rules = def_sub.add_parser("rules")
    _ = def_rules.add_argument("--json", action="store_true")

    obs = sub.add_parser(Command.OBSERVATIONS.value, help="evidence-backed consolidated observations")
    obs_sub = obs.add_subparsers(dest="obs_action", required=True)
    obs_build = obs_sub.add_parser("build")
    _ = obs_build.add_argument("--json", action="store_true")
    obs_stats = obs_sub.add_parser("stats")
    _ = obs_stats.add_argument("--json", action="store_true")
    obs_query = obs_sub.add_parser("query")
    _ = obs_query.add_argument("query", nargs="?", default="")
    _ = obs_query.add_argument("--kind")
    _ = obs_query.add_argument("--limit", type=int, default=10)
    _ = obs_query.add_argument("--json", action="store_true")

    mm = sub.add_parser(Command.MENTAL_MODELS.value, help="standing pre-computed Mental Models / Living Pages")
    mm_sub = mm.add_subparsers(dest="mm_action", required=True)
    mm_list = mm_sub.add_parser("list")
    _ = mm_list.add_argument("--tag")
    _ = mm_list.add_argument("--json", action="store_true")
    mm_get = mm_sub.add_parser("get")
    _ = mm_get.add_argument("slug")
    _ = mm_get.add_argument("--json", action="store_true")
    mm_set = mm_sub.add_parser("set")
    _ = mm_set.add_argument("slug")
    _ = mm_set.add_argument("--title", required=True)
    _ = mm_set.add_argument("--query", required=True)
    _ = mm_set.add_argument("--tag", action="append", default=[])
    _ = mm_set.add_argument("--json", action="store_true")
    mm_refresh = mm_sub.add_parser("refresh")
    _ = mm_refresh.add_argument("--slug")
    _ = mm_refresh.add_argument("--use-llm", action="store_true")
    _ = mm_refresh.add_argument("--json", action="store_true")

    refl = sub.add_parser(Command.REFLECT.value, help="multi-step reflect over recall, observations, and causal graph")
    _ = refl.add_argument("query")
    _ = refl.add_argument("--limit", type=int, default=8)
    _ = refl.add_argument("--token-budget", type=int, default=2500)
    _ = refl.add_argument("--no-rerank", action="store_true")
    _ = refl.add_argument("--use-llm", action="store_true")
    _ = refl.add_argument("--include-superseded", action="store_true")
    _ = refl.add_argument("--json", action="store_true")

    ah = sub.add_parser(Command.AGENT_HOOK.value, help="repo-aware coding agent auto-recall & retain hooks")
    ah_sub = ah.add_subparsers(dest="hook_action", required=True)
    ah_ss = ah_sub.add_parser("session-start")
    _ = ah_ss.add_argument("--agent", default="claude")
    _ = ah_ss.add_argument("--cwd")
    _ = ah_ss.add_argument("--session-id", default="")
    _ = ah_ss.add_argument("--token-budget", type=int, default=550)
    _ = ah_ss.add_argument("--stdin-json", action="store_true")
    _ = ah_ss.add_argument("--json", action="store_true")
    ah_pr = ah_sub.add_parser("prompt-recall")
    _ = ah_pr.add_argument("prompt", nargs="?", default="")
    _ = ah_pr.add_argument("--agent", default="claude")
    _ = ah_pr.add_argument("--cwd")
    _ = ah_pr.add_argument("--session-id", default="")
    _ = ah_pr.add_argument("--token-budget", type=int, default=450)
    _ = ah_pr.add_argument("--stdin-json", action="store_true")
    _ = ah_pr.add_argument("--json", action="store_true")
    ah_ret = ah_sub.add_parser("retain")
    _ = ah_ret.add_argument("summary")
    _ = ah_ret.add_argument("--repo")
    _ = ah_ret.add_argument("--cwd")
    _ = ah_ret.add_argument("--agent", default="claude")
    _ = ah_ret.add_argument("--session-id", default="")
    _ = ah_ret.add_argument("--decision", action="append", default=[])
    _ = ah_ret.add_argument("--mode", choices=("redact", "block"), default="redact")
    _ = ah_ret.add_argument("--include-pii", action="store_true")
    _ = ah_ret.add_argument("--json", action="store_true")
    ah_lr = ah_sub.add_parser("learnings")
    _ = ah_lr.add_argument("--repo")
    _ = ah_lr.add_argument("--limit", type=int, default=20)
    _ = ah_lr.add_argument("--json", action="store_true")
    ah_inst = ah_sub.add_parser("install")
    _ = ah_inst.add_argument("--target", action="append", default=[])
    _ = ah_inst.add_argument("--apply", action="store_true")
    _ = ah_inst.add_argument("--json", action="store_true")
    return parser


def _opt_str(ns: argparse.Namespace, name: str) -> str | None:
    value = vars(ns).get(name)
    return value if isinstance(value, str) else None


def _opt_int(ns: argparse.Namespace, name: str) -> int | None:
    value = vars(ns).get(name)
    return value if isinstance(value, int) else None


def _opt_flag(ns: argparse.Namespace, name: str) -> bool:
    return vars(ns).get(name) is True


def _print_outcome(already_running: bool, exit_code: int) -> int:
    if already_running:
        print("already running")
        return 0
    return exit_code


def _mcp() -> int:
    if importlib.util.find_spec("sb.mcp") is None:
        print("mcp not available")
        return 1
    completed = subprocess.run([sys.executable, "-m", "sb.mcp"], check=False)
    return int(completed.returncode)


def _dispatch(command: Command, ns: argparse.Namespace) -> int:
    config = load_config()
    require_vault_owner(Path(config.vault_root))
    if command == Command.LIFE:
        from sb.life_cli import run as run_life
        from sb.pipeline import run_life_import, run_life_maintenance, run_life_workflow

        return run_life(
            ns,
            config,
            workflow=run_life_workflow,
            importer=run_life_import,
            ingest=run_ingest,
            maintainer=run_life_maintenance,
        )

    def init() -> int:
        _ = init_vault(config.vault_root)
        return 0

    def ingest() -> int:
        source = _opt_str(ns, "source")
        selected = (source,) if source is not None else config.configured_source_ids
        outcome = run_ingest(config, selected, limit=_opt_int(ns, "limit"))
        if outcome.failure is not None:
            print(outcome.failure, file=sys.stderr)
        return _print_outcome(outcome.already_running, outcome.exit_code)

    def compile_cmd() -> int:
        dry = _opt_flag(ns, "dry_run")
        report = _opt_flag(ns, "state_report")
        if dry or report:
            from sb.compile import compile_state_report

            payload = compile_state_report(config, dry_run=dry, project=report)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        outcome = run_compile(config, llm_mode=_opt_str(ns, "llm") or "cli")
        return _print_outcome(outcome.already_running, outcome.exit_code)

    def brief() -> int:
        outcome = run_brief(config, llm_mode=_opt_str(ns, "llm") or "cli")
        return _print_outcome(outcome.already_running, outcome.exit_code)

    def run() -> int:
        outcome = run_all(config, config.configured_source_ids)
        if outcome.failure is not None:
            print(outcome.failure, file=sys.stderr)
        if not outcome.already_running:
            # A refresh that did not happen publishes nothing; one that did
            # publishes its state, success or failure. Publication never decides
            # the run's exit code - the refresh already succeeded or failed.
            try:
                _ = publish_refresh_receipt(
                    config,
                    run_id=outcome.run_id,
                    status=outcome.status,
                    exit_code=outcome.exit_code,
                )
            except (RefreshReceiptError, OSError) as exc:
                print(f"REFRESH_RECEIPT_NOT_PUBLISHED {exc}", file=sys.stderr)
        return _print_outcome(outcome.already_running, outcome.exit_code)

    def status() -> int:
        if _opt_flag(ns, "json"):
            print(json.dumps(status_snapshot(config), ensure_ascii=False, indent=2))
            return 0
        print(read_status(config))
        return 0

    def rollback() -> int:
        print("ROLLBACK_REQUIRES_GENERATION_AUTHORITY", file=sys.stderr)
        return 1

    def doctor() -> int:
        if _opt_flag(ns, "rebuild_ledger"):
            mutate_root(config, GenerationOperation.EFFECT, rebuild_from_vault)
            with read_config(config) as snapshot:
                checks = run_doctor(snapshot)
        else:
            checks = run_doctor(config)
        if _opt_flag(ns, "json"):
            print(json.dumps([check.as_dict() for check in checks], ensure_ascii=False, indent=2))
        else:
            for check in checks:
                line = f"{check.status.upper():4} {check.name}: {check.detail}"
                print(line, file=sys.stderr if check.status == "fail" else sys.stdout)
        return 1 if any(check.status == "fail" for check in checks) else 0

    def search() -> int:
        query = _opt_str(ns, "query")
        if query is None or not query.strip():
            print("search requires a query", file=sys.stderr)
            return 2
        raw_kinds = _ARG_VALUE.validate_python(vars(ns).get("kind"), strict=True)
        kinds = (
            tuple(item for item in raw_kinds if isinstance(item, str))
            if isinstance(raw_kinds, list)
            else None
        )
        explicit = Path(config.knowledge_registry) if "knowledge_registry" in config.raw else None
        hits = SearchIndex(
            vault_root=Path(config.vault_root),
            registry_path=explicit,
            hybrid=config.search_hybrid,
            min_similarity=config.search_min_similarity,
        ).search(
            query,
            _opt_int(ns, "limit") or 10,
            kinds=kinds,
            status=_opt_str(ns, "status"),
            updated_from=_opt_str(ns, "updated_from"),
            updated_to=_opt_str(ns, "updated_to"),
            scope=_opt_str(ns, "scope")
            or (
                "reference" if (Path(config.vault_root) / "generation.json").is_file() else "active"
            ),
        )
        if _opt_flag(ns, "json"):
            print(json.dumps([hit.as_dict() for hit in hits], ensure_ascii=False, indent=2))
            return 0
        if not hits:
            print("no match")
            return 0
        for hit in hits:
            print(f"{hit.page_id} — {hit.section}")
            print(f"  {hit.snippet}")
        return 0

    def postcompact_hook() -> int:
        explicit = Path(config.knowledge_registry) if "knowledge_registry" in config.raw else None
        try:
            raw = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read()
            result = handle_postcompact(
                raw if isinstance(raw, bytes) else raw.encode(),
                SearchIndex(
                    vault_root=Path(config.vault_root),
                    registry_path=explicit,
                    hybrid=config.search_hybrid,
                    min_similarity=config.search_min_similarity,
                ),
                Path(config.state_root),
            )
        except PostCompactHookError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        try:
            _ = sys.stdout.write(json.dumps(result.hook_payload, ensure_ascii=False) + "\n")
            _ = sys.stdout.flush()
        except BrokenPipeError:
            return 1
        if result.pending_confirm:
            confirm_delivery(Path(config.state_root), result.session_id)
        return 0

    def remember() -> int:
        content = _opt_str(ns, "content")
        if content is None or not content.strip():
            print("remember requires content", file=sys.stderr)
            return 2
        mutations = GenerationMutationService.from_config(config)
        try:
            rel = mutations.remember(
                content, _opt_str(ns, "title"), datetime.now(UTC), _opt_str(ns, "request_id"),
            )
            rel = promote_published(Path(config.vault_root), rel, _opt_str(ns, "title"))
        except RememberRejected as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            mutations.close()
        print(rel.as_posix())
        return 0

    def maintain() -> int:
        if not _opt_flag(ns, "once"):
            print("maintain requires --once", file=sys.stderr)
            return 2
        from sb.owner_effects import recover_owner_effects

        recovered = recover_owner_effects(config)
        mutations = GenerationMutationService.from_config(config)
        try:
            now = datetime.now(UTC)
            result = mutations.maintain(now)
            _ = mutations.settle_superseded_briefs(now)
            from sb.tombstone_admission import publish_terminal_tombstones

            _ = publish_terminal_tombstones(mutations, now)
        finally:
            mutations.close()
        workspace = _opt_str(ns, "restore_workspace")
        restore_report: JsonObject = {}
        if workspace is not None:
            from sb.restore_workspace import clean_restore_workspace

            try:
                count = clean_restore_workspace(Path(workspace))
            except (OSError, RuntimeError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
            restore_report = {
                "disposed_restore_workspaces": count or 0,
                "restore_workspace_busy": count is None,
            }
        print(
            json.dumps(
                {
                    "disposed_exports": len(result.disposed_export_digests),
                    "disposed_staging": len(result.disposed_staging_keys),
                    "recovered_owner_effects": recovered,
                    **restore_report,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return 0

    def apply_requests() -> int:
        if not _opt_flag(ns, "once"):
            print("apply-requests requires --once", file=sys.stderr)
            return 2
        return apply_requests_once(config, _opt_str(ns, "test_control_socket"))

    def retry() -> int:
        changed = mutate_root(
            config,
            GenerationOperation.EFFECT,
            lambda root: retry_failed(
                root,
                stage=_opt_str(ns, "stage"),
                limit=_opt_int(ns, "limit"),
            ),
        )
        print(f"requeued={changed}")
        return 0

    def backup() -> int:
        destination = _opt_str(ns, "destination")
        if destination is None:
            stamp = datetime.now().astimezone().strftime("%Y%m%dT%H%M%S%z")
            destination_path = Path(config.backup_root) / f"second-brain-{stamp}.tar.gz"
        else:
            destination_path = Path(destination)
        from sb.runtime_backup import backup_runtime, verify_runtime_backup

        result = backup_runtime(config, destination_path)
        verification = verify_runtime_backup(config, result.archive)
        print(
            json.dumps(
                {
                    "archive": str(result.archive),
                    "checksum": result.checksum,
                    "verification": verification.model_dump(mode="json"),
                    "files": result.files,
                    "bytes": result.bytes,
                },
                ensure_ascii=False,
            )
        )
        return 0

    def verify_backup_command() -> int:
        from sb.runtime_backup import verify_runtime_backup

        archive = _opt_str(ns, "archive")
        assert archive is not None
        result = verify_runtime_backup(config, Path(archive))
        print(result.model_dump_json())
        return 0

    def restore() -> int:
        archive = _opt_str(ns, "archive")
        if archive is None:
            print("restore requires archive", file=sys.stderr)
            return 2
        destination = _opt_str(ns, "to") or config.vault_root
        if (
            Path(destination).is_symlink()
            or Path(destination).absolute() == Path(config.vault_root).absolute()
            and "share_root" in config.raw
        ):
            print(
                "RESTORE_REQUIRES_ISOLATED_DESTINATION: use --to with a new directory",
                file=sys.stderr,
            )
            return 1
        result = restore_backup(archive, destination, force=_opt_flag(ns, "force"))
        print(
            json.dumps(
                {
                    "destination": str(result.destination),
                    "files": result.files,
                    "bytes": result.bytes,
                    "previous": None if result.previous is None else str(result.previous),
                },
                ensure_ascii=False,
            )
        )
        return 0

    def migrate() -> int:
        result = (
            mutate_root(
                config, GenerationOperation.EFFECT, lambda root: migrate_status(root, apply=True)
            )
            if _opt_flag(ns, "apply")
            else migrate_status(config.vault_root, apply=False)
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    def resolve() -> int:
        conflict_id = _opt_str(ns, "conflict_id")
        decision = _opt_str(ns, "decision")
        note = _opt_str(ns, "note") or ""
        if conflict_id is None or decision is None:
            print("resolve requires conflict_id and decision", file=sys.stderr)
            return 2
        try:
            commit = mutate_root(
                config,
                GenerationOperation.EFFECT,
                lambda root: Vault(root=root).resolve_conflict(
                    conflict_id, decision, note, f"manual-{conflict_id}"
                ),
            )
        except (FileNotFoundError, ValueError, VaultLintError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(commit or "unchanged")
        return 0

    def supersede() -> int:
        from sb.supersede import supersede_page

        page_id = _opt_str(ns, "page_id")
        canonical = _opt_str(ns, "by")
        reason = _opt_str(ns, "reason")
        if page_id is None or canonical is None or reason is None:
            print("supersede requires page_id, --by, and --reason", file=sys.stderr)
            return 2
        try:
            commit = mutate_root(
                config,
                GenerationOperation.EFFECT,
                lambda root: supersede_page(root, page_id, canonical, reason),
            )
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(commit or "unchanged")
        return 0

    def unsupersede() -> int:
        from sb.supersede import unsupersede_page

        page_id = _opt_str(ns, "page_id")
        if page_id is None:
            print("unsupersede requires page_id", file=sys.stderr)
            return 2
        try:
            commit = mutate_root(
                config,
                GenerationOperation.EFFECT,
                lambda root: unsupersede_page(root, page_id),
            )
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(commit or "unchanged")
        return 0

    def web() -> int:
        from sb.web import build_server

        host = _opt_str(ns, "host") or "127.0.0.1"
        port = _opt_int(ns, "port") or 8765
        try:
            server = build_server(config, host, port)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"http://{host}:{server.server_address[1]}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
        finally:
            server.server_close()
        return 0

    def sources() -> int:
        rows = source_status(config)
        if _opt_flag(ns, "json"):
            print(json.dumps(list(rows), ensure_ascii=False, indent=2))
            return 0
        if not rows:
            print("no configured sources")
            return 0
        for row in rows:
            coverage = row.get("coverage")
            counts = ""
            if isinstance(coverage, dict):
                counts = (
                    f" captured={coverage.get('captured')} parsed={coverage.get('parsed')}"
                    f" published={coverage.get('published')} searchable={coverage.get('searchable')}"
                    f" eligible={coverage.get('eligible')}"
                )
            print(
                f"{row['id']} adapter={row['adapter']} root={row['root']} "
                + f"exists={row['root_exists']} llm_policy={row['llm_policy']} "
                + f"sensitive={row['sensitive']}{counts}"
            )
        return 0

    def retention() -> int:
        report = retention_report(config.vault_root)
        if _opt_flag(ns, "json"):
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(
                f"raw_blobs={report.raw_blobs} raw_bytes={report.raw_bytes} "
                + f"protected={report.protected_blobs} "
                + f"orphans={len(report.orphan_blobs)} invalid={len(report.invalid_blobs)}"
            )
        return 0

    def gc() -> int:
        if _opt_flag(ns, "storage"):
            from sb.retention_gc import prune_backups, prune_releases

            state_root = Path(config.state_root)
            backup_root = Path(config.backup_root)
            dry = not _opt_flag(ns, "apply")
            rel = prune_releases(state_root / "app", keep_recent=5, dry_run=dry)
            bak = prune_backups(backup_root, keep_daily=7, keep_weekly=4, keep_monthly=3, dry_run=dry)
            payload = {
                "dry_run": dry,
                "releases": {
                    "kept": list(rel.kept),
                    "removed": list(rel.removed),
                    "pinned": list(rel.pinned),
                    "freed_bytes": rel.freed_bytes,
                },
                "backups": {
                    "kept_sets": list(bak.kept_sets),
                    "removed_files": list(bak.removed_files),
                    "freed_bytes": bak.freed_bytes,
                },
            }
            if _opt_flag(ns, "json"):
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(
                    f"storage_gc dry_run={dry} releases_removed={len(rel.removed)} "
                    f"backups_removed={len(bak.removed_files)} "
                    f"freed_bytes={rel.freed_bytes + bak.freed_bytes}"
                )
            return 0
        report = (
            mutate_root(
                config,
                GenerationOperation.EFFECT,
                lambda root: collect_orphans(root, apply=True, confirmed=_opt_flag(ns, "confirm")),
            )
            if _opt_flag(ns, "apply")
            else collect_orphans(config.vault_root, apply=False, confirmed=_opt_flag(ns, "confirm"))
        )
        if _opt_flag(ns, "json"):
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(
                f"remaining_orphans={len(report.orphan_blobs)} "
                + f"invalid={len(report.invalid_blobs)}"
            )
        return 0

    def metrics() -> int:
        report = metrics_summary(
            config.vault_root,
            _opt_int(ns, "limit") or 1000,
            state_root=config.state_root,
        )
        if _opt_flag(ns, "json"):
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(
                f"total={report.total} failures={report.failures} "
                + f"average_ms={report.average_ms} p95_ms={report.p95_ms} "
                + f"commands={report.commands}"
            )
        return 0

    def ontology_cmd() -> int:
        from sb.ecosystem_context import ontology_state_path
        from sb.ontology_bridge import ontology_state_summary, query_ontology_state
        from sb.ontology_indexer import DEFAULT_VAULT_SOURCES, build_vault_ontology

        action = _opt_str(ns, "ontology_action") or ""
        state_root = Path(config.state_root)
        if action == "build":
            out_opt = _opt_str(ns, "output")
            out_path = Path(out_opt).expanduser() if out_opt else state_root / "ontology-state.json"
            _, summary = build_vault_ontology(config.vault_root, output_path=out_path)
            if _opt_flag(ns, "json"):
                print(json.dumps(summary.as_dict(), ensure_ascii=False, indent=2))
            else:
                print(
                    f"ontology built: entities={summary.entities_total} "
                    f"relations={summary.relations_total} superseded={summary.superseded_count} "
                    f"path={summary.output_path}"
                )
            return 0
        state_opt = _opt_str(ns, "state")
        resolved_state = (
            Path(state_opt).expanduser()
            if state_opt
            else (ontology_state_path(state_root=state_root) or state_root / "ontology-state.json")
        )
        if action == "stats":
            info = ontology_state_summary(resolved_state)
            if _opt_flag(ns, "json"):
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                print(
                    f"state_loaded={info.get('state_loaded')} "
                    f"entities={info.get('entities_total', 0)} "
                    f"relations={info.get('relations_total', 0)}"
                )
            return 0
        if action == "query":
            q = _opt_str(ns, "query") or ""
            raw_sources = vars(ns).get("allow_source")
            allow = [str(s) for s in raw_sources if isinstance(s, str) and s] if isinstance(raw_sources, list) else []
            if _opt_flag(ns, "vault_sources"):
                for src in DEFAULT_VAULT_SOURCES:
                    if src not in allow:
                        allow.append(src)
            report = query_ontology_state(
                resolved_state,
                q,
                allowed_sources=tuple(allow),
                include_superseded=_opt_flag(ns, "include_superseded"),
                limit=_opt_int(ns, "limit") or 15,
                hops=_opt_int(ns, "hops") or 1,
            )
            if _opt_flag(ns, "json"):
                print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
            else:
                print(
                    f"hits={len(report.ontology_hits)} relations={len(report.relations)} "
                    f"superseded_filtered={report.superseded_filtered}"
                )
                for hit in report.ontology_hits:
                    print(f"  [{hit.kind}] {hit.label} ({hit.page_id or hit.item_id})")
            return 0
        return 2

    def semantic_cmd() -> int:
        from sb.semantic_onnx import (
            SemanticOnnxUnavailable,
            build_semantic_index,
            default_models_dir,
            query_semantic_index,
            semantic_index_path,
            semantic_index_summary,
            warmup_onnx_models,
        )

        action = _opt_str(ns, "semantic_action") or ""
        state_root = Path(config.state_root)
        m_dir = default_models_dir(state_root)
        idx_path = semantic_index_path(state_root)
        try:
            if action == "warmup":
                res = warmup_onnx_models(m_dir, include_reranker=not _opt_flag(ns, "no_reranker"))
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return 0
            if action == "build":
                summary = build_semantic_index(
                    config.vault_root,
                    idx_path,
                    models_dir=m_dir,
                    batch_size=_opt_int(ns, "batch_size") or 32,
                    max_pages=_opt_int(ns, "max_pages"),
                )
                if _opt_flag(ns, "json"):
                    print(json.dumps(summary.as_dict(), ensure_ascii=False, indent=2))
                else:
                    print(
                        f"semantic index built: pages={summary.pages_total} "
                        f"encoded={summary.pages_encoded} reused={summary.pages_reused} "
                        f"path={summary.index_path}"
                    )
                return 0
            if action == "stats":
                info = semantic_index_summary(idx_path, models_dir=m_dir)
                print(json.dumps(info, ensure_ascii=False, indent=2))
                return 0
            if action == "query":
                hits = query_semantic_index(
                    idx_path,
                    _opt_str(ns, "query") or "",
                    models_dir=m_dir,
                    limit=_opt_int(ns, "limit") or 10,
                    include_superseded=_opt_flag(ns, "include_superseded"),
                )
                if _opt_flag(ns, "json"):
                    print(json.dumps([h.as_dict() for h in hits], ensure_ascii=False, indent=2))
                else:
                    for h in hits:
                        print(f"{h.score:.4f}\t{h.page_id}\t{h.title}")
                return 0
        except SemanticOnnxUnavailable as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 2

    def recall4_cmd() -> int:
        from sb.ecosystem_context import ontology_state_path
        from sb.recall_4way import recall_4way

        state_root = Path(config.state_root)
        report = recall_4way(
            config.vault_root,
            _opt_str(ns, "query") or "",
            state_root=state_root,
            ontology_state=ontology_state_path(state_root=state_root),
            use_reranker=not _opt_flag(ns, "no_rerank"),
            include_superseded=_opt_flag(ns, "include_superseded"),
            limit=_opt_int(ns, "limit") or 10,
            token_budget=_opt_int(ns, "token_budget"),
        )
        if _opt_flag(ns, "json"):
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(
                f"arms={report.arm_counts} reranker={report.reranker_used} "
                f"items={len(report.items)} tokens~={report.estimated_tokens}"
            )
            for item in report.items:
                print(f"  {item.final_score:.4f} [{','.join(sorted(item.arms))}] {item.page_id}: {item.title}")
        return 0

    def defense_cmd() -> int:
        from sb.memory_defense import DefenseMode, DefensePolicy, rule_catalog, scan_memory_defense

        action = _opt_str(ns, "defense_action") or ""
        if action == "rules":
            print(json.dumps(rule_catalog(), ensure_ascii=False, indent=2))
            return 0
        if action == "scan":
            file_opt = _opt_str(ns, "file")
            text = Path(file_opt).expanduser().read_text(encoding="utf-8", errors="replace") if file_opt else (_opt_str(ns, "text") or "")
            raw_mode = _opt_str(ns, "mode") or "redact"
            mode: DefenseMode = "block" if raw_mode == "block" else "redact"
            res = scan_memory_defense(
                text,
                policy=DefensePolicy(mode=mode, include_pii=_opt_flag(ns, "include_pii")),
            )
            if _opt_flag(ns, "json"):
                print(json.dumps(res.as_dict(), ensure_ascii=False, indent=2))
            else:
                print(f"blocked={res.blocked} findings={len(res.findings)} rules={res.counts_by_rule}")
                print(res.redacted_text)
            return 1 if res.blocked else 0
        return 2

    def observations_cmd() -> int:
        from sb.ecosystem_context import ontology_state_path
        from sb.observations import (
            consolidate_observations,
            observations_summary,
            query_observations,
        )

        action = _opt_str(ns, "obs_action") or ""
        state_root = Path(config.state_root)
        if action == "build":
            _, summary = consolidate_observations(
                config.vault_root,
                ontology_state_path=ontology_state_path(state_root=state_root),
                state_root=state_root,
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        if action == "stats":
            print(json.dumps(observations_summary(state_root=state_root), ensure_ascii=False, indent=2))
            return 0
        if action == "query":
            res = query_observations(
                _opt_str(ns, "query") or "",
                state_root=state_root,
                kind=_opt_str(ns, "kind"),
                limit=_opt_int(ns, "limit") or 10,
            )
            if _opt_flag(ns, "json"):
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                for item in res.get("observations") or []:
                    print(f"[{item['subject_kind']}] {item['subject_label']} (proofs={item['proof_count']}): {item['summary'][:140]}")
            return 0
        return 2

    def mental_models_cmd() -> int:
        from sb.ecosystem_context import ontology_state_path
        from sb.llm import CliLLM
        from sb.mental_models import (
            get_mental_model,
            list_mental_models,
            refresh_mental_models,
            upsert_mental_model,
        )

        action = _opt_str(ns, "mm_action") or ""
        state_root = Path(config.state_root)
        if action == "list":
            models = list_mental_models(state_root=state_root, tag=_opt_str(ns, "tag"))
            if _opt_flag(ns, "json"):
                print(json.dumps(models, ensure_ascii=False, indent=2))
            else:
                for m in models:
                    print(f"{m['slug']}\trefreshed={m.get('refreshed_at')}\t{m['title']}")
            return 0
        if action == "get":
            entry = get_mental_model(_opt_str(ns, "slug") or "", state_root=state_root)
            if entry is None:
                print("mental model not found", file=sys.stderr)
                return 1
            if _opt_flag(ns, "json"):
                print(json.dumps(entry, ensure_ascii=False, indent=2))
            else:
                print(entry.get("content_markdown") or "")
            return 0
        if action == "set":
            raw_tags = vars(ns).get("tag")
            tags = [str(t) for t in raw_tags if isinstance(t, str) and t] if isinstance(raw_tags, list) else []
            entry = upsert_mental_model(
                _opt_str(ns, "slug") or "",
                _opt_str(ns, "title") or "",
                _opt_str(ns, "query") or "",
                tags=tags,
                state_root=state_root,
            )
            print(json.dumps(entry, ensure_ascii=False, indent=2))
            return 0
        if action == "refresh":
            llm_client = (
                CliLLM(list(config.llm.argv_template))
                if (_opt_flag(ns, "use_llm") and config.llm.argv_template)
                else None
            )
            res = refresh_mental_models(
                config.vault_root,
                slug=_opt_str(ns, "slug"),
                state_root=state_root,
                ontology_state=ontology_state_path(state_root=state_root),
                llm=llm_client,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        return 2

    def reflect_cmd() -> int:
        from sb.ecosystem_context import ontology_state_path
        from sb.llm import CliLLM
        from sb.reflect import reflect_memory

        state_root = Path(config.state_root)
        llm_client = (
            CliLLM(list(config.llm.argv_template))
            if (_opt_flag(ns, "use_llm") and config.llm.argv_template)
            else None
        )
        report = reflect_memory(
            config.vault_root,
            _opt_str(ns, "query") or "",
            state_root=state_root,
            ontology_state=ontology_state_path(state_root=state_root),
            use_reranker=not _opt_flag(ns, "no_rerank"),
            llm=llm_client,
            include_superseded=_opt_flag(ns, "include_superseded"),
            limit=_opt_int(ns, "limit") or 8,
            token_budget=_opt_int(ns, "token_budget") or 2500,
        )
        if _opt_flag(ns, "json"):
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(report.answer)
        return 0

    def agent_hook_cmd() -> int:
        from sb.agent_hooks import (
            handle_prompt_recall,
            handle_session_retain,
            handle_session_start,
            install_agent_hooks,
            list_agent_learnings,
        )
        from sb.memory_defense import DefenseMode, MemoryDefenseBlockedError

        action = _opt_str(ns, "hook_action") or ""
        state_root = Path(config.state_root)
        stdin_mode = _opt_flag(ns, "stdin_json")
        payload_in: dict[str, object] = {}
        if stdin_mode:
            try:
                raw_in = sys.stdin.read()
                parsed_in = json.loads(raw_in) if raw_in.strip() else {}
                if isinstance(parsed_in, dict):
                    payload_in = parsed_in
            except (OSError, ValueError):
                payload_in = {}
        cwd_opt = _opt_str(ns, "cwd") or (str(payload_in.get("cwd")) if isinstance(payload_in.get("cwd"), str) else None)
        sid = _opt_str(ns, "session_id") or (
            str(payload_in.get("session_id")) if isinstance(payload_in.get("session_id"), str) else ""
        )
        agent = _opt_str(ns, "agent") or "claude"

        try:
            if action == "session-start":
                res = handle_session_start(
                    config.vault_root,
                    state_root=state_root,
                    cwd=cwd_opt,
                    session_id=sid,
                    agent=agent,
                    token_budget=_opt_int(ns, "token_budget") or 550,
                )
                if stdin_mode:
                    print(json.dumps(res["hook_output"], ensure_ascii=False))
                elif _opt_flag(ns, "json"):
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                else:
                    print(res["context"] or "(no repo context)")
                return 0
            if action == "prompt-recall":
                prompt_text = _opt_str(ns, "prompt") or ""
                if not prompt_text and isinstance(payload_in.get("prompt"), str):
                    prompt_text = str(payload_in["prompt"])
                res = handle_prompt_recall(
                    config.vault_root,
                    prompt_text,
                    state_root=state_root,
                    cwd=cwd_opt,
                    session_id=sid,
                    agent=agent,
                    token_budget=_opt_int(ns, "token_budget") or 450,
                )
                if stdin_mode:
                    print(json.dumps(res["hook_output"], ensure_ascii=False))
                elif _opt_flag(ns, "json"):
                    print(json.dumps(res, ensure_ascii=False, indent=2))
                else:
                    print(res["context"] or "(no recall matches)")
                return 0
            if action == "retain":
                raw_decs = vars(ns).get("decision")
                decs = [str(d) for d in raw_decs if isinstance(d, str) and d] if isinstance(raw_decs, list) else []
                raw_mode = _opt_str(ns, "mode") or "redact"
                mode: DefenseMode = "block" if raw_mode == "block" else "redact"
                res = handle_session_retain(
                    _opt_str(ns, "summary") or "",
                    state_root=state_root,
                    cwd=cwd_opt,
                    repo=_opt_str(ns, "repo"),
                    session_id=sid,
                    agent=agent,
                    decisions=decs,
                    defense_mode=mode,
                    include_pii=_opt_flag(ns, "include_pii"),
                )
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return 0
            if action == "learnings":
                rows = list_agent_learnings(
                    state_root=state_root,
                    repo=_opt_str(ns, "repo"),
                    limit=_opt_int(ns, "limit") or 20,
                )
                print(json.dumps(rows, ensure_ascii=False, indent=2))
                return 0
            if action == "install":
                raw_targets = vars(ns).get("target")
                targets = (
                    tuple(str(t) for t in raw_targets if isinstance(t, str) and t)
                    if isinstance(raw_targets, list) and raw_targets
                    else ("claude", "gemini", "omo")
                )
                res = install_agent_hooks(targets=targets, apply=_opt_flag(ns, "apply"))
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return 0
        except MemoryDefenseBlockedError as exc:
            print(json.dumps(exc.result.as_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
            return 1
        except Exception:
            if stdin_mode:
                print("{}")
                return 0
            raise
        return 2

    handlers: dict[Command, Callable[[], int]] = {
        Command.INIT: init,
        Command.INGEST: ingest,
        Command.COMPILE: compile_cmd,
        Command.BRIEF: brief,
        Command.RUN: run,
        Command.STATUS: status,
        Command.ROLLBACK: rollback,
        Command.DOCTOR: doctor,
        Command.MCP: _mcp,
        Command.SEARCH: search,
        Command.POSTCOMPACT_HOOK: postcompact_hook,
        Command.REMEMBER: remember,
        Command.RETRY: retry,
        Command.BACKUP: backup,
        Command.VERIFY_BACKUP: verify_backup_command,
        Command.RESTORE: restore,
        Command.MIGRATE: migrate,
        Command.RESOLVE: resolve,
        Command.SUPERSEDE: supersede,
        Command.UNSUPERSEDE: unsupersede,
        Command.WEB: web,
        Command.SOURCES: sources,
        Command.RETENTION: retention,
        Command.GC: gc,
        Command.METRICS: metrics,
        Command.ONTOLOGY: ontology_cmd,
        Command.SEMANTIC: semantic_cmd,
        Command.RECALL4: recall4_cmd,
        Command.DEFENSE: defense_cmd,
        Command.OBSERVATIONS: observations_cmd,
        Command.MENTAL_MODELS: mental_models_cmd,
        Command.REFLECT: reflect_cmd,
        Command.AGENT_HOOK: agent_hook_cmd,
        Command.APPLY_CANCELLATION: lambda: apply_cancellation(
            config, _opt_str(ns, "intent_id") or ""
        ),
        Command.APPLY_REQUESTS: apply_requests,
        Command.MAINTAIN: maintain,
    }
    started = monotonic()
    exit_code = 1
    try:
        read_only = (
            command
            in {
                Command.STATUS,
                Command.SEARCH,
                Command.POSTCOMPACT_HOOK,
                Command.SOURCES,
                Command.RETENTION,
                Command.METRICS,
                Command.ONTOLOGY,
                Command.SEMANTIC,
                Command.RECALL4,
                Command.DEFENSE,
                Command.OBSERVATIONS,
                Command.MENTAL_MODELS,
                Command.REFLECT,
                Command.AGENT_HOOK,
            }
            or (command == Command.DOCTOR and not _opt_flag(ns, "rebuild_ledger"))
            or (command in {Command.GC, Command.MIGRATE} and not _opt_flag(ns, "apply"))
            or (
                command == Command.COMPILE
                and (_opt_flag(ns, "dry_run") or _opt_flag(ns, "state_report"))
            )
        )
        if read_only:
            with read_config(config) as snapshot:
                config = snapshot
                exit_code = handlers[command]()
        else:
            exit_code = handlers[command]()
        return exit_code
    finally:
        root = Path(config.vault_root)
        if root.is_dir():
            try:
                record_command(
                    root,
                    command.value,
                    exit_code,
                    (monotonic() - started) * 1000,
                    state_root=config.state_root,
                )
            except (OSError, VaultOwnerMismatch):
                pass


def main(argv: list[str] | None = None) -> int:
    """Parse argv and dispatch a second-brain command."""
    parser = _parser()
    tokens = sys.argv[1:] if argv is None else argv
    try:
        ns = parser.parse_args(tokens)
    except SystemExit as exc:
        return 0 if exc.code is None else int(exc.code)
    if not tokens:
        _ = parser.print_help()
        return 2
    if tokens[0] == Command.IDENTITY.value:
        from sb.runtime_identity import runtime_identity

        result = runtime_identity(load_config())
        print(json.dumps(result))
        return 0 if result["status"] == "ok" else 1
    try:
        return _dispatch(Command(tokens[0]), ns)
    except (
        OperationError,
        VaultLintError,
        GovernanceError,
        SearchQueryError,
        ConfigValueError,
        GenerationError,
        GenerationIndexError,
        PostCompactHookError,
        VaultOwnerMismatch,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
