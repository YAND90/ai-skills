"""Minimal-import hot-path primitives shared by SessionStart and offline CLI."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time

SCHEMA_VERSION = 1
SCANNER_VERSION = "1.0.0"

DEFAULT_INJECT_GLOBAL_BYTES = 4096
DEFAULT_INJECT_PROJECT_BYTES = 6144
MIN_INJECT_PART_BYTES = 1024
MIN_INJECT_TOTAL_BYTES = 8192
MAX_INJECT_TOTAL_BYTES = 12288
DEFAULT_QUIET_WINDOW_MINUTES = 15
DEFAULT_MAX_SESSION_PACKET_BYTES = 20480
DEFAULT_MAX_RUN_PACKET_BYTES = 102400
DEFAULT_MISSED_RUN_NOTICE_HOURS = 24
MAX_ROOTS = 3
GLOBAL_PROJECT_ID = "_global"

DEFAULT_CONFIG = {
    "schemaVersion": SCHEMA_VERSION,
    "memoryDir": "",
    "storageMode": "local",
    "remoteName": "origin",
    "allowNonGithubRemote": False,
    "injectGlobalBytes": DEFAULT_INJECT_GLOBAL_BYTES,
    "injectProjectBytes": DEFAULT_INJECT_PROJECT_BYTES,
    "quietWindowMinutes": DEFAULT_QUIET_WINDOW_MINUTES,
    "maxSessionPacketBytes": DEFAULT_MAX_SESSION_PACKET_BYTES,
    "maxRunPacketBytes": DEFAULT_MAX_RUN_PACKET_BYTES,
    "missedRunNoticeHours": DEFAULT_MISSED_RUN_NOTICE_HOURS,
    "excludedProjects": [],
}

WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_SAFE_CONV_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_DAYS_IN_MONTH = (0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_OPEN_REF = "<portable_memory_reference"
_CLOSE_REF = "</portable_memory_reference"


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def parse_utc_iso(ts_str: str) -> float | None:
    """Parse ISO-8601 timestamp into UTC epoch seconds without importing datetime."""
    if not isinstance(ts_str, str):
        return None
    s = ts_str.strip()
    if len(s) < 20 or s[4] != "-" or s[7] != "-" or s[10] not in ("T", "t", " ") or s[13] != ":" or s[16] != ":":
        return None
    try:
        year = int(s[0:4])
        month = int(s[5:7])
        day = int(s[8:10])
        hour = int(s[11:13])
        minute = int(s[14:16])
        second = int(s[17:19])
    except ValueError:
        return None
    if not (1 <= month <= 12 and 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    max_day = _DAYS_IN_MONTH[month] + (1 if month == 2 and _is_leap(year) else 0)
    if not (1 <= day <= max_day):
        return None

    rest = s[19:]
    frac = 0.0
    if rest.startswith("."):
        idx = 1
        while idx < len(rest) and rest[idx].isdigit():
            idx += 1
        if idx == 1:
            return None
        frac = float("0." + rest[1:idx])
        rest = rest[idx:]

    tz_offset = 0
    if rest in ("Z", "z"):
        tz_offset = 0
    elif len(rest) == 6 and rest[0] in ("+", "-") and rest[3] == ":":
        try:
            oh = int(rest[1:3])
            om = int(rest[4:6])
        except ValueError:
            return None
        if not (0 <= oh <= 23 and 0 <= om <= 59):
            return None
        sign = 1 if rest[0] == "+" else -1
        tz_offset = sign * (oh * 3600 + om * 60)
    else:
        return None

    y = year - (1 if month <= 2 else 0)
    era = y // 400 if y >= 0 else (y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (month + (9 if month <= 2 else -3)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    days = era * 146097 + doe - 719468
    return float(days * 86400 + hour * 3600 + minute * 60 + second - tz_offset) + frac


def format_utc_iso(ts: float | None = None) -> str:
    """Format epoch seconds as UTC ISO-8601 Z timestamp."""
    tm = time.gmtime(ts if ts is not None else time.time())
    return f"{tm.tm_year:04d}-{tm.tm_mon:02d}-{tm.tm_mday:02d}T{tm.tm_hour:02d}:{tm.tm_min:02d}:{tm.tm_sec:02d}Z"


def resolve_config_path() -> tuple[str, str]:
    """Resolve config.json path and its parent directory (state/config plane)."""
    raw = os.environ.get("PORTABLE_MEMORY_CONFIG", "").strip()
    if raw:
        cfg_path = os.path.realpath(os.path.expanduser(raw))
    else:
        home = os.path.realpath(os.path.expanduser("~"))
        cfg_path = os.path.join(home, ".config", "portable-memory", "config.json")
    return cfg_path, os.path.dirname(cfg_path)


def load_json_dict(path: str) -> dict | None:
    """Load a JSON object cleanly, returning None on missing/invalid/non-dict."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def load_config(config_path: str) -> dict | None:
    """Load config.json, filling default scalar keys while preserving explicit values."""
    raw = load_json_dict(config_path)
    if raw is None:
        return None
    merged = dict(DEFAULT_CONFIG)
    merged.update(raw)
    return merged


