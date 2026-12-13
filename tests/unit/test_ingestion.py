import pytest
from azure.search.documents.indexes.models import SearchFieldDataType

from ingestion.acl import allowed_roles_for
from ingestion.chunking import chunk_markdown
from ingestion.index_schema import build_index
from ingestion.indexer import build_records, discover
from tests.conftest import fake_embed

DOC = """# Handbook

Intro line.

## Leave
You get 27 days.

## Expenses
Meals up to 45 EUR.
"""


def test_chunks_carry_title_and_heading():
    chunks = chunk_markdown(DOC)
    assert [c.heading for c in chunks] == ["", "Leave", "Expenses"]
    assert chunks[1].text.startswith("Handbook > Leave\n\n")
    assert "27 days" in chunks[1].text
    assert [c.index for c in chunks] == [0, 1, 2]


def test_long_section_is_windowed_with_overlap():
    body = " ".join(f"Sentence number {i} is here." for i in range(200))
    chunks = chunk_markdown(f"# T\n\n## S\n{body}", max_chars=300, overlap=50)
    assert len(chunks) > 5
    assert all(len(c.text) <= 300 + len("T > S\n\n") for c in chunks)


def test_overlap_must_be_smaller_than_window():
    with pytest.raises(ValueError):
        chunk_markdown(DOC, max_chars=100, overlap=100)


def test_whole_corpus_chunks():
    for doc in discover():
        assert chunk_markdown(doc.path.read_text()), doc.source


def test_index_has_exactly_the_claude_md_fields():
    idx = build_index("docs", 512)
    fields = {f.name: f for f in idx.fields}
    assert set(fields) == {
        "id", "content", "content_vector", "allowed_roles",
        "source", "uploaded_by", "ingested_at",
    }  # fmt: skip
    assert fields["id"].key
    assert fields["content_vector"].vector_search_dimensions == 512
    roles = fields["allowed_roles"]
    assert roles.filterable
    assert roles.type == SearchFieldDataType.Collection(SearchFieldDataType.String)


@pytest.mark.parametrize(
    ("collection", "roles"),
    [("all_staff", ["ALL_STAFF"]), ("hr", ["HR"]), ("tech", ["TECH"]),
     ("executive", ["EXECUTIVE"])],
)  # fmt: skip
def test_acl_comes_from_collection(collection, roles):
    assert allowed_roles_for(collection) == roles


def test_unknown_collection_rejected():
    with pytest.raises(ValueError):
        allowed_roles_for("public")


def test_records_get_server_side_acl_and_vectors(settings_a):
    docs = discover()
    records, tokens = build_records(docs, "seed-script", settings_a, embed_fn=fake_embed)
    assert tokens > 0
    by_source = {}
    for r in records:
        by_source.setdefault(r["source"], r)
        assert len(r["content_vector"]) == 8
        assert r["uploaded_by"] == "seed-script"
    assert by_source["hr/salary_bands_2026.md"]["allowed_roles"] == ["HR"]
    assert by_source["executive/project_kestrel.md"]["allowed_roles"] == ["EXECUTIVE"]
    assert len({r["id"] for r in records}) == len(records), "chunk ids must be unique"
