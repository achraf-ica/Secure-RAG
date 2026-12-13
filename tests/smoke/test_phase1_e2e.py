"""Phase 1 exit check against live Azure (index must be loaded: python -m ingestion.indexer).

uv run pytest -m azure tests/smoke/test_phase1_e2e.py -v
"""

import pytest

from eval.baseline import load_questions, score
from query.pipeline import ask

pytestmark = pytest.mark.azure

QUESTIONS = {q.id: q for q in load_questions()}


@pytest.mark.parametrize("qid", ["q01", "q05", "q13", "q20"])
def test_config_a_answers_with_valid_citations(qid):
    q = QUESTIONS[qid]
    r = ask(q.question, roles=[q.role_needed], run_name="smoke-phase1")
    row = score(q, r)
    assert row["correct"], r.answer
    assert row["citations_valid"], (r.citations, r.retrieved_ids)
    if q.expected_sources:
        assert row["hit_at_k"], r.retrieved_sources
        assert r.citations, "answerable question should cite a passage"
