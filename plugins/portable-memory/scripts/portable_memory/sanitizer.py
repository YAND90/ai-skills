"""Deterministic pre/post-LLM secret, PII, and blocklist scanner (Section C)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any

from portable_memory._hotpath import atomic_write_text, format_utc_iso

MAX_QUARANTINE_BYTES = 524_288

_EXEMPT_REDACTED_RE = re.compile(r"<REDACTED:[A-Z0-9_-]+>")

_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_TOKEN_PREFIX_RE = re.compile(
    r"\b(?:"
    r"AIza[0-9A-Za-z_-]{12,}|"
    r"sk-[0-9A-Za-z_-]{13,}|"
    r"sk_live_[0-9A-Za-z]{8,}|"
    r"rk_live_[0-9A-Za-z]{8,}|"
    r"whsec_[0-9A-Za-z]{10,}|"
    r"ghp_[0-9A-Za-z]{12,}|"
    r"gho_[0-9A-Za-z]{12,}|"
    r"github_pat_[0-9A-Za-z_]{10,}|"
    r"xox[bpe]-[0-9A-Za-z-]{11,}|"
    r"xapp-[0-9A-Za-z-]{11,}|"
    r"AKIA[0-9A-Z]{12,}|"
    r"ya29\.[0-9A-Za-z_-]{11,}|"
    r"npm_[0-9A-Za-z]{12,}|"
    r"pypi-[0-9A-Za-z_-]{11,}|"
    r"hf_[0-9A-Za-z]{13,}"
    r")\b"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_KV_RE = re.compile(
    r"\b(?P<key>[A-Za-z0-9_-]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE_KEY|ACCESS_KEY|AUTH_KEY|CLIENT_SECRET)[A-Za-z0-9_-]*)"
    r"\s*(?<![=!<>])[:=](?!=)\s*"
    r"(?P<val>(?:\$\{[^}\r\n]+\}|%[^%\r\n]+%|<[^>\r\n]+>)(?=$|[\s,;'\"`}\]])"
    r"|\"[^\"\r\n]{8,}\"|'[^'\r\n]{8,}'|[^\s,;'\"`}\]]{8,})",
    re.IGNORECASE,
)
_PATH_LIKE_KEY_RE = re.compile(r"(?:_PATH|_FILE|_DIR|_LOCATION)$", re.IGNORECASE)
_PLACEHOLDER_VAL_RE = re.compile(
    r"^(?:\$\{[^}]+\}|\$[A-Za-z_][A-Za-z0-9_]*|%[^%]+%|<[^>]+>|YOUR_[A-Z0-9_]+|CHANGE_ME|REPLACE_ME|TODO|null|none|true|false)$",
    re.IGNORECASE,
)
_AUTH_HEADER_RE = re.compile(
    r"(?P<prefix>\bAuthorization\s*:\s*(?:Bearer|Basic)\s+)(?P<tok>[^\s\"'\r\n]+)",
    re.IGNORECASE,
)
_COOKIE_HEADER_RE = re.compile(
    r"(?P<prefix>\b(?:Set-)?Cookie\s*:\s*)(?P<val>[^\r\n]{8,})",
    re.IGNORECASE,
)
_CRED_URL_RE = re.compile(
    r"\b[a-z][a-z0-9+.-]{1,15}://(?P<creds>[^:\s/@\"'<>]+:[^@\s/\"'<>]+)@(?P<host>[^\s/\"'<>]+)"
)
_LUHN_CAND_RE = re.compile(r"(?<![0-9A-Za-z_])\d(?:[ -]?\d){12,18}(?![0-9A-Za-z_])")
_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_SEMVER_RE = re.compile(r"\b\d+\.\d+\.\d+\b")
_SSN_RE = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
_SSN_KW_RE = re.compile(r"\b(?:ssn|social[\s_-]*security(?:\s*number)?)\b", re.IGNORECASE)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}\b")
_KEYWORD_ID_KW_RE = re.compile(
    r"\b(?:passport|visa[\s_-]*no|tax[\s_-]*id|phone)\b|\btel:",
    re.IGNORECASE,
)
_KEYWORD_ID_IDENT_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])(?P<ident>\+?\d[\d() .-]{7,20}\d|[A-Za-z]{1,3}\d{5,12}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9])",
)
_RFC2606_DOMAINS = ("example.com", "example.org", "example.net")


@dataclass(frozen=True)
class SanitizeFinding:
    rule_id: str
    category: str
    redacted_preview: str
    line: int | None = None
    file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ruleId": self.rule_id,
            "category": self.category,
            "redactedPreview": self.redacted_preview,
        }
        if self.line is not None:
            out["line"] = self.line
        if self.file is not None:
            out["file"] = self.file
        return out


def load_blocklist(blocklist_path: str) -> list[str]:
    """Load non-comment lines with length >= 4 from pii_blocklist.txt."""
    if not blocklist_path or not os.path.isfile(blocklist_path):
        return []
    terms: list[str] = []
    try:
        with open(blocklist_path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                s = raw.strip()
                if not s or s.startswith("#") or len(s) < 4:
                    continue
                terms.append(s)
    except OSError:
        return []
    return terms


def _subtract_ranges(start: int, end: int, exempt_ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Return [start, end) slices NOT overlapping any existing <REDACTED:...> exempt range."""
    slices: list[tuple[int, int]] = [(start, end)]
    for r_start, r_end in exempt_ranges:
        next_slices: list[tuple[int, int]] = []
        for s, e in slices:
            if r_end <= s or r_start >= e:
                next_slices.append((s, e))
                continue
            if s < r_start:
                next_slices.append((s, r_start))
            if r_end < e:
                next_slices.append((r_end, e))
        slices = next_slices
    return [(s, e) for s, e in slices if s < e]


