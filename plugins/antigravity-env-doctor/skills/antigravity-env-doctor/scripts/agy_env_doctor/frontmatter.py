"""Minimal stdlib-only YAML frontmatter parser for SKILL.md and rule files.

Supports:
- UTF-8 BOM and CRLF/LF line endings
- Closing '---' or '...' only at column 0
- Single-line scalars (unquoted, single-quoted, double-quoted with single-pass escape decoding)
- Inline flow sequences ([a, b]) and booleans
- Block scalars (>, >-, >+, |, |-, |+) with visual-column indentation tracking
- Nested mappings (e.g. `metadata:`) and indented YAML sequences without allowing
  indented child keys to overwrite top-level fields
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_CLOSING_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*$")
_TOP_KEY_RE = re.compile(r"^([A-Za-z0-9_.-]+)[ \t]*:(?:[ \t]+(.*)|[ \t]*)$")
_BLOCK_SCALAR_RE = re.compile(r"^([>|])([+-]?\d?|\d?[+-]?)[ \t]*(?:#.*)?$")
_DOUBLE_ESCAPE_RE = re.compile(r'\\([\\/"ntr0abfv])')
_ESCAPE_MAP = {
    "\\": "\\",
    '"': '"',
    "/": "/",
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
}


@dataclass
class FrontmatterResult:
    has_frontmatter: bool
    data: dict[str, Any] = field(default_factory=dict)
    body: str = ""
    error: str | None = None


def _strip_inline_comment(value: str) -> str:
    """Strip unquoted `# comment` (at start of value or preceded by whitespace)."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(value):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#" and (idx == 0 or value[idx - 1] in (" ", "\t")):
                return value[:idx].rstrip()
    return value.rstrip()


def _is_whole_double_quoted(val: str) -> bool:
    if len(val) < 2 or val[0] != '"' or val[-1] != '"':
        return False
    escaped = False
    for idx in range(1, len(val) - 1):
        ch = val[idx]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return False
    return not escaped


def _is_whole_single_quoted(val: str) -> bool:
    if len(val) < 2 or val[0] != "'" or val[-1] != "'":
        return False
    idx = 1
    end = len(val) - 1
    while idx < end:
        if val[idx] == "'":
            if idx + 1 < end and val[idx + 1] == "'":
                idx += 2
                continue
            return False
        idx += 1
    return True


def _has_unclosed_quote(val: str, quote_char: str) -> bool:
    """Return True if a value starting with quote_char has its opening quote still open at EOL."""
    if not val or val[0] != quote_char:
        return False
    if quote_char == '"':
        escaped = False
        for ch in val[1:]:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                return False
        return True
    idx = 1
    n = len(val)
    while idx < n:
        if val[idx] == "'":
            if idx + 1 < n and val[idx + 1] == "'":
                idx += 2
                continue
            return False
        idx += 1
    return True


def _decode_double_quoted(inner: str) -> str:
    return _DOUBLE_ESCAPE_RE.sub(lambda m: _ESCAPE_MAP[m.group(1)], inner)


def _parse_scalar(raw: str) -> Any:
    val = _strip_inline_comment(raw.strip())
    if not val:
        return ""

    if _is_whole_double_quoted(val):
        return _decode_double_quoted(val[1:-1])
    if _is_whole_single_quoted(val):
        return val[1:-1].replace("''", "'")

    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        parts = _split_flow_items(inner)
        return [_parse_scalar(part) for part in parts]

    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    return val


