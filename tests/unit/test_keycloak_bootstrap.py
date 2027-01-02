from types import SimpleNamespace

import pytest

from scripts import keycloak_bootstrap as kb


def test_password_goes_to_the_clipboard_and_is_never_shown(monkeypatch, capsys):
    calls = []
    vault = SimpleNamespace(get_secret=lambda name: SimpleNamespace(value=f"pw-of-{name}"))
    monkeypatch.setattr(kb, "key_vault_client", lambda: vault)
    monkeypatch.setattr(kb.shutil, "which", lambda name: "/bin/clip.exe")
    monkeypatch.setattr(kb.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw["input"])))

    kb.copy_password("hr.officer")

    assert calls == [(["/bin/clip.exe"], "pw-of-kc-user-hr-officer")]  # stdin, not an argument
    assert "pw-of" not in capsys.readouterr().out


def test_password_rejects_unknown_users():
    with pytest.raises(SystemExit, match="unknown user"):
        kb.copy_password("admin")