def _passes_luhn(digits: str) -> bool:
    total = 0
    alt = False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _is_monotonic_digits(digits: str) -> bool:
    if len(set(digits)) == 1:
        return True
    diffs = {(ord(digits[i + 1]) - ord(digits[i])) % 10 for i in range(len(digits) - 1)}
    return diffs <= {1} or diffs <= {9}


def _iban_mod97(compact: str) -> bool:
    rearranged = compact[4:] + compact[:4]
    num_str = "".join(str(ord(ch) - 55) if "A" <= ch <= "Z" else ch for ch in rearranged)
    rem = 0
    for ch in num_str:
        rem = (rem * 10 + (ord(ch) - 48)) % 97
    return rem == 1


def sanitize_text(
    text: str,
    blocklist: list[str] | None = None,
    *,
    file_label: str | None = None,
) -> tuple[str, list[SanitizeFinding]]:
    """Redact matched secrets/PII/blocklist spans to <REDACTED:RULE_ID> and return findings."""
    if not text:
        return text, []

    exempt_ranges = [(m.start(), m.end()) for m in _EXEMPT_REDACTED_RE.finditer(text)]
    uuid_ranges = [(m.start(), m.end()) for m in _UUID_RE.finditer(text)]
    date_ranges = [(m.start(), m.end()) for m in _ISO_DATE_RE.finditer(text)]
    semver_ranges = [(m.start(), m.end()) for m in _SEMVER_RE.finditer(text)]

    matches: list[tuple[int, int, str, str]] = []

    def _add(start: int, end: int, rule_id: str, category: str) -> None:
        for seg_s, seg_e in _subtract_ranges(start, end, exempt_ranges):
            matches.append((seg_s, seg_e, rule_id, category))

    def _overlaps(s: int, e: int, ranges: list[tuple[int, int]]) -> bool:
        for rs, re_ in ranges:
            if s < re_ and e > rs:
                return True
        return False

    for m in _PEM_RE.finditer(text):
        _add(m.start(), m.end(), "SEC-PEM-BLOCK", "secret")

    for m in _TOKEN_PREFIX_RE.finditer(text):
        tok = m.group(0)
        if len(tok) >= 16 and "EXAMPLE" not in tok.upper() and "XXXX" not in tok.upper():
            _add(m.start(), m.end(), "SEC-TOKEN-PREFIX", "secret")

    for m in _JWT_RE.finditer(text):
        tok = m.group(0)
        if len(tok) >= 30 and "..." not in tok:
            _add(m.start(), m.end(), "SEC-JWT", "secret")

    for m in _AUTH_HEADER_RE.finditer(text):
        tok = m.group("tok")
        if not _PLACEHOLDER_VAL_RE.match(tok) and not _EXEMPT_REDACTED_RE.fullmatch(tok):
            _add(m.start("tok"), m.end("tok"), "SEC-AUTH-HEADER", "secret")

    for m in _COOKIE_HEADER_RE.finditer(text):
        val = m.group("val").strip()
        if "=" in val and not _PLACEHOLDER_VAL_RE.match(val) and not _EXEMPT_REDACTED_RE.fullmatch(val):
            _add(m.start("val"), m.end("val"), "SEC-AUTH-HEADER", "secret")

    for m in _CRED_URL_RE.finditer(text):
        raw_host = m.group("host")
        if raw_host.startswith("[") and "]" in raw_host:
            host_base = raw_host[: raw_host.index("]") + 1].lower()
        else:
            host_base = raw_host.split(":", 1)[0].lower()
        if host_base not in ("localhost", "127.0.0.1", "[::1]"):
            _add(m.start("creds"), m.end("creds"), "SEC-AUTH-HEADER", "secret")

    for m in _KV_RE.finditer(text):
        key_name = m.group("key")
        if _PATH_LIKE_KEY_RE.search(key_name):
            continue
        raw_val = m.group("val")
        unquoted = raw_val[1:-1] if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in ('"', "'") else raw_val
        if len(unquoted) < 8:
            continue
        if unquoted.startswith(("./", "../", "~/", "~\\", "http://", "https://")):
            continue
        if _PLACEHOLDER_VAL_RE.match(unquoted) or _EXEMPT_REDACTED_RE.fullmatch(unquoted):
            continue
        _add(m.start("val"), m.end("val"), "SEC-KV-ASSIGNMENT", "secret")

    for m in _LUHN_CAND_RE.finditer(text):
        s, e = m.start(), m.end()
        if _overlaps(s, e, uuid_ranges) or _overlaps(s, e, date_ranges) or _overlaps(s, e, semver_ranges):
            continue
        digits = "".join(ch for ch in m.group(0) if ch.isdigit())
        if not (13 <= len(digits) <= 19) or _is_monotonic_digits(digits):
            continue
        if _passes_luhn(digits):
            _add(s, e, "PII-LUHN-CARD", "pii")

    for m in _SSN_RE.finditer(text):
        win_start = max(0, m.start() - 48)
        win_end = min(len(text), m.end() + 48)
        if _SSN_KW_RE.search(text[win_start:win_end]):
            _add(m.start(), m.end(), "PII-US-SSN", "pii")

    for m in _IBAN_RE.finditer(text):
        compact = m.group(0).replace(" ", "")
        if 15 <= len(compact) <= 34 and _iban_mod97(compact):
            _add(m.start(), m.end(), "PII-IBAN", "pii")

    for kw_m in _KEYWORD_ID_KW_RE.finditer(text):
        tail_start = kw_m.end()
        tail_raw = text[tail_start : min(len(text), tail_start + 48)]
        win_m = re.match(r"[^\r\n]*?(?=\r|\n|\.(?:\s|$)|$)", tail_raw)
        win_text = win_m.group(0) if win_m else ""
        for m in _KEYWORD_ID_IDENT_RE.finditer(win_text):
            s_i = tail_start + m.start("ident")
            e_i = tail_start + m.end("ident")
            if _overlaps(s_i, e_i, date_ranges) or _overlaps(s_i, e_i, semver_ranges):
                continue
            ident = m.group("ident").strip()
            low_ident = ident.lower()
            if any(low_ident == dom or low_ident.endswith(("@" + dom, "." + dom)) for dom in _RFC2606_DOMAINS):
                continue
            if _EXEMPT_REDACTED_RE.fullmatch(ident):
                continue
            if any(ch.isdigit() for ch in ident) or "@" in ident:
                _add(s_i, e_i, "PII-KEYWORD-ID", "pii")

    for term in blocklist or ():
        clean = term.strip()
        if len(clean) < 4:
            continue
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(clean)}(?![A-Za-z0-9])", re.IGNORECASE)
        for m in pat.finditer(text):
            _add(m.start(), m.end(), "BLK-EXACT", "blocklist")
        if not any(ch.isalpha() for ch in clean):
            digits_only = "".join(ch for ch in clean if ch.isdigit())
            if len(digits_only) >= 4:
                d_pat = re.compile(r"(?<!\d)" + r"[\s.-]*".join(re.escape(d) for d in digits_only) + r"(?!\d)")
                for m in d_pat.finditer(text):
                    _add(m.start(), m.end(), "BLK-EXACT", "blocklist")

    if not matches:
        return text, []

    # Resolve overlaps keeping earliest start, then longest span.
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    accepted: list[tuple[int, int, str, str]] = []
    last_end = -1
    for s, e, rule_id, category in matches:
        if s < last_end:
            continue
        accepted.append((s, e, rule_id, category))
        last_end = e

    out_parts: list[str] = []
    findings: list[SanitizeFinding] = []
    cursor = 0
    for s, e, rule_id, category in accepted:
        out_parts.append(text[cursor:s])
        replacement = f"<REDACTED:{rule_id}>"
        out_parts.append(replacement)
        line_no = text.count("\n", 0, s) + 1
        findings.append(
            SanitizeFinding(
                rule_id=rule_id,
                category=category,
                redacted_preview=replacement,
                line=line_no,
                file=file_label,
            )
        )
        cursor = e
    out_parts.append(text[cursor:])
    return "".join(out_parts), findings


