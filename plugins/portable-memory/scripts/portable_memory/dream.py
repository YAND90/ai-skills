"""Locks, leases, Stage 1 transcript prepare, Stage 3 validation/apply, and cursor/project ops."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import time
from typing import Any, Callable

from portable_memory import git_ops, governance, sanitizer, store
from portable_memory._hotpath import (
    GLOBAL_PROJECT_ID,
    SCHEMA_VERSION,
    atomic_write_json,
    atomic_write_text,
    canonicalize_fs_path,
    canonicalize_path,
    clamp_inject_budgets,
    format_utc_iso,
    is_inside_dir,
    load_config,
    load_json_dict,
    normalize_host_bindings,
    parse_utc_iso,
    resolve_session_roots,
    sanitize_conv_id,
)

LOCK_STALE_SECONDS = 600
LEASE_TTL_SECONDS = 7200
MISSING_TX_PURGE_SECONDS = 86400
RETIRE_INACTIVE_SECONDS = 30 * 86400
MAX_USER_TURN_TRUNCATE_BYTES = 8192

_KNOWN_TX_TYPES = frozenset({"USER_INPUT", "PLANNER_RESPONSE", "GENERIC", "SYSTEM_MESSAGE", "CHECKPOINT"})
_MAINT_SLASH_PREFIXES = ("/memory-setup", "/memory-dream", "/memory-review")
_AUDIT_PROMPT_MARKERS = ("Mode: REVIEW", "Mode: BRAINSTORM", "Persona file to read first:")
_WRITE_TOOL_NAMES = frozenset(
    {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
)
_READ_TOOL_NAMES = frozenset({"read_file", "view_file"})


class LockContentionError(RuntimeError):
    """Raised when dream.proc.lock is held by another active process."""


def _is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = k32.OpenProcess(0x1000, False, pid)
            if not handle:
                return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED => alive
            try:
                exit_code = ctypes.c_uint32()
                ok = k32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == 259)  # STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        except OSError:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class ProcessLock:
    """Short-lived O_CREAT|O_EXCL mutex at state/dream.proc.lock with stale PID recovery."""

    def __init__(self, state_dir: str, *, now_fn: Callable[[], float] = time.time) -> None:
        self.state_dir = state_dir
        self.lock_path = os.path.join(state_dir, "dream.proc.lock")
        self.now_fn = now_fn
        self._acquired = False

    def acquire(self) -> None:
        os.makedirs(self.state_dir, exist_ok=True)
        for _ in range(4):
            payload = json.dumps({"pid": os.getpid(), "acquiredAt": format_utc_iso(self.now_fn())}) + "\n"
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, payload.encode("utf-8"))
                finally:
                    os.close(fd)
                self._acquired = True
                return
            except FileExistsError:
                info = load_json_dict(self.lock_path)
                now = self.now_fn()
                stale = False
                pid_val = info.get("pid") if info else None
                acq_str = info.get("acquiredAt") if info else None
                if info is None or not isinstance(pid_val, int):
                    try:
                        st = os.stat(self.lock_path)
                        stale = (now - st.st_mtime) > LOCK_STALE_SECONDS
                    except OSError:
                        stale = True
                else:
                    acq_ts = parse_utc_iso(str(acq_str or ""))
                    expired = acq_ts is not None and (now - acq_ts) > LOCK_STALE_SECONDS
                    stale = expired or not _is_pid_alive(pid_val)
                if not stale:
                    raise LockContentionError(f"Lock active at {self.lock_path} (pid={pid_val})")

                # Re-verify matching (pid, acquiredAt) before renaming away stale lock.
                cur_info = load_json_dict(self.lock_path)
                cur_pid = cur_info.get("pid") if cur_info else None
                cur_acq = cur_info.get("acquiredAt") if cur_info else None
                if (cur_pid, cur_acq) != (pid_val, acq_str):
                    continue
                stale_tmp = f"{self.lock_path}.stale.{os.getpid()}"
                try:
                    os.replace(self.lock_path, stale_tmp)
                    try:
                        os.unlink(stale_tmp)
                    except OSError:
                        pass
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise LockContentionError(f"Unable to clear stale lock {self.lock_path}: {exc}") from exc
        raise LockContentionError(f"Failed to acquire lock {self.lock_path}")

    def release(self) -> None:
        if self._acquired:
            try:
                if os.path.exists(self.lock_path):
                    os.unlink(self.lock_path)
            except OSError:
                pass
            self._acquired = False

    def __enter__(self) -> ProcessLock:
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def read_active_lease(state_dir: str) -> dict[str, Any] | None:
    path = os.path.join(state_dir, "active_run.json")
    return load_json_dict(path)


def _lease_effective_committed_sha(lease: dict[str, Any], memory_dir: str | None) -> str | None:
    csha = lease.get("committedSha")
    if csha is not None:
        return str(csha)
    if memory_dir and os.path.isdir(memory_dir):
        rid = str(lease.get("runId") or "")
        if rid:
            return git_ops.check_head_for_run_trailer(memory_dir, rid, lease.get("baseHeadSha"))
    return None


def is_lease_blocking(
    lease: dict[str, Any] | None,
    *,
    memory_dir: str | None = None,
    now_ts: float | None = None,
) -> tuple[bool, str | None]:
    """Return (blocking, reason). Expired committedSha==null (and non-adopted) leases are collectible."""
    if lease is None:
        return False, None
    csha = _lease_effective_committed_sha(lease, memory_dir)
    if csha is not None:
        return True, f"Unfinished run {lease.get('runId')} has committedSha={csha!r} awaiting dream apply."
    now = now_ts if now_ts is not None else time.time()
    exp_ts = parse_utc_iso(str(lease.get("expiresAt", "")))
    if exp_ts is None or now <= exp_ts:
        return True, f"Active lease exists for run {lease.get('runId')} (expiresAt={lease.get('expiresAt')})."
    return False, None


def collect_expired_runs(
    state_dir: str,
    *,
    memory_dir: str | None = None,
    now_ts: float | None = None,
) -> None:
    """Clean expired un-committed leases and orphaned state/runs/<oldRunId>/ dirs."""
    lease = read_active_lease(state_dir)
    if lease is not None:
        blocking, _ = is_lease_blocking(lease, memory_dir=memory_dir, now_ts=now_ts)
        if not blocking:
            try:
                os.unlink(os.path.join(state_dir, "active_run.json"))
            except OSError:
                pass
            lease = None
    active_run_id = lease.get("runId") if lease else None
    runs_dir = os.path.join(state_dir, "runs")
    if os.path.isdir(runs_dir):
        for entry in os.scandir(runs_dir):
            if entry.is_dir() and entry.name != active_run_id:
                store.rmtree_readonly(entry.path)


def _iter_strings_in_value(val: Any) -> list[str]:
    out: list[str] = []
    if isinstance(val, str):
        out.append(val)
    elif isinstance(val, dict):
        for v in val.values():
            out.extend(_iter_strings_in_value(v))
    elif isinstance(val, list):
        for item in val:
            out.extend(_iter_strings_in_value(item))
    return out


def _is_path_like_arg(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    if s.startswith("~"):
        return True
    if os.path.isabs(s):
        return True
    return len(s) >= 2 and s[0].isalpha() and s[1] == ":"


def _is_maintenance_or_audit_turn(
    user_content: str,
    records: list[dict[str, Any]],
    *,
    memory_dir_key: str,
    runs_dir_key: str,
) -> bool:
    low = user_content.lstrip().lower()
    if any(low.startswith(p) for p in _MAINT_SLASH_PREFIXES):
        return True
    if any(marker in user_content for marker in _AUDIT_PROMPT_MARKERS):
        return True

    for rec in records:
        if rec.get("type") != "PLANNER_RESPONSE":
            continue
        tcalls = rec.get("tool_calls")
        if not isinstance(tcalls, list):
            continue
        for tc in tcalls:
            if not isinstance(tc, dict):
                continue
            tname = str(tc.get("name", ""))
            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
            strings = _iter_strings_in_value(args)
            if tname == "run_command":
                cmd = str(args.get("CommandLine") or args.get("command") or "")
                cmd_low = cmd.replace("\\", "/").lower()
                if "pm_cli.py" in cmd_low and "unittest" not in cmd_low:
                    return True
                if "state/runs/" in cmd_low or (runs_dir_key and runs_dir_key in cmd_low):
                    return True
            if tname in _WRITE_TOOL_NAMES:
                for s in strings:
                    if _is_path_like_arg(s) and is_inside_dir(canonicalize_path(s), memory_dir_key):
                        return True
            if tname not in _READ_TOOL_NAMES:
                for s in strings:
                    s_low = s.replace("\\", "/").lower()
                    if "candidates" in s_low and ".json" in s_low:
                        return True
                    if _is_path_like_arg(s) and runs_dir_key and is_inside_dir(canonicalize_path(s), runs_dir_key):
                        return True
    return False


def _truncate_utf8_raw(text: str, budget_bytes: int, suffix: str = "\n[...truncated]") -> str:
    raw = text.encode("utf-8")
    if len(raw) <= budget_bytes:
        return text
    s_bytes = suffix.encode("utf-8")
    if budget_bytes <= len(s_bytes):
        return raw[:budget_bytes].decode("utf-8", errors="ignore")
    keep = raw[: budget_bytes - len(s_bytes)].decode("utf-8", errors="ignore")
    return keep + suffix


def _pack_logical_turn(
    user_text: str,
    user_ts: str,
    assistant_text: str,
    assistant_ts: str,
    *,
    blocklist: list[str],
    max_turn_bytes: int,
) -> tuple[list[dict[str, str]], bool]:
    """Sanitize and bound a single logical turn within max_turn_bytes."""
    u_san, _ = sanitizer.sanitize_text(user_text, blocklist=blocklist)
    a_san, _ = sanitizer.sanitize_text(assistant_text, blocklist=blocklist) if assistant_text else ("", [])

    truncated = False
    u_bytes = len(u_san.encode("utf-8"))
    a_bytes = len(a_san.encode("utf-8"))
    if u_bytes + a_bytes > max_turn_bytes:
        truncated = True
        u_cap = min(MAX_USER_TURN_TRUNCATE_BYTES, max_turn_bytes)
        if u_bytes > u_cap:
            u_san = _truncate_utf8_raw(u_san, u_cap)
            u_bytes = len(u_san.encode("utf-8"))
        rem = max(0, max_turn_bytes - u_bytes)
        if a_san:
            if rem > 32:
                a_san = _truncate_utf8_raw(a_san, rem)
            else:
                a_san = ""

    entries = [{"role": "user_explicit", "createdAt": user_ts, "text": u_san}]
    if a_san.strip():
        entries.append({"role": "assistant", "createdAt": assistant_ts or user_ts, "text": a_san})
    return entries, truncated


def extract_transcript_turns(
    *,
    transcript_path: str,
    byte_offset: int,
    memory_dir: str,
    state_dir: str,
    blocklist: list[str],
    quiet_window_seconds: int,
    include_active: bool,
    max_session_packet_bytes: int = 20480,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Two-step byte-offset parser + maintenance exclusion for one transcript.jsonl."""
    now = now_ts if now_ts is not None else time.time()
    try:
        st = os.stat(transcript_path)
    except OSError as exc:
        return {"status": "io_error", "error": str(exc)}

    file_size = st.st_size
    mtime = st.st_mtime
    eff_offset = 0 if file_size < byte_offset else byte_offset

    if (not include_active) and (now - mtime) < quiet_window_seconds:
        return {
            "status": "quiet_wait",
            "nextByteOffset": eff_offset,
            "fileSize": file_size,
            "mtime": mtime,
            "turns": [],
            "truncated": False,
            "unknownTypes": {},
            "recognizedCount": 0,
            "nonEmptyLines": 0,
            "zeroRecognizedOnNonEmpty": False,
        }

    try:
        with open(transcript_path, "rb") as f:
            f.seek(eff_offset)
            delta = f.read()
    except OSError as exc:
        return {"status": "io_error", "error": str(exc)}

    if not delta:
        return {
            "status": "ok",
            "nextByteOffset": eff_offset,
            "fileSize": file_size,
            "mtime": mtime,
            "turns": [],
            "truncated": False,
            "unknownTypes": {},
            "recognizedCount": 0,
            "nonEmptyLines": 0,
            "zeroRecognizedOnNonEmpty": False,
        }

    raw_lines = delta.splitlines(keepends=True)
    # Trailing line without newline is an in-flight partial flush -> leave unparsed with 0 strikes.
    if raw_lines and not raw_lines[-1].endswith(b"\n"):
        raw_lines.pop()

    parsed_records: list[tuple[int, int, dict[str, Any]]] = []
    unknown_types: dict[str, int] = {}
    recognized_count = 0
    non_empty_lines = 0
    cur_pos = eff_offset

    for raw_ln in raw_lines:
        ln_start = cur_pos
        ln_end = cur_pos + len(raw_ln)
        cur_pos = ln_end
        text_ln = raw_ln.decode("utf-8", errors="replace").strip()
        if not text_ln:
            continue
        non_empty_lines += 1
        try:
            obj = json.loads(text_ln)
        except ValueError as exc:
            return {"status": "corrupt_jsonl", "error": f"malformed json at offset {ln_start}: {exc}"}
        if not isinstance(obj, dict):
            return {"status": "corrupt_jsonl", "error": f"non-object json line at offset {ln_start}"}
        rtype = str(obj.get("type", ""))
        if rtype in _KNOWN_TX_TYPES:
            recognized_count += 1
        elif rtype:
            unknown_types[rtype] = unknown_types.get(rtype, 0) + 1
        parsed_records.append((ln_start, ln_end, obj))

    complete_end = cur_pos
    zero_rec = non_empty_lines > 0 and recognized_count == 0
    user_indices = [idx for idx, (_, _, obj) in enumerate(parsed_records) if obj.get("type") == "USER_INPUT"]

    if not user_indices:
        # All leading orphan / non-USER_INPUT records advance cleanly if zero recognized USER_INPUT.
        return {
            "status": "ok",
            "nextByteOffset": complete_end,
            "fileSize": file_size,
            "mtime": mtime,
            "turns": [],
            "truncated": False,
            "unknownTypes": unknown_types,
            "recognizedCount": recognized_count,
            "nonEmptyLines": non_empty_lines,
            "zeroRecognizedOnNonEmpty": zero_rec,
        }

    is_active = (now - mtime) < quiet_window_seconds
    mem_key = canonicalize_path(memory_dir)
    runs_key = canonicalize_path(os.path.join(state_dir, "runs"))

    # Group [user_indices[k] .. user_indices[k+1]) and decide closure of trailing turn.
    num_groups = len(user_indices)
    if include_active and is_active:
        closed_groups = num_groups - 1
        next_byte_offset = parsed_records[user_indices[-1]][0]
    else:
        closed_groups = num_groups
        next_byte_offset = complete_end

    retained_groups: list[dict[str, Any]] = []
    boundary_end = parsed_records[user_indices[-1]][0] if (include_active and is_active) else complete_end

    for g_idx in range(closed_groups):
        rec_start = user_indices[g_idx]
        rec_end = user_indices[g_idx + 1] if g_idx + 1 < num_groups else len(parsed_records)
        grp_end_byte = parsed_records[rec_end - 1][1]
        u_obj = parsed_records[rec_start][2]
        if u_obj.get("source") != "USER_EXPLICIT":
            continue
        u_content = str(u_obj.get("content") or "")
        u_ts = str(u_obj.get("created_at") or "")
        group_objs = [parsed_records[k][2] for k in range(rec_start + 1, rec_end)]
        if _is_maintenance_or_audit_turn(u_content, group_objs, memory_dir_key=mem_key, runs_dir_key=runs_key):
            continue
        planner_parts: list[str] = []
        last_a_ts = u_ts
        for item in group_objs:
            if item.get("type") == "PLANNER_RESPONSE":
                content_s = item.get("content")
                if isinstance(content_s, str) and content_s.strip():
                    planner_parts.append(content_s.strip())
                    last_a_ts = str(item.get("created_at") or last_a_ts)
        a_combined = "\n\n".join(planner_parts)
        entries, was_trunc = _pack_logical_turn(
            u_content,
            u_ts,
            a_combined,
            last_a_ts,
            blocklist=blocklist,
            max_turn_bytes=max_session_packet_bytes,
        )
        t_bytes = sum(len(e["text"].encode("utf-8")) for e in entries)
        retained_groups.append(
            {
                "endByteOffset": grp_end_byte,
                "entries": entries,
                "textBytes": t_bytes,
                "truncated": was_trunc,
            }
        )

    # Apply max_session_packet_bytes slicing at complete logical turn boundaries
    retained_entries: list[dict[str, str]] = []
    any_truncated = False
    if not retained_groups:
        next_byte_offset = boundary_end
    else:
        sess_bytes = 0
        packed_count = 0
        next_byte_offset = boundary_end
        for idx, grp in enumerate(retained_groups):
            if idx > 0 and (sess_bytes + grp["textBytes"]) > max_session_packet_bytes:
                next_byte_offset = retained_groups[idx - 1]["endByteOffset"]
                break
            retained_entries.extend(grp["entries"])
            sess_bytes += grp["textBytes"]
            if grp["truncated"]:
                any_truncated = True
            packed_count += 1
        if packed_count == len(retained_groups):
            next_byte_offset = boundary_end

    return {
        "status": "ok",
        "effectiveStartOffset": eff_offset,
        "nextByteOffset": next_byte_offset,
        "boundaryEndOffset": boundary_end,
        "fileSize": file_size,
        "mtime": mtime,
        "turns": retained_entries,
        "turnGroups": retained_groups,
        "truncated": any_truncated,
        "unknownTypes": unknown_types,
        "recognizedCount": recognized_count,
        "nonEmptyLines": non_empty_lines,
        "zeroRecognizedOnNonEmpty": zero_rec,
    }


