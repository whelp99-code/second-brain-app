"""Comprehensive unit & integration tests for the Hindsight-inspired Second Brain roadmap."""

from __future__ import annotations

import json
import stat
import subprocess
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Barrier
from typing import Any
from urllib.request import Request, urlopen

import anyio
import pytest

from sb.agent_hooks import (
    detect_repo_bank,
    handle_prompt_recall,
    handle_session_retain,
    handle_session_start,
    install_agent_hooks,
    list_agent_learnings,
)
from sb.config import Config
from sb.mcp import MCPServer, build_server
from sb.memory_defense import (
    DefensePolicy,
    MemoryDefenseBlockedError,
    defend_text,
    rule_catalog,
    scan_memory_defense,
)
from sb.mental_models import (
    get_mental_model,
    list_mental_models,
    refresh_mental_models,
    upsert_mental_model,
)
from sb.observability import collect_ops_overview, render_ops_dashboard_html
from sb.observations import consolidate_observations, observations_summary, query_observations
from sb.ontology_bridge import query_ontology_state
from sb.ontology_indexer import DEFAULT_VAULT_SOURCES, build_vault_ontology
from sb.recall_4way import recall_4way
from sb.reflect import reflect_memory
from sb.semantic_onnx import (
    build_semantic_index,
    query_semantic_index,
    semantic_index_summary,
)
from sb.temporal_query import extract_temporal_window, strip_temporal_text, temporal_proximity
from sb.vault import init_vault
from sb.web import build_server as build_web_server


class _FakeEmbedder:
    """Deterministic bag-of-keywords 8-d embedder for offline tests."""

    @property
    def model_id(self) -> str:
        return "fake/hs-embed-test"

    @property
    def dim(self) -> int:
        return 8

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        vocab = ("견적", "유지보수", "케이브이", "jarvis", "crm", "차단", "원인", "배포")
        out: list[list[float]] = []
        for t in texts:
            low = t.casefold()
            vec = [1.0 if kw in low else 0.05 for kw in vocab]
            out.append(vec)
        return out


class _FakeReranker:
    @property
    def model_id(self) -> str:
        return "fake/hs-rerank-test"

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        tokens = [w.casefold() for w in query.split() if len(w) >= 2]
        scores: list[float] = []
        for doc in documents:
            low = doc.casefold()
            hits = sum(1 for tok in tokens if tok in low)
            scores.append(min(0.99, 0.1 + 0.3 * hits))
        return scores


