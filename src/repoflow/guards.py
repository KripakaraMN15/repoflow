"""`repoflow guards install|status|remove` - manage Claude Code deny rules for GitHub writes.

The rules stop an AI agent from running `gh pr create`, `gh api` or `git push` through Claude
Code's Bash tool, so GitHub writes (issues, PRs, pushes) need a human.

Safety rules for editing the settings file:
- show a diff and ask y/N on a real TTY before writing (default No); `--yes` skips the prompt;
- never overwrite a file that is not valid JSON (or not a JSON object);
- keep every other setting and rule; back up the old file before writing; idempotent.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path

DENY_RULES = ("Bash(gh pr create:*)", "Bash(gh api:*)", "Bash(git push:*)")
NOT_TTY = (
    "Refusing: stdin is not an interactive terminal. Run this yourself in a terminal, "
    "or pass --yes if you really mean it."
)


class GuardsError(Exception):
    """The settings file cannot be safely read or changed."""


def stdin_is_console(stream=None) -> bool:
    """True only if `stream` (default stdin) is a real interactive terminal.

    On Windows, isatty() is also True for character devices such as NUL (`< NUL`), so there we
    additionally require GetConsoleMode to succeed on the handle, which only a real console does."""
    stream = sys.stdin if stream is None else stream
    try:
        fd = stream.fileno()
        if not (stream.isatty() and os.isatty(fd)):
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        import msvcrt

        handle = msvcrt.get_osfhandle(fd)
        mode = ctypes.c_uint32()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        return bool(kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)))
    except (AttributeError, ValueError, OSError):
        return False


def _isatty() -> bool:
    return stdin_is_console()


def settings_path(project: bool, *, home: Path | None = None, cwd: Path | None = None) -> Path:
    if project:
        return (cwd or Path.cwd()) / ".claude" / "settings.json"
    return (home or Path.home()) / ".claude" / "settings.json"


def load_settings(path: Path) -> tuple[dict, str | None]:
    """Return (settings, original_text). Missing file -> ({}, None). Raises on unusable content."""
    if not path.exists():
        return {}, None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise GuardsError(f"Cannot read {path}: {e}. Nothing was changed.") from e
    if not text.strip():
        return {}, text
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise GuardsError(f"{path} is not valid JSON ({e}). Nothing was changed; fix it by hand.") from e
    if not isinstance(data, dict):
        raise GuardsError(f"{path} does not contain a JSON object. Nothing was changed.")
    perms = data.get("permissions")
    if "permissions" in data and not isinstance(perms, dict):
        raise GuardsError(f"'permissions' in {path} is not an object. Nothing was changed.")
    deny = (perms or {}).get("deny")
    if deny is not None and not isinstance(deny, list):
        raise GuardsError(f"'permissions.deny' in {path} is not a list. Nothing was changed.")
    return data, text


def _deny(data: dict) -> list:
    return list((data.get("permissions") or {}).get("deny") or [])


def with_rules(data: dict, add: bool) -> dict:
    """Return a copy of `data` with the RepoFlow rules added (or removed). Other keys untouched."""
    new = json.loads(json.dumps(data))
    perms = new.setdefault("permissions", {})
    deny = list(perms.get("deny") or [])
    if add:
        deny += [r for r in DENY_RULES if r not in deny]
    else:
        deny = [r for r in deny if r not in DENY_RULES]
    perms["deny"] = deny
    if not add and not deny:
        del perms["deny"]
        if not perms and "permissions" not in data:
            del new["permissions"]
    return new


def _dump(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _diff(path: Path, old: dict, new: dict) -> str:
    return "".join(
        difflib.unified_diff(
            _dump(old).splitlines(keepends=True),
            _dump(new).splitlines(keepends=True),
            fromfile=f"{path} (current)",
            tofile=f"{path} (new)",
        )
    )


def _write(path: Path, data: dict, had_file: bool) -> Path | None:
    """Back up (if the file exists), then write atomically. Returns the backup path."""
    if path.is_symlink():  # write through the link (e.g. a dotfiles repo), don't replace it
        path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if had_file:
        backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        n = 1
        while backup.exists():
            backup = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}-{n}")
            n += 1
        shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".repoflow-tmp")
    try:
        tmp.write_text(_dump(data), encoding="utf-8")
        if had_file:
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return backup


def _change(
    path: Path,
    add: bool,
    yes: bool,
    out: Callable[[str], None],
    read: Callable[[str], str],
    isatty: Callable[[], bool],
) -> int:
    data, text = load_settings(path)
    new = with_rules(data, add)
    if _deny(new) == _deny(data):
        out(f"No change needed: RepoFlow deny rules are already {'present' if add else 'absent'} in {path}.")
        return 0
    out(_diff(path, data, new).rstrip("\n"))
    if not yes:
        if not isatty():
            out(NOT_TTY)
            return 2
        answer = read(f"{'Add' if add else 'Remove'} these rules in {path}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            out("Cancelled. Nothing was changed.")
            return 1
    # Re-check the file did not change while we were waiting for the answer.
    if path.exists() != (text is not None) or (text is not None and load_settings(path)[1] != text):
        out(f"{path} changed while waiting for your answer. Nothing was written; run again.")
        return 2
    backup = _write(path, new, had_file=text is not None)
    if backup:
        out(f"Backup saved to {backup}")
    out(f"{'Added' if add else 'Removed'} RepoFlow deny rules in {path}.")
    return 0


def _status(path: Path, out: Callable[[str], None]) -> int:
    data, text = load_settings(path)
    out(f"{path}{'' if text is not None else ' (does not exist)'}")
    deny = _deny(data)
    for r in DENY_RULES:
        out(f"  [{'x' if r in deny else ' '}] {r}")
    missing = [r for r in DENY_RULES if r not in deny]
    out(
        "All RepoFlow deny rules are installed."
        if not missing
        else "Run `repoflow guards install` to add the missing rules."
    )
    return 0


def main(
    argv: list[str] | None = None,
    *,
    read: Callable[[str], str] = input,
    out: Callable[[str], None] = print,
    isatty: Callable[[], bool] = _isatty,
    home: Path | None = None,
    cwd: Path | None = None,
) -> int:
    """Entry point for `repoflow guards ...` (argv excludes the leading 'guards')."""
    p = argparse.ArgumentParser(
        prog="repoflow guards", description="Manage Claude Code deny rules for GitHub writes."
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, help_ in (
        ("install", "add the deny rules (shows a diff, asks first)"),
        ("status", "show which deny rules are present"),
        ("remove", "remove the deny rules (shows a diff, asks first)"),
    ):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument(
            "--project",
            action="store_true",
            help="use ./.claude/settings.json instead of ~/.claude/settings.json",
        )
        if name != "status":
            sp.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    try:
        args = p.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as e:
        return int(e.code or 0)
    path = settings_path(args.project, home=home, cwd=cwd)
    try:
        if args.cmd == "status":
            return _status(path, out)
        return _change(path, args.cmd == "install", args.yes, out, read, isatty)
    except GuardsError as e:
        out(str(e))
        return 2
    except (KeyboardInterrupt, EOFError):
        out("\nCancelled. Nothing was changed.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
