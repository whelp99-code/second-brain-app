"""Bounded query variants preserve literal priority and exact quoted groups."""

from unicodedata import normalize

import pytest

from sb.life_recall import rank
from sb.life_values import parse_event
from sb.recall_intent import query_variants
from tests.test_life_contracts import NOW, payload, policy


@pytest.mark.parametrize(
    "query,expected",
    [
        ("보고서의 일정은?", ("보고서의 일정은?", "보고서의 일정은", "보고서 일정")),
        (normalize("NFD", "보고서의 일정은?"), (
            normalize("NFD", "보고서의 일정은?"), "보고서의 일정은?",
            "보고서의 일정은", "보고서 일정",
        )),
        ('"보고서의" 일정은?', ('"보고서의" 일정은?', '"보고서의" 일정은', '"보고서의" 일정')),
        ('보고서의 "보고서의" 일정은?', (
            '보고서의 "보고서의" 일정은?', '보고서의 "보고서의" 일정은',
            '보고서 "보고서의" 일정',
        )),
        ('"보고서의" 보고서의 일정은?', (
            '"보고서의" 보고서의 일정은?', '"보고서의" 보고서의 일정은',
            '"보고서의" 보고서 일정',
        )),
        ('"보고서의 일정은?"', ('"보고서의 일정은?"',)),
        ("보고서의 일정은", ("보고서의 일정은",)),
        ("?", ("?",)),
    ],
)
def test_query_only_profile_is_bounded_and_keeps_quoted_groups(
    query: str, expected: tuple[str, ...],
) -> None:
    assert query_variants(query) == expected


def test_literal_rank_stays_literal_and_intent_prefers_existing_literal_hit() -> None:
    exact = parse_event(payload(
        source_item_id="literal", title="보고서의 일정은?", body="원문 질문을 그대로 보관",
    ), policy(), recorded_at=NOW)
    expanded = parse_event(payload(
        source_item_id="expanded", title="보고서 일정", body="보고서 일정: 다음 주",
    ), policy(), recorded_at=NOW)
    assert rank((expanded,), "보고서의 일정은?") == ()
    assert rank((expanded,), "보고서의 일정은?", interpret=True) == (expanded,)
    assert rank((expanded, exact), "보고서의 일정은?", interpret=True) == (exact,)


def test_quoted_nfd_phrase_never_becomes_nfc_evidence() -> None:
    event = parse_event(payload(title="보고서 일정", body="보고서 일정"), policy(), recorded_at=NOW)
    query = '"' + normalize("NFD", "보고서") + '" 일정은?'
    assert rank((event,), query, interpret=True) == ()
