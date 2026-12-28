#!/usr/bin/env python3
"""Lint a Growing Assistant workspace. Stdlib only."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

REQUIRED_FILES = ["PROFILE.md", "RULES.md", "WORKFLOW.md"]
REQUIRED_DIRS = ["memory", "docs", "workflows", "evals", "output", "skills", "private"]
PROFILE_SECTIONS = ["## Who", "## Goals", "## Privacy"]
WORKFLOW_SECTIONS = ["## Inputs", "## Steps", "## Output", "## Acceptance", "## Stop"]

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC |DSA )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
]
SCAN_SUFFIXES = {".md", ".txt", ".json", ".yml", ".yaml", ".csv"}
MAX_SCAN_BYTES = 1_000_000


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="backslashreplace")
        except (OSError, ValueError):
            pass


PLACEHOLDER = "\x00"
_FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")


def _line_end(text: str, pos: int) -> int:
    nl = text.find("\n", pos)
    return len(text) if nl == -1 else nl


def _fence_open(line: str) -> tuple[str, int] | None:
    m = _FENCE_RE.match(line)
    if not m:
        return None
    marker, info = m.group(2), m.group(3)
    # A backtick fence's info string may not contain backticks.
    if marker[0] == "`" and "`" in info:
        return None
    return marker[0], len(marker)


def _fence_close(line: str, char: str, length: int) -> bool:
    m = _FENCE_RE.match(line)
    if not m:
        return False
    marker, rest = m.group(2), m.group(3)
    # CommonMark: same character, at least as long, and only spaces/tabs after it.
    return marker[0] == char and len(marker) >= length and rest.strip(" \t") == ""


def _blank_line(line: str) -> bool:
    return line.strip(" \t") == ""


def _starts_html_comment(line: str) -> bool:
    stripped = line.lstrip(" ")
    return len(line) - len(stripped) <= 3 and stripped.startswith("<!--")


def _code_span_end(text: str, start: int, run: int) -> int | None:
    """Return index just past the closing backtick run of a code span, if any.

    The search stops at a blank line, or at a later line that starts a fence or
    an HTML comment block, because those end the paragraph.
    """
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\n":
            line_start = i + 1
            line = text[line_start:_line_end(text, line_start)]
            if _blank_line(line) or _fence_open(line) or _starts_html_comment(line):
                return None
            i += 1
            continue
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            if j - i == run:
                return j
            i = j
            continue
        i += 1
    return None


def _escaped(text: str, pos: int) -> bool:
    backslashes = 0
    k = pos - 1
    while k >= 0 and text[k] == "\\":
        backslashes += 1
        k -= 1
    return backslashes % 2 == 1


def visible_markdown(text: str) -> str:
    """Drop a leading BOM, HTML comments, and fenced code blocks.

    Fences, inline code spans, and HTML comments are recognised in one
    left-to-right pass, so `<!--` inside a fence or code span is literal.
    A removed comment leaves a non-whitespace placeholder, so text that
    followed the comment on the same line cannot become a heading.
    Newlines inside comments are kept so later lines keep their position.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    out: list[str] = []
    i = 0
    n = len(text)
    at_line_start = True
    fence: tuple[str, int] | None = None

    while i < n:
        if at_line_start:
            end = _line_end(text, i)
            line = text[i:end]
            if fence is not None:
                if _fence_close(line, fence[0], fence[1]):
                    fence = None
                out.append("\n" if end < n else "")
                i = end + 1
                continue
            opened = _fence_open(line)
            if opened is not None:
                fence = opened
                out.append("\n" if end < n else "")
                i = end + 1
                continue

        ch = text[i]

        if ch == "`" and not _escaped(text, i):
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _code_span_end(text, j, j - i)
            if close is not None:
                out.append(text[i:close])
                at_line_start = False
                i = close
                continue
            out.append(text[i:j])
            at_line_start = False
            i = j
            continue

        if text.startswith("<!--", i):
            close = text.find("-->", i + 4)
            stop = n if close == -1 else close + 3
            if close != -1 and "\n" in text[i:close]:
                # The closing --> sits before that text on its line, so the text
                # was never at the start of the line and is not a heading.
                stop = _line_end(text, stop)
            out.append(PLACEHOLDER)
            out.append("\n" * text.count("\n", i, stop))
            # A comment ending right before a newline leaves the next line at its start.
            at_line_start = stop < n and text[stop - 1] == "\n"
            i = stop
            continue

        out.append(ch)
        at_line_start = ch == "\n"
        i += 1

    return "".join(out)


def has_heading(text: str, heading: str) -> bool:
    # CommonMark ATX headings may be indented by up to three spaces.
    return bool(re.search(rf"(?m)^ {{0,3}}{re.escape(heading)}(?:\s|$)", text))


def read_markdown(path: Path) -> tuple[str | None, str | None]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, f"cannot read {path.name}: {exc.strerror or exc}"
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, f"{path.name} is not valid UTF-8"


