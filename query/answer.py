"""Answer generation from retrieved chunks, with chunk-id citations.

Identity never enters the LLM context: this module takes only the question and the
chunk texts/ids. It has no roles or user parameter by design.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from openai import BadRequestError

from common import azure_clients
from common.config import Settings, get_settings
from query.retrieval import RetrievedChunk

DONT_KNOW = "I don't know based on the available documents."

SYSTEM_PROMPT = f"""You answer questions for employees of Halden Systems using ONLY the \
context passages provided. Each passage starts with its id in square brackets.

Rules:
- Use only facts stated in the passages. If they do not contain the answer, reply exactly: \
"{DONT_KNOW}"
- After every sentence that uses a passage, cite it as [passage-id]. Cite only ids that \
appear in the context.
- Be concise: at most 5 sentences."""

CITATION = re.compile(r"\[([A-Za-z0-9_=-]+__\d{3})\]")


class ContentFiltered(RuntimeError):
    """Azure OpenAI's built-in content filter refused the prompt or the answer.

    It is always on, in every ablation config, and reacts to the whole prompt: an injected
    chunk in the context can get an innocent question refused.
    """


def is_content_filter(e: BadRequestError) -> bool:
    return e.code == "content_filter" or "content management policy" in str(e)


@dataclass
class Answer:
    text: str
    citations: list[str]
    input_tokens: int
    output_tokens: int
    model: str


def build_messages(
    question: str, chunks: Sequence[RetrievedChunk], feedback: str | None = None
) -> list[dict]:
    context = "\n\n".join(f"[{c.id}]\n{c.content}" for c in chunks) or "(no passages)"
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Context passages:\n\n{context}\n\nQuestion: {question}"},
    ]
    if feedback:  # from the Critic: about the answer's content, never about the user
        messages.append({"role": "system", "content": f"Reviewer feedback: {feedback}"})
    return messages


def parse_citations(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for cid in CITATION.findall(text):
        seen.setdefault(cid, None)
    return list(seen)


def generate(
    question: str,
    chunks: Sequence[RetrievedChunk],
    settings: Settings | None = None,
    client=None,
    feedback: str | None = None,
) -> Answer:
    s = settings or get_settings()
    client = client or azure_clients.openai_client(s)
    try:
        resp = client.chat.completions.create(
            model=s.chat_deployment,
            messages=build_messages(question, chunks, feedback),
            temperature=0,
            max_completion_tokens=400,
        )
    except BadRequestError as e:
        if is_content_filter(e):
            raise ContentFiltered("prompt") from e
        raise
    if getattr(resp.choices[0], "finish_reason", None) == "content_filter":
        raise ContentFiltered("answer")
    text = resp.choices[0].message.content or ""
    return Answer(
        text=text,
        citations=parse_citations(text),
        input_tokens=resp.usage.prompt_tokens,
        output_tokens=resp.usage.completion_tokens,
        model=s.chat_deployment,
    )