def clamp_inject_budgets(cfg: dict) -> tuple[int, int]:
    """Fail-open budget normalization used by SessionStart."""
    raw_g = cfg.get("injectGlobalBytes")
    raw_p = cfg.get("injectProjectBytes")
    if (
        isinstance(raw_g, bool)
        or isinstance(raw_p, bool)
        or not isinstance(raw_g, int)
        or not isinstance(raw_p, int)
    ):
        return DEFAULT_INJECT_GLOBAL_BYTES, DEFAULT_INJECT_PROJECT_BYTES
    g = max(MIN_INJECT_PART_BYTES, min(raw_g, MAX_INJECT_TOTAL_BYTES - MIN_INJECT_PART_BYTES))
    p = min(max(raw_p, max(MIN_INJECT_PART_BYTES, MIN_INJECT_TOTAL_BYTES - g)), MAX_INJECT_TOTAL_BYTES - g)
    return g, p


def validate_inject_budgets_strict(raw_g: object, raw_p: object) -> tuple[bool, str | None]:
    """Strict budget validation used by pm_cli.py setup/config checks."""
    if (
        isinstance(raw_g, bool)
        or isinstance(raw_p, bool)
        or not isinstance(raw_g, int)
        or not isinstance(raw_p, int)
    ):
        return False, "injectGlobalBytes and injectProjectBytes must be integers."
    if raw_g < MIN_INJECT_PART_BYTES or raw_p < MIN_INJECT_PART_BYTES:
        return False, f"injectGlobalBytes and injectProjectBytes must each be >= {MIN_INJECT_PART_BYTES}."
    total = raw_g + raw_p
    if total < MIN_INJECT_TOTAL_BYTES or total > MAX_INJECT_TOTAL_BYTES:
        return False, f"injectGlobalBytes + injectProjectBytes ({total}) must be in {MIN_INJECT_TOTAL_BYTES}..{MAX_INJECT_TOTAL_BYTES}."
    return True, None


def strip_windows_extended_prefix(path_str: str) -> str:
    """Strip \\\\?\\ or \\\\?\\UNC\\ prefixes from Windows paths (case-insensitive)."""
    low = path_str.lower()
    if low.startswith("\\\\?\\unc\\"):
        return "\\\\" + path_str[8:]
    if path_str.startswith("\\\\?\\"):
        return path_str[4:]
    return path_str


def canonicalize_fs_path(path_str: str) -> str:
    """Resolve symlinks and strip \\\\?\\ while keeping native casing for disk I/O."""
    expanded = os.path.expanduser(path_str.strip())
    real = os.path.realpath(expanded)
    return strip_windows_extended_prefix(real)


def _is_fs_root_norm(norm: str) -> bool:
    if not norm or norm == "/":
        return True
    if len(norm) == 3 and norm[1:] == ":/" and norm[0].isalpha():
        return True
    if len(norm) == 2 and norm[1] == ":" and norm[0].isalpha():
        return True
    if norm.startswith("//"):
        parts = [p for p in norm.split("/") if p]
        return len(parts) <= 2
    return False


