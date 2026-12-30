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


_BLOCK_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|"
    "dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|"
    "frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|legend|li|link|main|menu|"
    "menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|"
    "tbody|td|tfoot|th|thead|title|tr|track|ul"
)
_HTML_TYPE1_RE = re.compile(r"^ {0,3}<(?:pre|script|style|textarea)(?:[ \t>]|$)", re.I)
_HTML_TYPE1_END_RE = re.compile(r"</(?:pre|script|style|textarea)>", re.I)
_HTML_TYPE4_RE = re.compile(r"^ {0,3}<![A-Za-z]")
_HTML_TYPE6_RE = re.compile(rf"^ {{0,3}}</?(?:{_BLOCK_TAGS})(?:[ \t>]|/>|$)", re.I)
_ATTR_RE = re.compile(
    r"""[ \t]+[A-Za-z_:][A-Za-z0-9_.:-]*"""
    r"""(?:[ \t]*=[ \t]*(?:[^ \t\r\n"'=<>`]+|'[^']*'|"[^"]*"))?"""
)
_OPEN_TAG_RE = re.compile(r"<([A-Za-z][A-Za-z0-9-]*)")
_CLOSE_TAG_RE = re.compile(r"</[A-Za-z][A-Za-z0-9-]*[ \t]*>")
_ATX_RE = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_THEMATIC_RE = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})[ \t]*$")
_SETEXT_RE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_QUOTE_RE = re.compile(r"^ {0,3}>")
_LIST_RE = re.compile(r"^ {0,3}(?:[-+*]|\d{1,9}[.)])(?:[ \t]|$)")
_RAW_HTML_TYPES = {"pre", "script", "style", "textarea"}


def _indent_width(line: str) -> int:
    width = 0
    for ch in line:
        if ch == " ":
            width += 1
        elif ch == "\t":
            width += 4 - (width % 4)
        else:
            break
    return width


def _complete_tag_end(line: str) -> int | None:
    """If line starts with a complete open or closing tag, return index after it."""
    m = _CLOSE_TAG_RE.match(line)
    if m:
        return m.end()
    m = _OPEN_TAG_RE.match(line)
    if not m:
        return None
    if m.group(1).lower() in _RAW_HTML_TYPES:
        return None
    pos = m.end()
    while True:
        a = _ATTR_RE.match(line, pos)
        if not a:
            break
        pos = a.end()
    rest = re.compile(r"[ \t]*/?>").match(line, pos)
    if not rest:
        return None
    return rest.end()


def _html_block_start(line: str, paragraph_open: bool) -> str | None:
    """Return the HTML block kind that `line` starts, if any."""
    if _indent_width(line) > 3:
        return None
    stripped = line.lstrip(" ")
    if _HTML_TYPE1_RE.match(line):
        return "until-close-tag"
    if stripped.startswith("<!--"):
        return "comment"
    if stripped.startswith("<?"):
        return "pi"
    if _HTML_TYPE4_RE.match(line):
        return "decl"
    if stripped.startswith("<![CDATA["):
        return "cdata"
    if _HTML_TYPE6_RE.match(line):
        return "until-blank"
    if not paragraph_open:
        end = _complete_tag_end(stripped)
        if end is not None and stripped[end:].strip(" \t") == "":
            return "until-blank"
    return None


def _html_block_ends(kind: str, line: str) -> bool:
    if kind == "until-close-tag":
        return bool(_HTML_TYPE1_END_RE.search(line))
    if kind == "comment":
        return "-->" in line
    if kind == "pi":
        return "?>" in line
    if kind == "decl":
        return ">" in line
    if kind == "cdata":
        return "]]>" in line
    return False


