"""Markdown, registry, backup, ACL, and state storage operations for portable-memory."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

from portable_memory._hotpath import (
    DEFAULT_INJECT_GLOBAL_BYTES,
    DEFAULT_INJECT_PROJECT_BYTES,
    GLOBAL_PROJECT_ID,
    SCHEMA_VERSION,
    WINDOWS_RESERVED_NAMES,
    atomic_write_json,
    atomic_write_text,
    format_utc_iso,
    load_json_dict,
    parse_utc_iso,
)

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_FORBIDDEN_SLUGS = frozenset({"memory", "index-archive"}) | WINDOWS_RESERVED_NAMES
_UNQUOTED_SPECIAL_RE = re.compile(r"^(?:true|false|null|~)$", re.IGNORECASE)
_RUN_ID_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6,}$")
MAX_MEMORY_LINES = 200
MAX_MEMORY_BYTES = 25_600
SHRINK_GUARD_MIN_BYTES = 512
MAX_CURSOR_HISTORY = 50
MAX_LOCAL_BACKUPS = 10


def validate_slug(slug: str) -> str | None:
    """Return error string if slug is invalid, else None."""
    if not isinstance(slug, str) or not (1 <= len(slug) <= 64):
        return "Slug must be 1-64 characters."
    if not SLUG_RE.match(slug):
        return f"Slug {slug!r} must match ^[a-z0-9]+(?:-[a-z0-9]+)*$."
    if slug in _FORBIDDEN_SLUGS:
        return f"Slug {slug!r} is reserved."
    return None


def validate_project_id(project_id: str) -> str | None:
    """Validate project directory identifier (slug syntax and never _global)."""
    if project_id == GLOBAL_PROJECT_ID:
        return f"Project ID {project_id!r} is reserved."
    return validate_slug(project_id)


def compute_synced_project_updated(
    memory_dir: str,
    project_id: str,
    topics_map: dict[str, dict[str, Any]],
    fallback_today: str,
) -> str:
    """Return latest topic updated date, falling back to project MEMORY.md frontmatter or today."""
    dates = [str(t.get("updated", "")) for t in topics_map.values() if t.get("updated")]
    if dates:
        return max(dates)
    mem_file = os.path.join(memory_dir, "projects", project_id, "MEMORY.md")
    if os.path.isfile(mem_file):
        try:
            with open(mem_file, "r", encoding="utf-8", errors="replace") as f:
                fm, _ = parse_markdown_frontmatter(f.read())
            fm_date = str(fm.get("updated", "")).strip()
            if fm_date:
                return fm_date
        except OSError:
            pass
    return fallback_today


def serialize_yaml_scalar(value: Any) -> str:
    """Serialize a frontmatter scalar or flat JSON list without PyYAML."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    s = "" if value is None else str(value)
    needs_quote = (
        s == ""
        or s[0] in ("[", "{", "'")
        or s.startswith("- ")
        or s[0] == " "
        or s[-1] == " "
        or any(ch in s for ch in (":", '"', "#", "\n", "\r"))
        or bool(_UNQUOTED_SPECIAL_RE.match(s))
    )
    if needs_quote:
        return json.dumps(s, ensure_ascii=False)
    return s


def _parse_yaml_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if val[0] in ('"', "[", "{"):
        try:
            return json.loads(val)
        except ValueError:
            return val
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1]
    if val == "true":
        return True
    if val == "false":
        return False
    if val in ("null", "~"):
        return None
    if val.isdigit():
        return int(val)
    return val


def parse_markdown_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse flat --- frontmatter lines and return (metadata, body)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text
    meta: dict[str, Any] = {}
    for line in lines[1:end_idx]:
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip()] = _parse_yaml_scalar(v)
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body


def format_frontmatter(meta: dict[str, Any]) -> str:
    """Format flat frontmatter dict as canonical YAML header."""
    out = ["---"]
    for k, v in meta.items():
        out.append(f"{k}: {serialize_yaml_scalar(v)}")
    out.append("---")
    return "\n".join(out)


def strip_duplicate_leading_h1(body_markdown: str, title: str) -> str:
    """Remove duplicate leading '# <Title>' header if already emitted by template."""
    lines = body_markdown.lstrip("\n").splitlines()
    expected = f"# {title.strip()}"
    if lines and lines[0].strip() == expected:
        lines = lines[1:]
        while lines and not lines[0].strip():
            lines.pop(0)
    return "\n".join(lines).strip()


