"""Extension points so add-on packages can plug into RepoFlow without RepoFlow importing them.

Two hooks:
- untrusted-run guards: a (before, after) pair called around every run of target-repo code
  (`core.proc.run_untrusted`). `before()` returns a state, `after(state)` checks it and may raise.
- record: called by policy checks that want to record a result for a finding. Without a
  registered recorder nothing is stored and the result says so.

Stdlib only. Nothing is registered by default.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

Before = Callable[[], Any]
After = Callable[[Any], None]
Recorder = Callable[[str, str, str, dict], Any]

NOT_RECORDED = {"attested": False, "reason": "not recorded in Lite"}

_LOCK = threading.Lock()
_GUARDS: list[tuple[Before, After]] = []
_RECORDER: Recorder | None = None


def add_untrusted_guard(before: Before, after: After) -> None:
    """Register a (before, after) pair to wrap every untrusted run. Adding the same pair twice is a no-op."""
    if not (callable(before) and callable(after)):
        raise TypeError("before and after must be callable")
    with _LOCK:
        if not any(b is before and a is after for b, a in _GUARDS):
            _GUARDS.append((before, after))


def untrusted_guards() -> list[tuple[Before, After]]:
    with _LOCK:
        return list(_GUARDS)


@contextmanager
def untrusted_run() -> Iterator[None]:
    """Wrap a run of target-repo code: call every `before`, run the body, then every `after`.
    The `after` checks run even if the body raised (fail closed)."""
    states = [(after, before()) for before, after in untrusted_guards()]
    try:
        yield
    finally:
        for after, state in states:
            after(state)


def set_attest(fn: Recorder | None) -> None:
    """Register the recorder `fn(repo, finding_id, kind, payload)`; None removes it."""
    global _RECORDER
    if fn is not None and not callable(fn):
        raise TypeError("fn must be callable or None")
    with _LOCK:
        _RECORDER = fn


def get_attest() -> Recorder | None:
    with _LOCK:
        return _RECORDER


def attest(repo: str, finding_id: str, kind: str, payload: dict) -> dict:
    """Record `payload` for a finding through the registered recorder, if any."""
    fn = get_attest()
    if fn is None:
        return dict(NOT_RECORDED)
    rec = fn(repo, finding_id, kind, payload)
    return {"attested": True, "kind": kind,
            "binding": rec.get("binding") if isinstance(rec, dict) else None}


def reset() -> None:
    """Remove every registered hook (for tests)."""
    global _RECORDER
    with _LOCK:
        _GUARDS.clear()
        _RECORDER = None