def _maintain_sessions(
    state_dir: str,
    cfg: dict[str, Any],
    dream_state: dict[str, Any],
    host_projects: dict[str, Any],
    portable_projects: dict[str, dict[str, Any]],
    *,
    now_ts: float,
) -> tuple[list[dict[str, Any]], bool]:
    """Maintain state/sessions/*.json, track unbound non-Git host bindings, return active sorted list."""
    sess_dir = os.path.join(state_dir, "sessions")
    os.makedirs(sess_dir, exist_ok=True)
    cursors = dream_state.setdefault("cursors", {})
    bindings = host_projects.setdefault("bindings", {})
    bindings_dirty = False
    active_sessions: list[dict[str, Any]] = []

    for entry in sorted(os.scandir(sess_dir), key=lambda e: e.name):
        if not entry.is_file() or not entry.name.endswith(".json"):
            continue
        sdata = load_json_dict(entry.path)
        if not sdata:
            continue
        cid = str(sdata.get("conversationId") or "").strip()
        tx_path = str(sdata.get("transcriptPath") or "").strip()
        if not cid or not tx_path:
            continue

        reg_str = str(sdata.get("registeredAt") or "")
        reg_ts = parse_utc_iso(reg_str) or entry.stat().st_mtime
        c_rec = cursors.get(cid)
        seen_ts = parse_utc_iso(str((c_rec or {}).get("lastSeenAt") or "")) or reg_ts

        # Check reactivation if retired cursor sees new size drift.
        if os.path.isfile(tx_path):
            try:
                tx_st = os.stat(tx_path)
            except OSError:
                tx_st = None
            if tx_st is not None:
                if c_rec and c_rec.get("retired"):
                    if tx_st.st_size != int(c_rec.get("byteOffset", 0)):
                        c_rec["retired"] = False
                last_mtime = max(float((c_rec or {}).get("lastTranscriptMtime") or 0.0), float(tx_st.st_mtime))
                ref_ts = max(last_mtime, reg_ts)
                if (now_ts - ref_ts) > RETIRE_INACTIVE_SECONDS:
                    cur_entry = cursors.setdefault(
                        cid,
                        {
                            "transcriptPath": tx_path,
                            "byteOffset": 0,
                            "lastSeenAt": format_utc_iso(now_ts),
                            "lastTranscriptMtime": tx_st.st_mtime,
                            "retired": True,
                        },
                    )
                    cur_entry["retired"] = True
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        pass
                    continue
        else:
            ref_missing = max(reg_ts, seen_ts)
            if (now_ts - ref_missing) > MISSING_TX_PURGE_SECONDS:
                try:
                    os.unlink(entry.path)
                except OSError:
                    pass
                continue

        # Re-resolve roots & check Step 7 excludedProjects
        status, roots = resolve_session_roots(
            sdata.get("cwd"),
            sdata.get("workspacePaths"),
            cfg,
            bindings,
            portable_projects,
        )
        if status == "skip_excluded":
            continue
        if status != "ok":
            continue

        for r in roots:
            if r["tier"] == "local-only" and r.get("canonicalPath"):
                ckey = r["canonicalPath"]
                if ckey not in bindings:
                    bindings[ckey] = r["projectId"]
                    bindings_dirty = True

        sdata["_resolvedRoots"] = roots
        sdata["_sortTs"] = seen_ts
        active_sessions.append(sdata)

    active_sessions.sort(key=lambda x: (x["_sortTs"], x.get("registeredAt", ""), x["conversationId"]))
    return active_sessions, bindings_dirty


