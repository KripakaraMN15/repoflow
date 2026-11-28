"""RepoFlow MCP server entry point. Each module exposes `register(mcp)` in its tools.py."""

from __future__ import annotations

import importlib
import logging
import sys

from mcp.server.mcpserver import MCPServer

INSTRUCTIONS = """RepoFlow helps a developer understand a public Python repo, find real bugs with evidence,
and learn from them before contributing.
Workflow: get_contribution_playbook -> analyze_repo -> run_tests / run_static_analysis / detect_flaky_tests
-> record_finding (with evidence) -> explain_finding (teaching card) -> export_report.
Rules: never claim a bug without evidence (a command that reproduces it). RepoFlow does not write to
GitHub: the user opens issues and PRs by hand. Many maintainers reject low-effort AI PRs: prefer
teaching over submitting."""

MODULES = ["understand", "discover", "teach", "sandbox", "policy"]


def create_server(
    instructions: str = INSTRUCTIONS,
    name: str = "repoflow",
    version: str = "0.2.0",
    modules: list[str] | None = None,
) -> MCPServer:
    """Build an MCP server with RepoFlow's modules registered (default: MODULES).
    Add-on packages call this with their own instructions and then register their own tools."""
    srv = MCPServer(name, instructions=instructions, version=version)
    for mod_name in MODULES if modules is None else modules:
        try:
            mod = importlib.import_module(f"repoflow.{mod_name}.tools")
        except ModuleNotFoundError as e:
            logging.warning("RepoFlow module %s not available: %s", mod_name, e)
            continue
        mod.register(srv)
    return srv


mcp = create_server()


def main() -> None:
    """`repoflow` runs the MCP server; `repoflow guards ...` manages Claude Code deny rules."""
    if len(sys.argv) > 1 and sys.argv[1] == "guards":
        from repoflow import guards

        sys.exit(guards.main(sys.argv[2:]))
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)  # stdout is the MCP channel
    mcp.run()


if __name__ == "__main__":
    main()
