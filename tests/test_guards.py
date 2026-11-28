"""Tests for `repoflow guards`. Only tmp_path is touched; HOME is monkeypatched."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from repoflow import guards
from repoflow.guards import DENY_RULES


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    return h


def run(argv, *, answer="y", tty=True, cwd=None):
    lines: list[str] = []
    asked: list[str] = []

    def read(prompt):
        asked.append(prompt)
        return answer

    code = guards.main(argv, read=read, out=lines.append, isatty=lambda: tty, cwd=cwd)
    return code, "\n".join(lines), asked


def settings(home):
    return home / ".claude" / "settings.json"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def backups(path):
    return sorted(path.parent.glob("settings.json.bak-*"))


def test_install_missing_file_creates_it(home):
    code, text, asked = run(["install"])
    assert code == 0 and asked
    assert "+" in text and "Bash(git push:*)" in text
    data = json.loads(settings(home).read_text())
    assert data["permissions"]["deny"] == list(DENY_RULES)
    assert backups(settings(home)) == []


def test_install_keeps_existing_settings_and_backs_up(home):
    orig = {"model": "x", "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Read(.env)"]},
            "hooks": {"a": 1}}
    write(settings(home), orig)
    code, _, _ = run(["install"])
    assert code == 0
    data = json.loads(settings(home).read_text())
    assert data["model"] == "x" and data["hooks"] == {"a": 1}
    assert data["permissions"]["allow"] == ["Bash(ls:*)"]
    assert data["permissions"]["deny"] == ["Read(.env)", *DENY_RULES]
    [bak] = backups(settings(home))
    assert json.loads(bak.read_text()) == orig


def test_install_is_idempotent(home):
    run(["install"])
    before = settings(home).read_text()
    code, text, asked = run(["install"])
    assert code == 0 and not asked and "No change needed" in text
    assert settings(home).read_text() == before


def test_partial_rules_only_adds_missing(home):
    write(settings(home), {"permissions": {"deny": ["Bash(gh api:*)"]}})
    run(["install"])
    deny = json.loads(settings(home).read_text())["permissions"]["deny"]
    assert sorted(deny) == sorted(DENY_RULES) and len(deny) == 3


def test_default_no_does_not_write(home):
    write(settings(home), {"a": 1})
    code, text, _ = run(["install"], answer="")
    assert code == 1 and "Cancelled" in text
    assert json.loads(settings(home).read_text()) == {"a": 1}
    assert backups(settings(home)) == []


def test_refuses_without_tty(home):
    code, text, asked = run(["install"], tty=False)
    assert code == 2 and not asked and "not an interactive terminal" in text
    assert not settings(home).exists()


def test_yes_skips_prompt_without_tty(home):
    code, _, asked = run(["install", "--yes"], tty=False)
    assert code == 0 and not asked
    assert json.loads(settings(home).read_text())["permissions"]["deny"] == list(DENY_RULES)


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"permissions": []}',
                                     '{"permissions": {"deny": "x"}}', '{"permissions": null}'])
def test_never_overwrites_unusable_file(home, content):
    write(settings(home), content)
    code, text, asked = run(["install", "--yes"])
    assert code == 2 and "Nothing was changed" in text and not asked
    assert settings(home).read_text() == content
    assert backups(settings(home)) == []


def test_project_flag_targets_cwd(home, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    code, _, _ = run(["install", "--project"], cwd=proj)
    assert code == 0
    assert (proj / ".claude" / "settings.json").exists()
    assert not settings(home).exists()


def test_status(home):
    write(settings(home), {"permissions": {"deny": ["Bash(git push:*)"]}})
    code, text, _ = run(["status"])
    assert code == 0
    assert "[x] Bash(git push:*)" in text and "[ ] Bash(gh api:*)" in text
    run(["install"])
    _, text, _ = run(["status"])
    assert "All RepoFlow deny rules are installed" in text


def test_status_missing_file(home):
    code, text, _ = run(["status"])
    assert code == 0 and "does not exist" in text and not settings(home).exists()


def test_remove_keeps_other_rules(home):
    write(settings(home), {"permissions": {"deny": ["Read(.env)", *DENY_RULES]}, "k": 2})
    code, text, asked = run(["remove"])
    assert code == 0 and asked and "-" in text
    data = json.loads(settings(home).read_text())
    assert data == {"permissions": {"deny": ["Read(.env)"]}, "k": 2}
    assert len(backups(settings(home))) == 1


def test_remove_when_absent_is_noop(home):
    write(settings(home), {"k": 1})
    code, text, asked = run(["remove"])
    assert code == 0 and not asked and "No change needed" in text
    assert json.loads(settings(home).read_text()) == {"k": 1}


def test_remove_refuses_without_tty(home):
    write(settings(home), {"permissions": {"deny": list(DENY_RULES)}})
    code, _, _ = run(["remove"], tty=False)
    assert code == 2
    assert json.loads(settings(home).read_text())["permissions"]["deny"] == list(DENY_RULES)


def test_bad_args():
    assert guards.main(["bogus"], out=lambda s: None) != 0


def test_non_utf8_file_is_refused(home):
    bad = bytes([0xFF, 0xFE]) + b"{bad"
    settings(home).parent.mkdir(parents=True)
    settings(home).write_bytes(bad)
    code, text, _ = run(["install", "--yes"])
    assert code == 2 and "Nothing was changed" in text
    assert settings(home).read_bytes() == bad
    assert backups(settings(home)) == []


def test_nul_redirected_stdin_is_not_a_console(monkeypatch):
    # On Windows `< NUL` makes isatty() True; it must still be refused.
    import os
    import sys
    with open(os.devnull) as nul:
        assert guards.stdin_is_console(nul) is False
        monkeypatch.setattr(sys, "stdin", nul)
        assert guards._isatty() is False


def test_stream_without_fileno_is_not_a_console():
    import io
    assert guards.stdin_is_console(io.StringIO("y\n")) is False
