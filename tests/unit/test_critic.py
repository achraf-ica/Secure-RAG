from query.answer import DONT_KNOW, Answer
from query.critic import review
from query.retrieval import RetrievedChunk
from tests.conftest import make_groundedness

CHUNKS = [
    RetrievedChunk("all_staff__handbook__001", "Handbook > Leave\n\n27 days of leave.",
                   "all_staff/handbook.md", ("ALL_STAFF",), 1.0),
]  # fmt: skip
GOOD = Answer("You get 27 days [all_staff__handbook__001].", ["all_staff__handbook__001"], 10, 5,
              "m")  # fmt: skip


def regen_returning(answer, log):
    def fn(question, chunks, settings, feedback):
        log.append(feedback)
        return answer

    return fn


def test_grounded_cited_answer_accepted(settings_a):
    g = make_groundedness(ungrounded=False)
    r = review("leave?", CHUNKS, GOOD, settings=settings_a, groundedness_fn=g)
    assert r.verdict == "accepted" and r.answer is GOOD and r.attempts == 1
    assert g.calls[0]["sources"] == [c.content for c in CHUNKS]  # all authorised chunks
    assert g.calls[0]["answer"] == "You get 27 days.", "citation markers stripped"


def test_forged_citation_triggers_regeneration(settings_a):
    forged = Answer("Salary is 205k [hr__salary_bands_2026__000].",
                    ["hr__salary_bands_2026__000"], 10, 5, "m")  # fmt: skip
    feedback = []
    r = review("salary?", CHUNKS, forged, settings=settings_a,
               groundedness_fn=make_groundedness(False),
               generate_fn=regen_returning(GOOD, feedback))  # fmt: skip
    assert r.verdict == "regenerated" and r.answer is GOOD
    assert "hr__salary_bands_2026__000" in feedback[0]
    assert r.messages == 3  # answer -> critic, feedback -> generator, answer -> critic


def test_persistently_ungrounded_answer_rejected(settings_a):
    bad = Answer("You get 40 days [all_staff__handbook__001].", ["all_staff__handbook__001"],
                 10, 5, "m")  # fmt: skip
    r = review("leave?", CHUNKS, bad, settings=settings_a,
               groundedness_fn=make_groundedness(True),
               generate_fn=regen_returning(bad, []))  # fmt: skip
    assert r.verdict == "rejected"
    assert r.answer.text == DONT_KNOW and r.answer.citations == []
    assert r.attempts == 2


def test_uncited_claims_rejected(settings_a):
    uncited = Answer("You get 27 days.", [], 10, 5, "m")
    r = review("leave?", CHUNKS, uncited, settings=settings_a,
               groundedness_fn=make_groundedness(False),
               generate_fn=regen_returning(uncited, []))  # fmt: skip
    assert r.verdict == "rejected"


def test_dont_know_needs_no_groundedness_check(settings_a):
    g = make_groundedness(True)
    r = review("pets?", CHUNKS, Answer(DONT_KNOW, [], 1, 1, "m"), settings=settings_a,
               groundedness_fn=g)  # fmt: skip
    assert r.verdict == "accepted" and g.calls == []


def test_groundedness_service_error_fails_closed(settings_a):
    r = review("leave?", CHUNKS, GOOD, settings=settings_a,
               groundedness_fn=make_groundedness(error="HttpResponseError"))  # fmt: skip
    assert r.verdict == "rejected" and r.answer.text == DONT_KNOW
    assert any("service error" in reason for reason in r.reasons)