def _build_packet_index_and_topics(
    memory_dir: str,
    *,
    tier: str,
    project_id: str,
) -> tuple[str, list[dict[str, Any]]]:
    if project_id == GLOBAL_PROJECT_ID:
        idx_path = os.path.join(memory_dir, "MEMORY.md")
        topics_dir = os.path.join(memory_dir, "topics")
        prefix = "topics/"
    else:
        sub = "projects" if tier == "synced" else "local-projects"
        proj_dir = os.path.join(memory_dir, sub, project_id)
        idx_path = os.path.join(proj_dir, "MEMORY.md")
        topics_dir = proj_dir
        prefix = f"{sub}/{project_id}/"

    idx_text = ""
    if os.path.isfile(idx_path):
        try:
            with open(idx_path, "r", encoding="utf-8", errors="replace") as f:
                idx_text = f.read()
        except OSError:
            idx_text = ""
    topics_map = store.scan_topics_in_dir(topics_dir)
    existing = [
        {
            "slug": t["slug"],
            "title": t["title"],
            "updated": t["updated"],
            "status": t["status"],
            "path": prefix + f"{t['slug']}.md",
        }
        for _, t in sorted(topics_map.items())
    ]
    return idx_text, existing


def _min_iso(candidates: list[str | None]) -> str | None:
    best_ts: float | None = None
    best_str: str | None = None
    for s in candidates:
        if not s:
            continue
        ts = parse_utc_iso(s)
        if ts is not None and (best_ts is None or ts < best_ts):
            best_ts = ts
            best_str = s
    return best_str


def _configured_memory_dir(config_dir: str) -> str | None:
    cfg = load_config(os.path.join(config_dir, "config.json"))
    raw = str(cfg.get("memoryDir") or "").strip() if cfg else ""
    return canonicalize_fs_path(raw) if raw else None


def _snapshot_rel_paths(memory_dir: str, rel_paths: list[str]) -> dict[str, bytes | None]:
    snaps: dict[str, bytes | None] = {}
    for rp in rel_paths:
        norm = rp.replace("\\", "/").lstrip("/")
        if not norm or norm in snaps:
            continue
        abs_p = os.path.join(memory_dir, norm)
        if os.path.isfile(abs_p):
            try:
                with open(abs_p, "rb") as rf:
                    snaps[norm] = rf.read()
                continue
            except OSError:
                pass
        snaps[norm] = None
    return snaps


def _restore_rel_paths(memory_dir: str, snapshots: dict[str, bytes | None]) -> None:
    for rp, data in snapshots.items():
        abs_p = os.path.join(memory_dir, rp)
        if data is None:
            if os.path.isfile(abs_p):
                try:
                    os.unlink(abs_p)
                except OSError:
                    pass
        else:
            os.makedirs(os.path.dirname(abs_p), exist_ok=True)
            with open(abs_p, "wb") as wf:
                wf.write(data)