def extract_topic_title_and_body(text: str, fallback_slug: str) -> tuple[dict[str, Any], str, str]:
    """Parse existing topic Markdown into (frontmatter_dict, title, body_without_h1)."""
    meta, body = parse_markdown_frontmatter(text)
    lines = body.splitlines()
    title = fallback_slug.replace("-", " ").title()
    for idx, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if s.startswith("# "):
            title = s[2:].strip() or title
            body = "\n".join(lines[idx + 1 :]).strip()
        break
    return meta, title, body


def render_topic_markdown(title: str, meta: dict[str, Any], body_markdown: str) -> str:
    """Render canonical UTF-8 LF topic Markdown file."""
    clean_title = " ".join(title.splitlines()).strip() or "Untitled Topic"
    clean_meta = {
        "schema_version": SCHEMA_VERSION,
        "scope": meta.get("scope", "project"),
        "updated": meta.get("updated", format_utc_iso()[:10]),
        "status": meta.get("status", "active"),
        "summary": " ".join(str(meta.get("summary", "")).splitlines()).strip(),
        "anchors": list(meta.get("anchors") or []),
    }
    clean_body = strip_duplicate_leading_h1(body_markdown, clean_title)
    parts = [format_frontmatter(clean_meta), "", f"# {clean_title}"]
    if clean_body:
        parts.extend(["", clean_body])
    return "\n".join(parts) + "\n"


def _format_topic_bullet(entry: dict[str, Any], prefix: str) -> str:
    slug = entry["slug"]
    title = entry.get("title") or slug
    summary = " ".join(str(entry.get("summary", "")).splitlines()).strip()
    updated = entry.get("updated", "")
    return f"- [{title}]({prefix}{slug}.md) — {summary} (updated {updated})"


def _format_project_bullet(entry: dict[str, Any], prefix: str) -> str:
    pid = entry["projectId"]
    updated = entry.get("updated", "")
    return f"- [{pid}]({prefix}{pid}/MEMORY.md) — Updated {updated}"


def _render_memory_doc(
    *,
    scope: str,
    title: str,
    updated: str,
    overflow_link: str,
    overflow_desc: str,
    topic_lines: list[str],
    project_lines: list[str] | None = None,
) -> str:
    fm = format_frontmatter(
        {
            "schema_version": SCHEMA_VERSION,
            "scope": scope,
            "updated": updated,
            "status": "active",
        }
    )
    lines = [
        fm,
        "",
        f"# {title}",
        "",
        "## Overflow Index",
        "",
        f"- [Index Archive]({overflow_link}) — {overflow_desc}",
        "",
        "## Active Topics",
        "",
    ]
    lines.extend(topic_lines or ["- _None._"])
    if project_lines is not None:
        lines.extend(["", "## Synced Projects", ""])
        lines.extend(project_lines or ["- _None._"])
    return "\n".join(lines) + "\n"


def _render_archive_doc(
    *,
    scope: str,
    updated: str,
    overflow_topics: list[dict[str, Any]],
    archived_topics: list[dict[str, Any]],
    overflow_projects: list[dict[str, Any]] | None = None,
) -> str:
    fm = format_frontmatter(
        {
            "schema_version": SCHEMA_VERSION,
            "scope": scope,
            "updated": updated,
            "status": "active",
        }
    )
    lines = [fm, "", "# Index Archive", "", "## Overflow Topics", ""]
    o_lines = [_format_topic_bullet(e, "./") for e in sorted(overflow_topics, key=lambda x: x["slug"])]
    lines.extend(o_lines or ["- _None._"])
    lines.extend(["", "## Archived Topics", ""])
    a_lines = [_format_topic_bullet(e, "./") for e in sorted(archived_topics, key=lambda x: x["slug"])]
    lines.extend(a_lines or ["- _None._"])
    if overflow_projects is not None:
        lines.extend(["", "## Overflow Projects", ""])
        p_lines = [_format_project_bullet(e, "../projects/") for e in sorted(overflow_projects, key=lambda x: x["projectId"])]
        lines.extend(p_lines or ["- _None._"])
    return "\n".join(lines) + "\n"


