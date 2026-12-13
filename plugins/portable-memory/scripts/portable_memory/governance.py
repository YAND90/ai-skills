"""Phase 2 governance artifacts: CHANGELOG rollover and PROPOSALS lifecycle."""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from portable_memory import git_ops, sanitizer, store
from portable_memory._hotpath import (
    SCHEMA_VERSION,
    atomic_write_text,
    canonicalize_fs_path,
    format_utc_iso,
    load_config,
)

MAX_OPEN_PROPOSALS = 50
MAX_CLOSED_PROPOSALS = 50

_CHANGELOG_HEADING_RE = re.compile(
    r"^##\s+\[(?P<run_id>[^\]]+)\]\s+(?P<date>\d{4}-\d{2}-\d{2})\b(?P<rest>.*)$"
)
_PROPOSAL_HEADING_RE = re.compile(
    r"^##\s+\[(?P<id>[A-Za-z0-9_-]{6,64})\]\s+(?P<status>open|accepted|dismissed)\s*$"
)


def normalize_learn_command(raw_cmd: str) -> str:
    """Collapse whitespace, replace backticks, lowercase, and ensure leading '/learn '."""
    collapsed = " ".join(str(raw_cmd or "").replace("`", "'").split()).lower()
    if not collapsed:
        return "/learn"
    if collapsed == "/learn" or collapsed.startswith("/learn "):
        return collapsed
    return f"/learn {collapsed}"


def compute_proposal_id(target: str, learn_cmd: str) -> str:
    """Return deterministic 12-hex ID from normalized target and /learn command."""
    norm_target = str(target or "").strip().lower()
    norm_cmd = normalize_learn_command(learn_cmd)
    return hashlib.sha256(f"{norm_target}|{norm_cmd}".encode("utf-8")).hexdigest()[:12]


def _sanitize_single_line(raw: Any, blocklist: list[str] | None = None) -> str:
    collapsed = " ".join(str(raw if raw is not None else "").replace("\r", " ").replace("\n", " ").split()).strip()
    if not collapsed:
        return ""
    red, _ = sanitizer.sanitize_text(collapsed, blocklist=blocklist)
    return red


