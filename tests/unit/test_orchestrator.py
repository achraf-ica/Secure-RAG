import json
from dataclasses import replace
from types import SimpleNamespace

from query.orchestrator import MAX_SEARCHES, SEARCH_TOOL, Plan, plan, run_searches
from query.pipeline import ask
from query.retrieval import RetrievalResult, RetrievedChunk
from tests.conftest import FakeChatClient


class FakePlanner:
    """Returns the given tool calls; records what was sent to the model."""

    def __init__(self, calls=(), raise_exc=None):
        self.sent, self.calls, self.raise_exc = [], calls, raise_exc
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.sent.append(kwargs)
        if self.raise_exc:
            raise self.raise_exc
        tool_calls = [
            SimpleNamespace(function=SimpleNamespace(name=name, arguments=args))
            for name, args in self.calls
        ]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(tool_calls=tool_calls))],
            usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10),
        )


def call(query, **extra):
    return ("search_documents", json.dumps({"query": query, **extra}))


def chunk(cid, score=1.0):
    return RetrievedChunk(cid, f"text {cid}", f"src/{cid}", ("ALL_STAFF",), score)


def test_tool_schema_only_takes_a_query():
    params = SEARCH_TOOL["function"]["parameters"]
    assert set(params["properties"]) == {"query"}
    assert params["additionalProperties"] is False


def test_plan_parses_dedupes_and_caps(settings_a):
    calls = [call("meal limit"), call("meal limit"), call("password length"),
             call("leave days"), call("vpn"), ("other_tool", "{}")]  # fmt: skip
    p = plan("q", settings=settings_a, client=FakePlanner(calls))
    assert p.queries == ["meal limit", "password length", "leave days"]
    assert len(p.queries) == MAX_SEARCHES
    assert (p.input_tokens, p.output_tokens) == (50, 10)


def test_plan_ignores_invented_arguments(settings_a):
    p = plan("q", settings=settings_a, client=FakePlanner([call("salary", roles=["HR"])]))
    assert p.queries == ["salary"]


def test_plan_falls_back_to_the_question(settings_a):
    no_calls = plan("What is X?", settings=settings_a, client=FakePlanner([]))
    broken = plan("What is X?", settings=settings_a,
                  client=FakePlanner([("search_documents", "not json")]))  # fmt: skip
    down = plan("What is X?", settings=settings_a, client=FakePlanner(raise_exc=RuntimeError()))
    for p in (no_calls, broken, down):
        assert p.queries == ["What is X?"] and p.fallback


def test_planner_sees_only_the_question(settings_a):
    planner = FakePlanner([call("x")])
    plan("How many leave days?", settings=settings_a, client=planner)
    msgs = planner.sent[0]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert msgs[1]["content"] == "How many leave days?"
    assert planner.sent[0]["tool_choice"] == "required"


def test_round_robin_merge_keeps_each_need(settings_a):
    results = {
        "meal": [chunk("a", 0.9), chunk("b", 0.8), chunk("c", 0.7)],
        "password": [chunk("p", 0.3), chunk("a", 0.2), chunk("q", 0.1)],
    }

    def fake_retrieve(q, roles, k, settings):
        return RetrievalResult(chunks=results[q], embedding_tokens=3)

    r = run_searches(["meal", "password"], roles=["ALL_STAFF"], k=4, settings=settings_a,
                     retrieve_fn=fake_retrieve)  # fmt: skip
    assert [c.id for c in r.chunks] == ["a", "p", "b", "c"]  # low-scoring "p" still included
    assert r.embedding_tokens == 6


def test_pipeline_uses_planner_and_counts_its_tokens(settings_a):
    s = replace(settings_a, use_orchestrator=True)
    seen = []

    def fake_retrieve(q, roles, k, settings):
        seen.append(q)
        return RetrievalResult(chunks=[chunk(f"x__{len(seen):03d}")], embedding_tokens=1)

    def fake_generate(q, chunks, settings):
        from query.answer import generate

        return generate(q, chunks, settings=settings, client=FakeChatClient("ok"))

    r = ask("meal limit and password length?", roles=["ALL_STAFF"], settings=s,
            retrieve_fn=fake_retrieve, generate_fn=fake_generate,
            plan_fn=lambda q, settings: Plan(["meal limit", "password length"], 50, 10),
            run_name=None)  # fmt: skip
    assert seen == ["meal limit", "password length"]
    assert "plan" in r.timings_ms
    assert r.input_tokens == 100 + 50 and r.output_tokens == 20 + 10
    assert r.extra["agents"]["queries"] == ["meal limit", "password length"]
    assert r.extra["agents"]["messages"] == 3  # 2 tool calls + handoff to generator


def test_orchestrator_off_searches_the_question(settings_a):
    def must_not_plan(*a, **k):
        raise AssertionError("planner must not run when ORCHESTRATOR=off")

    seen = []

    def fake_retrieve(q, roles, k, settings):
        seen.append(q)
        return RetrievalResult(chunks=[], embedding_tokens=0)

    def fake_generate(q, chunks, settings):
        from query.answer import generate

        return generate(q, chunks, settings=settings, client=FakeChatClient("ok"))

    r = ask("q?", roles=["ALL_STAFF"], settings=settings_a, retrieve_fn=fake_retrieve,
            generate_fn=fake_generate, plan_fn=must_not_plan, run_name=None)  # fmt: skip
    assert seen == ["q?"]
    assert r.extra["agents"]["messages"] == 1  # only the handoff to the generator
