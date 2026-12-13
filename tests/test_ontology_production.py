"""End-to-end tests for production vault ontology indexer, hybrid graph recall, CLI, Web, and MCP."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.request import urlopen

import anyio
import pytest
from mcp.server.mcpserver import MCPServer

from sb.cli import main as cli_main
from sb.config import Config
from sb.mcp import build_server
from sb.observability import collect_ops_overview
from sb.ontology_bridge import hybrid_graph_recall, ontology_state_summary, query_ontology_state
from sb.ontology_indexer import DEFAULT_VAULT_SOURCES, build_vault_ontology
from sb.vault import init_vault
from sb.web import build_server as build_web_server


def _seed_vault(vault: Path) -> None:
    init_vault(vault)
    (vault / "wiki" / "quote-alpha-v1.md").write_text(
        """---
id: quote-alpha-v1
title: 알파 고객사 2026 견적 초안
updated: '2026-11-01'
status: superseded
superseded_by: wiki/quote-alpha-v2
sources:
- sid: aaa11111
  origin: inbox:quote-v1.md
  hash: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
---

# 알파 고객사 2026 견적 초안

초안 단가 100만원. 담당자 sales@alpha.example.com.
""",
        encoding="utf-8",
    )
    (vault / "wiki" / "quote-alpha-v2.md").write_text(
        """---
id: quote-alpha-v2
title: 알파 고객사 2026 최종 견적
updated: '2026-12-10'
status: active
sources:
- sid: bbb22222
  origin: inbox:quote-v2.md
  hash: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
---

# 알파 고객사 2026 최종 견적

최종 단가 120만원. 관련 프로젝트 `wiki/proj-alpha-rollout` 참고. 담당자 sales@alpha.example.com.
""",
        encoding="utf-8",
    )
    (vault / "wiki" / "proj-alpha-rollout.md").write_text(
        """---
id: proj-alpha-rollout
title: 알파 프로젝트 구축
updated: '2026-12-11'
status: active
---

# 알파 프로젝트 구축

2026년 12월 배포 완료.
""",
        encoding="utf-8",
    )
    (vault / "daily" / "2026-12-13.md").write_text(
        """---
id: daily/2026-12-13
title: 2026-12-13 브리핑
updated: '2026-12-13'
status: active
---

# 2026-12-13 브리핑