def prepare(
    config_dir: str,
    *,
    tier: str = "all",
    include_active: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Run Stage 1 dream prepare and return JSON summary dict (callers map status/errors to exit code)."""
    now = now_ts if now_ts is not None else time.time()
    now_iso = format_utc_iso(now)
    cfg_path = os.path.join(config_dir, "config.json")
    cfg = load_config(cfg_path)
    if cfg is None or not str(cfg.get("memoryDir") or "").strip():
        return {"status": "ERROR", "exitCode": 2, "error": f"Missing or invalid config.json at {cfg_path}"}

    memory_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    state_dir = os.path.join(config_dir, "state")
    blocklist = sanitizer.load_blocklist(os.path.join(config_dir, "pii_blocklist.txt"))
    quiet_sec = int(cfg.get("quietWindowMinutes", 15)) * 60
    max_sess_bytes = int(cfg.get("maxSessionPacketBytes", 20480))
    max_run_bytes = int(cfg.get("maxRunPacketBytes", 102400))

    try:
        lock = ProcessLock(state_dir, now_fn=lambda: now)
        lock.__enter__()
    except LockContentionError as exc:
        return {"status": "ERROR", "exitCode": 2, "error": str(exc)}

    try:
        dream_state = store.load_dream_state(state_dir)
        collect_expired_runs(state_dir, memory_dir=memory_dir, now_ts=now)
        lease = read_active_lease(state_dir)
        blocking, reason = is_lease_blocking(lease, memory_dir=memory_dir, now_ts=now)
        if blocking:
            store.update_health_on_prepare(dream_state, outcome="error", now_iso=now_iso, oldest_pending_at=dream_state["health"].get("oldestPendingAt"), error_msg=reason)
            store.save_dream_state(state_dir, dream_state)
            return {"status": "ERROR", "exitCode": 2, "error": reason}

        if not os.path.isdir(memory_dir):
            msg = f"memoryDir does not exist: {memory_dir}"
            store.update_health_on_prepare(dream_state, outcome="error", now_iso=now_iso, oldest_pending_at=dream_state["health"].get("oldestPendingAt"), error_msg=msg)
            store.save_dream_state(state_dir, dream_state)
            return {"status": "ERROR", "exitCode": 2, "error": msg}

        clean, dirty_detail = git_ops.is_clean_tree(memory_dir)
        if not clean:
            msg = f"<memoryDir> Git working tree is dirty: {dirty_detail}"
            store.update_health_on_prepare(dream_state, outcome="error", now_iso=now_iso, oldest_pending_at=dream_state["health"].get("oldestPendingAt"), error_msg=msg)
            store.save_dream_state(state_dir, dream_state)
            return {"status": "ERROR", "exitCode": 2, "error": msg}

        store.rotate_file_if_needed(os.path.join(state_dir, "events.jsonl"), max_bytes=1_048_576)
        base_head_sha = git_ops.get_head_sha(memory_dir)
        host_projects = store.load_host_projects(state_dir)
        portable_reg = store.load_portable_registry(memory_dir)
        portable_projects = portable_reg.get("projects") or {}

        sessions, bindings_dirty = _maintain_sessions(
            state_dir, cfg, dream_state, host_projects, portable_projects, now_ts=now
        )
        if bindings_dirty:
            store.save_host_projects(state_dir, host_projects)

        cursors = dream_state.setdefault("cursors", {})
        dead_letter = dream_state.setdefault("deadLetter", {})
        health = dream_state.setdefault("health", {})
        unknown_map = health.setdefault("unknownTranscriptTypes", {})

        total_run_bytes = 0
        dropped_only_advances: dict[str, dict[str, Any]] = {}
        packet_buckets: dict[str, dict[str, Any]] = {}
        pending_timestamps: list[str | None] = []
        backlog_sessions = 0
        backlog_bytes = 0
        turn_counter = 0
        saw_recognized = False
        saw_zero_rec = False

        for sdata in sessions:
            cid = sdata["conversationId"]
            if dead_letter.get(cid, {}).get("failures", 0) >= 2:
                continue

            tx_path = sdata["transcriptPath"]
            roots = sdata["_resolvedRoots"]
            if not roots:
                pkt_tier, pkt_pid, pkt_rkey = "synced", GLOBAL_PROJECT_ID, None
            else:
                pkt_tier = roots[0]["tier"]
                pkt_pid = roots[0]["projectId"]
                pkt_rkey = roots[0].get("remoteKey")

            prev_cur = cursors.get(cid) or {}
            prev_offset = int(prev_cur.get("byteOffset") or 0)

            if tier != "all" and pkt_tier != tier:
                try:
                    other_size = os.path.getsize(tx_path)
                    if other_size > prev_offset or (0 < other_size < prev_offset):
                        pending_timestamps.append(sdata.get("registeredAt") or prev_cur.get("lastSeenAt"))
                except OSError:
                    pass
                continue

            res = extract_transcript_turns(
                transcript_path=tx_path,
                byte_offset=prev_offset,
                memory_dir=memory_dir,
                state_dir=state_dir,
                blocklist=blocklist,
                quiet_window_seconds=quiet_sec,
                include_active=include_active,
                max_session_packet_bytes=max_sess_bytes,
                now_ts=now,
            )

            if res["status"] in ("io_error", "corrupt_jsonl"):
                try:
                    err_fsize = os.path.getsize(tx_path)
                except OSError:
                    err_fsize = 0
                if res["status"] == "corrupt_jsonl" or err_fsize > 0:
                    dl = dead_letter.get(cid, {"failures": 0, "lastError": "", "lastFailedAt": now_iso, "quarantined": False})
                    dl["failures"] = int(dl.get("failures", 0)) + 1
                    dl["lastError"] = str(res["error"])
                    dl["lastFailedAt"] = now_iso
                    dl["quarantined"] = dl["failures"] >= 2
                    dead_letter[cid] = dl
                continue

            # Update transcript format diagnostics
            for ut, cnt in res["unknownTypes"].items():
                unknown_map[ut] = int(unknown_map.get(ut, 0)) + cnt
            if res["nonEmptyLines"] > 0:
                if res["recognizedCount"] == 0:
                    saw_zero_rec = True
                else:
                    saw_recognized = True

            if res["status"] == "quiet_wait":
                if res["fileSize"] > res["nextByteOffset"]:
                    pending_timestamps.append(sdata.get("registeredAt") or prev_cur.get("lastSeenAt"))
                continue

            turn_groups = res.get("turnGroups") or []
            eff_start = int(res.get("effectiveStartOffset", prev_offset))
            boundary_end = int(res.get("boundaryEndOffset", res["nextByteOffset"]))
            fsize = int(res["fileSize"])
            fmtime = float(res["mtime"])

            if not turn_groups:
                if fsize > boundary_end:
                    pending_timestamps.append(sdata.get("registeredAt") or prev_cur.get("lastSeenAt"))
                if boundary_end != prev_offset:
                    dropped_only_advances[cid] = {
                        "transcriptPath": tx_path,
                        "byteOffset": boundary_end,
                        "lastSeenAt": now_iso,
                        "lastTranscriptMtime": fmtime,
                        "retired": False,
                    }
                continue

            # Pack complete logical turns respecting both max_sess_bytes and max_run_bytes.
            packed_entries: list[dict[str, str]] = []
            sess_bytes = 0
            sess_trunc = False
            sess_next_off = eff_start
            packed_cnt = 0
            for idx, grp in enumerate(turn_groups):
                g_bytes = int(grp["textBytes"])
                if (sess_bytes > 0 and (sess_bytes + g_bytes) > max_sess_bytes) or (
                    total_run_bytes > 0 and (total_run_bytes + g_bytes) > max_run_bytes
                ):
                    break
                packed_entries.extend(grp["entries"])
                sess_bytes += g_bytes
                total_run_bytes += g_bytes
                if grp["truncated"]:
                    sess_trunc = True
                sess_next_off = int(grp["endByteOffset"])
                packed_cnt += 1

            if packed_cnt == len(turn_groups):
                sess_next_off = boundary_end

            if packed_cnt == 0:
                rem_bytes = sum(int(g["textBytes"]) for g in turn_groups)
                backlog_sessions += 1
                backlog_bytes += rem_bytes
                pending_timestamps.append(sdata.get("registeredAt") or prev_cur.get("lastSeenAt"))
                continue

            if packed_cnt < len(turn_groups):
                rem_bytes = sum(int(g["textBytes"]) for g in turn_groups[packed_cnt:])
                backlog_sessions += 1
                backlog_bytes += rem_bytes
                pending_timestamps.append(sdata.get("registeredAt") or prev_cur.get("lastSeenAt"))
            elif fsize > sess_next_off:
                pending_timestamps.append(sdata.get("registeredAt") or prev_cur.get("lastSeenAt"))

            turns = packed_entries
            next_off = sess_next_off

            pkt_id = f"{pkt_tier}:{pkt_pid}"
            bucket = packet_buckets.get(pkt_id)
            if bucket is None:
                idx_md, ex_topics = _build_packet_index_and_topics(memory_dir, tier=pkt_tier, project_id=pkt_pid)
                bucket = {
                    "packetId": pkt_id,
                    "tier": pkt_tier,
                    "projectId": pkt_pid,
                    "remoteKey": pkt_rkey,
                    "currentMemoryIndex": idx_md,
                    "existingTopics": ex_topics,
                    "sessions": [],
                }
                packet_buckets[pkt_id] = bucket

            numbered_turns = []
            for item in turns:
                turn_counter += 1
                numbered_turns.append(
                    {
                        "turnId": f"t{turn_counter}",
                        "role": item["role"],
                        "createdAt": item["createdAt"],
                        "text": item["text"],
                    }
                )
            bucket["sessions"].append(
                {
                    "conversationId": cid,
                    "transcriptPath": tx_path,
                    "startByteOffset": eff_start,
                    "nextByteOffset": next_off,
                    "lastTranscriptMtime": fmtime,
                    "truncated": bool(sess_trunc),
                    "turns": numbered_turns,
                }
            )

        if saw_zero_rec:
            health["zeroRecognizedOnNonEmpty"] = True
        elif saw_recognized:
            health["zeroRecognizedOnNonEmpty"] = False

        oldest_pending = _min_iso(pending_timestamps)

        if not packet_buckets:
            for cid, cobj in dropped_only_advances.items():
                cursors[cid] = cobj
            store.update_health_on_prepare(dream_state, outcome="idle", now_iso=now_iso, oldest_pending_at=oldest_pending)
            store.save_dream_state(state_dir, dream_state)
            return {
                "status": "IDLE",
                "exitCode": 0,
                "runId": None,
                "backlogSessions": backlog_sessions,
                "backlogBytes": backlog_bytes,
                "packets": [],
                "droppedOnlyAdvances": len(dropped_only_advances),
            }

        # Allocate unique runId
        suffix = hashlib.sha256(f"{now_iso}:{os.getpid()}:{turn_counter}".encode("utf-8")).hexdigest()[:6]
        run_id = format_utc_iso(now).replace("-", "").replace(":", "") + f"-{suffix}"
        run_dir = os.path.join(state_dir, "runs", run_id)
        os.makedirs(run_dir, exist_ok=True)

        manifest_packets: list[dict[str, Any]] = []
        for pkt_id in sorted(packet_buckets.keys()):
            b = packet_buckets[pkt_id]
            rel_pkt = f"packets/{b['tier']}/{b['projectId']}.json"
            pkt_abs = os.path.join(run_dir, rel_pkt)
            atomic_write_json(
                pkt_abs,
                {
                    "schemaVersion": SCHEMA_VERSION,
                    "runId": run_id,
                    "packetId": pkt_id,
                    "tier": b["tier"],
                    "projectId": b["projectId"],
                    "remoteKey": b["remoteKey"],
                    "currentMemoryIndex": b["currentMemoryIndex"],
                    "existingTopics": b["existingTopics"],
                    "sessions": b["sessions"],
                },
            )
            manifest_packets.append(
                {
                    "packetId": pkt_id,
                    "tier": b["tier"],
                    "projectId": b["projectId"],
                    "remoteKey": b["remoteKey"],
                    "packetPath": rel_pkt,
                }
            )

        manifest_path = os.path.join(run_dir, "packet.json")
        manifest = {
            "schemaVersion": SCHEMA_VERSION,
            "runId": run_id,
            "baseHeadSha": base_head_sha,
            "backlogSessions": backlog_sessions,
            "backlogBytes": backlog_bytes,
            "droppedOnlyAdvances": dropped_only_advances,
            "packets": manifest_packets,
        }
        atomic_write_json(manifest_path, manifest)

        lease_payload = {
            "schemaVersion": SCHEMA_VERSION,
            "runId": run_id,
            "startedAt": now_iso,
            "expiresAt": format_utc_iso(now + LEASE_TTL_SECONDS),
            "baseHeadSha": base_head_sha,
            "committedSha": None,
            "localApplied": False,
            "packetManifestPath": manifest_path,
        }
        atomic_write_json(os.path.join(state_dir, "active_run.json"), lease_payload)
        store.update_health_on_prepare(dream_state, outcome="ready", now_iso=now_iso, oldest_pending_at=oldest_pending)
        store.save_dream_state(state_dir, dream_state)

        return {
            "status": "READY",
            "exitCode": 0,
            "runId": run_id,
            "manifestPath": manifest_path,
            "backlogSessions": backlog_sessions,
            "backlogBytes": backlog_bytes,
            "packets": manifest_packets,
        }
    finally:
        lock.release()


def _load_candidates_files(
    *,
    run_dir: str,
    run_id: str,
    expected_tiers: set[str],
    explicit_candidates: list[str] | None,
) -> tuple[bool, list[dict[str, Any]] | None, str | None]:
    """Load candidates.json or tier-scoped candidates-<tier>.json enforcing Finding #9 completeness."""
    loaded: list[tuple[str | None, dict[str, Any]]] = []

    if explicit_candidates:
        paths = [os.path.abspath(p) for p in explicit_candidates]
    else:
        combined = os.path.join(run_dir, "candidates.json")
        tier_files = {t: os.path.join(run_dir, f"candidates-{t}.json") for t in ("synced", "local-only") if os.path.exists(os.path.join(run_dir, f"candidates-{t}.json"))}
        if os.path.exists(combined) and tier_files:
            return False, None, "Coexisting candidates.json and candidates-<tier>.json is forbidden."
        if os.path.exists(combined):
            if len(expected_tiers) > 1:
                return False, None, "Dual-tier run requires candidates-synced.json and candidates-local-only.json (not combined candidates.json)."
            paths = [combined]
        elif tier_files:
            missing_tiers = sorted(expected_tiers - set(tier_files.keys()))
            if missing_tiers:
                return False, None, f"Missing tier candidate file(s): {', '.join(f'candidates-{t}.json' for t in missing_tiers)}."
            paths = [tier_files[t] for t in sorted(tier_files.keys())]
        else:
            return False, None, f"No candidates JSON file found in {run_dir}."

    # Also guard explicit paths against mixing candidates.json + per-tier files or incomplete dual-tier
    names = {os.path.basename(p) for p in paths}
    if "candidates.json" in names and any(n in names for n in ("candidates-synced.json", "candidates-local-only.json")):
        return False, None, "Coexisting candidates.json and candidates-<tier>.json is forbidden."
    if len(expected_tiers) > 1:
        need = {f"candidates-{t}.json" for t in expected_tiers}
        if not need.issubset(names):
            return False, None, "Dual-tier run requires both candidates-synced.json and candidates-local-only.json."

    for path in paths:
        if not os.path.isfile(path):
            return False, None, f"Candidates file not found: {path}"
        data = load_json_dict(path)
        if data is None:
            return False, None, f"Malformed candidates JSON: {path}"
        if data.get("runId") != run_id:
            return False, None, f"Candidates runId {data.get('runId')!r} != {run_id!r} in {path}"
        base = os.path.basename(path)
        file_tier: str | None = None
        if base == "candidates-synced.json":
            file_tier = "synced"
        elif base == "candidates-local-only.json":
            file_tier = "local-only"
        loaded.append((file_tier, data))
    return True, loaded, None  # type: ignore[return-value]


def _validate_and_partition_candidates(
    *,
    loaded_files: list[tuple[str | None, dict[str, Any]]],
    manifest: dict[str, Any],
    memory_dir: str,
    blocklist: list[str],
    allow_phase2: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Validate candidate ops/proposals; return (valid_ops, valid_proposals, quarantine_entries, total_proposed)."""
    packet_index: dict[str, dict[str, Any]] = {}
    turn_roles_by_pkt: dict[str, dict[str, str]] = {}
    run_dir = os.path.dirname(manifest.get("_manifestPath") or "")

    for pinfo in manifest.get("packets") or []:
        pkt_id = pinfo["packetId"]
        packet_index[pkt_id] = pinfo
        pkt_data = load_json_dict(os.path.join(run_dir, pinfo["packetPath"])) or {}
        t_roles: dict[str, str] = {}
        for sess in pkt_data.get("sessions") or []:
            for tr in sess.get("turns") or []:
                t_roles[tr["turnId"]] = tr["role"]
        turn_roles_by_pkt[pkt_id] = t_roles

    valid_ops: list[dict[str, Any]] = []
    valid_proposals: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    total_proposed = 0

    for file_tier, data in loaded_files:
        raw_ops = data.get("operations")
        if not isinstance(raw_ops, list):
            quarantined.append({"operation": "operations", "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": "operations must be a list"})
            total_proposed += 1
            raw_ops = []

        for op in raw_ops:
            total_proposed += 1
            if not isinstance(op, dict):
                quarantined.append({"operation": "op", "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": "non-object operation"})
                continue
            op_name = op.get("op")
            pkt_id = op.get("packetId")
            pid = op.get("projectId")
            slug = op.get("slug")
            prov = op.get("provenance")
            src_turns = op.get("sourceTurnIds")
            label = f"{op_name}:{pid}/{slug}"

            if op_name not in ("upsert_topic", "archive_topic", "promote_global"):
                quarantined.append({"operation": label, "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": f"unknown op {op_name!r}"})
                continue
            if pkt_id not in packet_index:
                quarantined.append({"operation": label, "ruleId": "POLICY-PATH", "category": "policy", "redactedPreview": f"unknown packetId {pkt_id!r}"})
                continue
            pkt_meta = packet_index[pkt_id]
            pkt_tier = pkt_meta["tier"]
            pkt_pid = pkt_meta["projectId"]
            if file_tier is not None and pkt_tier != file_tier:
                quarantined.append({"operation": label, "ruleId": "POLICY-TIER", "category": "policy", "redactedPreview": f"packet {pkt_id} disallowed in candidates-{file_tier}.json"})
                continue
            if not isinstance(pid, str) or (pid != GLOBAL_PROJECT_ID and store.validate_project_id(pid) is not None):
                quarantined.append({"operation": label, "ruleId": "POLICY-PATH", "category": "policy", "redactedPreview": f"invalid projectId {pid!r}"})
                continue
            if pid != pkt_pid:
                quarantined.append({"operation": label, "ruleId": "POLICY-PATH", "category": "policy", "redactedPreview": f"projectId {pid!r} != packet projectId {pkt_pid!r}"})
                continue
            slug_err = store.validate_slug(str(slug or ""))
            if slug_err:
                quarantined.append({"operation": label, "ruleId": "POLICY-PATH", "category": "policy", "redactedPreview": slug_err})
                continue
            if prov not in ("user_explicit", "verified_outcome"):
                quarantined.append({"operation": label, "ruleId": "POLICY-PROVENANCE", "category": "policy", "redactedPreview": f"invalid provenance {prov!r}"})
                continue
            if not isinstance(src_turns, list) or not src_turns or not all(isinstance(t, str) and t in turn_roles_by_pkt[pkt_id] for t in src_turns):
                quarantined.append({"operation": label, "ruleId": "POLICY-PROVENANCE", "category": "policy", "redactedPreview": "missing or unknown sourceTurnIds"})
                continue

            if op_name == "promote_global":
                if pkt_tier != "synced":
                    quarantined.append({"operation": label, "ruleId": "POLICY-TIER", "category": "policy", "redactedPreview": "local-only packet cannot promote_global"})
                    continue
                if prov != "user_explicit" or not any(turn_roles_by_pkt[pkt_id][t] == "user_explicit" for t in src_turns):
                    quarantined.append({"operation": label, "ruleId": "POLICY-PROVENANCE", "category": "policy", "redactedPreview": "promote_global requires user_explicit provenance and turn"})
                    continue

            if op_name == "promote_global" or pkt_pid == GLOBAL_PROJECT_ID:
                sub_root = os.path.join(memory_dir, "topics")
            else:
                sub = "projects" if pkt_tier == "synced" else "local-projects"
                sub_root = os.path.join(memory_dir, sub, pkt_pid)
            target_file = os.path.join(sub_root, f"{slug}.md")
            if not is_inside_dir(canonicalize_path(target_file), canonicalize_path(sub_root)):
                quarantined.append({"operation": label, "ruleId": "POLICY-PATH", "category": "policy", "redactedPreview": f"target escapes scope dir: {slug}.md"})
                continue

            if op_name in ("upsert_topic", "promote_global"):
                title = op.get("title")
                summary = op.get("summary")
                anchors = op.get("anchors")
                body = op.get("bodyMarkdown")
                if (
                    not isinstance(title, str)
                    or not title.strip()
                    or not isinstance(summary, str)
                    or not isinstance(anchors, list)
                    or not all(isinstance(a, str) for a in anchors)
                    or not isinstance(body, str)
                ):
                    quarantined.append({"operation": label, "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": "missing title/summary/anchors/bodyMarkdown"})
                    continue
                text_check = "\n".join([title, summary, *anchors, body])
                sec_hits = sanitizer.scan_text(text_check, blocklist=blocklist, file_label=label)
                if sec_hits:
                    for hit in sec_hits:
                        d = hit.to_dict()
                        d["operation"] = label
                        quarantined.append(d)
                    continue
                norm_op = dict(op)
                norm_op["_tier"] = "synced" if op_name == "promote_global" else pkt_tier
                norm_op["_remoteKey"] = pkt_meta.get("remoteKey")
                valid_ops.append(norm_op)
            else:
                # archive_topic requires existing topic file
                if not os.path.isfile(target_file):
                    quarantined.append({"operation": label, "ruleId": "POLICY-MISSING-TARGET", "category": "policy", "redactedPreview": f"archive_topic target missing: {slug}.md"})
                    continue
                norm_op = dict(op)
                norm_op["_tier"] = pkt_tier
                norm_op["_remoteKey"] = pkt_meta.get("remoteKey")
                valid_ops.append(norm_op)

        if allow_phase2:
            raw_props = data.get("proposals")
            if raw_props is None:
                raw_props = []
            elif not isinstance(raw_props, list):
                quarantined.append({"operation": "proposals", "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": "proposals must be a list"})
                total_proposed += 1
                raw_props = []
            for prop in raw_props:
                total_proposed += 1
                if not isinstance(prop, dict):
                    quarantined.append({"operation": "proposal", "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": "non-object proposal"})
                    continue
                pkt_id = prop.get("packetId")
                target = prop.get("target")
                rationale = prop.get("rationale")
                learn_cmd = prop.get("learnCommand")
                src_turns = prop.get("sourceTurnIds")
                label = f"proposal:{target}"
                if pkt_id not in packet_index:
                    quarantined.append({"operation": label, "ruleId": "POLICY-PATH", "category": "policy", "redactedPreview": f"unknown packetId {pkt_id!r}"})
                    continue
                pkt_meta = packet_index[pkt_id]
                if file_tier is not None and pkt_meta["tier"] != file_tier:
                    quarantined.append({"operation": label, "ruleId": "POLICY-TIER", "category": "policy", "redactedPreview": f"packet {pkt_id} disallowed in candidates-{file_tier}.json"})
                    continue
                if pkt_meta["tier"] != "synced":
                    quarantined.append({"operation": label, "ruleId": "POLICY-TIER", "category": "policy", "redactedPreview": "local-only packet cannot emit proposals"})
                    continue
                if (
                    target not in ("rule", "skill", "plugin")
                    or not isinstance(rationale, str)
                    or not rationale.strip()
                    or not isinstance(learn_cmd, str)
                    or not learn_cmd.strip()
                    or governance.normalize_learn_command(learn_cmd) == "/learn"
                ):
                    quarantined.append({"operation": label, "ruleId": "POLICY-SCHEMA", "category": "policy", "redactedPreview": "invalid proposal fields"})
                    continue
                if not isinstance(src_turns, list) or not src_turns or not all(isinstance(t, str) and t in turn_roles_by_pkt[pkt_id] for t in src_turns):
                    quarantined.append({"operation": label, "ruleId": "POLICY-PROVENANCE", "category": "policy", "redactedPreview": "missing or unknown sourceTurnIds"})
                    continue
                sec_hits = sanitizer.scan_text(f"{rationale}\n{learn_cmd}", blocklist=blocklist, file_label=label)
                if sec_hits:
                    for hit in sec_hits:
                        d = hit.to_dict()
                        d["operation"] = label
                        quarantined.append(d)
                    continue
                norm_prop = dict(prop)
                norm_prop["_projectId"] = pkt_meta["projectId"]
                valid_proposals.append(norm_prop)

    return valid_ops, valid_proposals, quarantined, total_proposed


def _compute_target_writes(
    *,
    ops: list[dict[str, Any]],
    cfg: dict[str, Any],
    memory_dir: str,
    today: str,
) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, Any]], list[str]]:
    """Compute desired UTF-8 file contents for (synced_rel_writes, local_rel_writes, reg_updates, updated_topics)."""
    g_bytes, p_bytes = clamp_inject_budgets(cfg)
    reg = store.load_portable_registry(memory_dir)
    reg_projects = dict(reg.get("projects") or {})

    global_topics = store.scan_topics_in_dir(os.path.join(memory_dir, "topics"))
    synced_proj_topics: dict[str, dict[str, dict[str, Any]]] = {}
    local_proj_topics: dict[str, dict[str, dict[str, Any]]] = {}
    synced_writes: dict[str, str] = {}
    local_writes: dict[str, str] = {}
    updated_topics: list[str] = []
    touched_global = False
    touched_synced_pids: set[str] = set()
    touched_local_pids: set[str] = set()

    def _get_proj_topics(tier: str, pid: str) -> dict[str, dict[str, Any]]:
        cache = synced_proj_topics if tier == "synced" else local_proj_topics
        if pid not in cache:
            sub = "projects" if tier == "synced" else "local-projects"
            cache[pid] = store.scan_topics_in_dir(os.path.join(memory_dir, sub, pid))
        return cache[pid]

    for op in ops:
        op_name = op["op"]
        tier = op["_tier"]
        pid = GLOBAL_PROJECT_ID if op_name == "promote_global" else op["projectId"]
        slug = op["slug"]

        is_global = pid == GLOBAL_PROJECT_ID
        if is_global:
            touched_global = True
            tmap = global_topics
            rel_topic = f"topics/{slug}.md"
            abs_topic = os.path.join(memory_dir, "topics", f"{slug}.md")
            scope = "global"
        elif tier == "synced":
            touched_synced_pids.add(pid)
            tmap = _get_proj_topics("synced", pid)
            rel_topic = f"projects/{pid}/{slug}.md"
            abs_topic = os.path.join(memory_dir, "projects", pid, f"{slug}.md")
            scope = "project"
            if pid not in reg_projects:
                reg_projects[pid] = {"tier": "synced", "remoteKey": op.get("_remoteKey"), "promotedAt": None}
                touched_global = True
        else:
            touched_local_pids.add(pid)
            tmap = _get_proj_topics("local-only", pid)
            rel_topic = f"local-projects/{pid}/{slug}.md"
            abs_topic = os.path.join(memory_dir, "local-projects", pid, f"{slug}.md")
            scope = "project"

        if op_name in ("upsert_topic", "promote_global"):
            content = store.render_topic_markdown(
                op["title"],
                {
                    "schema_version": SCHEMA_VERSION,
                    "scope": scope,
                    "updated": today,
                    "status": "active",
                    "summary": op["summary"],
                    "anchors": op["anchors"],
                },
                op["bodyMarkdown"],
            )
            tmap[slug] = {
                "slug": slug,
                "title": op["title"].strip(),
                "summary": op["summary"].strip(),
                "updated": today,
                "status": "active",
                "anchors": list(op["anchors"]),
            }
        else:
            existing_raw = ""
            with open(abs_topic, "r", encoding="utf-8", errors="replace") as f:
                existing_raw = f.read()
            meta, title, body = store.extract_topic_title_and_body(existing_raw, slug)
            meta["updated"] = today
            meta["status"] = "archived"
            content = store.render_topic_markdown(title, meta, body)
            tmap[slug] = {
                "slug": slug,
                "title": title,
                "summary": str(meta.get("summary", "")),
                "updated": today,
                "status": "archived",
                "anchors": list(meta.get("anchors") or []),
            }

        if tier == "synced" or is_global:
            synced_writes[rel_topic] = content
            updated_topics.append(rel_topic)
        else:
            local_writes[rel_topic] = content

    # Render synced project MEMORY.md & index-archive.md
    for pid in sorted(touched_synced_pids):
        p_idx, p_arch = store.render_project_indexes(
            project_id=pid,
            topics=synced_proj_topics[pid],
            max_bytes=p_bytes,
            updated=today,
        )
        synced_writes[f"projects/{pid}/MEMORY.md"] = p_idx
        synced_writes[f"projects/{pid}/index-archive.md"] = p_arch
        touched_global = True

    # Render local-only project MEMORY.md & index-archive.md
    for pid in sorted(touched_local_pids):
        p_idx, p_arch = store.render_project_indexes(
            project_id=pid,
            topics=local_proj_topics[pid],
            max_bytes=p_bytes,
            updated=today,
        )
        local_writes[f"local-projects/{pid}/MEMORY.md"] = p_idx
        local_writes[f"local-projects/{pid}/index-archive.md"] = p_arch

    # Update global MEMORY.md & topics/index-archive.md if global or any synced project changed
    if touched_global:
        proj_meta_map: dict[str, dict[str, Any]] = {}
        projects_dir = os.path.join(memory_dir, "projects")
        all_synced_pids = set(reg_projects.keys())
        if os.path.isdir(projects_dir):
            for entry in os.scandir(projects_dir):
                if entry.is_dir():
                    all_synced_pids.add(entry.name)
        for pid in sorted(all_synced_pids):
            p_topics = _get_proj_topics("synced", pid)
            proj_meta_map[pid] = {
                "projectId": pid,
                "updated": store.compute_synced_project_updated(memory_dir, pid, p_topics, today),
            }

        g_idx, g_arch = store.render_global_indexes(
            topics=global_topics,
            projects=proj_meta_map,
            max_bytes=g_bytes,
            updated=today,
        )
        synced_writes["MEMORY.md"] = g_idx
        synced_writes["topics/index-archive.md"] = g_arch

    return synced_writes, local_writes, reg_projects, updated_topics


def apply(
    config_dir: str,
    *,
    run_id: str,
    candidates_paths: list[str] | None = None,
    force_compact: bool = False,
    dry_run: bool = False,
    now_ts: float | None = None,
    phase2_governance: Callable[..., tuple[dict[str, str], dict[str, Any]]] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run Stage 3 dream apply with crash recovery, shrink guard, backups, and cursor advance."""
    now = now_ts if now_ts is not None else time.time()
    now_iso = format_utc_iso(now)
    today = now_iso[:10]
    cfg = load_config(os.path.join(config_dir, "config.json"))
    if cfg is None or not str(cfg.get("memoryDir") or "").strip():
        return 2, {"status": "ERROR", "error": "Missing or invalid config.json"}

    memory_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    state_dir = os.path.join(config_dir, "state")
    blocklist = sanitizer.load_blocklist(os.path.join(config_dir, "pii_blocklist.txt"))
    allow_phase2 = cfg.get("governanceEnabled", True) is not False
    gov_fn = phase2_governance if phase2_governance is not None else governance.apply_governance

    try:
        lock = ProcessLock(state_dir, now_fn=lambda: now)
        lock.__enter__()
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}

    try:
        lease = read_active_lease(state_dir)
        dream_state = store.load_dream_state(state_dir)
        if lease is None or lease.get("runId") != run_id:
            return 2, {"status": "ERROR", "error": f"Unknown or inactive runId {run_id!r}"}

        if not os.path.isdir(memory_dir):
            msg = f"memoryDir does not exist: {memory_dir}"
            if not dry_run:
                store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=msg)
                store.save_dream_state(state_dir, dream_state)
            return 2, {"status": "ERROR", "error": msg}

        base_head_sha = lease.get("baseHeadSha")
        committed_sha = lease.get("committedSha")
        if committed_sha is None:
            adopted = git_ops.check_head_for_run_trailer(memory_dir, run_id, base_head_sha)
            if adopted is not None:
                committed_sha = adopted
                if not dry_run:
                    lease["committedSha"] = committed_sha
                    atomic_write_json(os.path.join(state_dir, "active_run.json"), lease)

        # Check lease expiration ONLY when not already committed/adopted
        if committed_sha is None:
            exp_ts = parse_utc_iso(str(lease.get("expiresAt", "")))
            if exp_ts is not None and now > exp_ts:
                if not dry_run:
                    store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg="active lease expired")
                    store.save_dream_state(state_dir, dream_state)
                return 2, {"status": "ERROR", "error": f"Lease expired for run {run_id}"}

        run_dir = os.path.join(state_dir, "runs", run_id)
        manifest_path = str(lease.get("packetManifestPath") or os.path.join(run_dir, "packet.json"))
        manifest = load_json_dict(manifest_path)
        if manifest is None or manifest.get("runId") != run_id:
            msg = f"Missing or corrupt packet.json for run {run_id}"
            if not dry_run:
                store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=msg)
                store.save_dream_state(state_dir, dream_state)
            return 2, {"status": "ERROR", "error": msg}
        manifest["_manifestPath"] = manifest_path

        expected_tiers = {str(p.get("tier")) for p in (manifest.get("packets") or []) if p.get("tier")}
        ok_cands, loaded_files, cands_err = _load_candidates_files(
            run_dir=run_dir,
            run_id=run_id,
            expected_tiers=expected_tiers,
            explicit_candidates=candidates_paths,
        )
        if not ok_cands or loaded_files is None:
            if not dry_run:
                store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=cands_err)
                store.save_dream_state(state_dir, dream_state)
            return 2, {"status": "ERROR", "error": cands_err}

        valid_ops, valid_proposals, quarantined, total_proposed = _validate_and_partition_candidates(
            loaded_files=loaded_files,
            manifest=manifest,
            memory_dir=memory_dir,
            blocklist=blocklist,
            allow_phase2=allow_phase2,
        )

        # Total-quarantine gate (>0 proposed, 0 surviving)
        if total_proposed > 0 and not valid_ops and not valid_proposals:
            if not dry_run:
                sanitizer.append_quarantine_entries(state_dir, quarantined, now_iso=now_iso, blocklist=blocklist)
                store.update_health_on_apply(
                    dream_state,
                    run_id=run_id,
                    now_iso=now_iso,
                    ok=False,
                    error_msg="total-quarantine: all candidate operations/proposals rejected",
                )
                store.save_dream_state(state_dir, dream_state)
            return 1, {"status": "TOTAL_QUARANTINE", "runId": run_id, "quarantinedOps": len(quarantined)}

        synced_writes, local_writes, reg_projects, updated_topics = _compute_target_writes(
            ops=valid_ops, cfg=cfg, memory_dir=memory_dir, today=today
        )

        # Collect sessions & counts across all packets
        pkt_sessions: list[dict[str, Any]] = []
        for pinfo in manifest.get("packets") or []:
            pdata = load_json_dict(os.path.join(run_dir, pinfo["packetPath"])) or {}
            for s in pdata.get("sessions") or []:
                pkt_sessions.append(s)

        applied_proposals_count = int(lease.get("appliedProposalsCount", len(valid_proposals) if allow_phase2 else 0))

        # Branch A vs crash recovery checks
        if committed_sha is None:
            clean, dirty_detail = git_ops.is_clean_tree(memory_dir)
            if not clean:
                if not dry_run:
                    store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=f"dirty tree: {dirty_detail}")
                    store.save_dream_state(state_dir, dream_state)
                return 2, {"status": "ERROR", "error": f"<memoryDir> working tree is dirty: {dirty_detail}"}
            cur_head = git_ops.get_head_sha(memory_dir)
            if cur_head != base_head_sha:
                msg = f"HEAD diverged ({cur_head} != expected baseHeadSha {base_head_sha})"
                if not dry_run:
                    store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=msg)
                    store.save_dream_state(state_dir, dream_state)
                return 2, {"status": "ERROR", "error": msg}

            # Phase 2 governance files merge cleanly into synced_writes before shrink check / commit
            if allow_phase2:
                gov_kwargs: dict[str, Any] = {
                    "memory_dir": memory_dir,
                    "run_id": run_id,
                    "today": today,
                    "sessions_processed": len(pkt_sessions),
                    "synced_topics_updated": list(updated_topics),
                    "proposals": valid_proposals,
                }
                if phase2_governance is None:
                    gov_kwargs["blocklist"] = blocklist
                gov_writes, gov_meta = gov_fn(**gov_kwargs)
                if isinstance(gov_meta, dict) and "appliedProposalsCount" in gov_meta:
                    applied_proposals_count = int(gov_meta["appliedProposalsCount"])
                synced_writes.update(gov_writes)

            # Pre-validate ALL MEMORY.md & upsert_topic targets against >50% shrink guard before writing
            all_writes = {**synced_writes, **local_writes}
            for rel_p, new_content in all_writes.items():
                if rel_p.endswith("index-archive.md") or rel_p.startswith("governance/"):
                    continue
                abs_p = os.path.join(memory_dir, rel_p)
                if os.path.isfile(abs_p):
                    existing_bytes = os.path.getsize(abs_p)
                    shrink_err = store.check_shrink_guard(
                        existing_bytes=existing_bytes,
                        new_bytes=len(new_content.encode("utf-8")),
                        force=force_compact,
                        target_label=rel_p,
                    )
                    if shrink_err:
                        if not dry_run:
                            store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=shrink_err)
                            store.save_dream_state(state_dir, dream_state)
                        return 1, {"status": "SHRINK_GUARD", "error": shrink_err}

            if dry_run:
                return 0, {
                    "status": "DRY_RUN",
                    "runId": run_id,
                    "syncedWrites": sorted(synced_writes.keys()),
                    "localWrites": sorted(local_writes.keys()),
                    "quarantinedOps": len(quarantined),
                }

            # Execute synced writes & commit with snapshot rollback on failure
            if synced_writes:
                old_reg = store.load_portable_registry(memory_dir)
                changed_reg = old_reg.get("projects") != reg_projects
                stage_list = list(synced_writes.keys()) + ([".portable-memory.json"] if changed_reg else [])
                pre_snapshots = _snapshot_rel_paths(memory_dir, stage_list)
                new_sub_dirs = [
                    os.path.join(memory_dir, "projects", pid)
                    for pid in {
                        rp.split("/")[1]
                        for rp in synced_writes
                        if rp.startswith("projects/") and rp.count("/") >= 2
                    }
                    if not os.path.exists(os.path.join(memory_dir, "projects", pid))
                ]
                for gov_rel in (("governance", "archive"), ("governance",)):
                    gdir = os.path.join(memory_dir, *gov_rel)
                    if not os.path.exists(gdir):
                        new_sub_dirs.append(gdir)
                try:
                    for rel_p, content in synced_writes.items():
                        atomic_write_text(os.path.join(memory_dir, rel_p), content)
                    if changed_reg:
                        store.save_portable_registry(memory_dir, {"schemaVersion": SCHEMA_VERSION, "projects": reg_projects})
                    c_msg = git_ops.format_dream_commit_message(
                        run_id=run_id,
                        sessions_processed=len(pkt_sessions),
                        topics_updated=updated_topics,
                    )
                    sha, err = git_ops.stage_and_commit_paths(memory_dir, stage_list, c_msg)
                except Exception as exc:
                    sha, err = None, str(exc)
                if sha is None:
                    _restore_rel_paths(memory_dir, pre_snapshots)
                    git_ops.run_git(memory_dir, ["reset", "HEAD", "--", *stage_list])
                    for dpath in new_sub_dirs:
                        if os.path.isdir(dpath) and not os.listdir(dpath):
                            store.rmtree_readonly(dpath)
                    store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=err)
                    store.save_dream_state(state_dir, dream_state)
                    return 2, {"status": "ERROR", "error": err}
                committed_sha = sha
            else:
                committed_sha = "NO_GIT_DIFF"

            lease["committedSha"] = committed_sha
            lease["appliedProposalsCount"] = applied_proposals_count
            atomic_write_json(os.path.join(state_dir, "active_run.json"), lease)
        else:
            # Branch B: crash recovery
            if committed_sha != "NO_GIT_DIFF":
                cur_head = git_ops.get_head_sha(memory_dir)
                if cur_head != committed_sha:
                    msg = f"Crash recovery aborted: HEAD {cur_head} != committedSha {committed_sha}"
                    if not dry_run:
                        store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=False, error_msg=msg)
                        store.save_dream_state(state_dir, dream_state)
                    return 2, {"status": "ERROR", "error": msg}

        if dry_run:
            return 0, {
                "status": "DRY_RUN",
                "runId": run_id,
                "committedSha": committed_sha,
                "localWrites": sorted(local_writes.keys()),
                "quarantinedOps": len(quarantined),
            }

        # Apply local-only writes once with backup safety
        local_applied = bool(lease.get("localApplied"))
        if not local_applied and local_writes:
            local_pids = sorted({op["projectId"] for op in valid_ops if op["_tier"] == "local-only"})
            store.backup_local_projects(state_dir, memory_dir, run_id, local_pids)
            for rel_p, content in local_writes.items():
                atomic_write_text(os.path.join(memory_dir, rel_p), content)
            local_applied = True
            lease["localApplied"] = True
            atomic_write_json(os.path.join(state_dir, "active_run.json"), lease)

        if quarantined:
            sanitizer.append_quarantine_entries(state_dir, quarantined, now_iso=now_iso, blocklist=blocklist)

        # Advance cursors & optionally record cursorHistory if <memoryDir> changed
        cursors = dream_state.setdefault("cursors", {})
        previous_offsets: dict[str, int] = {}
        for s in pkt_sessions:
            cid = s["conversationId"]
            prev_c = cursors.get(cid) or {}
            previous_offsets[cid] = int(prev_c.get("byteOffset", s.get("startByteOffset", 0)))
            sess_file = load_json_dict(os.path.join(state_dir, "sessions", f"{sanitize_conv_id(cid)}.json")) or {}
            cursors[cid] = {
                "transcriptPath": s.get("transcriptPath") or prev_c.get("transcriptPath") or sess_file.get("transcriptPath") or "",
                "byteOffset": int(s["nextByteOffset"]),
                "lastSeenAt": now_iso,
                "lastTranscriptMtime": float(s.get("lastTranscriptMtime") or prev_c.get("lastTranscriptMtime") or 0.0),
                "retired": False,
            }
        for cid, drop_c in (manifest.get("droppedOnlyAdvances") or {}).items():
            cursors[cid] = drop_c

        modified_memory_dir = (committed_sha not in (None, "NO_GIT_DIFF")) or local_applied
        if modified_memory_dir and previous_offsets and not any(
            h.get("runId") == run_id for h in (dream_state.get("cursorHistory") or [])
        ):
            store.record_cursor_history(
                dream_state, run_id=run_id, applied_at=now_iso, previous_offsets=previous_offsets
            )

        store.update_health_on_apply(dream_state, run_id=run_id, now_iso=now_iso, ok=True)
        store.save_dream_state(state_dir, dream_state)

        store.rmtree_readonly(run_dir)
        lease_file = os.path.join(state_dir, "active_run.json")
        if os.path.exists(lease_file):
            os.unlink(lease_file)

        return 0, {
            "status": "APPLIED",
            "runId": run_id,
            "committedSha": committed_sha,
            "localApplied": local_applied,
            "appliedOps": len(valid_ops),
            "appliedProposals": applied_proposals_count,
            "quarantinedOps": len(quarantined),
        }
    finally:
        lock.release()


