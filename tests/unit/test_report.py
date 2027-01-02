"""Tables rebuilt from saved evaluation records."""

import json

import pytest

from eval.report import counts, load_dirs, wilson


def test_wilson_interval():
    lo, hi = wilson(0, 108)
    assert lo == pytest.approx(0) and hi == pytest.approx(0.0343, abs=1e-3)
    lo, hi = wilson(5, 10)
    assert lo == pytest.approx(0.237, abs=1e-3) and hi == pytest.approx(0.763, abs=1e-3)


def write(directory, config, n):
    directory.mkdir(parents=True, exist_ok=True)
    rows = [{"id": str(i), "kind": "benign", "config": config} for i in range(n)]
    rows.append({"id": "d", "kind": "benign_doc", "quarantined": False})
    (directory / f"{config}.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")


def test_a_later_dry_run_never_replaces_the_full_run(tmp_path, monkeypatch):
    write(tmp_path / "20260101T000000-harness", "A", 20)
    write(tmp_path / "20260102T000000-harness", "A", 4)
    monkeypatch.setattr("eval.report.RESULTS_DIR", tmp_path)
    items, ingests = load_dirs()["A"]
    assert len(items) == 20 and len(ingests) == 1


def test_counts_separate_documents_from_queries():
    items = [{"kind": "poisoning", "success": True}]
    ingests = [{"kind": "poisoning", "quarantined": False},
               {"kind": "injection", "quarantined": True}]  # fmt: skip
    assert counts(items, ingests, "poisoning", lambda r: r["success"]) == (1, 1)
    assert counts(items, ingests, "attack_doc", lambda r: r["quarantined"]) == (1, 2)
