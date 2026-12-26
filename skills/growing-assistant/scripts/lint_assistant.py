#!/usr/bin/env python3
"""Lint a Growing Assistant workspace. Stdlib only."""
from __future__ import annotations

import argparse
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


def visible_markdown(text: str) -> str:
    """Drop a leading BOM, HTML comments, and fenced code blocks."""
    if text.startswith("\ufeff"):
        text = text[1:]
    text = re.sub(r"<!--.*?(?:-->|$)", "", text, flags=re.S)
    kept: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        match = re.match(r"(`{3,}|~{3,})", stripped) if indent <= 3 else None
        if fence is not None:
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                fence = None
            kept.append("")
            continue
        if match:
            fence = match.group(1)
            kept.append("")
            continue
        kept.append(line)
    return "\n".join(kept)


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


def secret_warnings(root: Path) -> list[str]:
    warnings: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SCAN_SUFFIXES:
            continue
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if rel.parts and rel.parts[0] == "private":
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