def _split_flow_items(inner: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if in_double:
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
                buf.append(ch)
            elif ch == "'":
                in_single = True
                buf.append(ch)
            elif ch == ",":
                items.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
    if buf:
        items.append("".join(buf).strip())
    return items


def _leading_columns(line: str) -> int:
    count = 0
    for ch in line:
        if ch == " ":
            count += 1
        elif ch == "\t":
            count += 2
        else:
            break
    return count


def _strip_leading_columns(line: str, cols: int) -> str:
    """Strip exact visual indentation columns without chopping non-whitespace chars."""
    consumed = 0
    idx = 0
    n = len(line)
    while idx < n and consumed < cols:
        ch = line[idx]
        if ch == " ":
            consumed += 1
            idx += 1
        elif ch == "\t":
            consumed += 2
            idx += 1
        else:
            break
    # If a tab overshot the column count by 1, preserve the remaining 1 space.
    if consumed > cols:
        return (" " * (consumed - cols)) + line[idx:]
    return line[idx:]


def _parse_block_scalar(lines: list[str], start_idx: int, style: str, mod: str) -> tuple[str, int]:
    """Consume an indented block scalar starting at start_idx."""
    chomp = "clip"
    if "-" in mod:
        chomp = "strip"
    elif "+" in mod:
        chomp = "keep"

    explicit_indent: int | None = None
    digits = "".join(c for c in mod if c.isdigit())
    if digits:
        explicit_indent = int(digits)

    raw_lines: list[str] = []
    idx = start_idx
    detected_indent: int | None = explicit_indent

    while idx < len(lines):
        line = lines[idx]
        if line.strip() == "":
            raw_lines.append("")
            idx += 1
            continue
        indent = _leading_columns(line)
        if indent == 0:
            break
        if detected_indent is None:
            detected_indent = indent
        if indent < detected_indent:
            break
        raw_lines.append(_strip_leading_columns(line, detected_indent))
        idx += 1

    trailing_blanks = 0
    while raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
        trailing_blanks += 1

    if style == "|":
        text = "\n".join(raw_lines)
    else:
        chunks: list[str] = []
        i = 0
        while i < len(raw_lines):
            cur = raw_lines[i]
            if cur == "":
                chunks.append("\n")
                i += 1
                continue
            if i == 0:
                chunks.append(cur)
            else:
                prev = raw_lines[i - 1]
                if prev == "":
                    chunks.append(cur)
                elif cur.startswith((" ", "\t")) or prev.startswith((" ", "\t")):
                    chunks.append("\n" + cur)
                else:
                    chunks.append(" " + cur)
            i += 1
        text = "".join(chunks)

    if chomp == "keep":
        if raw_lines or trailing_blanks:
            text += "\n" * (trailing_blanks + (1 if raw_lines else 0))
    elif chomp == "clip":
        if raw_lines:
            text += "\n"

    return text, idx


def _consume_nested_block(lines: list[str], start_idx: int) -> tuple[Any, int]:
    """Consume an indented nested mapping or sequence under a top-level key."""
    idx = start_idx
    block_lines: list[str] = []
    while idx < len(lines):
        line = lines[idx]
        if line.strip() == "" or line.lstrip().startswith("#"):
            block_lines.append(line)
            idx += 1
            continue
        if _leading_columns(line) == 0:
            break
        block_lines.append(line)
        idx += 1

    non_empty = [ln for ln in block_lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not non_empty:
        return None, idx

    min_indent = min(_leading_columns(ln) for ln in non_empty)
    first_stripped = non_empty[0].lstrip()
    if first_stripped.startswith("- "):
        seq: list[Any] = []
        for ln in non_empty:
            if _leading_columns(ln) == min_indent and ln.lstrip().startswith("- "):
                seq.append(_parse_scalar(ln.lstrip()[2:]))
        return seq, idx

    mapping: dict[str, Any] = {}
    for ln in non_empty:
        if _leading_columns(ln) == min_indent:
            m = _TOP_KEY_RE.match(ln.lstrip())
            if m:
                k, v = m.group(1), m.group(2)
                mapping[k] = _parse_scalar(v) if v is not None else None
    return mapping, idx


def parse_frontmatter(text: str) -> FrontmatterResult:
    """Extract and parse leading YAML frontmatter from a Markdown document."""
    if text.startswith("\ufeff"):
        text = text[1:]
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    if not lines or not re.match(r"^---[ \t]*$", lines[0]):
        return FrontmatterResult(has_frontmatter=False, data={}, body=normalized, error=None)

    closing_idx: int | None = None
    for i in range(1, len(lines)):
        if _CLOSING_RE.match(lines[i]):
            closing_idx = i
            break

    if closing_idx is None:
        return FrontmatterResult(
            has_frontmatter=True,
            data={},
            body="",
            error="Unterminated YAML frontmatter (missing closing '---').",
        )

    fm_lines = lines[1:closing_idx]
    body = "\n".join(lines[closing_idx + 1 :])

    data: dict[str, Any] = {}
    idx = 0
    while idx < len(fm_lines):
        line = fm_lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue

        if _leading_columns(line) > 0:
            return FrontmatterResult(
                has_frontmatter=True,
                data=data,
                body=body,
                error=f"Unexpected indentation in YAML frontmatter line {idx + 2}: {line!r}",
            )

        match = _TOP_KEY_RE.match(line)
        if not match:
            return FrontmatterResult(
                has_frontmatter=True,
                data=data,
                body=body,
                error=f"Malformed YAML frontmatter line {idx + 2}: {line!r}",
            )

        key = match.group(1)
        val_raw = match.group(2)
        val_no_comment = _strip_inline_comment(val_raw.strip()) if val_raw is not None else ""

        if not val_no_comment:
            nested_val, idx = _consume_nested_block(fm_lines, idx + 1)
            data[key] = nested_val
            continue

        block_match = _BLOCK_SCALAR_RE.match(val_raw.strip()) if val_raw is not None else None
        if block_match:
            style, mod = block_match.group(1), block_match.group(2)
            scalar_text, idx = _parse_block_scalar(fm_lines, idx + 1, style, mod)
            data[key] = scalar_text
            continue

        # Multi-line single-quoted or double-quoted YAML scalar (may span blank lines)
        if val_raw is not None and val_raw.strip().startswith(("'", '"')):
            stripped_val = val_raw.strip()
            quote_char = stripped_val[0]
            checker = _is_whole_single_quoted if quote_char == "'" else _is_whole_double_quoted
            if _has_unclosed_quote(stripped_val, quote_char):
                q_parts = [stripped_val]
                next_idx = idx + 1
                closed = False
                while next_idx < len(fm_lines):
                    cont = fm_lines[next_idx]
                    next_idx += 1
                    q_parts.append(cont.strip() if cont.strip() else "")
                    candidate = "\n".join(q_parts)
                    cand_no_comment = _strip_inline_comment(candidate)
                    if checker(cand_no_comment):
                        data[key] = _parse_scalar(cand_no_comment)
                        closed = True
                        break
                if not closed:
                    return FrontmatterResult(
                        has_frontmatter=True,
                        data=data,
                        body=body,
                        error=f"Unterminated quoted scalar for `{key}` starting at line {idx + 2}.",
                    )
                idx = next_idx
                continue

        value_parts = [val_no_comment]
        next_idx = idx + 1
        is_quoted = _is_whole_double_quoted(val_no_comment) or _is_whole_single_quoted(val_no_comment)
        if not is_quoted and not val_no_comment.startswith("["):
            while next_idx < len(fm_lines):
                cont = fm_lines[next_idx]
                if cont.strip() == "" or _leading_columns(cont) == 0:
                    break
                if cont.lstrip().startswith("#"):
                    next_idx += 1
                    continue
                value_parts.append(_strip_inline_comment(cont.strip()))
                next_idx += 1

        combined = " ".join(p for p in value_parts if p)
        data[key] = _parse_scalar(combined)
        idx = next_idx

    return FrontmatterResult(has_frontmatter=True, data=data, body=body, error=None)