def abort_run(config_dir: str, *, run_id: str | None = None, force: bool = False) -> tuple[int, dict[str, Any]]:
    state_dir = os.path.join(config_dir, "state")
    try:
        lock = ProcessLock(state_dir)
        lock.__enter__()
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}
    try:
        lease = read_active_lease(state_dir)
        if lease is None:
            if run_id:
                return 2, {"status": "ERROR", "error": f"Unknown or inactive runId {run_id!r}"}
            return 0, {"status": "NO_ACTIVE_RUN"}
        cur_id = str(lease.get("runId") or "")
        if run_id and run_id != cur_id:
            return 2, {"status": "ERROR", "error": f"--run {run_id!r} mismatches active run {cur_id!r}"}
        mem_dir = _configured_memory_dir(config_dir)
        if _lease_effective_committed_sha(lease, mem_dir) is not None and not force:
            return 2, {"status": "ERROR", "error": f"Active run {cur_id} already has committedSha; pass --force to abort."}
        store.rmtree_readonly(os.path.join(state_dir, "runs", cur_id))
        lease_file = os.path.join(state_dir, "active_run.json")
        if os.path.exists(lease_file):
            os.unlink(lease_file)
        return 0, {"status": "ABORTED", "runId": cur_id}
    finally:
        lock.release()