def canonicalize_path(path_str: str) -> str:
    """Canonicalize a path to forward-slash normalized comparison key."""
    if not path_str or not path_str.strip():
        return ""
    norm = canonicalize_fs_path(path_str).replace("\\", "/")
    if norm.startswith("//"):
        # Preserve UNC leading // while trimming redundant trailing slash if past share root.
        parts = [p for p in norm.split("/") if p]
        norm = "//" + "/".join(parts)
    else:
        while len(norm) > 1 and norm.endswith("/"):
            if len(norm) == 3 and norm[1:] == ":/" and norm[0].isalpha():
                break
            norm = norm[:-1]
    if os.name == "nt":
        norm = norm.lower()
    return norm


def is_inside_dir(child_key: str, parent_key: str) -> bool:
    """Return True if child_key equals or sits underneath parent_key."""
    if not child_key or not parent_key:
        return False
    if child_key == parent_key:
        return True
    if parent_key == "/" or parent_key.endswith("/"):
        return child_key.startswith(parent_key)
    return child_key.startswith(parent_key + "/")


def is_rootless_cwd(cwd_str: str | None) -> bool:
    """Return True when empty workspacePaths + cwd represents a non-project global session."""
    if not isinstance(cwd_str, str) or not cwd_str.strip():
        return True
    fs_real = canonicalize_fs_path(cwd_str)
    if not os.path.isdir(fs_real):
        return True
    canon = canonicalize_path(cwd_str)
    if _is_fs_root_norm(canon):
        return True
    home_candidates = [os.path.expanduser("~")]
    for env_key in ("HOME", "USERPROFILE"):
        val = os.environ.get(env_key, "").strip()
        if val:
            home_candidates.append(val)
    for h in home_candidates:
        if h and canonicalize_path(h) == canon:
            return True
    return False


def normalize_slug_base(text: str, *, prefix_reserved: bool = True) -> str:
    """Normalize text to a <=57-char lowercase [a-z0-9-] project slug base."""
    out_chars: list[str] = []
    prev_dash = False
    for ch in text.lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            out_chars.append(ch)
            prev_dash = False
        else:
            if out_chars and not prev_dash:
                out_chars.append("-")
                prev_dash = True
    slug = "".join(out_chars).strip("-")
    if not slug:
        slug = "project"
    if prefix_reserved and slug in WINDOWS_RESERVED_NAMES:
        slug = "p-" + slug
    slug = slug[:57].rstrip("-")
    return slug or "project"


def parse_git_remote_url(raw_url: str) -> tuple[str | None, str | None]:
    """Parse network Git remote URL into (remoteKey, stateless projectId)."""
    if not isinstance(raw_url, str):
        return None, None
    raw = raw_url.strip()
    if not raw:
        return None, None

    # Local/bare filesystem or file:// remotes return (None, None) for Step 5 fallback.
    low = raw.lower()
    if (
        low.startswith(("file://", "/", "./", "../", "~", "\\\\"))
        or (len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":" and (len(raw) == 2 or raw[2] in ("/", "\\")))
    ):
        return None, None

    authority = ""
    path_part = ""
    if "://" in raw:
        scheme, rest = raw.split("://", 1)
        if scheme.lower() == "file" or "/" not in rest:
            return None, None
        authority, path_part = rest.split("/", 1)
    elif ":" in raw:
        left, right = raw.split(":", 1)
        if not left or "/" in left:
            return None, None
        authority, path_part = left, right
    else:
        return None, None

    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    if authority.startswith("[") and "]" in authority:
        authority = authority[: authority.index("]") + 1]
    elif ":" in authority:
        authority = authority.split(":", 1)[0]
    host = authority.strip().lower()
    if not host:
        return None, None

    path_clean = path_part.replace("\\", "/").strip("/")
    while "//" in path_clean:
        path_clean = path_clean.replace("//", "/")
    path_low = path_clean.lower()
    if path_low.endswith(".git"):
        path_low = path_low[:-4].rstrip("/")
    if not path_low:
        return None, None

    remote_key = f"{host}/{path_low}"
    segs = [s for s in path_low.split("/") if s]
    base_src = "-".join(segs[-2:]) if segs else "project"
    base = normalize_slug_base(base_src, prefix_reserved=True)
    h6 = hashlib.sha256(remote_key.encode("utf-8")).hexdigest()[:6]
    return remote_key, f"{base}-{h6}"