def _interrupts_paragraph(line: str) -> bool:
    """Whether a line would end an open paragraph (block start or blank line)."""
    if _blank_line(line):
        return True
    if _indent_width(line) >= 4:
        return False
    if _fence_open(line) or _ATX_RE.match(line) or _THEMATIC_RE.match(line):
        return True
    if _SETEXT_RE.match(line) or _QUOTE_RE.match(line) or _LIST_RE.match(line):
        return True
    return _html_block_start(line, True) is not None


def _is_paragraph_text(line: str) -> bool:
    if _blank_line(line):
        return False
    if _indent_width(line) < 4 and (
        _ATX_RE.match(line) or _THEMATIC_RE.match(line) or _fence_open(line)
    ):
        return False
    return True



_LIST_MARKER_RE = re.compile(r"^( {0,3})([-+*]|\d{1,9}[.)])( {1,4}|\t|$)")
_QUOTE_MARKER_RE = re.compile(r"^ {0,3}>")


def _columns(fragment: str, start: int = 0) -> int:
    width = start
    for ch in fragment:
        width += 4 - (width % 4) if ch == "\t" else 1
    return width


def _list_marker(line: str) -> tuple[int, int] | None:
    """If line starts a list item, return (index where item content starts, content column)."""
    m = _LIST_MARKER_RE.match(line)
    if not m:
        return None
    marker_col = _columns(line[: m.end(2)])
    after = m.end(2)
    pad_end = m.end()
    pad_cols = _columns(line[:pad_end]) - marker_col
    if (pad_end < len(line) and line[pad_end] in " \t" and pad_cols >= 4) or line[pad_end:].strip(" \t") == "":
        # Empty item or marker followed by 5+ spaces: content starts one column after the marker.
        return after, marker_col + 1
    return pad_end, marker_col + pad_cols


def _quote_prefix_len(line: str) -> int:
    pos = 0
    while True:
        m = re.compile(r" {0,3}> ?").match(line, pos)
        if not m or m.end() == pos:
            return pos
        pos = m.end()



def _is_lazy_continuation(line: str) -> bool:
    if _blank_line(line):
        return False
    if _indent_width(line) >= 4:
        return True
    return not (
        _fence_open(line)
        or _ATX_RE.match(line)
        or _THEMATIC_RE.match(line)
        or _QUOTE_MARKER_RE.match(line)
        or _LIST_MARKER_RE.match(line)
        or _html_block_start(line, True) is not None
    )


def _container_comment_start(line: str, list_col: int) -> tuple[int, int] | None:
    """Detect an HTML comment block that starts inside a list item or block quote.

    Returns (quote prefix length, list content column) where unused parts are 0.
    """
    q = _quote_prefix_len(line)
    rest = line[q:]
    if q:
        inner_list = _list_marker(rest)
        if inner_list is not None:
            content = rest[inner_list[0] :]
            if content.lstrip(" ").startswith("<!--") and _indent_width(content) <= 3:
                return q, inner_list[1]
        if rest.lstrip(" ").startswith("<!--") and _indent_width(rest) <= 3:
            return q, 0
        return None
    marker = _list_marker(line)
    if marker is not None and _indent_width(line) < 4:
        content = line[marker[0] :]
        if content.lstrip(" ").startswith("<!--") and _indent_width(content) <= 3:
            return 0, marker[1]
        return None
    if list_col and not _blank_line(line):
        indent = _indent_width(line)
        if indent >= list_col and indent - list_col <= 3 and line.lstrip(" 	").startswith("<!--"):
            return 0, list_col
    return None


def _container_continues(line: str, quote_len: int, item_col: int) -> bool:
    if quote_len:
        if _quote_prefix_len(line) == 0:
            return False
        rest = line[_quote_prefix_len(line) :]
    else:
        rest = line
    if item_col:
        if _blank_line(rest):
            return True
        return _indent_width(rest) >= item_col
    return True


