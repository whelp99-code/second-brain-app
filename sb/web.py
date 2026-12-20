"""Minimal local web console over the existing second-brain service surface."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socket import socket
from socketserver import BaseServer
from typing import ClassVar, Final, override
from urllib.parse import parse_qs, unquote, urlsplit

from sb.config import Config, load_config
from sb.effect_values import JsonInput, JsonObject
from sb.generation_locks import generation_request
from sb.generation_runtime_models import GenerationOperation
from sb.governance import retention_report, source_status
from sb.inbox import RememberRejected, discard_inbox, write_inbox
from sb.life_actor import LifeActor
from sb.life_contracts import LifeInputError
from sb.life_json import decode_json
from sb.managed_file_inspection import ManagedInspectionError
from sb.mcp import PageNotFoundError, open_conflicts, read_page, recent_changes
from sb.metrics import summary as metrics_summary
from sb.observation_admission import AdmissionError, ObservationReceipt, admit, read
from sb.ops import status_snapshot
from sb.owner_effects import OwnerEffectError, apply_page_effect, page_receipt
from sb.parsers.capabilities import parser_capabilities
from sb.personal_observation import MAX_ENVELOPE_BYTES
from sb.pipeline import run_all
from sb.redaction import redact_credentials
from sb.runtime_access import mutate_root, read_root
from sb.search import SearchIndex, committed_paths, committed_text
from sb.uploads import (
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_REQUEST_BYTES,
    RetractReceiptDict,
    UploadRejected,
    accept_upload,
    read_retract_receipt,
    retract_upload,
    supported_suffixes,
)
from sb.vault import GitCommandError, PathEscapeError, Vault, VaultLintError
from sb.web_ui import INDEX_HTML as _INDEX_HTML

MAX_BODY_BYTES: Final = 1024 * 1024
DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8765


@dataclass(frozen=True, slots=True)
class WebContext:
    config: Config
    root: Path
    token: str | None


class WebHandlerContractError(TypeError):
    """The configured native server handler no longer implements this API."""


class SecondBrainHTTPServer(ThreadingHTTPServer):
    daemon_threads: bool = True
    allow_reuse_address: bool = True

    @property
    def handler_class(self) -> type[Handler]:
        handler = self.RequestHandlerClass
        if not isinstance(handler, type) or not issubclass(handler, Handler):
            raise WebHandlerContractError(
                "configured request handler must implement the web Handler"
            )
        return handler


def _query_int(values: dict[str, list[str]], key: str, default: int, maximum: int) -> int:
    raw = values.get(key, [str(default)])[0]
    try:
        parsed = int(raw)
    except ValueError as exc:
        raise ValueError(f"{key} must be an integer") from exc
    return min(max(parsed, 0), maximum)


def _query_optional(values: dict[str, list[str]], key: str) -> str | None:
    value = values.get(key, [""])[0].strip()
    return value or None


def _query_many(values: dict[str, list[str]], key: str) -> tuple[str, ...] | None:
    items = tuple(item for item in values.get(key, ()) if item)
    return items or None


def _is_loopback(host: str) -> bool:
    normalized = host.strip().casefold()
    return normalized in {"localhost", "127.0.0.1", "::1"}


def _latest_briefing(root: Path) -> Mapping[str, JsonInput] | None:
    paths = committed_paths(root, ("daily/",))
    if not paths:
        return None
    rel = max(paths)
    text = committed_text(root, rel)
    if text is None:
        return None
    page_id = rel.removesuffix(".md")
    page = read_page(root, page_id)
    return {
        "page_id": page_id,
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "frontmatter": page.frontmatter,
        "body": page.body,
    }


def _string_field(
    data: Mapping[str, JsonInput], key: str, *, required: bool = False, default: str = ""
) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise TypeError(f"{key} must be a string")
    if required and not value.strip():
        raise ValueError(f"{key} is required")
    return value


def _decode_upload(data: Mapping[str, JsonInput]) -> bytes:
    encoded = _string_field(data, "content_base64", required=True)
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("content_base64 is invalid") from exc


def _retract_upload(root: Path, upload_id: str, context: WebContext) -> RetractReceiptDict:
    receipt = retract_upload(root, upload_id)
    if receipt.content_sha256:
        SearchIndex(
            root,
            hybrid=context.config.search_hybrid,
            registry_path=Path(context.config.knowledge_registry)
            if "knowledge_registry" in context.config.raw
            else None,
            min_similarity=context.config.search_min_similarity,
        ).drop_content(receipt.content_sha256)
        vault = Vault(root)
        for folder in ("wiki", "daily", "conflicts"):
            directory = root / folder
            if not directory.is_dir():
                continue
            for path in directory.glob("*.md"):
                try:
                    text = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                if receipt.content_sha256 in text:
                    page_id = f"{folder}/{path.stem}"
                    try:
                        _ = vault.forget_page(page_id)
                    except (FileNotFoundError, PathEscapeError):
                        continue
    return receipt.as_dict()


def _observation_body(receipt: ObservationReceipt) -> dict[str, JsonInput]:
    body = receipt.as_dict()
    body["searchable"] = receipt.searchable
    return body


def _admission_status(exc: AdmissionError) -> HTTPStatus:
    if exc.code == "EMITTER_UNREGISTERED":
        return HTTPStatus.FORBIDDEN
    if exc.code == "OBSERVATION_CONFLICT":
        return HTTPStatus.CONFLICT
    return HTTPStatus.BAD_REQUEST


class Handler(BaseHTTPRequestHandler):
    connection: socket
    _life_actor: LifeActor | None = None
    _defer_response: bool = False
    _pending_response: tuple[HTTPStatus, JsonInput] | None = None
    context: ClassVar[WebContext]
    life_config: Config

    def __init__(
        self, request: socket, client_address: tuple[str, int], server: BaseServer
    ) -> None:
        self.life_config = self.context.config
        super().__init__(request, client_address, server)

    @property
    def life_actor(self) -> LifeActor:
        if self._life_actor is None:
            raise LifeInputError("LIFE_SOURCE_NOT_ALLOWED")
        return self._life_actor

    close_connection: bool
    server_version: str = "SecondBrain/1"

    @override
    def log_message(self, format: str, *args: JsonInput) -> None:
        del format, args

    def json_response(self, status: HTTPStatus, payload: JsonInput) -> None:
        if self._defer_response:
            self._pending_response = (status, payload)
            return
        if (
            200 <= int(status) < 300
            and self._life_actor is not None
            and urlsplit(self.path).path.startswith("/api/life/v1/")
        ):
            from sb.life_auth import admin_token, current_config
            from sb.life_contracts import LifeInputError
            from sb.life_http import authorize

            try:
                fresh = current_config(self.context.config)
                actor = authorize(
                    fresh,
                    self.headers.get("Authorization", ""),
                    admin_token(fresh, self.context.config, self.context.token),
                )
                if actor != self.life_actor or fresh.raw != self.life_config.raw:
                    status, payload = HTTPStatus.FORBIDDEN, {"error": "LIFE_AUTH_CHANGED_RETRY"}
            except LifeInputError:
                status, payload = (
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "LIFE_AUTH_CONFIG_UNAVAILABLE"},
                )
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            _ = self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _authorized(self) -> bool:
        if urlsplit(self.path).path.startswith("/api/life/v1/"):
            from sb.life_auth import admin_token, current_config
            from sb.life_contracts import LifeInputError
            from sb.life_http import authorize, error_status

            try:
                self.life_config = current_config(self.context.config)
                principal = authorize(
                    self.life_config,
                    self.headers.get("Authorization", ""),
                    admin_token(self.life_config, self.context.config, self.context.token),
                )
            except LifeInputError as exc:
                self.json_response(HTTPStatus(error_status(exc.code)), {"error": exc.code})
                return False
            self._life_actor = principal
            if principal is not None:
                return True
            self.json_response(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return False
        if self.context.token is None or not self.path.startswith("/api/"):
            return True
        supplied = self.headers.get("Authorization", "")
        expected = f"Bearer {self.context.token}"
        if hmac.compare_digest(supplied, expected):
            return True
        self.json_response(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return False

    def _body(self, maximum: int = MAX_BODY_BYTES) -> JsonObject:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length < 0 or length > maximum:
            raise ValueError("request body too large")
        loaded = decode_json(self.rfile.read(length) or b"{}")
        if not isinstance(loaded, dict):
            raise TypeError("JSON object required")
        return loaded

    def do_GET(self) -> None:
        with generation_request(self.path):
            self._dispatch_get()

    def _dispatch_get(self) -> None:
        if not self._authorized():
            return
        self._pending_response = None
        try:
            if urlsplit(self.path).path in {
                "/",
                "/ops",
                "/health",
                "/ready",
                "/api/ops/overview",
                "/api/ecosystem/context",
                "/api/ontology/query",
                "/api/observations",
                "/api/mental-models",
                "/api/obligations/recurrence",
                "/api/recall/intent",
            } or urlsplit(self.path).path.startswith("/api/mental-models/"):
                self._get(self.context.root)
                return
            self._defer_response = True
            try:
                with read_root(self.context.config) as pinned:
                    self._get(pinned)
            finally:
                self._defer_response = False
        except PageNotFoundError as exc:
            self._pending_response = (HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except (ValueError, PathEscapeError) as exc:
            self._pending_response = (HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
            self._pending_response = None
            return
        except (OSError, GitCommandError, RuntimeError) as exc:
            self._pending_response = (
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": type(exc).__name__},
            )
        pending = self._pending_response
        self._pending_response = None
        if pending is not None:
            # Materialize under the reader pin, but release its generation lock
            # before socket backpressure can block an owner-effect writer.
            # json_response still rechecks life authorization at emission time.
            self.json_response(*pending)

    def get_response(self, root: Path) -> None:
        parsed = urlsplit(self.path)
        if parsed.path.startswith("/api/life/v1/"):
            from sb.life_contracts import LifeInputError
            from sb.life_http import error_status, read_endpoint

            try:
                result = read_endpoint(self.life_config, root, self.life_actor, self.path)
                self.json_response(HTTPStatus.OK, result)
            except LifeInputError as exc:
                self.json_response(HTTPStatus(error_status(exc.code)), {"error": exc.code})
            return
        if parsed.path == "/":
            body = _INDEX_HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            _ = self.wfile.write(body)
            return
        if parsed.path == "/ops":
            from sb.observability import render_ops_dashboard_html

            body = render_ops_dashboard_html().encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            _ = self.wfile.write(body)
            return
        if parsed.path == "/api/ops/overview":
            from sb.observability import collect_ops_overview

            params = parse_qs(parsed.query)
            probe = params.get("probe", ["1"])[0] != "0"
            config = self.context.config
            self.json_response(
                HTTPStatus.OK,
                collect_ops_overview(
                    state_root=Path(config.state_root),
                    share_root=Path(config.share_root),
                    backup_root=Path(config.backup_root),
                    refresh_receipt_path=Path(config.refresh_receipt_path),
                    probe_system=probe,
                ),
            )
            return
        if parsed.path == "/api/ecosystem/context":
            from sb.ecosystem_context import collect_ecosystem_context

            params = parse_qs(parsed.query)
            probe = params.get("probe", ["1"])[0] != "0"
            config = self.context.config
            self.json_response(
                HTTPStatus.OK,
                collect_ecosystem_context(
                    state_root=Path(config.state_root),
                    share_root=Path(config.share_root),
                    backup_root=Path(config.backup_root),
                    refresh_receipt_path=Path(config.refresh_receipt_path),
                    probe_system=probe,
                ),
            )
            return
        if parsed.path == "/api/ontology/query":
            from sb.ecosystem_context import ontology_state_path
            from sb.ontology_bridge import query_ontology_state
            from sb.ontology_indexer import DEFAULT_VAULT_SOURCES
            from sb.search import _life_hit_allowed
            from sb.search_errors import SearchQueryError

            params = parse_qs(parsed.query)
            query = params.get("q", [""])[0]
            allow = [s for s in params.get("allow_source", []) if s]
            if params.get("scope", [""])[0] == "vault":
                for src in DEFAULT_VAULT_SOURCES:
                    if src not in allow:
                        allow.append(src)
            include_superseded = params.get("include_superseded", ["0"])[0] in {"1", "true", "yes"}
            limit = _query_int(params, "limit", 20, 100)
            state_path = ontology_state_path(state_root=Path(self.context.config.state_root))
            if state_path is None:
                self.json_response(
                    HTTPStatus.OK,
                    {
                        "query": query,
                        "variants": [],
                        "state_loaded": False,
                        "withdrawn_sources_filtered": 0,
                        "superseded_filtered": 0,
                        "ontology_hits": [],
                        "relations": [],
                    },
                )
                return
            try:
                report = query_ontology_state(
                    state_path,
                    query,
                    allowed_sources=tuple(allow),
                    include_superseded=include_superseded,
                    limit=limit,
                    visible=lambda page_id: _life_hit_allowed(Path(self.context.config.vault_root), page_id),
                )
            except SearchQueryError as exc:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.json_response(HTTPStatus.OK, report.as_dict())
            return
        if parsed.path == "/api/observations":
            from sb.observations import query_observations

            params = parse_qs(parsed.query)
            q = params.get("q", [""])[0]
            kind = params.get("kind", [None])[0]
            limit = _query_int(params, "limit", 15, 100)
            self.json_response(
                HTTPStatus.OK,
                query_observations(
                    q,
                    state_root=Path(self.context.config.state_root),
                    kind=kind if kind else None,
                    limit=limit,
                ),
            )
            return
        if parsed.path == "/api/mental-models":
            from sb.mental_models import list_mental_models

            params = parse_qs(parsed.query)
            tag = params.get("tag", [None])[0]
            models = list_mental_models(
                state_root=Path(self.context.config.state_root),
                tag=tag if tag else None,
            )
            self.json_response(HTTPStatus.OK, {"models": models, "total": len(models)})
            return
        if parsed.path.startswith("/api/mental-models/"):
            from sb.mental_models import get_mental_model

            slug = unquote(parsed.path.removeprefix("/api/mental-models/")).strip("/")
            entry = get_mental_model(slug, state_root=Path(self.context.config.state_root))
            if entry is None:
                self.json_response(HTTPStatus.NOT_FOUND, {"error": "mental model not found"})
                return
            self.json_response(HTTPStatus.OK, entry)
            return
        if parsed.path == "/api/obligations/recurrence":
            from sb.life_contracts import LifeInputError
            from sb.obligation_recurrence_rule import parse_rule

            params = parse_qs(parsed.query)
            raw_rule = params.get("rule", [""])[0]
            try:
                rule = parse_rule(raw_rule)
            except LifeInputError as exc:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": exc.code})
                return
            self.json_response(
                HTTPStatus.OK,
                {
                    "frequency": rule.frequency.value,
                    "interval": rule.interval,
                    "count": rule.count,
                    "until": None if rule.until is None else rule.until.isoformat(),
                    "normalized": rule.normalized,
                },
            )
            return
        if parsed.path == "/api/recall/intent":
            from sb.recall_intent import query_variants
            from sb.search_errors import SearchQueryError

            params = parse_qs(parsed.query)
            query = params.get("q", [""])[0]
            try:
                variants = query_variants(query)
            except SearchQueryError as exc:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.json_response(
                HTTPStatus.OK,
                {"query": query, "variants": list(variants)},
            )
            return
        if parsed.path == "/ready":
            from sb.readiness import readiness

            result = readiness(self.context.config)
            self.json_response(
                HTTPStatus.OK if result["status"] == "ready" else HTTPStatus.SERVICE_UNAVAILABLE,
                result,
            )
            return
        if parsed.path == "/health":
            self.json_response(HTTPStatus.OK, {"status": "ok"})
            return
        if parsed.path == "/api/status":
            pinned_config = replace(
                self.context.config, raw={**self.context.config.raw, "vault_root": str(root)}
            )
            snapshot = status_snapshot(pinned_config)
            last_run = snapshot.get("last_run")
            last_run_status: str | None = None
            summary = "원장에 기록된 실행 없음"
            if last_run is not None:
                candidate = last_run["status"]
                last_run_status = candidate
                summary = f"최근 단계 실행 {last_run.get('run_id')}: {candidate}"
            last_batch = snapshot.get("last_batch")
            if last_batch is not None:
                summary += (
                    f" · 최근 전체 배치 {last_batch.get('run_id')}: "
                    f"{last_batch.get('status')} (오류 {last_batch.get('errors')})"
                )
            self.json_response(
                HTTPStatus.OK,
                {
                    "status": summary,
                    "last_run_status": last_run_status,
                    "last_batch": last_batch,
                    "recent_stages": snapshot["recent_stages"],
                    "failures": {
                        "total": sum(snapshot["failed_by_stage"].values()),
                        "by_stage": snapshot["failed_by_stage"],
                        "items": snapshot["failed_derivations"],
                        "omitted": snapshot["failed_details_omitted"],
                    },
                },
            )
            return
        if parsed.path == "/api/capabilities":
            self.json_response(
                HTTPStatus.OK,
                {
                    "desktop": {
                        "file_upload": True,
                        "folder_sync": True,
                        "file_retract": True,
                        "run_now": True,
                        "latest_briefing": True,
                        "supported_suffixes": list(supported_suffixes()),
                        "max_upload_bytes": MAX_UPLOAD_BYTES,
                    },
                    "intake_max_bytes": MAX_UPLOAD_BYTES,
                    "parsers": decode_json(json.dumps(parser_capabilities())),
                },
            )
            return
        if parsed.path == "/api/briefing/latest":
            self.json_response(HTTPStatus.OK, {"briefing": _latest_briefing(root)})
            return
        if parsed.path == "/api/hybrid-recall":
            from sb.ecosystem_context import ontology_state_path
            from sb.ontology_bridge import hybrid_graph_recall
            from sb.ontology_indexer import DEFAULT_VAULT_SOURCES
            from sb.search_errors import SearchQueryError

            params = parse_qs(parsed.query)
            query = params.get("q", [""])[0]
            allow = [s for s in params.get("allow_source", []) if s]
            if params.get("scope", ["vault"])[0] == "vault" and not allow:
                allow = list(DEFAULT_VAULT_SOURCES)
            include_superseded = params.get("include_superseded", ["0"])[0] in {"1", "true", "yes"}
            limit = _query_int(params, "limit", 10, 50)
            state_path = ontology_state_path(state_root=Path(self.context.config.state_root))
            try:
                payload = hybrid_graph_recall(
                    root,
                    query,
                    state_path=state_path,
                    allowed_sources=tuple(allow),
                    include_superseded=include_superseded,
                    limit=limit,
                )
            except SearchQueryError as exc:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.json_response(HTTPStatus.OK, payload)
            return
        if parsed.path == "/api/recall4":
            from sb.ecosystem_context import ontology_state_path
            from sb.recall_4way import recall_4way
            from sb.search_errors import SearchQueryError

            params = parse_qs(parsed.query)
            query = params.get("q", [""])[0]
            include_superseded = params.get("include_superseded", ["0"])[0] in {"1", "true", "yes"}
            use_reranker = params.get("rerank", ["1"])[0] not in {"0", "false", "no"}
            limit = _query_int(params, "limit", 10, 50)
            tb_raw = params.get("token_budget", [""])[0]
            token_budget = int(tb_raw) if tb_raw.isdigit() and int(tb_raw) > 0 else None
            state_root = Path(self.context.config.state_root)
            try:
                report = recall_4way(
                    root,
                    query,
                    state_root=state_root,
                    ontology_state=ontology_state_path(state_root=state_root),
                    use_reranker=use_reranker,
                    include_superseded=include_superseded,
                    limit=limit,
                    token_budget=token_budget,
                )
            except SearchQueryError as exc:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.json_response(HTTPStatus.OK, report.as_dict())
            return
        if parsed.path == "/api/reflect":
            from sb.ecosystem_context import ontology_state_path
            from sb.reflect import reflect_memory
            from sb.search_errors import SearchQueryError

            params = parse_qs(parsed.query)
            query = params.get("q", [""])[0]
            include_superseded = params.get("include_superseded", ["0"])[0] in {"1", "true", "yes"}
            use_reranker = params.get("rerank", ["1"])[0] not in {"0", "false", "no"}
            limit = _query_int(params, "limit", 8, 30)
            tb_raw = params.get("token_budget", ["2500"])[0]
            token_budget = int(tb_raw) if tb_raw.isdigit() and int(tb_raw) > 0 else 2500
            state_root = Path(self.context.config.state_root)
            try:
                report = reflect_memory(
                    root,
                    query,
                    state_root=state_root,
                    ontology_state=ontology_state_path(state_root=state_root),
                    use_reranker=use_reranker,
                    include_superseded=include_superseded,
                    limit=limit,
                    token_budget=token_budget,
                )
            except SearchQueryError as exc:
                self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self.json_response(HTTPStatus.OK, report.as_dict())
            return
        if parsed.path == "/api/search":
            values = parse_qs(parsed.query, keep_blank_values=True)
            query = values.get("q", [""])[0]
            hits = SearchIndex(
                root,
                hybrid=self.context.config.search_hybrid,
                registry_path=Path(self.context.config.knowledge_registry)
                if "knowledge_registry" in self.context.config.raw
                else None,
                min_similarity=self.context.config.search_min_similarity,
            ).search(
                query,
                _query_int(values, "limit", 10, 100),
                kinds=_query_many(values, "kind"),
                status=_query_optional(values, "status"),
                updated_from=_query_optional(values, "updated_from"),
                updated_to=_query_optional(values, "updated_to"),
                scope=_query_optional(values, "scope"),
            )
            self.json_response(HTTPStatus.OK, {"results": [hit.as_dict() for hit in hits]})
            return
        if parsed.path.startswith("/api/retracts/"):
            receipt_id = unquote(parsed.path.removeprefix("/api/retracts/")).strip("/")
            receipt = read_retract_receipt(root, receipt_id)
            if receipt is None:
                self.json_response(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            self.json_response(HTTPStatus.OK, receipt.as_dict())
            return
        if parsed.path.startswith("/api/pages/"):
            page_id = unquote(parsed.path.removeprefix("/api/pages/"))
            page = read_page(root, page_id).as_dict()
            self.json_response(HTTPStatus.OK, {**page, **page_receipt(root, page_id)})
            return
        if parsed.path == "/api/changes":
            values = parse_qs(parsed.query, keep_blank_values=True)
            days = _query_int(values, "days", 7, 3650)
            self.json_response(
                HTTPStatus.OK,
                {"changes": [row.as_dict() for row in recent_changes(root, days)]},
            )
            return
        if parsed.path == "/api/conflicts":
            self.json_response(
                HTTPStatus.OK,
                {"conflicts": [row.as_dict() for row in open_conflicts(root)]},
            )
            return
        if parsed.path == "/api/sources":
            self.json_response(
                HTTPStatus.OK,
                {"sources": list(source_status(self.context.config))},
            )
            return
        if parsed.path.startswith("/api/source-observations/"):
            receipt_id = unquote(parsed.path.removeprefix("/api/source-observations/")).strip("/")
            if "/" in receipt_id or not receipt_id:
                self.json_response(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            try:
                receipt = read(root, receipt_id)
            except AdmissionError as exc:
                self.json_response(_admission_status(exc), {"error": exc.code})
                return
            if receipt is None:
                self.json_response(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            self.json_response(HTTPStatus.OK, _observation_body(receipt))
            return
        if parsed.path == "/api/retention":
            params = parse_qs(parsed.query, keep_blank_values=True)
            report_dict = retention_report(root).as_dict()
            if params.get("summary", ["0"])[0] in {"1", "true", "yes"}:
                omitted = len(report_dict["orphan_blobs"])
                self.json_response(
                    HTTPStatus.OK,
                    {
                        **report_dict,
                        "orphan_blobs": [],
                        "orphan_blobs_omitted": omitted,
                    },
                )
                return
            self.json_response(HTTPStatus.OK, report_dict)
            return
        if parsed.path == "/api/metrics":
            values = parse_qs(parsed.query, keep_blank_values=True)
            limit = _query_int(values, "limit", 1000, 10_000)
            self.json_response(
                HTTPStatus.OK,
                metrics_summary(
                    root, limit, state_root=self.context.config.state_root
                ).as_dict(),
            )
            return
        self.json_response(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        with generation_request(self.path):
            self._dispatch_post()

    def _dispatch_post(self) -> None:
        if not self._authorized():
            return
        try:
            self._post()
        except AdmissionError as exc:
            self.json_response(_admission_status(exc), {"error": exc.code})
        except OwnerEffectError as exc:
            self.json_response(HTTPStatus.CONFLICT, {"error": str(exc)})
        except ManagedInspectionError as exc:
            self.json_response(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
        except (
            ValueError,
            TypeError,
            RememberRejected,
            UploadRejected,
            FileNotFoundError,
            VaultLintError,
        ) as exc:
            self.json_response(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (OSError, GitCommandError, RuntimeError) as exc:
            self.json_response(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": type(exc).__name__})

    def _post(self) -> None:
        parsed = urlsplit(self.path)
        maximum = MAX_UPLOAD_REQUEST_BYTES if parsed.path == "/api/uploads" else MAX_BODY_BYTES
        if parsed.path == "/api/source-observations":
            maximum = ((MAX_ENVELOPE_BYTES + 2) // 3) * 4 + 8192
        if parsed.path in {
            "/api/life/v1/events:batch",
            "/api/life/v1/exports/import",
        } or parsed.path.startswith(("/api/life/v1/overland/", "/api/life/v1/health/")):
            maximum = 24 * 1024 * 1024
        data = self._body(maximum)
        if parsed.path.startswith("/api/life/v1/"):
            self._life_post(parsed.path, data)
            return
        if parsed.path == "/api/recall/answer":
            from sb.life_contracts import LifeInputError
            from sb.recall_answers import date_excerpt, written_field_excerpt

            text = _string_field(data, "text", required=True)
            kind = _string_field(data, "kind", required=True)
            try:
                if kind == "date":
                    value = date_excerpt(text)
                elif kind == "assignee":
                    value = written_field_excerpt(text, "assignee")
                elif kind == "status":
                    value = written_field_excerpt(text, "status")
                else:
                    raise ValueError("kind must be date, assignee, or status")
            except LifeInputError as exc:
                self.json_response(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": exc.code})
                return
            self.json_response(HTTPStatus.OK, {"kind": kind, "value": value})
            return
        if parsed.path == "/api/uploads/retract":
            upload_id = _string_field(data, "upload_id", required=True)
            try:
                receipt = mutate_root(
                    self.context.config,
                    GenerationOperation.INBOX,
                    lambda root: _retract_upload(root, upload_id, self.context),
                )
            except (OSError, TimeoutError, ConnectionError):
                from datetime import UTC, datetime

                checked_at = (
                    datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                )
                self.json_response(
                    HTTPStatus.OK,
                    {
                        "deleted": False,
                        "indexed": False,
                        "restored": False,
                        "receipt_id": "",
                        "checked_at": checked_at,
                        "upload_id": upload_id,
                    },
                )
                return
            self.json_response(HTTPStatus.OK, receipt)
            return
        if parsed.path == "/api/source-observations":
            emitter = _string_field(data, "emitter", required=True)
            encoded = data.get("payload_base64")
            if not isinstance(encoded, str) or not encoded:
                raise ValueError("payload_base64 is required")
            try:
                payload = base64.b64decode(encoded, validate=True)
            except binascii.Error as exc:
                raise ValueError("payload_base64 is invalid") from exc
            receipt = mutate_root(
                self.context.config,
                GenerationOperation.INBOX,
                lambda root: admit(root, payload, emitter=emitter, config=self.context.config),
            )
            status = HTTPStatus.CREATED if receipt.state == "accepted_pending" else HTTPStatus.OK
            self.json_response(status, _observation_body(receipt))
            return
        if parsed.path == "/api/uploads":
            filename = _string_field(data, "filename", required=True)
            relative_path = _string_field(data, "relative_path", default=filename)
            device_id = _string_field(data, "device_id", default="mac")
            declared = _string_field(data, "content_sha256", default="") or None
            receipt = mutate_root(
                self.context.config,
                GenerationOperation.INBOX,
                lambda root: accept_upload(
                    root,
                    filename,
                    _decode_upload(data),
                    device_id=device_id,
                    relative_path=relative_path,
                    declared_sha256=declared,
                ),
            )
            status = HTTPStatus.CREATED if receipt.state == "queued" else HTTPStatus.OK
            self.json_response(status, receipt.as_dict())
            return
        if parsed.path == "/api/remember":
            content = data.get("content")
            title = data.get("title")
            if not isinstance(content, str) or not content.strip():
                raise ValueError("content is required")
            if title is not None and not isinstance(title, str):
                raise ValueError("title must be a string")
            rel = mutate_root(
                self.context.config,
                GenerationOperation.INBOX,
                lambda root: write_inbox(root, content, title),
            )
            self.json_response(HTTPStatus.CREATED, {"inbox_path": rel.as_posix()})
            return
        if parsed.path == "/api/inbox-discard":
            inbox_path = data.get("inbox_path")
            if not isinstance(inbox_path, str) or not inbox_path.strip():
                raise ValueError("inbox_path is required")
            discarded = mutate_root(
                self.context.config,
                GenerationOperation.INBOX,
                lambda root: discard_inbox(root, inbox_path),
            )
            self.json_response(HTTPStatus.OK, {"discarded": discarded})
            return
        if parsed.path == "/api/run":
            outcome = run_all(self.context.config, self.context.config.configured_source_ids)
            self.json_response(
                HTTPStatus.OK,
                {
                    "run_id": outcome.run_id,
                    "status": outcome.status,
                    "pages": outcome.pages,
                    "conflicts": outcome.conflicts,
                    "errors": outcome.errors,
                    "exit_code": outcome.exit_code,
                    "already_running": outcome.already_running,
                    "failure": redact_credentials(outcome.failure)[:1000]
                    if outcome.failure
                    else None,
                },
            )
            return
        if parsed.path.startswith("/api/pages/") and parsed.path.endswith(("/forget", "/correct")):
            prefix, _, operation = parsed.path.rpartition("/")
            page_id = unquote(prefix.removeprefix("/api/pages/")).strip("/")
            if not page_id:
                raise ValueError("page_id is required")
            result = apply_page_effect(
                self.context.config,
                page_id,
                "correct" if operation == "correct" else "forget",
                data.get("receipt"),
                record_id=_string_field(data, "record_id"),
                content=_string_field(data, "content"),
            )
            self.json_response(HTTPStatus.OK, result)
            return
        prefix = "/api/conflicts/"
        suffix = "/resolve"
        if parsed.path.startswith(prefix) and parsed.path.endswith(suffix):
            conflict_id = unquote(parsed.path[len(prefix) : -len(suffix)]).strip("/")
            decision = data.get("decision")
            note = data.get("note", "")
            if not isinstance(decision, str) or not isinstance(note, str):
                raise ValueError("decision and note must be strings")
            try:
                commit = mutate_root(
                    self.context.config,
                    GenerationOperation.EFFECT,
                    lambda root: Vault(root).resolve_conflict(
                        conflict_id,
                        decision,
                        note,
                        f"web-{conflict_id}",
                    ),
                )
            except FileNotFoundError as exc:
                raise ValueError("conflict missing") from exc
            self.json_response(HTTPStatus.OK, {"commit": commit})
            return
        if parsed.path == "/api/defense/scan":
            from sb.memory_defense import DefenseMode, DefensePolicy, scan_memory_defense

            text_val = data.get("text")
            if not isinstance(text_val, str):
                raise ValueError("text must be a string")
            mode_raw = str(data.get("mode") or "redact")
            mode: DefenseMode = "block" if mode_raw == "block" else "redact"
            include_pii = bool(data.get("include_pii", False))
            res = scan_memory_defense(
                text_val,
                policy=DefensePolicy(mode=mode, include_pii=include_pii),
            )
            self.json_response(HTTPStatus.OK, res.as_dict())
            return
        if parsed.path == "/api/mental-models/refresh":
            from sb.ecosystem_context import ontology_state_path
            from sb.mental_models import refresh_mental_models

            slug_val = data.get("slug")
            slug_str = slug_val.strip() if isinstance(slug_val, str) and slug_val.strip() else None
            state_root = Path(self.context.config.state_root)
            with read_root(self.context.config) as pinned:
                res = refresh_mental_models(
                    pinned,
                    slug=slug_str,
                    state_root=state_root,
                    ontology_state=ontology_state_path(state_root=state_root),
                )
            self.json_response(HTTPStatus.OK, res)
            return
        if parsed.path == "/api/reflect":
            from sb.ecosystem_context import ontology_state_path
            from sb.reflect import reflect_memory

            query_val = data.get("query")
            if not isinstance(query_val, str) or not query_val.strip():
                raise ValueError("query is required")
            state_root = Path(self.context.config.state_root)
            with read_root(self.context.config) as pinned:
                rep = reflect_memory(
                    pinned,
                    query_val.strip(),
                    state_root=state_root,
                    ontology_state=ontology_state_path(state_root=state_root),
                )
            self.json_response(HTTPStatus.OK, rep.as_dict())
            return
        self.json_response(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _life_import_request(self, path: str, data: JsonObject) -> bool:
        import base64
        import binascii

        from sb.life_contracts import LifeInputError
        from sb.life_http import error_status, require_source
        from sb.life_values import canonical_bytes, text
        from sb.pipeline import run_life_import

        route = path.removeprefix("/api/life/v1/")
        if not (route == "exports/import" or route.startswith(("overland/", "health/"))):
            return False
        try:
            if self.life_actor.client and not self.life_actor.can_write:
                raise LifeInputError("LIFE_SOURCE_NOT_ALLOWED")
            if route == "exports/import":
                if set(data) != {"source_id", "format", "filename", "content_base64"}:
                    raise LifeInputError("LIFE_IMPORT_INVALID")
                source = require_source(self.life_actor, data["source_id"])
                kind = text(data["format"], maximum=64)
                filename = text(data["filename"], maximum=512)
                try:
                    encoded = data["content_base64"]
                    if not isinstance(encoded, str):
                        raise LifeInputError("LIFE_IMPORT_INVALID")
                    raw = base64.b64decode(encoded, validate=True)
                except (binascii.Error, ValueError, TypeError) as exc:
                    raise LifeInputError("LIFE_IMPORT_INVALID") from exc
            else:
                kind, _, name = route.partition("/")
                source = require_source(self.life_actor, unquote(name))
                filename = kind + ".json"
                raw = canonical_bytes(data)
            outcome, result = run_life_import(
                self.life_config, source, kind, raw, filename=filename
            )
            if outcome.already_running:
                self.json_response(HTTPStatus.CONFLICT, {"error": "LIFE_WRITER_BUSY"})
            elif outcome.exit_code:
                code = (outcome.failure or "LIFE_IMPORT_FAILED").split(": ")[-1]
                code = (
                    code if code.startswith("LIFE_") and len(code) <= 100 else "LIFE_IMPORT_FAILED"
                )
                self.json_response(
                    HTTPStatus(error_status(code))
                    if code != "LIFE_IMPORT_FAILED"
                    else HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": code, "run_id": outcome.run_id},
                )
            else:
                # Overland removes its local queue only for this result.
                self.json_response(
                    HTTPStatus.OK if kind == "overland" else HTTPStatus.ACCEPTED,
                    {"result": "ok", **result, "run_id": outcome.run_id},
                )
        except LifeInputError as exc:
            self.json_response(HTTPStatus(error_status(exc.code)), {"error": exc.code})
        return True

    def _life_workflow_request(self, path: str, data: JsonObject) -> bool:
        from datetime import UTC, datetime

        from sb.life_api_reads import recall_request
        from sb.life_contracts import LifeInputError
        from sb.life_http import error_status
        from sb.pipeline import run_life_workflow

        route = path.removeprefix("/api/life/v1/")
        routes = {
            "questions/generate": "questions_generate",
            "briefings/generate": "briefing_generate",
            "tick": "tick",
            "deliveries/prepare": "delivery_prepare",
            "deliveries/state": "delivery_finish",
            "deliveries/opened": "delivery_opened",
            "relations": "relation_put",
            "entity-aliases": "entity_alias",
            "predictions/issue": "prediction_issue",
            "predictions/evaluate": "prediction_evaluate",
            "models/reserve": "model_reserve",
            "models/settle": "model_settle",
            "views/obsidian/ack": "view_ack",
            "collection/status": "collection_status",
        }
        command = routes.get(route)
        if route.startswith("questions/") and route.endswith("/response"):
            command = "question_response"
            data = {
                **data,
                "question_id": unquote(route[len("questions/") : -len("/response")]),
            }
        if route != "recall" and command is None:
            return False
        clock = datetime.now(UTC)
        try:
            if route == "recall":
                with read_root(self.context.config) as root:
                    result = recall_request(
                        self.life_config, root, self.life_actor, data, now=clock
                    )
                self.json_response(HTTPStatus.OK, result)
                return True
            if command is None:
                return False
            outcome, result = run_life_workflow(
                self.life_config,
                command,
                data,
                source_ids=self.life_actor.source_ids,
                scopes=self.life_actor.scopes,
                now=clock,
                client=self.life_actor.client,
                device_id=self.life_actor.device_id,
                client_can_write=self.life_actor.can_write,
            )
            if outcome.already_running:
                self.json_response(
                    HTTPStatus.CONFLICT, {"error": "LIFE_WRITER_BUSY", "retryable": True}
                )
            elif outcome.exit_code:
                detail = outcome.failure or "LIFE_WORKFLOW_FAILED"
                code = detail.split(": ")[-1]
                if not code.startswith("LIFE_") or len(code) > 100:
                    code = "LIFE_WORKFLOW_FAILED"
                status = error_status(code) if code != "LIFE_WORKFLOW_FAILED" else 503
                self.json_response(HTTPStatus(status), {"error": code, "run_id": outcome.run_id})
            else:
                self.json_response(
                    HTTPStatus.ACCEPTED,
                    {"state": "recorded", "result": result, "run_id": outcome.run_id},
                )
        except LifeInputError as exc:
            self.json_response(HTTPStatus(error_status(exc.code)), {"error": exc.code})
        return True

    def _life_post(self, path: str, data: JsonObject) -> None:
        if self._life_import_request(path, data):
            return
        if self._life_workflow_request(path, data):
            return
        from datetime import UTC, datetime
        from hashlib import sha256

        from sb.life_contracts import LifeInputError
        from sb.life_http import current_event, error_status, require_source
        from sb.life_values import text
        from sb.pipeline import run_life_batch, run_life_forget
        from sb.store.life import read_life_store

        clock = datetime.now(UTC)
        try:
            if self.life_actor.client and not self.life_actor.can_write:
                raise LifeInputError("LIFE_SOURCE_NOT_ALLOWED")
            if path == "/api/life/v1/events:batch":
                if set(data) != {"source_id", "items"} or not isinstance(data["items"], list):
                    raise LifeInputError("LIFE_BATCH_INVALID")
                source = require_source(self.life_actor, data["source_id"])
                outcome, receipts = run_life_batch(
                    self.life_config, source, data["items"], now=clock
                )
            elif path == "/api/life/v1/corrections":
                allowed = {
                    "event_id",
                    "expected_revision",
                    "replacement",
                    "reason",
                    "idempotency_key",
                    "event_status",
                }
                if set(data) - allowed:
                    raise LifeInputError("LIFE_UNKNOWN_FIELD")
                identity = text(data.get("event_id"), maximum=160)
                key = text(data.get("idempotency_key"), maximum=256)
                replacement = text(data.get("replacement"), maximum=100000, empty=True)
                reason = text(data.get("reason"), maximum=2000)
                expected = data.get("expected_revision")
                if type(expected) is not int or expected < 1:
                    raise LifeInputError("LIFE_REVISION_INVALID")
                with read_root(self.context.config) as root:
                    event = current_event(self.life_config, root, self.life_actor, identity, clock)
                    with read_life_store(root) as store:
                        original = decode_json(
                            store.evidence(
                                identity,
                                scopes=self.life_actor.scopes,
                                now=clock,
                                revision=expected,
                            )
                        )
                if not isinstance(original, dict):
                    raise LifeInputError("LIFE_RECORD_CORRUPT")
                original.update(
                    body=replacement,
                    change_reason=reason,
                    source_version="correction-" + sha256(key.encode()).hexdigest(),
                    evidence_level="user_asserted",
                    review_state="confirmed",
                )
                if "event_status" in data:
                    original["event_status"] = data["event_status"]
                outcome, receipts = run_life_batch(
                    self.life_config,
                    event.source_id,
                    [
                        {
                            "idempotency_key": key,
                            "payload": original,
                            "expected_revision": expected,
                        }
                    ],
                    now=clock,
                )
            elif path == "/api/life/v1/withdrawals":
                if self.life_actor.client:
                    raise LifeInputError("LIFE_SOURCE_NOT_ALLOWED")
                if set(data) != {"source_id", "event_id", "expected_revision"}:
                    raise LifeInputError("LIFE_INPUT_INVALID")
                source = require_source(self.life_actor, data["source_id"])
                identity = text(data.get("event_id"), maximum=160)
                expected = data.get("expected_revision")
                if type(expected) is not int or expected < 1:
                    raise LifeInputError("LIFE_REVISION_INVALID")
                outcome = run_life_forget(self.life_config, source, identity, expected, now=clock)
                receipts = ()
            else:
                raise LifeInputError("LIFE_ROUTE_NOT_FOUND")
            if outcome.already_running:
                self.json_response(
                    HTTPStatus.CONFLICT, {"error": "LIFE_WRITER_BUSY", "retryable": True}
                )
            elif outcome.exit_code != 0:
                detail = outcome.failure or "LIFE_PUBLICATION_FAILED"
                code = detail.split(": ")[-1]
                if not code.startswith("LIFE_"):
                    code = "LIFE_PUBLICATION_FAILED"
                self.json_response(
                    HTTPStatus(error_status(code))
                    if code != "LIFE_PUBLICATION_FAILED"
                    else HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": code, "run_id": outcome.run_id, "state": "not_confirmed"},
                )
            else:
                result = {
                    "receipts": list(receipts),
                    "run_id": outcome.run_id,
                    "state": "published",
                    "device_projected": False,
                }
                if path.endswith("withdrawals"):
                    result.update(physical_raw_erasure=False, offline_copies_recalled=False)
                self.json_response(HTTPStatus.ACCEPTED, result)
        except LifeInputError as exc:
            self.json_response(HTTPStatus(error_status(exc.code)), {"error": exc.code})

    def _json(self, status: HTTPStatus, payload: JsonInput) -> None:
        self.json_response(status, payload)

    def _get(self, root: Path) -> None:
        # Keep the original fault-injection seam while dispatching the public method.
        self.get_response(root)


def _handler(web_context: WebContext) -> type[Handler]:
    class ConfiguredHandler(Handler):
        context: ClassVar[WebContext] = web_context

    return ConfiguredHandler


def build_server(
    config: Config | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> SecondBrainHTTPServer:
    """Build a local console server; non-loopback binding requires a token."""
    chosen = load_config() if config is None else config
    from sb.vault_owner import require_vault_owner

    require_vault_owner(Path(chosen.vault_root))
    token = os.environ.get("SB_WEB_TOKEN") or None
    if not _is_loopback(host) and token is None:
        raise ValueError("non-loopback web binding requires SB_WEB_TOKEN")
    context = WebContext(chosen, Path(chosen.vault_root).expanduser(), token)
    return SecondBrainHTTPServer((host, port), _handler(context))


def main(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Run the local web console until interrupted."""
    server = build_server(host=host, port=port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