def render_global_indexes(
    *,
    topics: dict[str, dict[str, Any]],
    projects: dict[str, dict[str, Any]],
    max_bytes: int = DEFAULT_INJECT_GLOBAL_BYTES,
    updated: str | None = None,
) -> tuple[str, str]:
    """Render Global MEMORY.md and topics/index-archive.md enforcing eviction & caps."""
    eff_updated = updated or format_utc_iso()[:10]
    ceiling_bytes = min(max_bytes, MAX_MEMORY_BYTES)

    kept_topics = [dict(v, slug=k) for k, v in topics.items() if v.get("status", "active") == "active"]
    overflow_topics: list[dict[str, Any]] = []
    archived_topics = [dict(v, slug=k) for k, v in topics.items() if v.get("status") == "archived"]

    all_projects = [dict(v, projectId=k) for k, v in projects.items()]
    all_projects.sort(key=lambda x: (str(x.get("updated", "")), x["projectId"]))
    overflow_projects: list[dict[str, Any]] = []
    while len(all_projects) > 25:
        overflow_projects.append(all_projects.pop(0))
    kept_projects = all_projects

    while True:
        t_lines = [_format_topic_bullet(t, "./topics/") for t in sorted(kept_topics, key=lambda x: x["slug"])]
        p_lines = [_format_project_bullet(p, "./projects/") for p in sorted(kept_projects, key=lambda x: x["projectId"])]
        rendered = _render_memory_doc(
            scope="global",
            title="Global Memory",
            updated=eff_updated,
            overflow_link="./topics/index-archive.md",
            overflow_desc="Topics and projects beyond active index budget",
            topic_lines=t_lines,
            project_lines=p_lines,
        )
        if len(rendered.encode("utf-8")) <= ceiling_bytes and len(rendered.splitlines()) <= MAX_MEMORY_LINES:
            break
        if kept_topics:
            oldest_t = min(kept_topics, key=lambda x: (str(x.get("updated", "")), x["slug"]))
            kept_topics.remove(oldest_t)
            overflow_topics.append(oldest_t)
        elif kept_projects:
            oldest_p = min(kept_projects, key=lambda x: (str(x.get("updated", "")), x["projectId"]))
            kept_projects.remove(oldest_p)
            overflow_projects.append(oldest_p)
        else:
            break

    archive_md = _render_archive_doc(
        scope="global",
        updated=eff_updated,
        overflow_topics=overflow_topics,
        archived_topics=archived_topics,
        overflow_projects=overflow_projects,
    )
    return rendered, archive_md


def render_project_indexes(
    *,
    project_id: str,
    topics: dict[str, dict[str, Any]],
    max_bytes: int = DEFAULT_INJECT_PROJECT_BYTES,
    updated: str | None = None,
) -> tuple[str, str]:
    """Render Project MEMORY.md and <project>/index-archive.md enforcing eviction & caps."""
    eff_updated = updated or format_utc_iso()[:10]
    ceiling_bytes = min(max_bytes, MAX_MEMORY_BYTES)

    kept_topics = [dict(v, slug=k) for k, v in topics.items() if v.get("status", "active") == "active"]
    overflow_topics: list[dict[str, Any]] = []
    archived_topics = [dict(v, slug=k) for k, v in topics.items() if v.get("status") == "archived"]

    while True:
        t_lines = [_format_topic_bullet(t, "./") for t in sorted(kept_topics, key=lambda x: x["slug"])]
        rendered = _render_memory_doc(
            scope="project",
            title=f"Project Memory: {project_id}",
            updated=eff_updated,
            overflow_link="./index-archive.md",
            overflow_desc="Topics beyond active index budget",
            topic_lines=t_lines,
            project_lines=None,
        )
        if len(rendered.encode("utf-8")) <= ceiling_bytes and len(rendered.splitlines()) <= MAX_MEMORY_LINES:
            break
        if kept_topics:
            oldest_t = min(kept_topics, key=lambda x: (str(x.get("updated", "")), x["slug"]))
            kept_topics.remove(oldest_t)
            overflow_topics.append(oldest_t)
        else:
            break

    archive_md = _render_archive_doc(
        scope="project",
        updated=eff_updated,
        overflow_topics=overflow_topics,
        archived_topics=archived_topics,
        overflow_projects=None,
    )
    return rendered, archive_md


