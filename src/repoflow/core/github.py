"""GitHub auth + HTTP client. Token is optional for reads, required for writes."""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
from functools import lru_cache

import httpx

from .workspace import RepoFlowError

API = "https://api.github.com"


@lru_cache(maxsize=1)
def token() -> str | None:
    """GITHUB_TOKEN / GH_TOKEN env, else `gh auth token`. Never log or return this.

    Cached for the process lifetime. Tests should monkeypatch this function (or call
    token.cache_clear() after changing env vars) rather than only setting GITHUB_TOKEN."""
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t:
        return t.strip()
    if shutil.which("gh"):
        try:
            p = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


def require_token() -> str:
    t = token()
    if not t:
        raise RepoFlowError(
            "No GitHub token. Run `gh auth login` or set GITHUB_TOKEN, then restart the MCP server."
        )
    return t


def client() -> httpx.Client:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "repoflow-mcp",
    }
    t = token()
    if t:
        headers["Authorization"] = f"Bearer {t}"
    return httpx.Client(base_url=API, headers=headers, timeout=30)


def check(resp: httpx.Response) -> dict | list:
    if resp.status_code >= 400:
        msg = resp.text[:500]
        t = token()
        if t:  # never echo the token back, even if the API response contains it
            msg = msg.replace(t, "***")
        if resp.status_code in (401, 403) and "rate limit" in msg.lower():
            raise RepoFlowError("GitHub rate limit hit. Log in (`gh auth login`) for higher limits, or wait.")
        raise RepoFlowError(f"GitHub API {resp.status_code}: {msg}")
    return resp.json() if resp.content else {}


def git_auth_env() -> dict[str, str]:
    """Env that makes git authenticate to github.com without storing the token in .git/config
    or putting it on the command line."""
    t = require_token()
    basic = base64.b64encode(f"x-access-token:{t}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
    }