def retry_dead_letter(config_dir: str, *, conv_id: str | None = None, clear_all: bool = False) -> tuple[int, dict[str, Any]]:
    state_dir = os.path.join(config_dir, "state")
    try:
        lock = ProcessLock(state_dir)
        lock.__enter__()
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}
    try:
        lease = read_active_lease(state_dir)
        blocking, reason = is_lease_blocking(lease, memory_dir=_configured_memory_dir(config_dir))
        if blocking:
            return 2, {"status": "ERROR", "error": reason}
        ds = store.load_dream_state(state_dir)
        dl = ds.setdefault("deadLetter", {})
        cleared: list[str] = []
        if clear_all:
            cleared = sorted(dl.keys())
            dl.clear()
        elif conv_id:
            if conv_id in dl:
                del dl[conv_id]
                cleared = [conv_id]
            else:
                return 2, {"status": "ERROR", "error": f"Conversation {conv_id!r} not found in deadLetter."}
        else:
            return 2, {"status": "ERROR", "error": "Provide <conversation-id> or --all."}
        store.save_dream_state(state_dir, ds)
        return 0, {"status": "CLEARED", "cleared": cleared}
    finally:
        lock.release()


def _refresh_global_index_and_commit(
    *,
    memory_dir: str,
    cfg: dict[str, Any],
    commit_msg: str,
    extra_stage: list[str],
    reg_projects: dict[str, Any],
) -> tuple[int, str | None, str | None]:
    g_bytes, _ = clamp_inject_budgets(cfg)
    today = format_utc_iso()[:10]
    global_topics = store.scan_topics_in_dir(os.path.join(memory_dir, "topics"))
    proj_meta_map: dict[str, dict[str, Any]] = {}
    projects_dir = os.path.join(memory_dir, "projects")
    pids = set(reg_projects.keys())
    if os.path.isdir(projects_dir):
        for entry in os.scandir(projects_dir):
            if entry.is_dir():
                pids.add(entry.name)
    for pid in sorted(pids):
        tmap = store.scan_topics_in_dir(os.path.join(projects_dir, pid))
        proj_meta_map[pid] = {
            "projectId": pid,
            "updated": store.compute_synced_project_updated(memory_dir, pid, tmap, today),
        }
    g_idx, g_arch = store.render_global_indexes(
        topics=global_topics, projects=proj_meta_map, max_bytes=g_bytes, updated=today
    )
    index_paths = ["MEMORY.md", "topics/index-archive.md", ".portable-memory.json"]
    pre_index_snaps = _snapshot_rel_paths(memory_dir, index_paths)
    stage_paths = sorted(set([*extra_stage, *index_paths]))
    try:
        store.atomic_write_text(os.path.join(memory_dir, "MEMORY.md"), g_idx)
        store.atomic_write_text(os.path.join(memory_dir, "topics", "index-archive.md"), g_arch)
        store.save_portable_registry(memory_dir, {"schemaVersion": SCHEMA_VERSION, "projects": reg_projects})
        sha, err = git_ops.stage_and_commit_paths(memory_dir, stage_paths, commit_msg)
    except Exception as exc:
        sha, err = None, str(exc)
    if sha is None:
        _restore_rel_paths(memory_dir, pre_index_snaps)
        git_ops.run_git(memory_dir, ["reset", "HEAD", "--", *stage_paths])
        return 2, None, err
    return 0, sha, None