def visible_markdown(text: str) -> str:
    """Drop a leading BOM, HTML comments and blocks, fenced and indented code.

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
    indented_code = False
    paragraph_open = False
    list_col = 0

    while i < n:
        if at_line_start:
            end = _line_end(text, i)
            line = text[i:end]
            newline = "\n" if end < n else ""
            if fence is None:
                marker = _list_marker(line[_quote_prefix_len(line):])
                if marker is not None and _indent_width(line) < 4:
                    list_col = marker[1] + _columns(line[: _quote_prefix_len(line)])
                elif list_col and not _blank_line(line) and _indent_width(line) < list_col and not _QUOTE_MARKER_RE.match(line):
                    # Lazy paragraph continuation stays in the item; a new block ends it.
                    if not _is_lazy_continuation(line):
                        list_col = 0
            if fence is not None:
                if _fence_close(line, fence[0], fence[1]):
                    fence = None
                out.append(newline)
                i = end + 1
                continue
            if indented_code:
                if _blank_line(line) or _indent_width(line) >= 4:
                    # Keep a placeholder so a removed indented-code line is not
                    # mistaken for a blank line that ends a list or quote.
                    out.append(PLACEHOLDER)
                    out.append(newline)
                    i = end + 1
                    continue
                indented_code = False
            opened = _fence_open(line)
            if opened is not None:
                fence = opened
                paragraph_open = False
                out.append(newline)
                i = end + 1
                continue
            if not paragraph_open and not _blank_line(line) and _indent_width(line) >= 4:
                indented_code = True
                out.append(PLACEHOLDER)
                out.append(newline)
                i = end + 1
                continue
            container = _container_comment_start(line, list_col)
            if container is not None:
                paragraph_open = False
                kind_quote, kind_list = container
                while True:
                    out.append(PLACEHOLDER)
                    out.append(newline)
                    closed = "-->" in line
                    i = end + 1
                    if closed or i >= n:
                        break
                    next_end = _line_end(text, i)
                    next_line = text[i:next_end]
                    if not _container_continues(next_line, kind_quote, kind_list):
                        break
                    end = next_end
                    line = next_line
                    newline = "\n" if end < n else ""
                at_line_start = True
                continue
            kind = _html_block_start(line, paragraph_open)
            if kind is not None:
                paragraph_open = False
                # Consume the block through its end condition.
                while True:
                    out.append(PLACEHOLDER)
                    out.append(newline)
                    ended = kind != "until-blank" and _html_block_ends(kind, line)
                    i = end + 1
                    if ended or i >= n:
                        break
                    next_end = _line_end(text, i)
                    next_line = text[i:next_end]
                    if kind == "until-blank" and _blank_line(next_line):
                        break
                    end = next_end
                    line = next_line
                    newline = "\n" if end < n else ""
                at_line_start = True
                continue
            # A setext underline is only an underline when a paragraph is open;
            # otherwise a line like `===` is ordinary paragraph text.
            if _SETEXT_RE.match(line) and _indent_width(line) < 4 and paragraph_open:
                paragraph_open = False
            else:
                paragraph_open = _is_paragraph_text(line)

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

        if text.startswith("<!--", i) and not _escaped(text, i):
            # Inline comment inside a paragraph. It ends at `-->`, at `<!-->`
            # or `<!--->`, or where the paragraph is interrupted by a new block.
            if text.startswith("<!-->", i):
                stop = i + 5
            elif text.startswith("<!--->", i):
                stop = i + 6
            else:
                close = text.find("-->", i + 4)
                stop = n if close == -1 else close + 3
            # A block start on a later line ends the paragraph, and with it
            # the unclosed inline comment.
            scan = text.find("\n", i, stop)
            while scan != -1:
                line_start = scan + 1
                next_line = text[line_start:_line_end(text, line_start)]
                if _interrupts_paragraph(next_line):
                    stop = scan
                    break
                scan = text.find("\n", line_start, stop)
            closed = stop < n and text[stop - 1] == ">" and text.startswith("-->", max(i, stop - 3)) or (
                stop <= n and (text.startswith("<!-->", i) and stop == i + 5 or text.startswith("<!--->", i) and stop == i + 6)
            )
            if closed and "\n" in text[i:stop]:
                # The closing --> sits before that text on its line, so the text
                # was never at the start of the line and is not a heading.
                stop = _line_end(text, stop)
            out.append(PLACEHOLDER)
            out.append("\n" * text.count("\n", i, stop))
            at_line_start = stop < n and stop > 0 and text[stop - 1] == "\n"
            i = stop
            if i < n and text[i] == "\n":
                # leave newline to be processed normally
                at_line_start = False
            continue

        out.append(ch)
        at_line_start = ch == "\n"
        i += 1

    return "".join(out)


def _dash_setext_underline(line: str) -> bool:
    return _indent_width(line) < 4 and bool(re.match(r"^ {0,3}-+[ \t]*$", line))


def _equals_setext_underline(line: str) -> bool:
    return _indent_width(line) < 4 and bool(re.match(r"^ {0,3}=+[ \t]*$", line))


def _removed_block_line(line: str) -> bool:
    stripped = line.strip(" \t")
    return stripped != "" and stripped.strip(PLACEHOLDER) == ""


def _starts_quote_or_list(line: str) -> bool:
    if _indent_width(line) >= 4:
        return False
    return bool(_QUOTE_RE.match(line) or _LIST_RE.match(line))


def setext_h2_titles(text: str) -> list[str]:
    """Return level-2 setext heading texts that are top-level paragraphs.

    A dash underline turns the preceding paragraph into an h2. Lines that only
    contain the placeholder left by a removed code or HTML block end a paragraph
    instead of becoming heading text. A paragraph that lazily continues a list
    item or block quote is not a top-level heading, matching ATX headings that
    begin with a list marker or quote marker.
    """
    titles: list[str] = []
    para: list[str] = []
    block: str | None = None
    after_blank = False

    def end_paragraph() -> None:
        nonlocal para, block
        para = []
        if block == "para":
            block = None

    for line in text.split("\n"):
        if _blank_line(line):
            end_paragraph()
            after_blank = True
            continue

        if block == "para" and para and _dash_setext_underline(line):
            titles.append(" ".join(part.strip() for part in para))
            para = []
            block = None
            after_blank = False
            continue
        if block == "para" and para and _equals_setext_underline(line):
            para = []
            block = None
            after_blank = False
            continue

        if _removed_block_line(line):
            if block in ("list", "quote"):
                after_blank = False
                continue
            end_paragraph()
            block = None
            after_blank = False
            continue

        if block in ("list", "quote"):
            if after_blank and _indent_width(line) < 4 and not _starts_quote_or_list(line):
                block = None
            else:
                after_blank = False
                continue

        after_blank = False
        if _starts_quote_or_list(line):
            block = "quote" if _QUOTE_RE.match(line) else "list"
            para = []
            continue
        if _indent_width(line) < 4 and (
            _ATX_RE.match(line) or _THEMATIC_RE.match(line) or _fence_open(line)
        ):
            block = None
            para = []
            continue
        if block == "para":
            para.append(line)
        else:
            block = "para"
            para = [line]
    return titles


def has_heading(text: str, heading: str) -> bool:
    # CommonMark ATX headings may be indented by up to three spaces, and the
    # opening # sequence may be followed by spaces or tabs.
    hashes, title = heading.split(" ", 1)
    if re.search(rf"(?m)^ {{0,3}}{re.escape(hashes)}[ \t]+{re.escape(title)}(?:\s|$)", text):
        return True
    if len(hashes) != 2:
        return False
    pattern = re.compile(rf"{re.escape(title)}(?:\s|$)")
    return any(pattern.match(candidate) for candidate in setext_h2_titles(text))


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
        if not re.search(r"(?m)^ {0,3}##[ \t]+R-", rules) and not any(
            re.match(r"R-", title) for title in setext_h2_titles(rules)
        ):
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
