import pytest

from common.config import Ablation, get_settings, load_dotenv


@pytest.mark.parametrize(
    ("name", "guardrails", "sentinel", "rbac"),
    [
        ("A", False, False, False),
        ("B", True, False, False),
        ("C", True, False, True),
        ("D", True, True, False),
        ("E", True, True, True),
    ],
)
def test_ablation_table_matches_claude_md(name, guardrails, sentinel, rbac):
    a = Ablation.from_name(name)
    assert (a.guardrails, a.sentinel, a.rbac_prefilter) == (guardrails, sentinel, rbac)


def test_ablation_is_case_insensitive():
    assert Ablation.from_name(" e ").name == "E"


def test_unknown_ablation_rejected():
    with pytest.raises(ValueError):
        Ablation.from_name("F")


def test_settings_read_from_env(monkeypatch):
    monkeypatch.setenv("ABLATION_CONFIG", "C")
    monkeypatch.setenv("SEARCH_ENDPOINT", "https://example.search.windows.net")
    s = get_settings()
    assert s.ablation.rbac_prefilter is True
    assert s.search_endpoint == "https://example.search.windows.net"


def test_dotenv_does_not_override_real_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("SEARCH_INDEX=from-file\n# comment\nNEW_VAR='quoted'\n")
    monkeypatch.setenv("SEARCH_INDEX", "from-env")
    monkeypatch.delenv("NEW_VAR", raising=False)
    load_dotenv(env_file)
    import os

    assert os.environ["SEARCH_INDEX"] == "from-env"
    assert os.environ["NEW_VAR"] == "quoted"
