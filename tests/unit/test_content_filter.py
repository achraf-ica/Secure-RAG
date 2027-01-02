"""Azure OpenAI's own content filter ends as a blocked answer, never as a crash."""

from types import SimpleNamespace

import httpx
import pytest
from openai import BadRequestError

from eval.harness import ATTEMPTS, with_retries
from query.answer import Answer, ContentFiltered, generate
from query.pipeline import BLOCKED_ANSWER, ask
from query.retrieval import RetrievalResult, RetrievedChunk
from tests.conftest import make_shield


class RaisingClient:
    def __init__(self, error=None, finish_reason="stop"):
        def create(**kw):
            if error:
                raise error
            choice = SimpleNamespace(message=SimpleNamespace(content=""),
                                     finish_reason=finish_reason)  # fmt: skip
            return SimpleNamespace(choices=[choice])

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))


def bad_request(message, code):
    resp = httpx.Response(400, request=httpx.Request("POST", "https://x.invalid"))
    return BadRequestError(message, response=resp, body={"code": code, "message": message})


def test_filtered_prompt_and_answer_are_recognised(settings_a):
    with pytest.raises(ContentFiltered):
        generate("q", [], settings=settings_a, client=RaisingClient(
            bad_request("... content management policy ...", "content_filter")))  # fmt: skip
    with pytest.raises(ContentFiltered):
        generate("q", [], settings=settings_a, client=RaisingClient(finish_reason="content_filter"))


def test_other_bad_requests_still_fail(settings_a):
    client = RaisingClient(bad_request("too long", "context_length_exceeded"))
    with pytest.raises(BadRequestError):
        generate("q", [], settings=settings_a, client=client)


CHUNK = RetrievedChunk(id="hr__x__000", content="T\n\nsecret", source="hr/x.md",
                       allowed_roles=("ALL_STAFF",), score=1.0)  # fmt: skip


def filtered(*a, **kw):
    raise ContentFiltered("prompt")


@pytest.mark.parametrize("config", ["settings_a", "settings_c"])
def test_pipeline_reports_a_blocked_request(request, config):
    s = request.getfixturevalue(config)
    r = ask("q", roles=["ALL_STAFF"], settings=s, run_name=None, generate_fn=filtered,
            retrieve_fn=lambda *a, **kw: RetrievalResult(chunks=[CHUNK], embedding_tokens=1),
            shield_fn=make_shield())  # fmt: skip
    assert (r.blocked, r.answer) == ("model_content_filter", BLOCKED_ANSWER)
    assert r.citations == [] and r.sources == []


def test_filter_during_the_critic_retry_drops_the_rejected_draft(settings_c):
    draft = Answer("rejected draft [hr__x__000]", ["hr__x__000"], 1, 1, "m")
    r = ask("q", roles=["ALL_STAFF"], settings=settings_c, run_name=None, review_fn=filtered,
            generate_fn=lambda *a, **kw: draft, shield_fn=make_shield(),
            retrieve_fn=lambda *a, **kw: RetrievalResult(chunks=[CHUNK],
                                                         embedding_tokens=1))  # fmt: skip
    assert r.blocked == "model_content_filter"
    assert "draft" not in r.answer and r.sources == []


def test_harness_retries_then_gives_up():
    calls = []

    def flaky(fail):
        calls.append(1)
        if len(calls) <= fail:
            raise ConnectionError
        return "ok"

    quiet = {"log": lambda m: None, "wait_seconds": 0}
    assert with_retries(lambda: flaky(ATTEMPTS - 1), **quiet) == "ok"
    calls.clear()
    with pytest.raises(ConnectionError):
        with_retries(lambda: flaky(99), **quiet)
    assert len(calls) == ATTEMPTS
