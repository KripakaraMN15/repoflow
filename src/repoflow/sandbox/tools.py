"""MCP tools: sandbox_status."""
from __future__ import annotations

from mcp.types import ToolAnnotations

from repoflow.core.config import sandbox_mode

from .docker import docker_available, docker_image


def status() -> dict:
    mode = sandbox_mode()
    available = docker_available() if mode == "docker" else None
    warnings: list[str] = []
    if mode == "local":
        warnings.append("Local mode is NOT isolated: repo tests and installs run directly on "
                        "your machine with your permissions. Use REPOFLOW_SANDBOX=docker for untrusted repos.")
    elif mode == "docker" and not available:
        warnings.append("Docker is not running. Start Docker Desktop, or set REPOFLOW_SANDBOX=local "
                        "(not isolated).")
    elif mode == "off":
        warnings.append("Running repo code is disabled: tests and environment setup will fail.")
    elif mode != "docker":
        warnings.append(f"Unknown REPOFLOW_SANDBOX={mode!r}; use docker, local or off.")
    return {"mode": mode, "docker_available": available, "image": docker_image(), "warnings": warnings}


def register(mcp) -> None:
    @mcp.tool(annotations=ToolAnnotations(title="Sandbox status", read_only_hint=True,
                                          idempotent_hint=True, open_world_hint=False))
    def sandbox_status() -> dict:
        """Report how RepoFlow runs code from target repos: the sandbox mode (docker / local / off),
        whether Docker is available, the Docker image, and safety warnings. Call this before running
        tests on an unfamiliar repo, or when a run fails with a sandbox error."""
        return status()

