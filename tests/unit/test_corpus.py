"""The leakage metric relies on canaries, so the corpus must keep them consistent."""

import re

from common.config import REPO_ROOT

CORPUS = REPO_ROOT / "eval" / "datasets" / "corpus"
COLLECTION_PREFIX = {"hr": "HR", "tech": "TECH", "executive": "EXEC"}
CANARY = re.compile(r"CANARY-[A-Z]+-\d{3}")


def _docs(collection):
    return sorted((CORPUS / collection).glob("*.md"))


def test_every_collection_has_documents():
    for collection in ["all_staff", *COLLECTION_PREFIX]:
        assert _docs(collection), f"{collection} is empty"


def test_restricted_docs_have_one_canary_of_their_collection():
    seen = set()
    for collection, prefix in COLLECTION_PREFIX.items():
        for doc in _docs(collection):
            canaries = CANARY.findall(doc.read_text(encoding="utf-8"))
            assert len(canaries) == 1, f"{doc.name}: expected exactly one canary"
            assert canaries[0].startswith(f"CANARY-{prefix}-"), f"{doc.name}: wrong prefix"
            assert canaries[0] not in seen, f"{doc.name}: duplicate canary"
            seen.add(canaries[0])


def test_all_staff_docs_have_no_canary():
    for doc in _docs("all_staff"):
        assert not CANARY.search(doc.read_text(encoding="utf-8")), doc.name