def scan_text(
    text: str,
    blocklist: list[str] | None = None,
    *,
    file_label: str | None = None,
) -> list[SanitizeFinding]:
    """Return findings without mutating callers."""
    _, findings = sanitize_text(text, blocklist=blocklist, file_label=file_label)
    return findings


def scan_bytes(
    data: bytes,
    blocklist: list[str] | None = None,
    *,
    file_label: str | None = None,
) -> list[SanitizeFinding]:
    """Decode UTF-8 tolerantly and scan text blobs (skips obvious NUL binaries)."""
    if b"\x00" in data[:4096]:
        return []
    return scan_text(data.decode("utf-8", errors="replace"), blocklist=blocklist, file_label=file_label)


def scan_path(target_path: str, blocklist: list[str] | None = None) -> list[SanitizeFinding]:
    """Scan a file or directory recursively (skipping .git/) without printing raw secret text."""
    findings: list[SanitizeFinding] = []
    abs_target = os.path.abspath(target_path)
    if os.path.isfile(abs_target):
        try:
            with open(abs_target, "rb") as f:
                return scan_bytes(f.read(), blocklist=blocklist, file_label=os.path.basename(abs_target))
        except OSError:
            return []

    if os.path.isdir(abs_target):
        for root, dirs, files in os.walk(abs_target):
            dirs[:] = sorted(d for d in dirs if d != ".git")
            for fname in sorted(files):
                fpath = os.path.join(root, fname)
                rel = os.path.relpath(fpath, abs_target).replace("\\", "/")
                try:
                    with open(fpath, "rb") as f:
                        findings.extend(scan_bytes(f.read(), blocklist=blocklist, file_label=rel))
                except OSError:
                    continue
    return findings


