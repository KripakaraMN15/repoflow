"""MCP tools for Layer 1: understand the repo before hunting bugs."""

from __future__ import annotations

import json

from mcp.types import ToolAnnotations

from repoflow.core.workspace import RepoFlowError, ensure_cloned

from .analysis import architecture, cached_map, hotspots, load_or_build_map

# Clones on first use (network), otherwise only reads the local clone.
_READ_ONLY = dict(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)


def analyze_repo(repo: str, refresh: bool = False) -> dict:
    """Map a public Python GitHub repo. CALL THIS FIRST for any new repo.

    Clones the repo if needed (full history, so later blame/bisect work), then returns a
    RepoMap: lines per language, top-level packages, entry points (console scripts,
    __main__.py), test framework and the exact suggested test command, the 25 largest
    non-test modules with their intra-repo imports (parsed with ast), a README excerpt,
    and notes such as "no tests found" or "uses C extensions".
    Results are cached per HEAD commit; pass refresh=True to rebuild.

    Args:
        repo: "owner/name" or a github.com URL.
        refresh: rebuild even if a map for this commit is cached.
    """
    root = ensure_cloned(repo)
    data, cached = load_or_build_map(repo, root, refresh)
    return {"cached": cached, **data}


def find_hotspots(repo: str, top: int = 15, since: str = "12 months") -> dict:
    """Rank files where bugs most likely hide: change frequency (churn) x code complexity.

    Use after analyze_repo to decide where to look for bugs or what to read first.
    Churn = number of commits touching the file in the window (`git log --numstat`);
    complexity = approximate McCabe cyclomatic complexity per function via ast.
    Research basis: relative code churn predicts defect density (Nagappan & Ball,
    ICSE 2005), and churn combined with complexity pinpoints defect-prone "hotspots"
    (Tornhill, "Your Code as a Crime Scene", 2015). Test files are excluded.

    Returns per file: rank, score (0..1), churn, lines_changed, complexity_total,
    complexity_max, the 3 most complex functions (name, line, complexity), and the git
    command used as evidence.

    Args:
        repo: "owner/name" or a github.com URL.
        top: how many files to return (1-50).
        since: history window, e.g. "12 months", "6 weeks", or a date "2024-01-31".
    """
    root = ensure_cloned(repo)
    return hotspots(root, max(1, min(top, 50)), since)


def get_architecture(repo: str) -> dict:
    """Summarize the repo's internal module dependency structure from static imports.

    Use to explain how the code fits together, or to judge the blast radius of a change.
    Returns core modules (most imported by other internal modules), leaf modules (imported
    but import nothing internal), the most dependent modules (most internal imports),
    a count of isolated modules, and import cycles (groups of modules that import each
    other, often a design smell). Test modules are excluded; dynamic imports are not seen.

    Args:
        repo: "owner/name" or a github.com URL.
    """
    return architecture(ensure_cloned(repo))


def repo_map_resource(owner: str, name: str) -> str:
    """The cached RepoMap JSON written by analyze_repo."""
    data = cached_map(f"{owner}/{name}")
    if data is None:
        raise RepoFlowError(f"No map for {owner}/{name} yet. Run analyze_repo('{owner}/{name}') first.")
    return json.dumps(data, indent=2)


def register(mcp) -> None:
    mcp.tool(annotations=ToolAnnotations(title="Analyze repo", **_READ_ONLY))(analyze_repo)
    mcp.tool(annotations=ToolAnnotations(title="Find hotspots", **_READ_ONLY))(find_hotspots)
    mcp.tool(annotations=ToolAnnotations(title="Get architecture", **_READ_ONLY))(get_architecture)
    mcp.resource("repo://{owner}/{name}/map", name="repo_map", mime_type="application/json")(
        repo_map_resource
    )