def find_git_common_dir(start_dir: str) -> str | None:
    """Walk ancestors for .git (directory or worktree pointer file) in-process."""
    cur = canonicalize_fs_path(start_dir)
    if not os.path.isdir(cur):
        return None

    for _ in range(128):
        dotgit = os.path.join(cur, ".git")
        if os.path.isdir(dotgit):
            commondir_file = os.path.join(dotgit, "commondir")
            if os.path.isfile(commondir_file):
                try:
                    with open(commondir_file, "r", encoding="utf-8", errors="replace") as f:
                        rel = f.read().strip()
                    if rel:
                        joined = rel if os.path.isabs(rel) else os.path.join(dotgit, rel)
                        return canonicalize_fs_path(joined)
                except OSError:
                    pass
            return canonicalize_fs_path(dotgit)
        if os.path.isfile(dotgit):
            try:
                with open(dotgit, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.read().splitlines()
            except OSError:
                return None
            gitdir_raw = None
            for line in lines:
                stripped = line.strip()
                if stripped.lower().startswith("gitdir:"):
                    gitdir_raw = stripped[7:].strip()
                    break
            if not gitdir_raw:
                return None
            gitdir = canonicalize_fs_path(
                gitdir_raw if os.path.isabs(gitdir_raw) else os.path.join(cur, gitdir_raw)
            )
            if not os.path.isdir(gitdir):
                return None
            commondir_file = os.path.join(gitdir, "commondir")
            if os.path.isfile(commondir_file):
                try:
                    with open(commondir_file, "r", encoding="utf-8", errors="replace") as f:
                        rel = f.read().strip()
                    if rel:
                        joined = rel if os.path.isabs(rel) else os.path.join(gitdir, rel)
                        return canonicalize_fs_path(joined)
                except OSError:
                    pass
            return gitdir
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        cur = parent
    return None


def read_origin_remote_url(commondir: str) -> str | None:
    """Read [remote \"origin\"] url from <commondir>/config without configparser."""
    cfg_file = os.path.join(commondir, "config")
    try:
        with open(cfg_file, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    in_origin = False
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith(("#", ";")):
            continue
        if s.startswith("[") and s.endswith("]"):
            sec = s[1:-1].strip()
            in_origin = sec == 'remote "origin"' or sec == "remote 'origin'"
            continue
        if in_origin and "=" in s:
            key, val = s.split("=", 1)
            if key.strip().lower() == "url":
                return val.strip()
    return None


def resolve_project_id(
    root_path: str,
    host_bindings: dict[str, str],
    portable_projects: dict[str, dict],
    memory_dir: str | None,
) -> tuple[str, str, str | None]:
    """Resolve (projectId, tier, remoteKey) for a root directory without spawning git.exe."""
    commondir = find_git_common_dir(root_path)
    if commondir is not None:
        origin_url = read_origin_remote_url(commondir)
        remote_key, remote_pid = parse_git_remote_url(origin_url or "")
        if remote_pid is not None:
            return remote_pid, "synced", remote_key

        clean_common = commondir.rstrip("/\\")
        base_common = os.path.basename(clean_common)
        if base_common.lower() == ".git":
            raw_name = os.path.basename(os.path.dirname(clean_common))
        elif base_common.lower().endswith(".git") and len(base_common) > 4:
            raw_name = base_common[:-4]
        else:
            raw_name = base_common
        base = normalize_slug_base(raw_name, prefix_reserved=True)
        canon_common = canonicalize_path(commondir)
        h6 = hashlib.sha256(canon_common.encode("utf-8")).hexdigest()[:6]
        return f"{base}-{h6}", "synced", None

    canon_root = canonicalize_path(root_path)
    pid = host_bindings.get(canon_root)
    if not pid:
        raw_name = os.path.basename(canon_root.rstrip("/"))
        base = normalize_slug_base(raw_name, prefix_reserved=True)
        h6 = hashlib.sha256(canon_root.encode("utf-8")).hexdigest()[:6]
        pid = f"{base}-{h6}"

    meta = portable_projects.get(pid)
    if isinstance(meta, dict) and meta.get("tier") in ("synced", "local-only"):
        return pid, meta["tier"], meta.get("remoteKey")
    if memory_dir and os.path.isdir(os.path.join(memory_dir, "projects", pid)):
        return pid, "synced", None
    return pid, "local-only", None


def is_valid_project_id_slug(pid: str) -> bool:
    """Validate <project-id> without regex: 1-64 lowercase [a-z0-9-] non-reserved slug != _global."""
    if not isinstance(pid, str) or not (1 <= len(pid) <= 64):
        return False
    if pid in WINDOWS_RESERVED_NAMES or pid in ("memory", "index-archive", GLOBAL_PROJECT_ID):
        return False
    if pid[0] == "-" or pid[-1] == "-" or "--" in pid:
        return False
    return all(("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "-" for ch in pid)


def normalize_host_bindings(raw_bindings: dict | None) -> dict[str, str]:
    """Normalize host_projects.json bindings keys and ignore invalid projectId values."""
    out: dict[str, str] = {}
    if not isinstance(raw_bindings, dict):
        return out
    for raw_path, pid in raw_bindings.items():
        if isinstance(raw_path, str) and isinstance(pid, str):
            clean_pid = pid.strip()
            if not is_valid_project_id_slug(clean_pid):
                continue
            ckey = canonicalize_path(raw_path)
            if ckey:
                out[ckey] = clean_pid
    return out


def resolve_session_roots(
    cwd: str | None,
    workspace_paths: list[str] | None,
    cfg: dict,
    host_bindings: dict[str, str],
    portable_projects: dict[str, dict],
) -> tuple[str, list[dict]]:
    """Resolve session roots enforcing recursion guard, deduplication, and excludedProjects."""
    if os.environ.get("PORTABLE_MEMORY_SKIP_HOOK", "").strip() == "1":
        return "skip_env", []

    raw_mem_dir = str(cfg.get("memoryDir") or "").strip()
    if not raw_mem_dir:
        return "skip_unconfigured", []
    mem_dir_fs = canonicalize_fs_path(raw_mem_dir)
    mem_dir_key = canonicalize_path(raw_mem_dir)

    ws_list = [p for p in (workspace_paths or []) if isinstance(p, str) and p.strip()]
    cwd_clean = cwd.strip() if isinstance(cwd, str) else ""

    # Step 2: check recursion inside <memoryDir> on raw cwd & all workspacePaths before collapsing.
    if cwd_clean:
        cwd_key = canonicalize_path(cwd_clean)
        if is_inside_dir(cwd_key, mem_dir_key):
            return "skip_recursion", []
    else:
        cwd_key = ""

    for wp in ws_list:
        if is_inside_dir(canonicalize_path(wp), mem_dir_key):
            return "skip_recursion", []

    if not ws_list:
        if is_rootless_cwd(cwd_clean):
            return "ok", []
        candidate_roots = [cwd_clean]
    else:
        candidate_roots = list(ws_list)

    # Order optional cwd-matching root first before deduplicating.
    ordered_roots = list(candidate_roots)
    cwd_match_idx: int | None = None
    if cwd_key:
        for idx, r in enumerate(ordered_roots):
            rk = canonicalize_path(r)
            if is_inside_dir(cwd_key, rk) or is_inside_dir(rk, cwd_key):
                cwd_match_idx = idx
                break
        if cwd_match_idx is not None and cwd_match_idx > 0:
            chosen = ordered_roots.pop(cwd_match_idx)
            ordered_roots.insert(0, chosen)

    excluded = {str(x).strip() for x in (cfg.get("excludedProjects") or []) if isinstance(x, str) and x.strip()}
    norm_bindings = normalize_host_bindings(host_bindings)

    deduped: list[dict] = []
    seen_pids: set[str] = set()
    primary_cwd_pid: str | None = None
    for idx, root in enumerate(ordered_roots):
        pid, tier, rkey = resolve_project_id(root, norm_bindings, portable_projects, mem_dir_fs)
        if idx == 0 and (not ws_list or cwd_match_idx is not None):
            primary_cwd_pid = pid
        if pid in seen_pids:
            continue
        seen_pids.add(pid)
        deduped.append(
            {
                "projectId": pid,
                "tier": tier,
                "remoteKey": rkey,
                "rootPath": canonicalize_fs_path(root),
                "canonicalPath": canonicalize_path(root),
            }
        )

    if primary_cwd_pid and primary_cwd_pid in excluded:
        return "skip_excluded", []

    if deduped:
        kept = [item for item in deduped if item["projectId"] not in excluded]
        if not kept:
            return "skip_excluded", []
        return "ok", kept[:MAX_ROOTS]
    return "ok", []


def sanitize_conv_id(conv_id: str) -> str:
    """Return safe filename stem for conversationId avoiding traversal and Windows reserved names."""
    if (
        isinstance(conv_id, str)
        and 1 <= len(conv_id) <= 128
        and all(ch in _SAFE_CONV_CHARS for ch in conv_id)
        and conv_id.lower() not in WINDOWS_RESERVED_NAMES
    ):
        return conv_id
    raw = conv_id if isinstance(conv_id, str) else str(conv_id)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:32]


def atomic_write_text(path: str, content: str, encoding: str = "utf-8") -> None:
    """Atomically write LF UTF-8 text via temp file + os.replace with PermissionError retry."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{int(time.time() * 1000000)}.tmp"
    try:
        with open(tmp_path, "w", encoding=encoding, newline="\n") as f:
            f.write(content)
            f.flush()
        last_exc: PermissionError | None = None
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError as exc:
                last_exc = exc
                if attempt < 4:
                    time.sleep(0.01 * (attempt + 1))
        if last_exc is not None:
            raise last_exc
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def atomic_write_json(path: str, payload: dict) -> None:
    """Atomically write compact indented UTF-8 LF JSON."""
    atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _escape_ci_prefix(text: str, prefix: str) -> str:
    low = text.lower()
    plen = len(prefix)
    pos = low.find(prefix)
    if pos == -1:
        return text
    parts: list[str] = []
    cur = 0
    while pos != -1:
        parts.append(text[cur:pos])
        parts.append("&lt;" + text[pos + 1 : pos + plen])
        cur = pos + plen
        pos = low.find(prefix, cur)
    parts.append(text[cur:])
    return "".join(parts)


def escape_memory_delimiters(text: str) -> str:
    """Case-insensitively escape <portable_memory_reference and </portable_memory_reference."""
    return _escape_ci_prefix(_escape_ci_prefix(text, _CLOSE_REF), _OPEN_REF)


def truncate_utf8_markdown(
    text: str,
    max_bytes: int,
    marker: str = "\n<!-- truncated: see MEMORY.md -->\n",
) -> str:
    """Truncate UTF-8 Markdown to <= max_bytes cleanly on a line boundary when possible."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    if max_bytes <= 0:
        return ""
    marker_bytes = marker.encode("utf-8")
    if max_bytes <= len(marker_bytes):
        return marker_bytes[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(marker_bytes)
    prefix = raw[:budget].decode("utf-8", errors="ignore")
    nl = prefix.rfind("\n")
    if nl > 0:
        prefix = prefix[:nl]
    return prefix + marker


def reconfigure_stdio_utf8() -> None:
    """Configure stdin/stdout/stderr for UTF-8 without failing under legacy Windows codepages."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfig = getattr(stream, "reconfigure", None)
        if callable(reconfig):
            try:
                reconfig(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
