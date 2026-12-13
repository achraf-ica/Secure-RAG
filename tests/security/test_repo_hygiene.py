"""Guards for the non-negotiable rules: no keys in code or config, .env never committed."""

import re
import shutil
import subprocess

import pytest

from common.config import REPO_ROOT

pytestmark = pytest.mark.security

PY_FILES = [p for p in REPO_ROOT.rglob("*.py") if ".venv" not in p.parts and "tests" not in p.parts]


SECRET_NAME = re.compile(r"(^|_)(API_?)?KEY$|SECRET|PASSWORD|TOKEN|CONNECTION_STRING", re.I)
# A long run of hex/base64 characters is what keys, SAS tokens and passwords look like.
SECRET_VALUE = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")


def test_env_file_is_gitignored():
    git = shutil.which("git")
    assert git, "git is required for this test"
    result = subprocess.run([git, "check-ignore", "-q", ".env"], cwd=REPO_ROOT, check=False)  # noqa: S603
    assert result.returncode == 0, ".env must be listed in .gitignore"


def test_env_example_holds_no_secrets():
    text = (REPO_ROOT / ".env.example").read_text()
    for line in text.splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        assert not SECRET_NAME.search(key), f"{key} looks like a secret; use Key Vault"
        assert not SECRET_VALUE.search(value), f"{key} has a key-like value; use Key Vault"


# The single documented exception (see CLAUDE.md, "Azure AI Search keys"): the tenant has
# disabled Entra auth for Search, so this one file may build a key credential, and only
# from a Key Vault lookup (checked below).
KEY_CREDENTIAL_ALLOWED = REPO_ROOT / "common" / "azure_clients.py"


@pytest.mark.parametrize("path", PY_FILES, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_no_key_based_auth_in_source(path):
    src = path.read_text(encoding="utf-8")
    if path != KEY_CREDENTIAL_ALLOWED:
        assert "AzureKeyCredential" not in src, "use DefaultAzureCredential, not keys"
    assert not re.search(r"api_key\s*=", src), "use DefaultAzureCredential, not api_key"
    literals = re.findall(r"[\"']([^\"'\s]{32,})[\"']", src)
    assert not any(SECRET_VALUE.fullmatch(lit) for lit in literals), "key-like literal in source"


def test_search_key_credential_only_from_key_vault():
    src = KEY_CREDENTIAL_ALLOWED.read_text(encoding="utf-8")
    calls = re.findall(r"AzureKeyCredential\((.*)\)", src)
    assert calls, "expected the Search key credential in this file"
    for args in calls:
        assert "get_secret" in args, f"AzureKeyCredential must wrap a Key Vault lookup: {args}"
