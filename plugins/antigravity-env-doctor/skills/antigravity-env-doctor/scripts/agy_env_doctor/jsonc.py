"""Spec-compliant JSONC parser (comments + trailing commas, newline/column-preserving)."""

from __future__ import annotations

import json
from typing import Any


def strip_jsonc(text: str) -> str:
    """Strip // line comments, non-nested /* */ block comments, and trailing commas.

    Preserves line breaks and replaces single-line block comment characters with
    spaces so token boundaries and json.JSONDecodeError line/column numbers stay exact.
    Raises json.JSONDecodeError on unterminated block comments.
    """
    if text.startswith("\ufeff"):
        text = text[1:]

    # Pass 1: strip comments while preserving string literals, newlines, and token boundaries.
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escaped = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                i += 2
                while i < n and text[i] not in ("\n", "\r"):
                    i += 1
                continue
            if nxt == "*":
                start = i
                out.append("  ")
                i += 2
                closed = False
                while i < n:
                    if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                        out.append("  ")
                        i += 2
                        closed = True
                        break
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
                if not closed:
                    raise json.JSONDecodeError("Unterminated block comment", text, start)
                continue

        out.append(ch)
        i += 1

    no_comments = "".join(out)

    # Pass 2: remove trailing commas before '}' or ']' outside string literals,
    # ONLY when a valid value preceded the comma (rejecting lone '[,]' / '{,}').
    final: list[str] = []
    j = 0
    m = len(no_comments)
    in_string = False
    escaped = False
    last_non_ws = ""

    while j < m:
        ch = no_comments[j]
        if in_string:
            final.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
                last_non_ws = '"'
            j += 1
            continue

        if ch == '"':
            in_string = True
            final.append(ch)
            j += 1
            continue

        if ch == ",":
            k = j + 1
            while k < m and no_comments[k] in (" ", "\t", "\r", "\n"):
                k += 1
            if k < m and no_comments[k] in ("}", "]") and last_non_ws not in ("", "{", "[", ","):
                # Replace trailing comma with space so column offsets remain exact.
                final.append(" ")
                j += 1
                continue

        final.append(ch)
        if ch not in (" ", "\t", "\r", "\n"):
            last_non_ws = ch
        j += 1

    return "".join(final)


def loads_jsonc(text: str) -> Any:
    """Parse JSONC text into Python objects using stdlib json."""
    cleaned = strip_jsonc(text)
    return json.loads(cleaned)
