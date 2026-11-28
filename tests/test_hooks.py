"""core/hooks.py extension points and the create_server factory."""
from __future__ import annotations

import asyncio
import sys

import pytest

from repoflow.core import hooks


@pytest.fixture(autouse=True)
def _clean_hooks():
    hooks.reset()
    yield
    hooks.reset()


def test_attest_without_recorder_records_nothing():
    assert hooks.get_attest() is None
    assert hooks.attest("o/r", "F1", "ai_policy", {"x": 1}) == {"attested": False,
                                                              "reason": "not recorded in Lite"}


def test_attest_uses_registered_recorder():
    seen = []
    hooks.set_attest(lambda repo, fid, kind, payload: seen.append((repo, fid, kind, payload))
                     or {"binding": "b1"})
    out = hooks.attest("o/r", "F1", "readiness", {"ok": True})
    assert out == {"attested": True, "kind": "readiness", "binding": "b1"}
    assert seen == [("o/r", "F1", "readiness", {"ok": True})]
    hooks.set_attest(None)
    assert hooks.attest("o/r", "F1", "readiness", {})["attested"] is False


def test_set_attest_rejects_non_callable():
    with pytest.raises(TypeError):
        hooks.set_attest("nope")  # type: ignore[arg-type]


def test_untrusted_guard_runs_before_and_after_even_on_error():
    log = []
    before = lambda: log.append("before") or "state"  # noqa: E731
    after = lambda st: log.append(("after", st))  # noqa: E731
    hooks.add_untrusted_guard(before, after)
    hooks.add_untrusted_guard(before, after)  # same pair twice: registered once
    assert len(hooks.untrusted_guards()) == 1
    with hooks.untrusted_run():
        log.append("body")
    assert log == ["before", "body", ("after", "state")]
    log.clear()
    with pytest.raises(ValueError), hooks.untrusted_run():
        raise ValueError("run failed")
    assert log == ["before", ("after", "state")]  # after-check still ran


def test_untrusted_guard_after_can_block():
    def after(_state):
        raise RuntimeError("tampered")
    hooks.add_untrusted_guard(lambda: None, after)
    with pytest.raises(RuntimeError, match="tampered"), hooks.untrusted_run():
        pass


def test_add_untrusted_guard_rejects_non_callable():
    with pytest.raises(TypeError):
        hooks.add_untrusted_guard(None, lambda s: None)  # type: ignore[arg-type]


def test_run_untrusted_goes_through_guards(monkeypatch, tmp_path):
    from repoflow.core import proc
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")
    log = []
    hooks.add_untrusted_guard(lambda: log.append("before"), lambda s: log.append("after"))
    r = proc.run_untrusted([sys.executable, "-c", "print('hi')"], tmp_path)
    assert r.ok and r.stdout.strip() == "hi"
    assert log == ["before", "after"]


def test_policy_attest_uses_hook():
    from repoflow.policy import tools as pt
    assert pt._attest("o/r", "F1", "ai_policy", {})["reason"] == "not recorded in Lite"
    hooks.set_attest(lambda *a: {"binding": "z"})
    assert pt._attest("o/r", "F1", "ai_policy", {}) == {"attested": True, "kind": "ai_policy",
                                                         "binding": "z"}


def test_create_server_default_and_custom():
    from repoflow import server
    default = asyncio.run(server.create_server().list_tools())
    assert {t.name for t in default} == {t.name for t in asyncio.run(server.mcp.list_tools())}
    only = server.create_server("custom instructions", name="x", version="9.9", modules=["teach"])
    names = {t.name for t in asyncio.run(only.list_tools())}
    assert names and names < {t.name for t in default}
    assert "analyze_repo" not in names
    empty = server.create_server(modules=[])
    assert asyncio.run(empty.list_tools()) == []


def test_lite_server_has_no_addon_modules():
    from repoflow import server
    assert server.MODULES == ["understand", "discover", "teach", "sandbox", "policy"]
