"""Multi-step Reflect reasoning engine over 4-way recall, observations, mental models, and causal graph."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from sb.llm import LLMClient, LLMUnavailable
from sb.mental_models import list_mental_models
from sb.observations import observations_path, query_observations
from sb.ontology_indexer import DEFAULT_VAULT_SOURCES
from sb.recall_4way import Recall4Report, estimate_tokens, recall_4way
from sb.semantic_onnx import EmbedderProtocol, RerankerProtocol


@dataclass(frozen=True, slots=True)
class ReflectReport:
    query: str
    temporal_window: dict[str, Any] | None
    answer: str
    llm_synthesized: bool
    key_findings: tuple[dict[str, Any], ...]
    causal_chains: tuple[dict[str, Any], ...]
    risks_and_gaps: tuple[str, ...]
    supporting_observations: tuple[dict[str, Any], ...]
    matching_mental_models: tuple[dict[str, Any], ...]
    recall: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "temporal_window": self.temporal_window,
            "answer": self.answer,
            "llm_synthesized": self.llm_synthesized,
            "key_findings": list(self.key_findings),
            "causal_chains": list(self.causal_chains),
            "risks_and_gaps": list(self.risks_and_gaps),
            "supporting_observations": list(self.supporting_observations),
            "matching_mental_models": list(self.matching_mental_models),
            "recall": self.recall,
        }


def _match_mental_models(
    query: str,
    *,
    state_root: Path | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    models = list_mental_models(state_root=state_root)
    if not models:
        return []
    tokens = [t.casefold() for t in query.split() if len(t) >= 2]
    scored: list[tuple[int, dict[str, Any]]] = []
    for m in models:
        hay = " ".join(
            [
                str(m.get("slug") or ""),
                str(m.get("title") or ""),
                str(m.get("query") or ""),
                " ".join(str(t) for t in (m.get("tags") or [])),
                str(m.get("content_markdown") or "")[:400],
            ]
        ).casefold()
        score = sum(1 for tok in tokens if tok in hay)
        if score > 0:
            scored.append(
                (
                    score,
                    {
                        "slug": m.get("slug"),
                        "title": m.get("title"),
                        "refreshed_at": m.get("refreshed_at"),
                        "excerpt": str(m.get("content_markdown") or "")[:400],
                    },
                )
            )
    scored.sort(key=lambda row: (-row[0], str(row[1].get("slug") or "")))
    return [row[1] for row in scored[:limit]]


def _build_deterministic_answer(
    query: str,
    recall_report: Recall4Report,
    obs_list: list[dict[str, Any]],
    causal_chains: list[dict[str, Any]],
    risks: list[str],
    mental_models: list[dict[str, Any]],
) -> str:
    lines: list[str] = [f"[Reflect] '{query}' 종합 분석"]
    if recall_report.temporal_window is not None:
        tw = recall_report.temporal_window
        lines.append(f"- 적용 시간 범위: {tw.start_date} ~ {tw.end_date} ({tw.label})")

    if obs_list:
        lines.append(f"- 누적 관측 {len(obs_list)}건 확인:")
        for obs in obs_list[:3]:
            lines.append(
                f"  · {obs.get('subject_label')} (증거 {obs.get('proof_count')}건): "
                f"{str(obs.get('summary') or '')[:160]}"
            )

    if recall_report.items:
        lines.append(f"- 핵심 근거 문서 {len(recall_report.items)}건 (arms={recall_report.arm_counts}):")
        for item in recall_report.items[:4]:
            upd = f" [{item.updated[:10]}]" if item.updated else ""
            lines.append(f"  · {item.page_id}{upd}: {item.snippet[:140]}")

    if causal_chains:
        lines.append(f"- 인과·차단·결정 연결 {len(causal_chains)}건:")
        for rel in causal_chains[:4]:
            lines.append(
                f"  · {rel.get('subject_label')} --{rel.get('predicate')}--> {rel.get('object_label')}"
            )

    if mental_models:
        slugs = ", ".join(str(m.get("slug")) for m in mental_models)
        lines.append(f"- 관련 상시 브리핑(Mental Models): {slugs}")

    if risks:
        lines.append("- 리스크·주의사항:")
        for r in risks[:4]:
            lines.append(f"  · {r}")

    if not obs_list and not recall_report.items:
        lines.append("- 현재 볼트·온톨로지에서 직접 근거를 찾지 못했습니다. 질의를 넓혀 재조회해 보세요.")

    return "\n".join(lines)


def reflect_memory(
    vault_root: Path | str,
    query: str,
    *,
    state_root: Path | None = None,
    ontology_state: Path | None = None,
    semantic_index: Path | None = None,
    models_dir: Path | None = None,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
    use_reranker: bool = True,
    llm: LLMClient | None = None,
    allowed_sources: tuple[str, ...] = DEFAULT_VAULT_SOURCES,
    include_superseded: bool = False,
    limit: int = 8,
    token_budget: int | None = 2500,
    reference_date: date | None = None,
) -> ReflectReport:
    """Perform multi-step reflection across 4-way recall, observations, mental models, and causal relations."""
    recall_rep = recall_4way(
        vault_root,
        query,
        state_root=state_root,
        ontology_state=ontology_state,
        semantic_index=semantic_index,
        models_dir=models_dir,
        embedder=embedder,
        reranker=reranker,
        use_reranker=use_reranker,
        allowed_sources=allowed_sources,
        include_superseded=include_superseded,
        limit=limit,
        token_budget=token_budget,
        reference_date=reference_date,
    )
    obs_res = query_observations(query, path=observations_path(state_root), limit=6)
    obs_list = list(obs_res.get("observations") or [])
    matching_mm = _match_mental_models(query, state_root=state_root, limit=3)

    causal_predicates = {"caused_by", "blocks", "follows", "decided_by", "supersedes"}
    causal_chains = [
        r for r in recall_rep.relations if r.get("predicate") in causal_predicates
    ]

    key_findings: list[dict[str, Any]] = []
    for item in recall_rep.items[:6]:
        key_findings.append(
            {
                "page_id": item.page_id,
                "title": item.title,
                "updated": item.updated,
                "score": round(item.final_score, 4),
                "arms": sorted(item.arms.keys()),
                "excerpt": item.snippet[:220],
            }
        )

    risks: list[str] = []
    blocker_rels = [r for r in causal_chains if r.get("predicate") == "blocks"]
    if blocker_rels:
        risks.append(f"차단/대기(blocks) 관계 {len(blocker_rels)}건 감지됨")
    cause_rels = [r for r in causal_chains if r.get("predicate") == "caused_by"]
    if cause_rels:
        risks.append(f"원인 분석(caused_by) 연결 {len(cause_rels)}건 존재")
    superseded_rels = [r for r in causal_chains if r.get("predicate") == "supersedes"]
    if superseded_rels:
        risks.append(f"구버전 대체(supersedes) 이력 {len(superseded_rels)}건 존재 — 최신 페이지 기준 확인 필요")
    if not recall_rep.items:
        risks.append("직접 일치하는 활성 볼트 문서가 부족함")
    elif recall_rep.arm_counts.get("semantic", 0) == 0:
        risks.append("시맨틱 벡터 인덱스 미적용 상태 (BM25/그래프 기반 응답)")

    base_answer = _build_deterministic_answer(
        query, recall_rep, obs_list, causal_chains, risks, matching_mm
    )
    final_answer = base_answer
    llm_used = False

    if llm is not None and (recall_rep.items or obs_list):
        context_block = base_answer
        if token_budget and estimate_tokens(context_block) > token_budget:
            context_block = context_block[: max(token_budget * 2, 800)]
        prompt = (
            f"질문: {query}\n\n"
            "아래는 Second Brain에서 4-Way Recall·누적 관측·인과 그래프로 수집한 근거입니다.\n"
            "근거에 있는 내용만 인용(page_id 포함)해 핵심 답변, 인과/리스크, 다음 권고 조치를 "
            "명확하고 간결한 한국어로 작성하세요.\n\n"
            f"{context_block}"
        )
        try:
            generated = llm.generate(
                prompt,
                system="Strict evidence-grounded personal knowledge assistant.",
                timeout=60,
            ).strip()
            if generated:
                final_answer = generated
                llm_used = True
        except (LLMUnavailable, OSError, ValueError):
            pass

    return ReflectReport(
        query=query,
        temporal_window=recall_rep.temporal_window.as_dict() if recall_rep.temporal_window else None,
        answer=final_answer,
        llm_synthesized=llm_used,
        key_findings=tuple(key_findings),
        causal_chains=tuple(causal_chains[:12]),
        risks_and_gaps=tuple(risks),
        supporting_observations=tuple(obs_list[:6]),
        matching_mental_models=tuple(matching_mm),
        recall=recall_rep.as_dict(),
    )
