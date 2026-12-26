#!/usr/bin/env python3
"""Scaffold a Growing Assistant workspace. Stdlib only."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"

DIRS = ["memory", "docs", "workflows", "evals", "output", "skills", "private"]
TEMPLATE_FILES = ["PROFILE.md", "RULES.md", "WORKFLOW.md", "EVAL.md"]
GENERATED = {
    "memory/open-loops.md": "# Open loops\n\n- \n",
    "docs/README.md": "# Docs\n\nPut read-only source material here. Cite by path#heading or path:line.\n",
    "skills/README.md": "# Skills\n\nDistilled standalone skills live here, one folder per skill.\n",
    "output/.gitkeep": "",
    "private/.gitkeep": "",
    ".gitignore": "private/\noutput/*\n!output/.gitkeep\n__pycache__/\n*.pyc\n.DS_Store\n",
}


def configure_stdio() -> None:
    # A non-UTF-8 console must not crash after the workspace was written.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="backslashreplace")
        except (OSError, ValueError):
            pass


def refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def normalize_name(name: str) -> str | None:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        return None
    cleaned = " ".join(name.split())
    return cleaned or None


def escapes_root(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root)
    except (OSError, ValueError):
        return True
    return False


def default_file_mode() -> int:
    """Mode a normally created file gets under the current umask (0666 & ~umask)."""
    current = os.umask(0)
    os.umask(current)
    return 0o666 & ~current


def stage_write(path: Path, data: bytes, mode: int) -> str:
    """Write bytes to a temp file beside `path` and return the temp path.

    The caller swaps it in with os.replace, which replaces the directory
    entry, so a symlink at `path` is replaced instead of being followed.
    """
    fd, tmp = tempfile.mkstemp(prefix=".ga-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        # mkstemp creates 0600; use the mode a normal open() would give.
        os.chmod(tmp, mode)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return tmp


def write_all(files: list[tuple[Path, bytes]]) -> None:
    """Stage every file first, then swap them in, so a failure while staging
    (for example an unwritable directory) leaves existing files untouched."""
    mode = default_file_mode()
    staged: list[tuple[str, Path]] = []
    try:
        for path, data in files:
            staged.append((stage_write(path, data, mode), path))
        while staged:
            tmp, path = staged[0]
            os.replace(tmp, path)
            staged.pop(0)
    finally:
        for tmp, _ in staged:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def preflight(root: Path) -> str | None:
    if root.exists() and not root.is_dir():
        return f"REFUSE: {root} is a file, not a directory."

    for name in DIRS:
        path = root / name
        if path.is_symlink():
            return f"REFUSE: {path} is a symlink; refusing to write through it."
        if path.exists() and not path.is_dir():
            return f"REFUSE: {path} exists and is not a directory."

    for name in [*TEMPLATE_FILES, *GENERATED]:
        path = root / name
        if path.is_symlink():
            return f"REFUSE: {path} is a symlink; refusing to write through it."
        if path.exists() and path.is_dir():
            return f"REFUSE: {path} exists and is a directory."
        parent = path.parent
        if parent != root and parent.exists() and not parent.is_dir():
            return f"REFUSE: {parent} exists and is not a directory."
        if parent.is_symlink() or (path.exists() and escapes_root(root, path)):
            return f"REFUSE: {path} resolves outside {root}."

    # Every directory that will receive a file (or a new subdirectory) must be
    # writable before anything is written, so --force cannot partially overwrite.
    targets: set[Path] = set()
    if root.exists():
        targets.add(root)
    else:
        ancestor = root.parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        targets.add(ancestor)
    for name in DIRS:
        path = root / name
        if path.is_dir():
            targets.add(path)
    for name in [*TEMPLATE_FILES, *GENERATED]:
        parent = (root / name).parent
        if parent.exists():
            targets.add(parent)
    for directory in sorted(targets):
        if not directory.is_dir():
            return f"REFUSE: {directory} exists and is not a directory."
        if not os.access(directory, os.W_OK | os.X_OK):
            return f"REFUSE: {directory} is not writable."
    return None


def template_bytes(name: str) -> bytes:
    src = TEMPLATES / name
    if src.is_file():
        return src.read_bytes()
    return f"# {name[:-3]}\n".encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    ap = argparse.ArgumentParser(description="Scaffold a Growing Assistant workspace.")
    ap.add_argument("--root", default="./assistant")
    ap.add_argument("--name", default="My Assistant")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if not args.root.strip():
        return refuse("REFUSE: --root is empty.")
    name = normalize_name(args.name)
    if name is None:
        return refuse("REFUSE: --name must be a single non-empty line.")

    try:
        requested = Path(args.root).expanduser()
        # resolve() follows symlinks, so check the unresolved path first.
        if requested.is_symlink():
            return refuse(f"REFUSE: {requested} is a symlink; refusing to write through it.")
        root = requested.resolve()
        problem = preflight(root)
        if problem:
            return refuse(problem)
        if root.exists() and any(root.iterdir()) and not args.force:
            return refuse(f"REFUSE: {root} is not empty. Use --force to overwrite.")
    except OSError as exc:
        return refuse(f"REFUSE: could not inspect workspace: {exc.strerror or exc}")

    try:
        templates = {filename: template_bytes(filename) for filename in TEMPLATE_FILES}
        profile_text = templates["PROFILE.md"].decode("utf-8")
        body = profile_text.split("\n", 1)[1] if "\n" in profile_text else ""
        templates["PROFILE.md"] = f"# PROFILE — {name}\n\n{body}".encode("utf-8")

        root.mkdir(parents=True, exist_ok=True)
        for dirname in DIRS:
            (root / dirname).mkdir(exist_ok=True)

        files = [(root / filename, data) for filename, data in templates.items()]
        files.extend((root / rel, text.encode("utf-8")) for rel, text in GENERATED.items())
        write_all(files)
    except UnicodeDecodeError:
        return refuse("REFUSE: PROFILE.md template is not valid UTF-8.")
    except OSError as exc:
        return refuse(f"REFUSE: could not write workspace: {exc.strerror or exc}")

    print(f"OK: {root}")
    print("Next:")
    print("  1) fill PROFILE.md (5-8 questions)")
    print("  2) write WORKFLOW.md")
    print(f"  3) python scripts/lint_assistant.py --root {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
