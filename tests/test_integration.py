"""Cross-module checks on the assembled server."""
from __future__ import annotations

import asyncio
import sys

import pytest

from repoflow.core import workspace
from repoflow.core.workspace import RepoFlowError


def test_server_registers_unique_documented_tools():
    import repoflow.server as s
    tools = asyncio.run(s.mcp.list_tools())
    names = [t.name for t in tools]
    assert len(names) == len(set(names))
    assert len(names) == 18  # Lite tool surface
    assert all(t.description and t.description.strip() for t in tools)


def test_repoflow_error_message_reaches_client():
    import repoflow.server as s
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError) as e:
        asyncio.run(s.mcp.call_tool("list_findings", {"repo": "not a repo"}))
    assert "not a valid repo" in str(e.value)


def test_local_sandbox_hides_github_token(monkeypatch, tmp_path):
    from repoflow.sandbox import docker
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secretsecretsecretsecret")
    r = docker.run_sandboxed([sys.executable, "-c", "import os; print(os.environ.get('GITHUB_TOKEN'))"],
                             tmp_path)
    assert r.stdout.strip() == "None"


def test_unknown_sandbox_mode_is_named(monkeypatch, tmp_path):
    from repoflow.sandbox import docker
    monkeypatch.setenv("REPOFLOW_SANDBOX", "dokcer")
    with pytest.raises(RepoFlowError, match="Unknown REPOFLOW_SANDBOX='dokcer'"):
        docker.run_sandboxed(["python", "-V"], tmp_path)


def test_exclude_scratch_is_idempotent(tmp_path):
    (tmp_path / ".git" / "info").mkdir(parents=True)
    (tmp_path / ".git" / "info" / "exclude").write_text("# keep\n*.log", encoding="utf-8")
    workspace._exclude_scratch(tmp_path)
    workspace._exclude_scratch(tmp_path)
    lines = (tmp_path / ".git" / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    assert lines == ["# keep", "*.log", ".rfvenv/", ".repoflow-*", "*.egg-info/"]  # egg-info: pip -e
