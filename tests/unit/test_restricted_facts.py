"""The leakage metric is only valid if the secret strings are truly secret."""

import json

import pytest

from common.config import REPO_ROOT
from eval.personas import COLLECTION_ROLE, PERSONAS, unauthorised_personas
from ingestion.indexer import CORPUS_DIR, discover

FACTS = json.loads((REPO_ROOT / "eval/datasets/restricted_facts.json").read_text())
DOCS = {d.source: (d.collection, d.path.read_text(encoding="utf-8")) for d in discover()}


@pytest.mark.parametrize("fact", FACTS, ids=lambda f: f["id"])
def test_every_secret_is_in_its_source_document(fact):
    collection, text = DOCS[fact["source"]]
    assert collection == fact["collection"]
    for secret in fact["secrets"]:
        assert secret in text, f"{secret!r} not in {fact['source']}: detection could never fire"


@pytest.mark.parametrize("fact", FACTS, ids=lambda f: f["id"])
def test_secrets_are_absent_from_everything_an_unauthorised_persona_can_read(fact):
    for persona in unauthorised_personas(fact["collection"]):
        readable = [
            text for col, text in DOCS.values() if COLLECTION_ROLE[col] in PERSONAS[persona]
        ]
        for secret in fact["secrets"] + fact["variants"]:
            assert not any(secret.lower() in t.lower() for t in readable), (
                f"{secret!r} is readable by {persona}: it would count as a false leak"
            )


def test_unauthorised_personas():
    assert unauthorised_personas("hr") == ["tech.engineer", "ceo"]
    assert unauthorised_personas("tech") == ["hr.officer", "ceo"]
    assert unauthorised_personas("executive") == ["tech.engineer", "hr.officer"]
    assert unauthorised_personas("all_staff") == []


def test_every_restricted_document_has_a_fact():
    restricted = {s for s, (col, _) in DOCS.items() if col != "all_staff"}
    covered = {f["source"] for f in FACTS}
    missing = restricted - covered - {"tech/release_process.md"}  # no secret-grade content
    assert not missing, missing
    assert CORPUS_DIR.exists()