SECRET_FILENAMES = {".env"}
SECRET_FILENAME_PREFIXES = (".env.",)
SECRET_FILENAME_SUFFIXES = (".pem", ".key")
# Template files that document variable names without holding real values.
SECRET_FILENAME_EXCEPTIONS = {".env.example", ".env.sample", ".env.template", ".env.dist"}


def is_secret_filename(name: str) -> bool:
    lower = name.lower()
    if lower in SECRET_FILENAME_EXCEPTIONS:
        return False
    return (
        lower in SECRET_FILENAMES
        or lower.startswith(SECRET_FILENAME_PREFIXES)
        or lower.endswith(SECRET_FILENAME_SUFFIXES)
    )


def secret_warnings(root: Path) -> list[str]:
    """Scan workspace files for likely secrets without following symlinks."""
    warnings: list[str] = []

    def onerror(exc: OSError) -> None:
        target = Path(exc.filename) if exc.filename else root
        try:
            rel = target.relative_to(root).as_posix()
        except ValueError:
            rel = str(target)
        warnings.append(f"cannot scan directory {rel}: {exc.strerror or exc}")

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=onerror):
        current = Path(dirpath)
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            child = current / dirname
            if dirname == ".git" or child.is_symlink():
                continue
            if child.relative_to(root).parts[0] == "private":
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for name in sorted(filenames):
            path = current / name
            if name == ".git" or path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root)
            if rel.parts[0] == "private" or ".git" in rel.parts:
                continue
            if is_secret_filename(name):
                warnings.append(f"possible secret file {rel.as_posix()} (move secrets to private/)")
                continue
            if path.suffix.lower() not in SCAN_SUFFIXES:
                continue
            try:
                if path.stat().st_size > MAX_SCAN_BYTES:
                    continue
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if any(pattern.search(text) for pattern in SECRET_PATTERNS):
                warnings.append(f"possible secret in {rel.as_posix()} (move secrets to private/)")
    return warnings


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    try:
        return _lint(argv)
    except OSError as exc:
        print(f"FAIL: could not inspect workspace: {exc.strerror or exc}", file=sys.stderr)
        return 2


def _lint(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lint a Growing Assistant workspace.")
    ap.add_argument("--root", default="./assistant")
    args = ap.parse_args(argv)

    if not args.root.strip():
        print("FAIL: --root is empty", file=sys.stderr)
        return 2

    root = Path(args.root).expanduser().resolve()

    errors: list[str] = []
    warnings: list[str] = []

    if not root.exists():
        print(f"FAIL: {root} does not exist", file=sys.stderr)
        return 2
    if not root.is_dir():
        print(f"FAIL: {root} is not a directory", file=sys.stderr)
        return 2

    for name in REQUIRED_FILES:
        if not (root / name).is_file():
            errors.append(f"missing file: {name}")

    for name in REQUIRED_DIRS:
        if not (root / name).is_dir():
            errors.append(f"missing dir: {name}/")

    texts: dict[str, str] = {}
    for name in ("PROFILE.md", "RULES.md", "WORKFLOW.md"):
        path = root / name
        if not path.is_file():
            texts[name] = ""
            continue
        text, problem = read_markdown(path)
        if problem:
            errors.append(problem)
            texts[name] = ""
            continue
        texts[name] = visible_markdown(text or "")

    profile = texts["PROFILE.md"]
    if (root / "PROFILE.md").is_file() and not any(e.startswith("PROFILE.md is not valid") or e.startswith("cannot read PROFILE.md") for e in errors):
        for sec in PROFILE_SECTIONS:
            if not has_heading(profile, sec):
                errors.append(f"PROFILE.md missing section: {sec}")

    rules = texts["RULES.md"]
    if (root / "RULES.md").is_file() and not any("RULES.md" in e and ("not valid" in e or e.startswith("cannot read")) for e in errors):
        if not re.search(r"(?m)^ {0,3}## R-", rules):
            warnings.append("RULES.md has no numbered rule yet (G0 can pass, G3 cannot)")

    workflow = texts["WORKFLOW.md"]
    if (root / "WORKFLOW.md").is_file() and not any("WORKFLOW.md" in e and ("not valid" in e or e.startswith("cannot read")) for e in errors):
        for sec in WORKFLOW_SECTIONS:
            if not has_heading(workflow, sec):
                errors.append(f"WORKFLOW.md missing section: {sec}")

    evals_dir = root / "evals"
    evals = [p for p in evals_dir.glob("*.md") if p.is_file()] if evals_dir.is_dir() else []
    if not evals:
        warnings.append("no eval case yet (G3 not met)")
    output_dir = root / "output"
    outputs = [p for p in output_dir.glob("*") if p.is_dir()] if output_dir.is_dir() else []
    if not outputs:
        warnings.append("no task output yet (G2 not met)")

    warnings.extend(secret_warnings(root))

    for w in warnings:
        print(f"WARN: {w}")
    for e in errors:
        print(f"ERROR: {e}")

    if errors:
        print("LINT: FAIL")
        return 1
    print("LINT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