def check_shrink_guard(*, existing_bytes: int, new_bytes: int, force: bool, target_label: str) -> str | None:
    """Return error description when >=512B target shrinks by >50% without --force-compact."""
    if force or existing_bytes < SHRINK_GUARD_MIN_BYTES:
        return None
    if new_bytes < (existing_bytes * 0.5):
        return (
            f"Shrink guard tripped on {target_label}: {existing_bytes} -> {new_bytes} bytes "
            "(>50% shrink without --force-compact)"
        )
    return None


def scan_topics_in_dir(topics_dir: str) -> dict[str, dict[str, Any]]:
    """Read metadata/titles from existing sibling *.md topic files (excluding MEMORY/index-archive)."""
    out: dict[str, dict[str, Any]] = {}
    if not os.path.isdir(topics_dir):
        return out
    for entry in os.scandir(topics_dir):
        if not entry.is_file() or not entry.name.endswith(".md"):
            continue
        stem = entry.name[:-3]
        if validate_slug(stem) is not None:
            continue
        try:
            with open(entry.path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        meta, title, _ = extract_topic_title_and_body(text, stem)
        out[stem] = {
            "slug": stem,
            "title": title,
            "summary": str(meta.get("summary", "")),
            "updated": str(meta.get("updated", "")),
            "status": str(meta.get("status", "active")),
            "anchors": list(meta.get("anchors") or []),
            "path": entry.name,
        }
    return out


def load_portable_registry(memory_dir: str) -> dict[str, Any]:
    """Load <memoryDir>/.portable-memory.json or return empty default."""
    path = os.path.join(memory_dir, ".portable-memory.json")
    data = load_json_dict(path)
    if data is None or not isinstance(data.get("projects"), dict):
        return {"schemaVersion": SCHEMA_VERSION, "projects": {}}
    return data


def save_portable_registry(memory_dir: str, data: dict[str, Any]) -> None:
    """Persist <memoryDir>/.portable-memory.json atomically."""
    data["schemaVersion"] = SCHEMA_VERSION
    atomic_write_json(os.path.join(memory_dir, ".portable-memory.json"), data)


def load_host_projects(state_dir: str) -> dict[str, Any]:
    """Load plane-2 state/host_projects.json."""
    path = os.path.join(state_dir, "host_projects.json")
    data = load_json_dict(path)
    if data is None or not isinstance(data.get("bindings"), dict):
        return {"schemaVersion": SCHEMA_VERSION, "bindings": {}}
    return data


def save_host_projects(state_dir: str, data: dict[str, Any]) -> None:
    """Persist plane-2 state/host_projects.json atomically."""
    data["schemaVersion"] = SCHEMA_VERSION
    atomic_write_json(os.path.join(state_dir, "host_projects.json"), data)


def default_dream_state() -> dict[str, Any]:
    """Return initial dream_state.json payload."""
    return {
        "schemaVersion": SCHEMA_VERSION,
        "cursors": {},
        "cursorHistory": [],
        "deadLetter": {},
        "health": {
            "lastRunId": None,
            "lastRunAt": None,
            "lastStatus": "idle",
            "lastError": None,
            "oldestPendingAt": None,
            "unknownTranscriptTypes": {},
            "zeroRecognizedOnNonEmpty": False,
        },
    }


def load_dream_state(state_dir: str) -> dict[str, Any]:
    """Load state/dream_state.json merging missing top-level sections safely."""
    path = os.path.join(state_dir, "dream_state.json")
    raw = load_json_dict(path)
    base = default_dream_state()
    if raw is None:
        return base
    for key in ("cursors", "deadLetter"):
        if isinstance(raw.get(key), dict):
            base[key] = raw[key]
    if isinstance(raw.get("cursorHistory"), list):
        base["cursorHistory"] = list(raw["cursorHistory"])[-MAX_CURSOR_HISTORY:]
    if isinstance(raw.get("health"), dict):
        base["health"].update(raw["health"])
    return base


def save_dream_state(state_dir: str, state: dict[str, Any]) -> None:
    """Atomically write state/dream_state.json."""
    state["schemaVersion"] = SCHEMA_VERSION
    atomic_write_json(os.path.join(state_dir, "dream_state.json"), state)


def update_health_on_prepare(
    state: dict[str, Any],
    *,
    outcome: str,
    now_iso: str,
    oldest_pending_at: str | None,
    error_msg: str | None = None,
) -> None:
    """Enforce Section A.6 health transitions for dream prepare."""
    h = state.setdefault("health", default_dream_state()["health"])
    h["oldestPendingAt"] = oldest_pending_at
    if outcome == "idle":
        h["lastRunId"] = None
        h["lastRunAt"] = now_iso
        h["lastStatus"] = "idle"
        h["lastError"] = None
    elif outcome == "error":
        h["lastRunAt"] = now_iso
        h["lastStatus"] = "error"
        h["lastError"] = error_msg or "prepare failed"
    # outcome == "ready": updates oldestPendingAt / transcript diagnostics only.


def update_health_on_apply(
    state: dict[str, Any],
    *,
    run_id: str | None,
    now_iso: str,
    ok: bool,
    error_msg: str | None = None,
) -> None:
    """Enforce Section A.6 health transitions for non-dry-run dream apply."""
    h = state.setdefault("health", default_dream_state()["health"])
    h["lastRunId"] = run_id
    h["lastRunAt"] = now_iso
    if ok:
        h["lastStatus"] = "ok"
        h["lastError"] = None
    else:
        h["lastStatus"] = "error"
        h["lastError"] = error_msg or "apply failed"


def record_cursor_history(
    state: dict[str, Any],
    *,
    run_id: str,
    applied_at: str,
    previous_offsets: dict[str, int],
) -> None:
    """Record a <memoryDir>-modifying apply run and retain newest 50 entries."""
    hist = state.setdefault("cursorHistory", [])
    hist.append(
        {
            "runId": run_id,
            "appliedAt": applied_at,
            "previousOffsets": dict(previous_offsets),
        }
    )
    if len(hist) > MAX_CURSOR_HISTORY:
        state["cursorHistory"] = hist[-MAX_CURSOR_HISTORY:]


def rewind_cursors(state: dict[str, Any], *, since: str) -> tuple[bool, dict[str, Any] | str]:
    """Fold backwards across cursorHistory[match_idx:] restoring earliest previousOffset."""
    hist: list[dict[str, Any]] = state.get("cursorHistory") or []
    match_idx: int | None = None

    if _RUN_ID_RE.match(since.strip()):
        target_id = since.strip()
        for idx, item in enumerate(hist):
            if item.get("runId") == target_id:
                match_idx = idx
                break
        if match_idx is None:
            return False, f"Run ID {target_id!r} not found in cursorHistory."
    else:
        since_ts = parse_utc_iso(since)
        if since_ts is None:
            return False, f"Invalid run-id or ISO-8601 timestamp: {since!r}."
        for idx, item in enumerate(hist):
            ts = parse_utc_iso(str(item.get("appliedAt", "")))
            if ts is not None and ts >= since_ts:
                match_idx = idx
                break
        if match_idx is None:
            return True, {"rewoundConversations": [], "removedHistoryEntries": 0}

    cursors = state.setdefault("cursors", {})
    earliest_offsets: dict[str, int] = {}
    for entry in reversed(hist[match_idx:]):
        prev_map = entry.get("previousOffsets") or {}
        for cid, prev_off in prev_map.items():
            if isinstance(prev_off, int):
                earliest_offsets[cid] = prev_off

    for cid, off in earliest_offsets.items():
        if cid in cursors and isinstance(cursors[cid], dict):
            cursors[cid]["byteOffset"] = off
        else:
            cursors[cid] = {
                "transcriptPath": "",
                "byteOffset": off,
                "lastSeenAt": format_utc_iso(),
                "lastTranscriptMtime": 0.0,
                "retired": False,
            }

    removed_count = len(hist) - match_idx
    state["cursorHistory"] = hist[:match_idx]
    return True, {
        "rewoundConversations": sorted(earliest_offsets.keys()),
        "removedHistoryEntries": removed_count,
    }


def rmtree_readonly(path: str) -> None:
    """Remove directory tree cleanly on Windows even with read-only git pack files."""
    if not os.path.exists(path):
        return

    def _onexc(func: Any, target: str, exc: BaseException) -> None:
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        func(target)

    shutil.rmtree(path, onexc=_onexc)


def backup_local_projects(
    state_dir: str,
    memory_dir: str,
    run_id: str,
    project_ids: list[str],
) -> bool:
    """Copy existing local-projects/<id> folders to state/backups/local-projects/<run-id>/ if absent."""
    backups_parent = os.path.join(state_dir, "backups", "local-projects")
    backup_run_dir = os.path.join(backups_parent, run_id)
    if os.path.exists(backup_run_dir):
        return False

    os.makedirs(backup_run_dir, exist_ok=True)
    for pid in sorted(set(project_ids)):
        src = os.path.join(memory_dir, "local-projects", pid)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(backup_run_dir, pid), dirs_exist_ok=True)

    existing = sorted(e.name for e in os.scandir(backups_parent) if e.is_dir())
    while len(existing) > MAX_LOCAL_BACKUPS:
        oldest = existing.pop(0)
        rmtree_readonly(os.path.join(backups_parent, oldest))
    return True