def _format_topic_slug_label(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/").strip().lstrip("/")
    if norm.endswith(".md"):
        norm = norm[:-3]
    if norm.startswith("topics/"):
        return norm[len("topics/") :]
    if norm.startswith("projects/"):
        return norm[len("projects/") :]
    return norm


def parse_changelog_sections(text: str) -> list[dict[str, str]]:
    """Parse ## [<runId>] YYYY-MM-DD ... sections after frontmatter."""
    if not text or not text.strip():
        return []
    _, body = store.parse_markdown_frontmatter(text)
    sections: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    cur_lines: list[str] = []

    def _flush() -> None:
        nonlocal cur, cur_lines
        if cur is not None:
            cur["body"] = "\n".join(cur_lines).strip()
            sections.append(cur)
        cur = None
        cur_lines = []

    for line in body.splitlines():
        m = _CHANGELOG_HEADING_RE.match(line.strip())
        if m:
            _flush()
            d_str = m.group("date")
            cur = {
                "run_id": m.group("run_id").strip(),
                "date": d_str,
                "year": d_str[:4],
                "heading": line.strip(),
                "body": "",
            }
        elif cur is not None:
            cur_lines.append(line)
    _flush()
    return sections


def _wrap_governance_doc(body: str, *, updated: str) -> str:
    fm = store.format_frontmatter(
        {"schema_version": SCHEMA_VERSION, "scope": "governance", "updated": updated, "status": "active"}
    )
    return f"{fm}\n\n{body.lstrip()}"


def render_changelog_markdown(
    sections: list[dict[str, str]],
    *,
    updated: str,
    title: str = "# Memory Changelog",
) -> str:
    """Render governance/CHANGELOG.md (or archive file) with canonical frontmatter."""
    parts: list[str] = [title]
    for sec in sections:
        parts.append(sec["heading"])
        if sec.get("body"):
            parts.append(sec["body"])
    return _wrap_governance_doc("\n\n".join(parts) + "\n", updated=updated)


def parse_proposals_markdown(text: str) -> list[dict[str, Any]]:
    """Parse structured entries from governance/PROPOSALS.md."""
    if not text or not text.strip():
        return []
    _, body = store.parse_markdown_frontmatter(text)
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def _flush() -> None:
        nonlocal cur
        if cur is not None and cur.get("id"):
            entries.append(cur)
        cur = None

    for raw_ln in body.splitlines():
        line = raw_ln.strip()
        m = _PROPOSAL_HEADING_RE.match(line)
        if m:
            _flush()
            cur = {
                "id": m.group("id"),
                "status": m.group("status"),
                "target": "",
                "project": "",
                "updated": "",
                "rationale": "",
                "command": "",
            }
            continue
        if cur is None:
            continue
        for key in ("target", "project", "updated", "rationale", "command"):
            prefix = f"- {key}:"
            if line.startswith(prefix):
                val = line[len(prefix) :].strip()
                if key == "command" and len(val) >= 2 and val.startswith("`") and val.endswith("`"):
                    val = val[1:-1].strip()
                cur[key] = val
                break
    _flush()
    return entries


def _partition_with_caps(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_ids: set[str] = set()
    open_list: list[dict[str, Any]] = []
    closed_list: list[dict[str, Any]] = []
    for raw in entries:
        pid = str(raw.get("id") or "").strip()
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        item = dict(raw)
        if item.get("status") == "open":
            if len(open_list) < MAX_OPEN_PROPOSALS:
                open_list.append(item)
        elif item.get("status") in ("accepted", "dismissed"):
            if len(closed_list) < MAX_CLOSED_PROPOSALS:
                closed_list.append(item)
    return open_list + closed_list


def render_proposals_markdown(
    entries: list[dict[str, Any]],
    *,
    updated: str,
    blocklist: list[str] | None = None,
) -> str:
    """Render governance/PROPOSALS.md enforcing independent 50 open + 50 closed caps."""
    kept = _partition_with_caps(entries)
    blocks: list[str] = ["# Governance Proposals"]
    for item in kept:
        safe_target = _sanitize_single_line(item.get("target") or "rule", blocklist=blocklist)
        safe_proj = _sanitize_single_line(item.get("project") or "_global", blocklist=blocklist)
        safe_upd = _sanitize_single_line(item.get("updated") or updated, blocklist=blocklist)
        safe_rat = _sanitize_single_line(item.get("rationale") or "", blocklist=blocklist)
        safe_cmd = normalize_learn_command(str(item.get("command") or ""))
        blocks.append(
            "\n".join(
                [
                    f"## [{item['id']}] {item['status']}",
                    "",
                    f"- target: {safe_target}",
                    f"- project: {safe_proj}",
                    f"- updated: {safe_upd}",
                    f"- rationale: {safe_rat}",
                    f"- command: `{safe_cmd}`",
                ]
            )
        )
    return _wrap_governance_doc("\n\n".join(blocks) + "\n", updated=updated)


def _read_text_if_exists(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _merge_archive_sections(existing: list[dict[str, str]], incoming: list[dict[str, str]]) -> list[dict[str, str]]:
    seen = {s["run_id"] for s in existing}
    merged = list(existing)
    for sec in incoming:
        if sec["run_id"] not in seen:
            seen.add(sec["run_id"])
            merged.append(sec)
    return merged


def apply_governance(
    memory_dir: str,
    *,
    run_id: str,
    today: str,
    sessions_processed: int,
    synced_topics_updated: list[str],
    proposals: list[dict[str, Any]],
    blocklist: list[str] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Compute governance Markdown updates for dream apply without touching disk directly."""
    writes: dict[str, str] = {}
    unique_slugs = sorted({_format_topic_slug_label(p) for p in synced_topics_updated if str(p).strip()})

    if unique_slugs:
        cl_path = os.path.join(memory_dir, "governance", "CHANGELOG.md")
        existing_cl = parse_changelog_sections(_read_text_if_exists(cl_path))
        cur_year = today[:4]
        cur_sections: list[dict[str, str]] = []
        prior_by_year: dict[str, list[dict[str, str]]] = {}
        for sec in existing_cl:
            if sec["run_id"] == run_id:
                continue
            if sec["year"] < cur_year:
                prior_by_year.setdefault(sec["year"], []).append(sec)
            else:
                cur_sections.append(sec)

        new_entry = {
            "run_id": run_id,
            "date": today,
            "year": cur_year,
            "heading": f"## [{run_id}] {today} — {int(sessions_processed)} sessions, {len(unique_slugs)} topics updated: {', '.join(unique_slugs)}",
            "body": "",
        }
        writes["governance/CHANGELOG.md"] = render_changelog_markdown([new_entry, *cur_sections], updated=today)

        for yr, moved in sorted(prior_by_year.items()):
            arch_rel = f"governance/archive/CHANGELOG-{yr}.md"
            arch_abs = os.path.join(memory_dir, arch_rel)
            existing_arch = parse_changelog_sections(_read_text_if_exists(arch_abs))
            merged = _merge_archive_sections(existing_arch, moved)
            writes[arch_rel] = render_changelog_markdown(
                merged, updated=today, title=f"# Memory Changelog Archive ({yr})"
            )

    prop_changed = False
    applied_ids: set[str] = set()
    if proposals:
        prop_path = os.path.join(memory_dir, "governance", "PROPOSALS.md")
        existing_prop_text = _read_text_if_exists(prop_path)
        existing_entries = parse_proposals_markdown(existing_prop_text)
        by_id: dict[str, dict[str, Any]] = {e["id"]: dict(e) for e in existing_entries}
        ordered_open = [dict(e) for e in existing_entries if e["status"] == "open"]
        ordered_closed = [dict(e) for e in existing_entries if e["status"] in ("accepted", "dismissed")]

        for raw_p in proposals:
            if not isinstance(raw_p, dict):
                continue
            target = str(raw_p.get("target") or "").strip().lower()
            rationale_raw = str(raw_p.get("rationale") or "").strip()
            cmd_raw = str(raw_p.get("learnCommand") or "").strip()
            if target not in ("rule", "skill", "plugin") or not rationale_raw or not cmd_raw:
                continue
            norm_cmd = normalize_learn_command(cmd_raw)
            if norm_cmd == "/learn":
                continue
            if sanitizer.scan_text(f"{rationale_raw}\n{cmd_raw}", blocklist=blocklist):
                continue

            pid = compute_proposal_id(target, norm_cmd)
            proj = _sanitize_single_line(raw_p.get("_projectId") or raw_p.get("project") or "_global", blocklist)
            rationale = _sanitize_single_line(rationale_raw, blocklist)

            prev = by_id.get(pid)
            if prev is not None:
                if prev["status"] in ("accepted", "dismissed"):
                    continue
                updated_item = {
                    "id": pid,
                    "status": "open",
                    "target": target,
                    "project": proj or prev.get("project") or "_global",
                    "updated": today,
                    "rationale": rationale,
                    "command": norm_cmd,
                }
                ordered_open = [updated_item, *[x for x in ordered_open if x["id"] != pid]]
                by_id[pid] = updated_item
                applied_ids.add(pid)
                prop_changed = True
            else:
                new_item = {
                    "id": pid,
                    "status": "open",
                    "target": target,
                    "project": proj or "_global",
                    "updated": today,
                    "rationale": rationale,
                    "command": norm_cmd,
                }
                ordered_open.insert(0, new_item)
                by_id[pid] = new_item
                applied_ids.add(pid)
                prop_changed = True

        if prop_changed:
            rendered_props = render_proposals_markdown(
                ordered_open + ordered_closed, updated=today, blocklist=blocklist
            )
            if rendered_props != existing_prop_text:
                writes["governance/PROPOSALS.md"] = rendered_props
            else:
                prop_changed = False

    return writes, {
        "changelogUpdated": "governance/CHANGELOG.md" in writes,
        "proposalsUpdated": prop_changed,
        "appliedProposalsCount": len(applied_ids),
    }


def count_open_proposals(memory_dir: str) -> int:
    """Return number of open governance proposals in <memoryDir>/governance/PROPOSALS.md."""
    txt = _read_text_if_exists(os.path.join(memory_dir, "governance", "PROPOSALS.md"))
    if not txt:
        return 0
    return sum(1 for item in parse_proposals_markdown(txt) if item.get("status") == "open")


def list_proposals(config_dir: str, *, status: str | None = None) -> tuple[int, dict[str, Any]]:
    """Read governance/PROPOSALS.md and optionally filter by status."""
    cfg = load_config(os.path.join(config_dir, "config.json"))
    if not cfg or not cfg.get("memoryDir"):
        return 2, {"status": "ERROR", "error": "Missing config.json; run setup first."}
    mem_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    if not os.path.isdir(mem_dir):
        return 2, {"status": "ERROR", "error": f"memoryDir does not exist: {mem_dir}"}
    prop_path = os.path.join(mem_dir, "governance", "PROPOSALS.md")
    entries = parse_proposals_markdown(_read_text_if_exists(prop_path))
    if status:
        entries = [e for e in entries if e.get("status") == status]
    return 0, {"status": "OK", "proposals": entries}


def set_proposal_status(
    config_dir: str,
    proposal_id: str,
    *,
    new_status: str,
) -> tuple[int, dict[str, Any]]:
    """Transition a proposal to accepted/dismissed under lock, lease, and clean-tree checks."""
    if new_status not in ("accepted", "dismissed"):
        return 2, {"status": "ERROR", "error": f"Invalid target status {new_status!r}"}

    from portable_memory import dream

    cfg = load_config(os.path.join(config_dir, "config.json"))
    if not cfg or not cfg.get("memoryDir"):
        return 2, {"status": "ERROR", "error": "Missing config.json; run setup first."}
    mem_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    if not os.path.isdir(mem_dir):
        return 2, {"status": "ERROR", "error": f"memoryDir does not exist: {mem_dir}"}
    state_dir = os.path.join(config_dir, "state")

    try:
        with dream.ProcessLock(state_dir):
            blocking, reason = dream.is_lease_blocking(dream.read_active_lease(state_dir), memory_dir=mem_dir)
            if blocking:
                return 2, {"status": "ERROR", "error": reason}
            clean, dirty = git_ops.is_clean_tree(mem_dir)
            if not clean:
                return 2, {"status": "ERROR", "error": f"Working tree is dirty: {dirty}"}

            prop_rel = "governance/PROPOSALS.md"
            prop_path = os.path.join(mem_dir, prop_rel)
            if not os.path.isfile(prop_path):
                return 2, {"status": "ERROR", "error": f"Unknown proposal ID {proposal_id!r} (PROPOSALS.md missing)."}

            existing_text = _read_text_if_exists(prop_path)
            entries = parse_proposals_markdown(existing_text)
            target_entry = next((dict(e) for e in entries if e["id"] == proposal_id), None)
            if target_entry is None:
                return 2, {"status": "ERROR", "error": f"Unknown proposal ID {proposal_id!r}."}

            if target_entry["status"] == new_status:
                return 0, {"status": "UNCHANGED", "proposalId": proposal_id, "newStatus": new_status}

            today = format_utc_iso()[:10]
            target_entry["status"] = new_status
            target_entry["updated"] = today

            remaining_open = [dict(e) for e in entries if e["id"] != proposal_id and e["status"] == "open"]
            remaining_closed = [dict(e) for e in entries if e["id"] != proposal_id and e["status"] in ("accepted", "dismissed")]
            new_entries = remaining_open + [target_entry, *remaining_closed]
            blocklist = sanitizer.load_blocklist(os.path.join(config_dir, "pii_blocklist.txt"))
            new_text = render_proposals_markdown(new_entries, updated=today, blocklist=blocklist)

            snaps = dream._snapshot_rel_paths(mem_dir, [prop_rel])
            try:
                atomic_write_text(prop_path, new_text)
                sha, err = git_ops.stage_and_commit_paths(
                    mem_dir, [prop_rel], f"memory: proposal {new_status} {proposal_id}"
                )
            except Exception as exc:
                sha, err = None, str(exc)

            if sha is None:
                dream._restore_rel_paths(mem_dir, snaps)
                git_ops.run_git(mem_dir, ["reset", "HEAD", "--", prop_rel])
                return 2, {"status": "ERROR", "error": err or "Failed to commit proposal update."}

            return 0, {
                "status": "UPDATED",
                "proposalId": proposal_id,
                "newStatus": new_status,
                "committedSha": sha,
            }
    except dream.LockContentionError as exc:
        return 2, {"status": "ERROR", "error": str(exc)}