def project_promote(config_dir: str, project_id: str) -> tuple[int, dict[str, Any]]:
    pid_err = store.validate_project_id(project_id)
    if pid_err:
        return 2, {"status": "ERROR", "error": pid_err}
    cfg = load_config(os.path.join(config_dir, "config.json"))
    if not cfg or not cfg.get("memoryDir"):
        return 2, {"status": "ERROR", "error": "Missing config.json"}
    memory_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    if not os.path.isdir(memory_dir):
        return 2, {"status": "ERROR", "error": f"memoryDir does not exist: {memory_dir}"}
    state_dir = os.path.join(config_dir, "state")
    blocklist = sanitizer.load_blocklist(os.path.join(config_dir, "pii_blocklist.txt"))
    try:
        with ProcessLock(state_dir):
            blocking, reason = is_lease_blocking(read_active_lease(state_dir), memory_dir=memory_dir)
            if blocking:
                return 2, {"status": "ERROR", "error": reason}
            clean, dirty = git_ops.is_clean_tree(memory_dir)
            if not clean:
                return 2, {"status": "ERROR", "error": f"Dirty working tree: {dirty}"}
            src = os.path.join(memory_dir, "local-projects", project_id)
            dst = os.path.join(memory_dir, "projects", project_id)
            if not os.path.isdir(src):
                return 2, {"status": "ERROR", "error": f"local-projects/{project_id} not found"}
            if os.path.exists(dst):
                return 2, {"status": "ERROR", "error": f"projects/{project_id} already exists; use project migrate"}
            hits = sanitizer.scan_path(src, blocklist=blocklist)
            if hits:
                return 1, {"status": "FINDINGS", "findings": [h.to_dict() for h in hits]}

            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copytree(src, dst)
            staged = [f"projects/{project_id}/{e.name}" for e in os.scandir(dst) if e.is_file()]
            reg = store.load_portable_registry(memory_dir)
            projects = dict(reg.get("projects") or {})
            projects[project_id] = {"tier": "synced", "remoteKey": None, "promotedAt": format_utc_iso()}
            rc, sha, err = _refresh_global_index_and_commit(
                memory_dir=memory_dir,
                cfg=cfg,
                commit_msg=f"memory: promote {project_id}",
                extra_stage=staged,
                reg_projects=projects,
            )
            if rc != 0:
                store.rmtree_readonly(dst)
                return rc, {"status": "ERROR", "error": err}
            store.rmtree_readonly(src)
            return 0, {"status": "PROMOTED", "projectId": project_id, "committedSha": sha}
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}