def rotate_file_if_needed(path: str, *, max_bytes: int) -> bool:
    """Rotate path -> path.1 cleanly when size > max_bytes."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    if size <= max_bytes:
        return False
    bak = f"{path}.1"
    if os.path.exists(bak):
        os.unlink(bak)
    os.replace(path, bak)
    return True


def apply_user_only_acl(path: str) -> tuple[bool, str | None]:
    """Restrict file ACLs to the current user (chmod 0600 on POSIX; icacls + SID on Windows)."""
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
            return True, None
        except OSError as exc:
            return False, str(exc)

    try:
        who = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if who.returncode != 0:
            return False, f"whoami failed ({who.returncode}): {who.stderr.strip()}"
        line = who.stdout.strip().splitlines()[0] if who.stdout.strip() else ""
        # Format: "DOMAIN\User","S-1-5-21-..."
        parts = [p.strip().strip('"') for p in line.split(",")]
        sid = parts[-1] if parts else ""
        if not sid.startswith("S-"):
            return False, f"Unable to parse Windows SID from {who.stdout!r}"
        acl = subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"*{sid}:(F)"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if acl.returncode != 0:
            return False, f"icacls failed ({acl.returncode}): {acl.stderr.strip()}"
        return True, None
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def list_project_inventory(memory_dir: str, config_dir: str) -> list[dict[str, Any]]:
    """Build combined synced + local-only project inventory for pm_cli.py project list."""
    reg = load_portable_registry(memory_dir)
    reg_projects = reg.get("projects") or {}
    host_bindings = load_host_projects(os.path.join(config_dir, "state")).get("bindings") or {}
    inv_bindings: dict[str, list[str]] = {}
    for p_str, pid in host_bindings.items():
        inv_bindings.setdefault(pid, []).append(p_str)

    found: dict[str, dict[str, Any]] = {}
    for pid, meta in reg_projects.items():
        if isinstance(meta, dict):
            found[pid] = {
                "projectId": pid,
                "tier": meta.get("tier", "synced"),
                "remoteKey": meta.get("remoteKey"),
                "promotedAt": meta.get("promotedAt"),
                "hostPaths": sorted(inv_bindings.get(pid, [])),
            }
    for sub, tier in (("projects", "synced"), ("local-projects", "local-only")):
        parent = os.path.join(memory_dir, sub)
        if not os.path.isdir(parent):
            continue
        for entry in sorted(os.scandir(parent), key=lambda e: e.name):
            if not entry.is_dir():
                continue
            pid = entry.name
            if pid not in found:
                found[pid] = {
                    "projectId": pid,
                    "tier": tier,
                    "remoteKey": None,
                    "promotedAt": None,
                    "hostPaths": sorted(inv_bindings.get(pid, [])),
                }
            else:
                found[pid]["hostPaths"] = sorted(set(found[pid]["hostPaths"]) | set(inv_bindings.get(pid, [])))
    for pid, paths in inv_bindings.items():
        if pid not in found:
            found[pid] = {
                "projectId": pid,
                "tier": "local-only",
                "remoteKey": None,
                "promotedAt": None,
                "hostPaths": sorted(paths),
            }
    return [found[k] for k in sorted(found.keys())]


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