def _make_sample_vault(tmp_path: Path) -> tuple[Path, Path]:
    vault_root = tmp_path / "vault"
    state_root = tmp_path / "state"
    vault_root.mkdir()
    state_root.mkdir()
    _ = init_vault(vault_root)
    wiki = vault_root / "wiki"
    wiki.mkdir(exist_ok=True)
    daily = vault_root / "daily"
    daily.mkdir(exist_ok=True)

    (wiki / "customer-kv.md").write_text(
        "---\n"
        "title: 케이브이머티리얼즈 고객사 현황\n"
        "status: active\n"
        "updated: 2026-11-26\n"
        "---\n"
        "# 케이브이머티리얼즈 고객사 현황\n\n"
        "담당자 woosang.kim@goodussolution.com 승인 완료.\n"
        "관련 견적: [[quote-kv-2027]]\n"
        "Core5 CRM 연계 진행 중.\n",
        encoding="utf-8",
    )
    (wiki / "quote-kv-2027.md").write_text(
        "---\n"
        "title: 케이브이머티리얼즈 27년 유지보수 견적\n"
        "status: active\n"
        "updated: 2026-11-28\n"
        "---\n"
        "# 케이브이머티리얼즈 27년 유지보수 견적\n\n"
        "단가표 미확정 때문에 발송 지연(차단) 상태: [[price-blocker]]\n"
        "후속 단계로 고객 회신 확인 예정.\n",
        encoding="utf-8",
    )
    (wiki / "price-blocker.md").write_text(
        "---\n"
        "title: 가격정책 단가표 지연 원인 분석\n"
        "status: active\n"
        "updated: 2026-11-25\n"
        "---\n"
        "# 가격정책 단가표 지연 원인 분석\n\n"
        "외부 공급사 회신 지연이 원인이며 JARVIS 알림 연동 결정됨.\n"
        "price-api 데이터 동기화 보류 중.\n",
        encoding="utf-8",
    )
    (wiki / "quote-kv-old.md").write_text(
        "---\n"
        "title: 케이브이머티리얼즈 구버전 견적\n"
        "status: superseded\n"
        "superseded_by: wiki/quote-kv-2027\n"
        "updated: 2026-09-10\n"
        "---\n"
        "# 구버전 견적\n\n폐기된 견적입니다.\n",
        encoding="utf-8",
    )
    (daily / "2026-11-28.md").write_text(
        "---\n"
        "title: 2026-11-28 Daily\n"
        "status: active\n"
        "updated: 2026-11-28\n"
        "---\n"
        "# 2026-11-28\n\nSecond Brain 배포 및 온톨로지 검증 완료.\n",
        encoding="utf-8",
    )
    # Commit & rebuild FTS search index
    _ = subprocess.run(["git", "-C", str(vault_root), "add", "-A"], check=True, capture_output=True)
    _ = subprocess.run(
        [
            "git",
            "-C",
            str(vault_root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "-qm",
            "seed pages",
        ],
        check=True,
        capture_output=True,
    )
    from sb.search import SearchIndex

    SearchIndex(vault_root, hybrid=False).project()
    return vault_root, state_root


def test_semantic_onnx_incremental_index_and_query(tmp_path: Path) -> None:
    vault_root, state_root = _make_sample_vault(tmp_path)
    idx_path = state_root / "semantic-index.sqlite"
    embedder = _FakeEmbedder()

    s1 = build_semantic_index(vault_root, idx_path, embedder=embedder, batch_size=2)
    assert s1.pages_total == 5
    assert s1.pages_encoded == 5
    assert s1.pages_reused == 0
    assert stat.S_IMODE(idx_path.stat().st_mode) == 0o600

    # Incremental second run should reuse 100% of unchanged pages
    s2 = build_semantic_index(vault_root, idx_path, embedder=embedder, batch_size=2)
    assert s2.pages_encoded == 0
    assert s2.pages_reused == 5

    # Active-only default excludes superseded quote
    hits = query_semantic_index(idx_path, "케이브이 유지보수 견적", embedder=embedder, limit=10)
    page_ids = [h.page_id for h in hits]
    assert "wiki/quote-kv-2027" in page_ids
    assert "wiki/quote-kv-old" not in page_ids

    # Date filter works
    nov_hits = query_semantic_index(
        idx_path,
        "케이브이 견적",
        embedder=embedder,
        limit=10,
        date_from="2026-11-26",
        date_to="2026-11-30",
    )
    assert all((h.updated or "") >= "2026-11-26" for h in nov_hits)

    summary = semantic_index_summary(idx_path, models_dir=state_root / "models")
    assert summary["state_loaded"] is True
    assert summary["pages_total"] == 5


def test_temporal_query_extraction_korean_and_english() -> None:
    ref = date(2026, 12, 14)

    w_day = extract_temporal_window("2026-11-26 견적 확인", reference_date=ref)
    assert w_day is not None and w_day.start_date == "2026-11-26" and w_day.end_date == "2026-11-26"

    w_ym = extract_temporal_window("2026년 11월 유지보수 건", reference_date=ref)
    assert w_ym is not None and w_ym.start_date == "2026-11-01" and w_ym.end_date == "2026-11-30"

    w_lw = extract_temporal_window("지난주 회의 요약", reference_date=ref)
    assert w_lw is not None and w_lw.start_date == "2026-12-07" and w_lw.end_date == "2026-12-13"

    w_rec = extract_temporal_window("최근 14일 장애 이력", reference_date=ref)
    assert w_rec is not None and w_rec.start_date == "2026-11-30" and w_rec.end_date == "2026-12-14"

    w_en = extract_temporal_window("What quotes were sent in November?", reference_date=ref)
    assert w_en is not None and w_en.start_date == "2026-11-01" and w_en.end_date == "2026-11-30"

    assert temporal_proximity("2026-11-26", w_ym) == 1.0
    assert 0.0 < temporal_proximity("2026-10-15", w_ym) < 0.8


def test_memory_defense_45_plus_rules_redact_and_block() -> None:
    cat = rule_catalog()
    assert cat["total_rules"] >= 45

    aws_key = "AKIA" + "1234567890ABCDEF"
    anth_key = "sk-ant-" + "aB12cD34eF56gH78iJ90kL"
    slack_key = "xoxb-" + "123456789012-123456789012-abcdefghijkl"
    db_uri = "postgres://admin:supersecretpass@db.internal:5432/prod"
    sample = f"aws={aws_key} claude={anth_key} slack={slack_key} db={db_uri} phone=010-1234-5678"

    res = scan_memory_defense(sample, policy=DefensePolicy(mode="redact", include_pii=False))
    assert not res.blocked
    assert aws_key not in res.redacted_text
    assert anth_key not in res.redacted_text
    assert slack_key not in res.redacted_text
    assert "supersecretpass" not in res.redacted_text
    # Contact phone preserved when include_pii=False
    assert "010-1234-5678" in res.redacted_text
    assert res.counts_by_rule.get("aws_access_key") == 1
    assert res.counts_by_rule.get("anthropic_api_key") == 1
    assert res.counts_by_rule.get("slack_token") == 1
    assert res.counts_by_rule.get("db_connection_uri") == 1

    # PII mode catches phone too
    res_pii = scan_memory_defense(sample, policy=DefensePolicy(mode="redact", include_pii=True))
    assert "010-1234-5678" not in res_pii.redacted_text
    assert res_pii.counts_by_rule.get("kr_mobile_phone") == 1

    # Block mode raises MemoryDefenseBlockedError
    with pytest.raises(MemoryDefenseBlockedError):
        _ = defend_text(sample, policy=DefensePolicy(mode="block"))


def test_causal_ontology_4way_observations_mental_models_and_reflect(tmp_path: Path) -> None:
    vault_root, state_root = _make_sample_vault(tmp_path)
    embedder = _FakeEmbedder()
    reranker = _FakeReranker()

    onto_path = state_root / "ontology-state.json"
    sem_path = state_root / "semantic-index.sqlite"
    _, onto_sum = build_vault_ontology(vault_root, output_path=onto_path)
    assert onto_sum.relations_total >= 4
    # Causal/blocker/decision predicates extracted
    preds = set(onto_sum.relations_by_predicate.keys())
    assert preds & {"caused_by", "blocks", "decided_by", "follows", "belongs_to"}
    assert onto_sum.superseded_count == 1

    # 2-hop ontology query traverses customer -> quote -> price-blocker
    q2 = query_ontology_state(
        onto_path,
        "케이브이머티리얼즈",
        allowed_sources=DEFAULT_VAULT_SOURCES,
        hops=2,
        limit=10,
    )
    assert len(q2.ontology_hits) >= 1
    assert len(q2.relations) >= 2

    # Build semantic index + run 4-way recall with temporal window & reranker & token budget
    _ = build_semantic_index(vault_root, sem_path, embedder=embedder)
    r4 = recall_4way(
        vault_root,
        "2026년 11월 케이브이 유지보수 견적",
        state_root=state_root,
        ontology_state=onto_path,
        semantic_index=sem_path,
        embedder=embedder,
        reranker=reranker,
        token_budget=600,
        reference_date=date(2026, 12, 14),
    )
    assert r4.temporal_window is not None
    assert r4.reranker_used is True
    assert r4.arm_counts["bm25"] >= 1
    assert r4.arm_counts["semantic"] >= 1
    assert r4.arm_counts["graph"] >= 1
    assert r4.arm_counts["temporal"] >= 1
    assert r4.estimated_tokens <= 600 or len(r4.items) == 1
    assert any(item.page_id == "wiki/quote-kv-2027" for item in r4.items)
    assert all(item.page_id != "wiki/quote-kv-old" for item in r4.items)

    # Observations consolidation + revision history tracking across runs
    _, obs_sum1 = consolidate_observations(vault_root, ontology_state_path=onto_path, state_root=state_root)
    assert obs_sum1["active_total"] >= 2
    assert obs_sum1["created"] >= 2
    _, obs_sum2 = consolidate_observations(vault_root, ontology_state_path=onto_path, state_root=state_root)
    assert obs_sum2["created"] == 0  # idempotent refinement
    obs_q = query_observations("케이브이", state_root=state_root)
    assert len(obs_q["observations"]) >= 1
    assert observations_summary(state_root=state_root)["state_loaded"] is True

    # Mental Models: upsert + deterministic refresh + LLM-assisted refresh + 0-latency read
    _ = upsert_mental_model(
        "kv-status",
        "케이브이 현황",
        "케이브이 견적 지연",
        tags=["kv", "quotes"],
        state_root=state_root,
    )
    mm_res = refresh_mental_models(
        vault_root,
        state_root=state_root,
        ontology_state=onto_path,
        semantic_index=sem_path,
        embedder=embedder,
        reranker=reranker,
        synthesizer=lambda _p, _s: "케이브이 27년 유지보수 견적은 단가표 지연으로 보류 중입니다.",
    )
    assert "kv-status" in mm_res["refreshed_slugs"]
    mm_entry = get_mental_model("kv-status", state_root=state_root)
    assert mm_entry is not None
    assert mm_entry["llm_synthesized"] is True
    assert (state_root / "mental-models" / "kv-status.md").is_file()
    assert len(list_mental_models(state_root=state_root, tag="kv")) == 1

    # Reflect multi-step synthesis
    ref = reflect_memory(
        vault_root,
        "케이브이 견적 지연 원인은?",
        state_root=state_root,
        ontology_state=onto_path,
        semantic_index=sem_path,
        embedder=embedder,
        reranker=reranker,
        synthesizer=lambda _p, _s: "외부 공급사 회신 지연으로 인한 단가표 미확정이 원인입니다 (wiki/price-blocker).",
    )
    assert ref.llm_synthesized is True
    assert "wiki/price-blocker" in ref.answer
    assert len(ref.key_findings) >= 1
    assert len(ref.supporting_observations) >= 1


def test_omo_hook_install_keeps_global_hooks_and_moves_the_legacy_file(tmp_path: Path) -> None:
    hook_file = tmp_path / ".omo" / "agent" / "hooks.json"
    legacy = tmp_path / ".omo" / "hooks" / "second-brain-hooks.json"
    for path in (hook_file, legacy):
        path.parent.mkdir(parents=True)
    existing = {"hooks": [{"type": "command", "command": "existing-hook"}]}
    _ = hook_file.write_text(json.dumps({"hooks": {"SessionStart": [existing]}}), encoding="utf-8")
    _ = legacy.write_text("{}", encoding="utf-8")

    _ = install_agent_hooks(home_dir=tmp_path, targets=("omo",))
    assert legacy.is_file()
    installed = install_agent_hooks(home_dir=tmp_path, targets=("omo",), apply=True)
    assert installed["targets"]["omo"] == {"path": str(hook_file), "status": "installed"}
    entries = json.loads(hook_file.read_text(encoding="utf-8"))["hooks"]["SessionStart"]
    assert entries[0] == existing and len(entries) == 2
    assert not legacy.parent.exists()
    again = install_agent_hooks(home_dir=tmp_path, targets=("omo",), apply=True)
    assert again["targets"]["omo"]["status"] == "already_installed"


def test_omo_hook_install_leaves_an_unexpected_hooks_shape_and_the_legacy_hook_alone(tmp_path: Path) -> None:
    hook_file = tmp_path / ".omo" / "agent" / "hooks.json"
    legacy = tmp_path / ".omo" / "hooks" / "second-brain-hooks.json"
    for path in (hook_file, legacy):
        path.parent.mkdir(parents=True)
    original = json.dumps({"hooks": {"SessionStart": {"hooks": [{"type": "command", "command": "existing-hook"}]}}})
    _ = hook_file.write_text(original, encoding="utf-8")
    _ = legacy.write_text("{}", encoding="utf-8")

    result = install_agent_hooks(home_dir=tmp_path, targets=("omo",), apply=True)
    assert result["targets"]["omo"]["status"] == "skipped_unexpected_config"
    assert hook_file.read_text(encoding="utf-8") == original
    assert legacy.is_file()


def test_agent_hooks_auto_recall_defended_retain_and_safe_install(tmp_path: Path) -> None:
    vault_root, state_root = _make_sample_vault(tmp_path)
    onto_path = state_root / "ontology-state.json"
    _ = build_vault_ontology(vault_root, output_path=onto_path)
    _ = consolidate_observations(vault_root, ontology_state_path=onto_path, state_root=state_root)
    _ = refresh_mental_models(vault_root, state_root=state_root, ontology_state=onto_path)

    # Repo bank detection
    assert detect_repo_bank(vault_root) == "vault"

    # Defended retain redacts embedded secret before writing jsonl
    secret_val = "ghp_" + "A" * 36
    ret = handle_session_retain(
        f"Decided to use ONNX hs-embed-1; leaked={secret_val}",
        state_root=state_root,
        repo="vault",
        session_id="sess-1",
        decisions=["Use 384d float16 vectors"],
    )
    assert ret["stored"] is True
    assert secret_val not in ret["record"]["summary"]
    assert "github_token" in ret["record"]["defense_rules"]
    assert len(list_agent_learnings(state_root=state_root, repo="vault")) == 1

    # SessionStart injects learning + mental models within token budget
    ss = handle_session_start(vault_root, state_root=state_root, cwd=vault_root, session_id="sess-2", agent="claude")
    assert ss["repo"] == "vault"
    assert "hs-embed-1" in ss["context"]
    assert ss["hook_output"]["hookSpecificOutput"]["hookEventName"] == "SessionStart"

    # Prompt recall skips trivial acknowledgements and recalls substantive prompts
    skip = handle_prompt_recall(vault_root, "진행해", state_root=state_root, cwd=vault_root)
    assert skip["skipped"] is True
    hit = handle_prompt_recall(vault_root, "케이브이 유지보수 견적", state_root=state_root, cwd=vault_root)
    assert hit["skipped"] is False
    assert hit["items_count"] >= 1

    # Safe non-destructive hook installation preserves existing hooks
    fake_home = tmp_path / "home"
    (fake_home / ".claude").mkdir(parents=True)
    (fake_home / ".gemini").mkdir(parents=True)
    (fake_home / ".omo").mkdir(parents=True)
    (fake_home / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "existing-hide-hook"}]}]}}),
        encoding="utf-8",
    )
    (fake_home / ".gemini" / "settings.json").write_text(
        json.dumps({"hooks": {"BeforeAgent": [{"hooks": [{"type": "command", "command": "existing-orca-hook"}]}]}}),
        encoding="utf-8",
    )

    dry = install_agent_hooks(home_dir=fake_home, apply=False)
    assert dry["targets"]["claude"]["status"] == "would_install"

    applied = install_agent_hooks(home_dir=fake_home, apply=True)
    assert applied["targets"]["claude"]["status"] == "installed"
    assert applied["targets"]["gemini"]["status"] == "installed"
    assert applied["targets"]["omo"]["status"] == "installed"

    claude_cfg = json.loads((fake_home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert len(claude_cfg["hooks"]["SessionStart"]) == 2
    assert claude_cfg["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "existing-hide-hook"
    assert (fake_home / ".claude" / "settings.json.bak-sb-hooks").is_file()

    # Second call is idempotent
    again = install_agent_hooks(home_dir=fake_home, apply=True)
    assert again["targets"]["claude"]["status"] == "already_installed"


def _tool_names(srv: MCPServer) -> set[str]:
    async def _list() -> set[str]:
        return {t.name for t in await srv.list_tools()}

    return anyio.run(_list)


def test_mcp_contract_isolation_and_web_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault_root, state_root = _make_sample_vault(tmp_path)
    onto_path = state_root / "ontology-state.json"
    _ = build_vault_ontology(vault_root, output_path=onto_path)
    _ = consolidate_observations(vault_root, ontology_state_path=onto_path, state_root=state_root)
    _ = refresh_mental_models(vault_root, state_root=state_root, ontology_state=onto_path)

    cfg = Config(
        raw={
            "vault_root": str(vault_root),
            "state_root": str(state_root),
            "share_root": str(tmp_path / "share"),
            "backup_root": str(tmp_path / "backups"),
        }
    )

    # Locked default & task32-schema4 profiles MUST NOT leak cognitive tools
    monkeypatch.delenv("SB_MCP_ONTOLOGY", raising=False)
    default_tools = _tool_names(build_server(config=cfg))
    for name in (
        "sb_ontology_query",
        "sb_hybrid_recall",
        "sb_recall4",
        "sb_reflect",
        "sb_observations",
        "sb_mental_models",
        "sb_agent_retain",
    ):
        assert name not in default_tools

    # Opt-in agent MCP exposes all 7 cognitive tools
    agent_srv = build_server(config=cfg, enable_ontology=True)
    agent_tools = _tool_names(agent_srv)
    for name in (
        "sb_ontology_query",
        "sb_hybrid_recall",
        "sb_recall4",
        "sb_reflect",
        "sb_observations",
        "sb_mental_models",
        "sb_agent_retain",
    ):
        assert name in agent_tools

    # Ops overview & HTML dashboard include new cards
    ov = collect_ops_overview(state_root=state_root, share_root=tmp_path / "share", probe_system=False)
    assert ov["observations"]["state_loaded"] is True
    assert ov["mental_models"]["state_loaded"] is True
    assert ov["capabilities"]["recall_4way"] is True
    assert "Cognitive Memory" in render_ops_dashboard_html()

    # Live HTTP checks on ephemeral loopback server
    srv = build_web_server(cfg, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    import threading

    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        def _get(path: str) -> dict[str, Any]:
            with urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))

        def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
            req = Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))

        r4 = _get("/api/recall4?q=%EA%B2%AC%EC%A0%81&rerank=0")
        assert len(r4["items"]) >= 1

        rf = _get("/api/reflect?q=%EA%B2%AC%EC%A0%81&rerank=0")
        assert "[Reflect]" in rf["answer"]

        ob = _get("/api/observations?q=%EC%BC%80%EC%9D%B4%EB%B8%8C%EC%9D%B4")
        assert ob["state_loaded"] is True

        mm = _get("/api/mental-models")
        assert mm["total"] >= 4

        df = _post("/api/defense/scan", {"text": "token=ghp_" + "Z" * 36, "mode": "redact"})
        assert df["findings_total"] >= 1
        assert "ghp_" not in df["redacted_text"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_semantic_index_uses_committed_pages_and_refreshes_reused_metadata(tmp_path: Path) -> None:
    root, state = _make_sample_vault(tmp_path)
    path = state / "semantic-index.sqlite"
    embedder = _FakeEmbedder()
    page = root / "wiki/quote-kv-2027.md"
    committed = page.read_text()
    page.write_text(committed.replace("단가표", "uncommitted-marker"))
    (root / "wiki/untracked.md").write_text("# Untracked")
    first = build_semantic_index(root, path, embedder=embedder)
    assert first.pages_total == 5
    hits = query_semantic_index(path, "견적", embedder=embedder, limit=10)
    quote = next(hit for hit in hits if hit.page_id == "wiki/quote-kv-2027")
    assert "단가표" in quote.snippet
    assert "uncommitted-marker" not in quote.snippet

    page.write_text(
        committed.replace("status: active", "status: active\nsuperseded_by: wiki/new")
        .replace("updated: 2026-11-28", "updated: 2026-12-01")
    )
    subprocess.run(["git", "add", "--", "wiki/quote-kv-2027.md"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-qm", "update metadata"],
        cwd=root,
        check=True,
    )
    second = build_semantic_index(root, path, embedder=embedder)
    assert second.pages_encoded == 0
    assert second.pages_reused == 5
    assert all(
        hit.page_id != quote.page_id
        for hit in query_semantic_index(path, "견적", embedder=embedder, limit=10)
    )
    dated = query_semantic_index(
        path, "견적", embedder=embedder, include_superseded=True,
        date_from="2026-12-01", date_to="2026-12-01",
    )
    assert [(hit.page_id, hit.status) for hit in dated] == [(quote.page_id, "superseded")]


@pytest.mark.parametrize(
    ("phrase", "topic"),
    [("Last  Week", "maintenance"), ("이번주", "견적"), ("지난 주", "회의"), ("그저께", "작업")],
)
def test_strip_named_relative_time(phrase: str, topic: str) -> None:
    query = f"{phrase} {topic}"
    window = extract_temporal_window(query, reference_date=date(2026, 12, 14))
    assert window is not None
    assert window.matched_text == phrase
    assert strip_temporal_text(query, window) == topic


@pytest.mark.parametrize("assignment", ["token=FORBIDDEN_TOKEN", "secret=FORBIDDEN", "password=short"])
def test_memory_defense_preserves_baseline_credential_assignments(assignment: str) -> None:
    redacted, result = defend_text(assignment)
    assert redacted == "[REDACTED:credential_assignment]"
    assert len(result.findings) == 1
    with pytest.raises(MemoryDefenseBlockedError):
        defend_text(assignment, policy=DefensePolicy(mode="block"))


@pytest.mark.parametrize("phrase", ["blocked by", "waiting on"])
def test_passive_blocker_refs_point_from_blocker_to_dependent(tmp_path: Path, phrase: str) -> None:
    root, state = _make_sample_vault(tmp_path)
    (root / "wiki/task-a.md").write_text(f"# Task A\n\nTask A is {phrase} [[task-b]]\n")
    (root / "wiki/task-b.md").write_text("# Task B\n")
    path = state / "ontology-state.json"
    build_vault_ontology(root, output_path=path)
    report = query_ontology_state(path, "Task A", allowed_sources=DEFAULT_VAULT_SOURCES)
    assert [(rel.subject_label, rel.object_label) for rel in report.relations
            if rel.predicate == "blocks"] == [("Task B", "Task A")]


def test_temporal_ontology_fallback_applies_source_evidence_and_status_guards(tmp_path: Path) -> None:
    root, state = _make_sample_vault(tmp_path)
    path = state / "ontology-state.json"
    build_vault_ontology(root, output_path=path)
    raw = json.loads(path.read_text())
    wiki, daily = DEFAULT_VAULT_SOURCES
    by_page = {
        row["page_id"]: row for rows in raw["dataset"].values()
        if isinstance(rows, list) for row in rows if "page_id" in row and "label" in row
    }
    customer = by_page["wiki/customer-kv"]
    quote = by_page["wiki/quote-kv-2027"]
    raw["fact_status"][customer["id"]]["status"] = "superseded"
    raw["fact_evidence"][quote["id"]] = raw["fact_evidence"][by_page["daily/2026-11-28"]["id"]]
    path.write_text(json.dumps(raw))

    def temporal_pages(sources: tuple[str, ...]) -> set[str]:
        report = recall_4way(
            root, "2026년 11월", state_root=state, ontology_state=path,
            allowed_sources=sources, use_reranker=False,
        )
        return {item.page_id for item in report.items if "temporal" in item.arms}

    assert temporal_pages((wiki,)) == {"wiki/price-blocker"}
    assert temporal_pages((wiki, daily)) == {"wiki/price-blocker", "daily/2026-11-28"}
    raw["withdrawn_source_ids"] = [wiki]
    path.write_text(json.dumps(raw))
    assert temporal_pages((wiki, daily)) == {"daily/2026-11-28"}


def test_memory_defense_redacts_overlapping_assignment_and_pem() -> None:
    secret = "secret=-----BEGIN PRIVATE KEY-----\nFORBIDDEN_MATERIAL\n-----END PRIVATE KEY-----"
    redacted, result = defend_text(f"before {secret} after")
    assert redacted == "before [REDACTED:credential_assignment] after"
    assert result.findings[0].end == len("before ") + len(secret)


def test_observations_remove_withdrawn_evidence_from_existing_store(tmp_path: Path) -> None:
    root, state = _make_sample_vault(tmp_path)
    path = state / "ontology-state.json"
    raw, _ = build_vault_ontology(root, output_path=path)
    payload, _ = consolidate_observations(root, state_root=state)
    assert "케이브이머티리얼즈" in json.dumps(payload, ensure_ascii=False)

    raw["withdrawn_source_ids"] = [DEFAULT_VAULT_SOURCES[0]]
    path.write_text(json.dumps(raw))
    payload, _ = consolidate_observations(root, state_root=state)

    assert "케이브이머티리얼즈" not in json.dumps(payload, ensure_ascii=False)
    assert all(
        not evidence["page_id"].startswith("wiki/")
        for observation in payload["observations"]
        for evidence in observation["evidence"]
    )


def test_hub_membership_does_not_inherit_body_causal_predicate(tmp_path: Path) -> None:
    root, state = _make_sample_vault(tmp_path)
    (root / "wiki/incident.md").write_text(
        "# Incident\n\nJARVIS failed because of [[network]].\nCore5 is unaffected.\n"
    )
    (root / "wiki/network.md").write_text("# Network\n")
    path = state / "ontology-state.json"
    build_vault_ontology(root, output_path=path)
    report = query_ontology_state(path, "Incident", allowed_sources=DEFAULT_VAULT_SOURCES)
    assert {
        (rel.predicate, rel.object_label)
        for rel in report.relations if rel.subject_label == "Incident"
    } == {("belongs_to", "JARVIS"), ("belongs_to", "Core5 CRM"), ("caused_by", "Network")}


def test_concurrent_model_refresh_preserves_both_updates_and_upsert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sb import mental_models

    root, state = _make_sample_vault(tmp_path)
    upsert_mental_model("first", "First", "견적", state_root=state)
    upsert_mental_model("second", "Second", "배포", state_root=state)

    def upsert_during_retrieval() -> None:
        upsert_mental_model("first", "First", "견적", tags=["updated"], state_root=state)

    barrier = Barrier(2, action=upsert_during_retrieval, timeout=10)

    def synchronized_recall(*args: Any, **kwargs: Any) -> Any:
        barrier.wait()
        return recall_4way(*args, **kwargs)

    monkeypatch.setattr(mental_models, "recall_4way", synchronized_recall)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {
            slug: pool.submit(refresh_mental_models, root, slug=slug, state_root=state)
            for slug in ("first", "second")
        }
        for slug, future in pending.items():
            assert future.result(timeout=20)["refreshed_slugs"] == [slug]

    for slug in pending:
        model = get_mental_model(slug, state_root=state)
        assert model is not None and model["refreshed_at"]
        assert (state / "mental-models" / f"{slug}.md").read_text() == model["content_markdown"]
    assert list_mental_models(state_root=state, tag="updated")[0]["slug"] == "first"