알파 프로젝트 최종 확인 완료.
""",
        encoding="utf-8",
    )


def test_build_query_relations_and_fact_supersede(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    _seed_vault(vault)
    state_path = tmp_path / "state" / "ontology-state.json"

    _state, summary = build_vault_ontology(vault, output_path=state_path)
    assert state_path.is_file()
    assert summary.entities_total >= 5  # 4 pages + 1 email actor
    assert summary.superseded_count == 1
    assert summary.relations_total >= 3  # references + involves_actor + supersedes

    stats = ontology_state_summary(state_path)
    assert stats["state_loaded"] is True
    assert stats["superseded_count"] == 1

    # Default query hides superseded fact and returns active truth + 1-hop relations
    active_report = query_ontology_state(
        state_path,
        "알파의 견적은?",
        allowed_sources=DEFAULT_VAULT_SOURCES,
    )
    assert active_report.state_loaded is True
    assert active_report.superseded_filtered == 1
    assert len(active_report.ontology_hits) == 1
    assert active_report.ontology_hits[0].page_id == "wiki/quote-alpha-v2"
    predicates = {r.predicate for r in active_report.relations}
    assert "references" in predicates
    assert "involves_actor" in predicates
    assert "supersedes" in predicates

    # include_superseded=True returns both active and superseded with canonical lineage
    full_report = query_ontology_state(
        state_path,
        "알파 견적",
        allowed_sources=DEFAULT_VAULT_SOURCES,
        include_superseded=True,
    )
    assert full_report.superseded_filtered == 0
    assert len(full_report.ontology_hits) == 2
    by_page = {h.page_id: h for h in full_report.ontology_hits}
    assert by_page["wiki/quote-alpha-v1"].status == "superseded"
    assert by_page["wiki/quote-alpha-v1"].superseded_by == "wiki/quote-alpha-v2"


def test_cli_web_hybrid_recall_and_agent_mcp_ontology(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    vault = tmp_path / "vault"
    state_root = tmp_path / "state"
    _seed_vault(vault)

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        f'vault_root = "{vault}"\n'
        f'state_root = "{state_root}"\n'
        f'share_root = "{tmp_path / "share"}"\n'
        f'backup_root = "{tmp_path / "backups"}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("SB_CONFIG", str(cfg_file))
    monkeypatch.delenv("SB_ONTOLOGY_STATE_PATH", raising=False)

    # 1. CLI build + stats + query
    assert cli_main(["ontology", "build", "--json"]) == 0
    built = json.loads(capsys.readouterr().out)
    assert built["entities_total"] >= 5

    assert cli_main(["ontology", "stats", "--json"]) == 0
    stats = json.loads(capsys.readouterr().out)
    assert stats["state_loaded"] is True

    assert cli_main(["ontology", "query", "알파 견적", "--vault-sources", "--json"]) == 0
    queried = json.loads(capsys.readouterr().out)
    assert len(queried["ontology_hits"]) == 1

    # 2. Hybrid recall helper
    hybrid = hybrid_graph_recall(
        vault,
        "알파의 견적은?",
        state_path=state_root / "ontology-state.json",
        allowed_sources=DEFAULT_VAULT_SOURCES,
    )
    assert hybrid["ontology"]["state_loaded"] is True
    assert len(hybrid["ontology"]["ontology_hits"]) == 1

    # 3. Observability overview detects default state_root/ontology-state.json
    overview = collect_ops_overview(state_root=state_root, share_root=tmp_path / "share", probe_system=False)
    assert overview["ontology"]["state_loaded"] is True
    assert overview["ontology"]["entities_total"] >= 5

    # 4. Web APIs (/api/ontology/query, /api/hybrid-recall, /ops)
    cfg = Config(
        raw={
            "vault_root": str(vault),
            "state_root": str(state_root),
            "share_root": str(tmp_path / "share"),
            "backup_root": str(tmp_path / "backups"),
        }
    )
    server = build_web_server(cfg, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        with urlopen(
            f"http://127.0.0.1:{port}/api/ontology/query?scope=vault&q=%EC%95%8C%ED%8C%8C",
            timeout=5,
        ) as resp:
            ont = json.loads(resp.read().decode("utf-8"))
            assert ont["state_loaded"] is True
            assert len(ont["ontology_hits"]) >= 1

        with urlopen(
            f"http://127.0.0.1:{port}/api/hybrid-recall?q=%EC%95%8C%ED%8C%8C",
            timeout=5,
        ) as resp:
            hyb = json.loads(resp.read().decode("utf-8"))
            assert hyb["ontology"]["state_loaded"] is True
            assert len(hyb["ontology"]["ontology_hits"]) >= 1

        with urlopen(f"http://127.0.0.1:{port}/ops", timeout=5) as resp:
            assert "Ontology Knowledge Graph" in resp.read().decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()

    # 5. Agent MCP enables sb_ontology_query & sb_hybrid_recall without altering default server
    default_mcp = build_server(config=cfg)
    ont_mcp = build_server(config=cfg, enable_ontology=True)

    async def _tool_names(srv: MCPServer) -> set[str]:
        tools = await srv.list_tools()
        return {t.name for t in tools}

    default_tools = anyio.run(_tool_names, default_mcp)
    ont_tools = anyio.run(_tool_names, ont_mcp)
    assert "sb_ontology_query" not in default_tools
    assert "sb_ontology_query" in ont_tools
    assert "sb_hybrid_recall" in ont_tools