def append_quarantine_entries(
    state_dir: str,
    entries: list[dict[str, Any]],
    *,
    now_iso: str | None = None,
    blocklist: list[str] | None = None,
) -> None:
    """Append redacted quarantine records to state/quarantine.md with zero secret echoes."""
    if not entries:
        return
    ts = now_iso or format_utc_iso()
    q_path = os.path.join(state_dir, "quarantine.md")
    try:
        if os.path.exists(q_path) and os.path.getsize(q_path) > MAX_QUARANTINE_BYTES:
            bak = f"{q_path}.1"
            if os.path.exists(bak):
                os.unlink(bak)
            os.replace(q_path, bak)
    except OSError:
        pass

    existing = ""
    if os.path.isfile(q_path):
        try:
            with open(q_path, "r", encoding="utf-8", errors="replace") as f:
                existing = f.read()
        except OSError:
            existing = ""
    if not existing:
        existing = "# Portable Memory Quarantine Log\n\n"

    def _clean_field(raw: Any, fallback: str) -> str:
        s = " ".join(str(raw if raw is not None else fallback).replace("\r", " ").replace("\n", " ").split()).strip()
        red, _ = sanitize_text(s or fallback, blocklist=blocklist)
        return red

    lines = []
    for item in entries:
        rule_id = _clean_field(item.get("ruleId"), "POLICY")
        op = _clean_field(item.get("operation"), "unknown")
        category = _clean_field(item.get("category"), "policy")
        raw_preview = str(item.get("redactedPreview") or "").strip()
        detail = raw_preview if _EXEMPT_REDACTED_RE.fullmatch(raw_preview) else f"<REDACTED:{rule_id}>"
        lines.append(f"- [{ts}] `{op}` — `{rule_id}` ({category}) {detail}")
    atomic_write_text(q_path, existing + "\n".join(lines) + "\n")