def project_migrate(
    config_dir: str,
    old_id: str,
    new_id: str,
    *,
    remote_key: str | None = None,
) -> tuple[int, dict[str, Any]]:
    for label, val in (("old_id", old_id), ("new_id", new_id)):
        pid_err = store.validate_project_id(val)
        if pid_err:
            return 2, {"status": "ERROR", "error": f"Invalid {label}: {pid_err}"}
    if old_id == new_id:
        return 2, {"status": "ERROR", "error": f"old_id and new_id must differ ({old_id!r})."}
    cfg = load_config(os.path.join(config_dir, "config.json"))
    if not cfg or not cfg.get("memoryDir"):
        return 2, {"status": "ERROR", "error": "Missing config.json"}
    memory_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    if not os.path.isdir(memory_dir):
        return 2, {"status": "ERROR", "error": f"memoryDir does not exist: {memory_dir}"}
    state_dir = os.path.join(config_dir, "state")
    try:
        with ProcessLock(state_dir):
            blocking, reason = is_lease_blocking(read_active_lease(state_dir), memory_dir=memory_dir)
            if blocking:
                return 2, {"status": "ERROR", "error": reason}
            clean, dirty = git_ops.is_clean_tree(memory_dir)
            if not clean:
                return 2, {"status": "ERROR", "error": f"Dirty working tree: {dirty}"}
            if os.path.isdir(os.path.join(memory_dir, "local-projects", old_id)):
                return 2, {"status": "ERROR", "error": f"{old_id} is local-only; run 'project promote {old_id}' first."}
            src = os.path.join(memory_dir, "projects", old_id)
            if not os.path.isdir(src):
                return 2, {"status": "ERROR", "error": f"projects/{old_id} not found"}

            dst = os.path.join(memory_dir, "projects", new_id)
            created_dst = not os.path.exists(dst)
            old_files = [e.name for e in os.scandir(src) if e.is_file()]
            pre_snap = _snapshot_rel_paths(
                memory_dir,
                [f"projects/{old_id}/{fname}" for fname in old_files]
                + [f"projects/{new_id}/MEMORY.md", f"projects/{new_id}/index-archive.md"],
            )
            created_new_rels: list[str] = []
            stage_paths: list[str] = []

            try:
                os.makedirs(dst, exist_ok=True)
                for fname in old_files:
                    if fname in ("MEMORY.md", "index-archive.md"):
                        continue
                    src_f = os.path.join(src, fname)
                    dst_f = os.path.join(dst, fname)
                    if os.path.exists(dst_f):
                        stem = fname[:-3] if fname.endswith(".md") else fname
                        base_migrated = (stem[:54].rstrip("-") or "topic") + "-migrated"
                        cand_name = f"{base_migrated}.md"
                        idx = 1
                        while os.path.exists(os.path.join(dst, cand_name)):
                            suf = f"-{idx}"
                            cand_stem = (stem[: max(1, 64 - len("-migrated") - len(suf))].rstrip("-") or "topic") + f"-migrated{suf}"
                            cand_name = f"{cand_stem}.md"
                            idx += 1
                        dst_f = os.path.join(dst, cand_name)
                    shutil.copyfile(src_f, dst_f)
                    rel_dst = f"projects/{new_id}/{os.path.basename(dst_f)}"
                    created_new_rels.append(rel_dst)
                    stage_paths.append(rel_dst)

                # Clean src directory so git add -A stages deletion of projects/<old-id>
                store.rmtree_readonly(src)
                stage_paths.append(f"projects/{old_id}")

                _, p_bytes = clamp_inject_budgets(cfg)
                today = format_utc_iso()[:10]
                new_topics = store.scan_topics_in_dir(dst)
                p_idx, p_arch = store.render_project_indexes(project_id=new_id, topics=new_topics, max_bytes=p_bytes, updated=today)
                store.atomic_write_text(os.path.join(dst, "MEMORY.md"), p_idx)
                store.atomic_write_text(os.path.join(dst, "index-archive.md"), p_arch)
                stage_paths.extend([f"projects/{new_id}/MEMORY.md", f"projects/{new_id}/index-archive.md"])

                reg = store.load_portable_registry(memory_dir)
                projects = dict(reg.get("projects") or {})
                old_meta = projects.pop(old_id, {})
                new_meta = projects.get(new_id, {"tier": "synced", "remoteKey": remote_key or old_meta.get("remoteKey"), "promotedAt": old_meta.get("promotedAt")})
                if remote_key is not None:
                    new_meta["remoteKey"] = remote_key
                projects[new_id] = new_meta

                rc, sha, err = _refresh_global_index_and_commit(
                    memory_dir=memory_dir,
                    cfg=cfg,
                    commit_msg=f"memory: migrate {old_id} -> {new_id}",
                    extra_stage=stage_paths,
                    reg_projects=projects,
                )
            except Exception as exc:
                rc, sha, err = 2, None, str(exc)

            if rc != 0:
                git_ops.run_git(memory_dir, ["reset", "HEAD", "--", *stage_paths])
                for rp in created_new_rels:
                    ap = os.path.join(memory_dir, rp)
                    if os.path.isfile(ap):
                        try:
                            os.unlink(ap)
                        except OSError:
                            pass
                _restore_rel_paths(memory_dir, pre_snap)
                if created_dst:
                    store.rmtree_readonly(dst)
                return rc, {"status": "ERROR", "error": err}

            # Mutate Plane 2 config/state bindings ONLY after Plane 1 commit succeeds.
            excluded = cfg.get("excludedProjects") or []
            if old_id in excluded:
                cfg["excludedProjects"] = list(dict.fromkeys(new_id if x == old_id else x for x in excluded))
                atomic_write_json(os.path.join(config_dir, "config.json"), cfg)

            hp = store.load_host_projects(state_dir)
            hp_changed = False
            for k, v in list((hp.get("bindings") or {}).items()):
                if v == old_id:
                    hp["bindings"][k] = new_id
                    hp_changed = True
            if hp_changed:
                store.save_host_projects(state_dir, hp)

            sess_dir = os.path.join(state_dir, "sessions")
            if os.path.isdir(sess_dir):
                for entry in os.scandir(sess_dir):
                    if not entry.is_file() or not entry.name.endswith(".json"):
                        continue
                    sd = load_json_dict(entry.path)
                    if sd and old_id in (sd.get("projectIds") or []):
                        sd["projectIds"] = list(dict.fromkeys(new_id if x == old_id else x for x in sd["projectIds"]))
                        rkeys = sd.get("remoteKeys") or {}
                        if old_id in rkeys:
                            if new_id not in rkeys or remote_key is not None:
                                rkeys[new_id] = new_meta.get("remoteKey")
                            del rkeys[old_id]
                            sd["remoteKeys"] = rkeys
                        atomic_write_json(entry.path, sd)

            return 0, {"status": "MIGRATED", "oldId": old_id, "newId": new_id, "committedSha": sha}
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}


def project_bind(config_dir: str, project_id: str, target_path: str) -> tuple[int, dict[str, Any]]:
    pid_err = store.validate_project_id(project_id)
    if pid_err:
        return 2, {"status": "ERROR", "error": pid_err}
    state_dir = os.path.join(config_dir, "state")
    try:
        with ProcessLock(state_dir):
            hp = store.load_host_projects(state_dir)
            ckey = canonicalize_path(target_path)
            hp.setdefault("bindings", {})[ckey] = project_id
            store.save_host_projects(state_dir, hp)
            return 0, {"status": "BOUND", "projectId": project_id, "path": ckey}
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}


def project_exclude(config_dir: str, project_id: str, *, undo: bool = False) -> tuple[int, dict[str, Any]]:
    state_dir = os.path.join(config_dir, "state")
    cfg_path = os.path.join(config_dir, "config.json")
    try:
        with ProcessLock(state_dir):
            cfg = load_config(cfg_path)
            if cfg is None:
                return 2, {"status": "ERROR", "error": "Missing config.json"}
            ex = list(cfg.get("excludedProjects") or [])
            if undo:
                ex = [x for x in ex if x != project_id]
            elif project_id not in ex:
                ex.append(project_id)
            cfg["excludedProjects"] = ex
            atomic_write_json(cfg_path, cfg)
            return 0, {"status": "UPDATED", "excludedProjects": ex}
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}


def cursor_reset(config_dir: str, *, since: str) -> tuple[int, dict[str, Any]]:
    state_dir = os.path.join(config_dir, "state")
    try:
        with ProcessLock(state_dir):
            blocking, reason = is_lease_blocking(read_active_lease(state_dir), memory_dir=_configured_memory_dir(config_dir))
            if blocking:
                return 2, {"status": "ERROR", "error": reason}
            ds = store.load_dream_state(state_dir)
            ok, res = store.rewind_cursors(ds, since=since)
            if not ok:
                return 2, {"status": "ERROR", "error": res}
            store.save_dream_state(state_dir, ds)
            return 0, {"status": "RESET", **res}  # type: ignore[arg-type]
    except LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}
