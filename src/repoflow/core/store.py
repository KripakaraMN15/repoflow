"""Evidence ledger: findings persisted per repo at <workspace>/.repoflow/<owner>__<name>/findings.json."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from .config import workspace_dir
from .models import Finding
from .workspace import RepoFlowError, parse_repo

_LOCK = threading.Lock()


class FindingStore:
    def __init__(self, repo: str):
        self.repo = parse_repo(repo)
        d = workspace_dir() / ".repoflow" / self.repo.replace("/", "__")
        d.mkdir(parents=True, exist_ok=True)
        self.dir = d
        self.path = d / "findings.json"

    def _load(self) -> list[Finding]:
        if not self.path.exists():
            return []
        return [Finding.from_dict(x) for x in json.loads(self.path.read_text(encoding="utf-8"))]

    def _save(self, items: list[Finding]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([f.to_dict() for f in items], indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def all(self) -> list[Finding]:
        with _LOCK:
            return self._load()

    def get(self, finding_id: str) -> Finding:
        for f in self.all():
            if f.id == finding_id:
                return f
        raise RepoFlowError(f"No finding {finding_id} for {self.repo}. Call list_findings to see ids.")

    def add(self, finding: Finding) -> Finding:
        with _LOCK:
            items = self._load()
            finding.id = f"F-{len(items) + 1:03d}"
            finding.repo = self.repo
            items.append(finding)
            self._save(items)
            return finding

    def update(self, finding: Finding) -> Finding:
        with _LOCK:
            items = self._load()
            for i, f in enumerate(items):
                if f.id == finding.id:
                    items[i] = finding
                    self._save(items)
                    return finding
        raise RepoFlowError(f"No finding {finding.id} for {self.repo}.")

    def artifact_path(self, name: str) -> Path:
        """Scratch place for module artifacts (repo map json, coverage data, etc.)."""
        return self.dir / name
