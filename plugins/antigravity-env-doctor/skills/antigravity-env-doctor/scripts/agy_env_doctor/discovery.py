"""Antigravity environment discovery engine (filesystem + optional loopback LS RPC)."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from agy_env_doctor.frontmatter import parse_frontmatter
from agy_env_doctor.jsonc import loads_jsonc
from agy_env_doctor.models import (
    EnvironmentSnapshot,
    Finding,
    HookFileRecord,
    JsonConfigRecord,
    LsPluginInfo,
    McpServerRecord,
    PluginRecord,
    RuleRecord,
    Severity,
    SkillRecord,
)

WORKSPACE_DOTDIRS: tuple[str, ...] = (".agents", ".agent", "_agents", "_agent")
PLUGIN_MANIFEST_RELPATHS: tuple[tuple[str, ...], ...] = (
    ("plugin.json",),
    (".antigravity-plugin", "plugin.json"),
    (".gemini-plugin", "plugin.json"),
)
RULE_FILENAMES: tuple[str, ...] = ("GEMINI.md", "AGENTS.md")

_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[/\\]")
_INCLUDE_RE = re.compile(r"@\[[^\]]*\]\(([^)]+)\)")
_HEADING_RE = re.compile(r"^#{1,2}[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"(?m)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}\1[ \t]*$|\Z)", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"(`+)([^`]*?)\1")

_MAX_INCLUDE_DEPTH = 8
_MAX_INCLUDE_EXPANSIONS = 100
_MAX_EXPANDED_BYTES = 1_000_000
_MAX_TEXT_READ_BYTES = 2 * 1024 * 1024
_MAX_LS_RESPONSE_BYTES = 32 * 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def canonical_key(path: Path) -> str:
    """Return a cross-platform canonical dedup key for a filesystem path."""
    try:
        resolved = os.path.realpath(str(path))
    except OSError:
        resolved = os.path.abspath(str(path))
    return os.path.normcase(resolved)


def is_absolute_config_path(raw: str) -> bool:
    """Detect POSIX, Windows drive-letter, or UNC absolute paths."""
    if not raw:
        return False
    return (
        raw.startswith("/")
        or raw.startswith("\\\\")
        or raw.startswith("//")
        or bool(_WIN_ABS_RE.match(raw))
    )


def safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def safe_iterdir(path: Path) -> list[Path]:
    try:
        if not path.is_dir():
            return []
        return sorted(path.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []


def safe_read_text(path: Path, *, max_bytes: int = _MAX_TEXT_READ_BYTES) -> tuple[str | None, str | None]:
    """Read UTF-8 text safely with an upper byte bound to avoid OOM on giant files."""
    try:
        size = path.stat().st_size
        if size > max_bytes:
            return None, f"File exceeds {max_bytes:,}-byte safety read limit ({size:,} bytes)."
        return path.read_text(encoding="utf-8-sig", errors="replace"), None
    except OSError as exc:
        return None, str(exc)


def find_workspace_ancestors(workspace: Path) -> tuple[list[Path], Path | None]:
    """Walk upward from workspace to the repo root (.git file or dir).

    If no .git marker is found, returns ([workspace_resolved], None) rather than
    walking up to the filesystem root.
    """
    start = workspace.resolve()
    ancestors: list[Path] = []
    cur = start
    while True:
        ancestors.append(cur)
        if safe_exists(cur / ".git"):
            return ancestors, cur
        if cur.parent == cur:
            return [start], None
        cur = cur.parent


def resolve_manifest_entry_path(
    raw: str,
    *,
    home_dir: Path,
    dotdir_parent: Path | None,
    repo_root: Path | None,
    config_root: Path,
) -> Path:
    """Resolve a path from plugins.json or skills.json per Antigravity docs."""
    raw_clean = raw.strip()
    if raw_clean == "~":
        return home_dir
    if raw_clean.startswith("~/") or raw_clean.startswith("~\\"):
        return home_dir / raw_clean[2:]
    if is_absolute_config_path(raw_clean):
        return Path(raw_clean)
    if dotdir_parent is not None:
        primary = dotdir_parent / raw_clean
        if safe_exists(primary):
            return primary
        if repo_root is not None:
            fallback = repo_root / raw_clean
            if safe_exists(fallback):
                return fallback
        return primary
    return config_root / raw_clean


def _mask_markdown_code(text: str) -> str:
    """Mask fenced code blocks and inline code spans with spaces (preserving length/newlines)."""
    def _blank_keep_newlines(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    masked = _FENCED_CODE_RE.sub(_blank_keep_newlines, text)
    masked = _INLINE_CODE_RE.sub(_blank_keep_newlines, masked)
    return masked


def _expand_rule_includes(
    body_text: str,
    base_dir: Path,
    visited: set[str],
    broken: list[str],
    budget_state: dict[str, int],
    depth: int = 0,
) -> str:
    if depth >= _MAX_INCLUDE_DEPTH:
        return body_text
    if budget_state["expansions"] >= _MAX_INCLUDE_EXPANSIONS or budget_state["bytes"] >= _MAX_EXPANDED_BYTES:
        return body_text

    masked = _mask_markdown_code(body_text)
    matches = list(_INCLUDE_RE.finditer(masked))
    if not matches:
        return body_text

    out_parts: list[str] = []
    last_end = 0
    for match in matches:
        out_parts.append(body_text[last_end : match.start()])
        last_end = match.end()

        if budget_state["expansions"] >= _MAX_INCLUDE_EXPANSIONS or budget_state["bytes"] >= _MAX_EXPANDED_BYTES:
            out_parts.append(body_text[match.start() : match.end()])
            continue

        raw_target = match.group(1).strip()
        if not raw_target or raw_target.startswith(("http://", "https://", "mailto:", "#")):
            out_parts.append(body_text[match.start() : match.end()])
            continue
        if raw_target.startswith("~/") or raw_target.startswith("~\\"):
            target = Path.home() / raw_target[2:]
        elif is_absolute_config_path(raw_target):
            target = Path(raw_target)
        else:
            target = base_dir / raw_target

        ckey = canonical_key(target)
        if ckey in visited:
            out_parts.append(body_text[match.start() : match.end()])
            continue
        if not safe_is_file(target):
            broken.append(raw_target)
            out_parts.append(body_text[match.start() : match.end()])
            continue

        inc_text, err = safe_read_text(target)
        if err is not None or inc_text is None:
            broken.append(raw_target)
            out_parts.append(body_text[match.start() : match.end()])
            continue

        budget_state["expansions"] += 1
        budget_state["bytes"] += len(inc_text.encode("utf-8"))
        next_visited = visited | {ckey}
        expanded_inc = _expand_rule_includes(
            inc_text, target.parent, next_visited, broken, budget_state, depth + 1
        )
        out_parts.append(expanded_inc)

    out_parts.append(body_text[last_end:])
    return "".join(out_parts)


def _extract_section_hashes(body: str) -> dict[str, str]:
    """Hash substantial H1/H2 Markdown sections (>= 150 normalized chars), ignoring code fences."""
    masked = _mask_markdown_code(body)
    matches = list(_HEADING_RE.finditer(masked))
    if not matches:
        return {}
    sections: dict[str, str] = {}
    for idx, match in enumerate(matches):
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        chunk = body[start:end]
        norm = re.sub(r"\s+", " ", chunk).strip()
        if len(norm) >= 150:
            digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
            heading_line = body[match.start() : match.end()].lstrip("#").strip()
            sections[digest] = heading_line
    return sections


def load_rule_record(
    path: Path,
    *,
    scope: str,
    source_name: str,
    is_builtin: bool = False,
    is_enabled: bool = True,
) -> RuleRecord | None:
    """Load and analyze a Markdown rule file."""
    text, err = safe_read_text(path)
    if err is not None or text is None:
        return None

    fm = parse_frontmatter(text)
    trigger = "always_on"
    if fm.has_frontmatter and not fm.error:
        raw_trigger = fm.data.get("trigger")
        if isinstance(raw_trigger, str) and raw_trigger.strip():
            trigger = raw_trigger.strip().lower()
        body = fm.body
        fm_prefix_bytes = len(text.encode("utf-8")) - len(body.encode("utf-8"))
    else:
        body = text
        fm_prefix_bytes = 0

    raw_bytes = len(text.encode("utf-8"))
    broken_includes: list[str] = []
    budget_state = {"expansions": 0, "bytes": raw_bytes}
    expanded_body = _expand_rule_includes(
        body,
        path.parent,
        visited={canonical_key(path)},
        broken=broken_includes,
        budget_state=budget_state,
    )
    expanded_bytes = fm_prefix_bytes + len(expanded_body.encode("utf-8"))
    estimated_tokens = math.ceil(expanded_bytes / 4) if expanded_bytes > 0 else 0

    normalized_body = re.sub(r"\s+", " ", body).strip()
    content_hash = hashlib.sha256(normalized_body.encode("utf-8")).hexdigest()
    section_hashes = _extract_section_hashes(body)

    return RuleRecord(
        path=path,
        scope=scope,
        source_name=source_name,
        trigger=trigger,
        raw_bytes=raw_bytes,
        expanded_bytes=expanded_bytes,
        estimated_tokens=estimated_tokens,
        content_hash=content_hash,
        normalized_body=normalized_body,
        section_hashes=section_hashes,
        broken_includes=broken_includes,
        is_builtin=is_builtin,
        is_enabled=is_enabled,
    )


def load_skill_record(
    skill_md_path: Path,
    *,
    scope: str,
    source_name: str,
    priority_rank: int,
    ancestor_depth: int = 0,
    is_builtin: bool = False,
    is_marketplace: bool = False,
    is_enabled: bool = True,
) -> SkillRecord:
    """Load and parse a SKILL.md file."""
    dir_name = skill_md_path.parent.name
    text, err = safe_read_text(skill_md_path)
    if err is not None or text is None:
        return SkillRecord(
            name=None,
            dir_name=dir_name,
            skill_md_path=skill_md_path,
            description="",
            metadata_bytes=0,
            scope=scope,
            source_name=source_name,
            priority_rank=priority_rank,
            ancestor_depth=ancestor_depth,
            is_builtin=is_builtin,
            is_marketplace=is_marketplace,
            is_enabled=is_enabled,
            frontmatter_present=False,
            frontmatter_error=f"Unreadable file: {err}",
        )

    fm = parse_frontmatter(text)
    raw_name = fm.data.get("name") if fm.has_frontmatter else None
    raw_desc = fm.data.get("description") if fm.has_frontmatter else None
    name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
    description = raw_desc.strip() if isinstance(raw_desc, str) else ""
    metadata_bytes = len(f"{name or ''}\n{description}".encode("utf-8"))

    return SkillRecord(
        name=name,
        dir_name=dir_name,
        skill_md_path=skill_md_path,
        description=description,
        metadata_bytes=metadata_bytes,
        scope=scope,
        source_name=source_name,
        priority_rank=priority_rank,
        ancestor_depth=ancestor_depth,
        is_builtin=is_builtin,
        is_marketplace=is_marketplace,
        is_enabled=is_enabled,
        frontmatter_present=fm.has_frontmatter,
        frontmatter_error=fm.error,
    )


def find_plugin_manifest(plugin_dir: Path) -> Path | None:
    """Locate a native Antigravity plugin manifest inside plugin_dir."""
    for parts in PLUGIN_MANIFEST_RELPATHS:
        candidate = plugin_dir.joinpath(*parts)
        if safe_is_file(candidate):
            return candidate
    return None


def _parse_json_file(path: Path, *, allow_empty: bool = False) -> tuple[Any, bool, str | None]:
    text, err = safe_read_text(path)
    if err is not None or text is None:
        return None, False, f"Unreadable file: {err}"
    if not text.strip():
        if allow_empty:
            return {}, True, None
        return None, True, "File is empty (expected JSON object)."
    try:
        return loads_jsonc(text), False, None
    except json.JSONDecodeError as exc:
        return None, False, f"JSON/JSONC parse error at line {exc.lineno}, col {exc.colno}: {exc.msg}"


def _read_config_json_plugins(config_json_path: Path) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Read ONLY plugin enablement and marketplace provenance from config.json.

    Never copies or returns userSettings, credentials, or permission grants.
    """
    if not safe_exists(config_json_path):
        return {}, None
    data, _, err = _parse_json_file(config_json_path, allow_empty=False)
    if err is not None:
        return {}, err
    if not isinstance(data, dict):
        return {}, "Root of config.json must be a JSON object."

    raw_plugins = data.get("plugins")
    if raw_plugins is None:
        return {}, None
    if not isinstance(raw_plugins, dict):
        return {}, "`plugins` field in config.json must be an object."

    sanitized: dict[str, dict[str, Any]] = {}
    for key, val in raw_plugins.items():
        if not isinstance(key, str):
            continue
        if isinstance(val, dict):
            entry: dict[str, Any] = {}
            if isinstance(val.get("enabled"), bool):
                entry["enabled"] = val["enabled"]
            entry["hasProvenance"] = bool(
                val.get("installedFrom") or val.get("installProvenance")
            )
            sanitized[key] = entry
        else:
            sanitized[key] = {"hasProvenance": False}
    return sanitized, None


def _load_mcp_file(
    mcp_path: Path,
    *,
    scope: str,
    source_name: str,
    source_key: str,
    is_enabled: bool,
    allow_empty: bool,
    snapshot: EnvironmentSnapshot,
) -> None:
    data, is_empty, err = _parse_json_file(mcp_path, allow_empty=allow_empty)
    snapshot.json_configs.append(
        JsonConfigRecord(
            path=mcp_path,
            kind="mcp_config.json",
            scope=scope,
            source_name=source_name,
            is_enabled=is_enabled,
            is_empty=is_empty,
            data=data,
            parse_error=err,
        )
    )
    if err is not None or not isinstance(data, dict):
        return
    servers = data.get("mcpServers")
    if isinstance(servers, dict):
        for srv_name, srv_cfg in servers.items():
            if isinstance(srv_name, str) and isinstance(srv_cfg, dict):
                snapshot.mcp_servers.append(
                    McpServerRecord(
                        name=srv_name,
                        config_path=mcp_path,
                        scope=scope,
                        source_name=source_name,
                        is_enabled=is_enabled,
                        raw_config=srv_cfg,
                        source_key=source_key,
                    )
                )


def _load_hooks_file(
    hooks_path: Path,
    *,
    scope: str,
    source_name: str,
    source_key: str,
    is_enabled: bool,
    is_misplaced: bool,
    snapshot: EnvironmentSnapshot,
) -> None:
    data, is_empty, err = _parse_json_file(hooks_path, allow_empty=False)
    snapshot.json_configs.append(
        JsonConfigRecord(
            path=hooks_path,
            kind="hooks.json",
            scope=scope,
            source_name=source_name,
            is_enabled=is_enabled,
            is_empty=is_empty,
            data=data,
            parse_error=err,
        )
    )
    snapshot.hook_files.append(
        HookFileRecord(
            path=hooks_path,
            scope=scope,
            source_name=source_name,
            is_enabled=is_enabled,
            is_misplaced=is_misplaced,
            data=data,
            parse_error=err,
            source_key=source_key,
        )
    )


def _load_plugin_dir(
    plugin_dir: Path,
    *,
    scope: str,
    priority_rank: int,
    ancestor_depth: int,
    is_builtin: bool,
    snapshot: EnvironmentSnapshot,
    seen_plugin_dirs: set[str],
    seen_skill_files: set[str],
    seen_rule_files: set[str],
) -> PluginRecord | None:
    ckey = canonical_key(plugin_dir)
    if ckey in seen_plugin_dirs:
        return None
    manifest_path = find_plugin_manifest(plugin_dir)
    if manifest_path is None:
        return None
    seen_plugin_dirs.add(ckey)

    data, _, err = _parse_json_file(manifest_path, allow_empty=False)
    manifest_data = data if isinstance(data, dict) else None
    manifest_error = err
    if manifest_error is None and not isinstance(data, dict):
        manifest_error = "Root of plugin.json must be a JSON object."

    dir_name = plugin_dir.name
    raw_name = manifest_data.get("name") if manifest_data else None
    manifest_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
    effective_name = manifest_name or dir_name

    cfg_entry = snapshot.config_json_plugins.get(dir_name)
    is_marketplace = bool(cfg_entry and cfg_entry.get("hasProvenance"))

    if isinstance(cfg_entry, dict) and isinstance(cfg_entry.get("enabled"), bool):
        enabled = cfg_entry["enabled"]
        enabled_source = "config.json"
    elif isinstance(manifest_data, dict) and isinstance(manifest_data.get("disabled"), bool):
        enabled = not manifest_data["disabled"]
        enabled_source = "plugin.json"
    else:
        enabled = True
        enabled_source = "default"

    skill_scope = "builtin_plugin" if is_builtin else "plugin"
    rule_scope = "builtin_plugin" if is_builtin else "plugin"

    # Discover skills (both skills/SKILL.md and skills/<subdir>/SKILL.md)
    skills: list[SkillRecord] = []
    skills_dir = plugin_dir / "skills"
    if safe_is_dir(skills_dir):
        direct_skill = skills_dir / "SKILL.md"
        if safe_is_file(direct_skill):
            skey = canonical_key(direct_skill)
            if skey not in seen_skill_files:
                seen_skill_files.add(skey)
                skills.append(
                    load_skill_record(
                        direct_skill,
                        scope=skill_scope,
                        source_name=dir_name,
                        priority_rank=priority_rank,
                        ancestor_depth=ancestor_depth,
                        is_builtin=is_builtin,
                        is_marketplace=is_marketplace,
                        is_enabled=enabled,
                    )
                )
        for child in safe_iterdir(skills_dir):
            if safe_is_dir(child):
                cand = child / "SKILL.md"
                if safe_is_file(cand):
                    skey = canonical_key(cand)
                    if skey not in seen_skill_files:
                        seen_skill_files.add(skey)
                        skills.append(
                            load_skill_record(
                                cand,
                                scope=skill_scope,
                                source_name=dir_name,
                                priority_rank=priority_rank,
                                ancestor_depth=ancestor_depth,
                                is_builtin=is_builtin,
                                is_marketplace=is_marketplace,
                                is_enabled=enabled,
                            )
                        )

    # Discover rules (strictly *.md, ignoring Cursor .mdc)
    rules: list[RuleRecord] = []
    rules_dir = plugin_dir / "rules"
    for child in safe_iterdir(rules_dir):
        if safe_is_file(child) and child.suffix.lower() == ".md":
            rkey = canonical_key(child)
            if rkey not in seen_rule_files:
                seen_rule_files.add(rkey)
                rec = load_rule_record(
                    child,
                    scope=rule_scope,
                    source_name=dir_name,
                    is_builtin=is_builtin,
                    is_enabled=enabled,
                )
                if rec is not None:
                    rules.append(rec)

    agents = [
        c for c in safe_iterdir(plugin_dir / "agents") if safe_is_file(c) and c.suffix.lower() == ".md"
    ]
    sidecars = [
        c for c in safe_iterdir(plugin_dir / "sidecars") if safe_is_dir(c) or safe_is_file(c)
    ]

    mcp_path = plugin_dir / "mcp_config.json"
    has_mcp = safe_is_file(mcp_path)
    if has_mcp:
        _load_mcp_file(
            mcp_path,
            scope=skill_scope,
            source_name=dir_name,
            source_key=ckey,
            is_enabled=enabled,
            allow_empty=False,
            snapshot=snapshot,
        )

    hooks_path = plugin_dir / "hooks.json"
    misplaced_hooks = plugin_dir / "hooks" / "hooks.json"
    has_hooks = safe_is_file(hooks_path)
    has_misplaced = safe_is_file(misplaced_hooks)

    if has_hooks:
        _load_hooks_file(
            hooks_path,
            scope=skill_scope,
            source_name=dir_name,
            source_key=ckey,
            is_enabled=enabled,
            is_misplaced=False,
            snapshot=snapshot,
        )
    if has_misplaced:
        _load_hooks_file(
            misplaced_hooks,
            scope=skill_scope,
            source_name=dir_name,
            source_key=ckey,
            is_enabled=enabled,
            is_misplaced=True,
            snapshot=snapshot,
        )

    record = PluginRecord(
        dir_name=dir_name,
        manifest_name=manifest_name,
        effective_name=effective_name,
        root_path=plugin_dir,
        manifest_path=manifest_path,
        scope=scope,
        priority_rank=priority_rank,
        enabled=enabled,
        enabled_source=enabled_source,
        is_builtin=is_builtin,
        is_marketplace=is_marketplace,
        skills=skills,
        rules=rules,
        agents=agents,
        sidecars=sidecars,
        mcp_config_path=mcp_path if has_mcp else None,
        hooks_path=hooks_path if has_hooks else None,
        misplaced_hooks_path=misplaced_hooks if has_misplaced else None,
        manifest_data=manifest_data,
        manifest_error=manifest_error,
    )
    snapshot.plugins.append(record)
    return record


def _compile_pattern_list(
    patterns: Any,
    field_name: str,
    manifest_path: Path,
    snapshot: EnvironmentSnapshot,
) -> list[re.Pattern[str]]:
    if patterns is None:
        return []
    if not isinstance(patterns, list):
        snapshot.discovery_findings.append(
            Finding(
                check_id="MAN-004",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Invalid `{field_name}` field in {manifest_path.name}",
                message=f"`{field_name}` must be an array of pattern strings.",
                paths=(str(manifest_path),),
                remediation=f"Change `{field_name}` to a JSON array of strings.",
            )
        )
        return []

    compiled: list[re.Pattern[str]] = []
    for raw in patterns:
        if not isinstance(raw, str):
            snapshot.discovery_findings.append(
                Finding(
                    check_id="MAN-004",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Non-string pattern in `{field_name}`",
                    message=f"Pattern entry {raw!r} in {manifest_path.name} must be a string.",
                    paths=(str(manifest_path),),
                    remediation=f"Replace {raw!r} with a valid regex or directory name string.",
                )
            )
            continue
        try:
            compiled.append(re.compile(raw))
        except re.error as exc:
            snapshot.discovery_findings.append(
                Finding(
                    check_id="MAN-004",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid regex in `{field_name}`",
                    message=f"Pattern {raw!r} in {manifest_path.name} failed regex compilation: {exc}",
                    paths=(str(manifest_path),),
                    remediation="Fix the regular expression syntax.",
                )
            )
    return compiled


def _item_matches_filters(
    name: str,
    include_layers: list[list[re.Pattern[str]]],
    exclude: list[re.Pattern[str]],
) -> bool:
    """Every active include_only layer must match (intersection); any exclude skips."""
    for layer in include_layers:
        if layer and not any(p.search(name) for p in layer):
            return False
    if exclude and any(p.search(name) for p in exclude):
        return False
    return True


def process_collection_manifest(
    manifest_path: Path,
    *,
    kind: str,  # "plugins.json" | "skills.json"
    scope: str,
    priority_rank: int,
    ancestor_depth: int,
    home_dir: Path,
    dotdir_parent: Path | None,
    repo_root: Path | None,
    config_root: Path,
    snapshot: EnvironmentSnapshot,
    visited: set[str],
    seen_plugin_dirs: set[str],
    seen_skill_files: set[str],
    seen_rule_files: set[str],
    inherited_include_layers: list[list[re.Pattern[str]]] | None = None,
    inherited_exclude: list[re.Pattern[str]] | None = None,
) -> None:
    ckey = canonical_key(manifest_path)
    if ckey in visited:
        snapshot.discovery_findings.append(
            Finding(
                check_id="MAN-004",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Inheritance cycle in {kind}",
                message=f"Circular `inherits` reference detected involving {manifest_path}.",
                paths=(str(manifest_path),),
                remediation="Remove the circular reference from `inherits`.",
            )
        )
        return
    visited = visited | {ckey}

    data, is_empty, err = _parse_json_file(manifest_path, allow_empty=False)
    snapshot.json_configs.append(
        JsonConfigRecord(
            path=manifest_path,
            kind=kind,
            scope=scope,
            source_name=str(manifest_path.parent),
            is_enabled=True,
            is_empty=is_empty,
            data=data,
            parse_error=err,
        )
    )
    if err is not None:
        return
    if not isinstance(data, dict):
        snapshot.discovery_findings.append(
            Finding(
                check_id="MAN-004",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Invalid {kind} root type",
                message=f"{manifest_path} must contain a JSON object with `entries` and/or `inherits`.",
                paths=(str(manifest_path),),
                remediation=f"Wrap {kind} contents in a JSON object.",
            )
        )
        return

    top_include = _compile_pattern_list(data.get("include_only"), "include_only", manifest_path, snapshot)
    top_exclude = _compile_pattern_list(data.get("exclude"), "exclude", manifest_path, snapshot)
    base_include_layers = list(inherited_include_layers or [])
    if top_include:
        base_include_layers.append(top_include)
    combined_exclude = list(inherited_exclude or []) + top_exclude

    # Process `inherits` first (per docs/json_configs.md)
    inherits = data.get("inherits")
    if inherits is not None:
        if not isinstance(inherits, list):
            snapshot.discovery_findings.append(
                Finding(
                    check_id="MAN-004",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `inherits` in {kind}",
                    message=f"`inherits` in {manifest_path} must be an array of objects.",
                    paths=(str(manifest_path),),
                    remediation="Define `inherits` as a list of `{ \"path\": \"...\" }` objects.",
                )
            )
        else:
            for idx, item in enumerate(inherits):
                if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"].strip():
                    snapshot.discovery_findings.append(
                        Finding(
                            check_id="MAN-004",
                            severity=Severity.ERROR,
                            category="manifests",
                            title=f"Missing `path` in `inherits[{idx}]`",
                            message=f"Entry {idx} in `inherits` of {manifest_path} must be an object with a non-empty string `path`.",
                            paths=(str(manifest_path),),
                            remediation="Add a valid `path` field pointing to another JSON config file.",
                        )
                    )
                    continue
                target_file = resolve_manifest_entry_path(
                    item["path"],
                    home_dir=home_dir,
                    dotdir_parent=dotdir_parent,
                    repo_root=repo_root,
                    config_root=config_root,
                )
                inc_pats = _compile_pattern_list(item.get("include_only"), "include_only", manifest_path, snapshot)
                exc_pats = _compile_pattern_list(item.get("exclude"), "exclude", manifest_path, snapshot)
                if not safe_is_file(target_file):
                    snapshot.discovery_findings.append(
                        Finding(
                            check_id="MAN-004",
                            severity=Severity.ERROR,
                            category="manifests",
                            title=f"Missing inherited {kind} target",
                            message=f"`inherits[{idx}].path` ({item['path']!r}) resolved to {target_file}, which does not exist.",
                            paths=(str(manifest_path), str(target_file)),
                            remediation="Fix the inherited config path or remove the stale entry.",
                        )
                    )
                    continue

                next_layers = list(base_include_layers)
                if inc_pats:
                    next_layers.append(inc_pats)

                # Resolve relative entries inside an inherited file against that file's directory
                child_dotdir_parent = (
                    target_file.parent.parent if target_file.parent.name in WORKSPACE_DOTDIRS else None
                )
                process_collection_manifest(
                    target_file,
                    kind=kind,
                    scope=scope,
                    priority_rank=priority_rank,
                    ancestor_depth=ancestor_depth,
                    home_dir=home_dir,
                    dotdir_parent=child_dotdir_parent,
                    repo_root=repo_root if child_dotdir_parent is not None else None,
                    config_root=target_file.parent,
                    snapshot=snapshot,
                    visited=visited,
                    seen_plugin_dirs=seen_plugin_dirs,
                    seen_skill_files=seen_skill_files,
                    seen_rule_files=seen_rule_files,
                    inherited_include_layers=next_layers,
                    inherited_exclude=combined_exclude + exc_pats,
                )

    # Process `entries`
    entries = data.get("entries")
    if entries is not None:
        if not isinstance(entries, list):
            snapshot.discovery_findings.append(
                Finding(
                    check_id="MAN-004",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `entries` in {kind}",
                    message=f"`entries` in {manifest_path} must be an array of objects.",
                    paths=(str(manifest_path),),
                    remediation="Define `entries` as a list of `{ \"path\": \"...\" }` objects.",
                )
            )
            return
        for idx, item in enumerate(entries):
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"].strip():
                snapshot.discovery_findings.append(
                    Finding(
                        check_id="MAN-004",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Missing `path` in `entries[{idx}]`",
                        message=f"Entry {idx} in `entries` of {manifest_path} must be an object with a non-empty string `path`.",
                        paths=(str(manifest_path),),
                        remediation="Add a valid directory `path` field.",
                    )
                )
                continue
            target_dir = resolve_manifest_entry_path(
                item["path"],
                home_dir=home_dir,
                dotdir_parent=dotdir_parent,
                repo_root=repo_root,
                config_root=config_root,
            )
            entry_inc = _compile_pattern_list(item.get("include_only"), "include_only", manifest_path, snapshot)
            entry_exc = _compile_pattern_list(item.get("exclude"), "exclude", manifest_path, snapshot)
            include_layers = list(base_include_layers)
            if entry_inc:
                include_layers.append(entry_inc)
            exc_pats = combined_exclude + entry_exc

            if not safe_is_dir(target_dir):
                snapshot.discovery_findings.append(
                    Finding(
                        check_id="MAN-004",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Missing {kind} entry directory",
                        message=f"`entries[{idx}].path` ({item['path']!r}) resolved to {target_dir}, which is not an existing directory.",
                        paths=(str(manifest_path), str(target_dir)),
                        remediation="Update the entry path to an existing directory or remove the stale entry.",
                    )
                )
                continue

            for child in safe_iterdir(target_dir):
                if not safe_is_dir(child):
                    continue
                if not _item_matches_filters(child.name, include_layers, exc_pats):
                    continue
                if kind == "plugins.json":
                    _load_plugin_dir(
                        child,
                        scope=scope,
                        priority_rank=priority_rank,
                        ancestor_depth=ancestor_depth,
                        is_builtin=False,
                        snapshot=snapshot,
                        seen_plugin_dirs=seen_plugin_dirs,
                        seen_skill_files=seen_skill_files,
                        seen_rule_files=seen_rule_files,
                    )
                else:
                    skill_md = child / "SKILL.md"
                    if safe_is_file(skill_md):
                        skey = canonical_key(skill_md)
                        if skey not in seen_skill_files:
                            seen_skill_files.add(skey)
                            snapshot.loose_skills.append(
                                load_skill_record(
                                    skill_md,
                                    scope=scope,
                                    source_name=str(target_dir),
                                    priority_rank=priority_rank,
                                    ancestor_depth=ancestor_depth,
                                )
                            )


def _scan_skills_dir(
    skills_dir: Path,
    *,
    scope: str,
    source_name: str,
    priority_rank: int,
    ancestor_depth: int,
    is_builtin: bool,
    target_list: list[SkillRecord],
    seen_skill_files: set[str],
) -> None:
    for child in safe_iterdir(skills_dir):
        if not safe_is_dir(child):
            continue
        skill_md = child / "SKILL.md"
        if not safe_is_file(skill_md):
            continue
        skey = canonical_key(skill_md)
        if skey in seen_skill_files:
            continue
        seen_skill_files.add(skey)
        target_list.append(
            load_skill_record(
                skill_md,
                scope=scope,
                source_name=source_name,
                priority_rank=priority_rank,
                ancestor_depth=ancestor_depth,
                is_builtin=is_builtin,
            )
        )


def _scan_rules_dir(
    rules_dir: Path,
    *,
    scope: str,
    source_name: str,
    snapshot: EnvironmentSnapshot,
    seen_rule_files: set[str],
) -> None:
    for child in safe_iterdir(rules_dir):
        if safe_is_file(child) and child.suffix.lower() == ".md":
            rkey = canonical_key(child)
            if rkey in seen_rule_files:
                continue
            seen_rule_files.add(rkey)
            rec = load_rule_record(child, scope=scope, source_name=source_name)
            if rec is not None:
                snapshot.rules.append(rec)


def _scan_plugins_dir(
    plugins_dir: Path,
    *,
    scope: str,
    priority_rank: int,
    ancestor_depth: int,
    is_builtin: bool,
    snapshot: EnvironmentSnapshot,
    seen_plugin_dirs: set[str],
    seen_skill_files: set[str],
    seen_rule_files: set[str],
) -> None:
    for child in safe_iterdir(plugins_dir):
        if safe_is_dir(child):
            _load_plugin_dir(
                child,
                scope=scope,
                priority_rank=priority_rank,
                ancestor_depth=ancestor_depth,
                is_builtin=is_builtin,
                snapshot=snapshot,
                seen_plugin_dirs=seen_plugin_dirs,
                seen_skill_files=seen_skill_files,
                seen_rule_files=seen_rule_files,
            )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all HTTP redirects so CSRF tokens are never forwarded off-loopback."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"Refused HTTP redirect ({code}) to protect CSRF token",
            headers,
            fp,
        )


def _parse_loopback_ls_url(raw_address: str) -> tuple[str | None, str | None]:
    """Validate ANTIGRAVITY_LS_ADDRESS targets strictly loopback before sending CSRF token."""
    addr = raw_address.strip()
    if not addr:
        return None, "ANTIGRAVITY_LS_ADDRESS is empty."
    if any(ch in addr for ch in ("\r", "\n", "\t", " ")):
        return None, "ANTIGRAVITY_LS_ADDRESS contains invalid whitespace/control characters."

    url_candidate = addr if "://" in addr else f"http://{addr}"
    try:
        parsed = urllib.parse.urlparse(url_candidate)
    except ValueError as exc:
        return None, f"Invalid ANTIGRAVITY_LS_ADDRESS URL: {exc}"

    if parsed.scheme not in ("http", "https"):
        return None, f"Unsupported scheme {parsed.scheme!r} in ANTIGRAVITY_LS_ADDRESS."
    if parsed.username is not None or parsed.password is not None:
        return None, "Refused userinfo in ANTIGRAVITY_LS_ADDRESS."

    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        return None, f"Refused non-loopback ANTIGRAVITY_LS_ADDRESS host {host!r} to protect CSRF token."

    try:
        port = parsed.port
    except ValueError:
        return None, "Invalid port in ANTIGRAVITY_LS_ADDRESS."
    if port is not None and not (1 <= port <= 65535):
        return None, f"Out-of-range port {port} in ANTIGRAVITY_LS_ADDRESS."

    host_fmt = f"[{host}]" if ":" in host else host
    netloc = f"{host_fmt}:{port}" if port is not None else host_fmt
    return f"{parsed.scheme}://{netloc}/exa.language_server_pb.LanguageServerService/GetAllPlugins", None


def fetch_ls_plugins(
    *,
    workspace_path: Path | None,
    global_only: bool,
    timeout: float = 3.0,
) -> tuple[list[LsPluginInfo] | None, str, str]:
    """Query local Antigravity Language Server GetAllPlugins read-only.

    Returns (plugins_or_none, status, note) where status is ok|skipped|unavailable|rejected.
    """
    raw_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not raw_addr or not csrf:
        return None, "skipped", "ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN not set."

    endpoint, err = _parse_loopback_ls_url(raw_addr)
    if err is not None or endpoint is None:
        return None, "rejected", err or "Invalid LS address."

    payload: dict[str, Any] = {}
    if not global_only and workspace_path is not None:
        try:
            payload = {"workspaceUris": [workspace_path.resolve().as_uri()]}
        except (ValueError, OSError):
            payload = {}

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-codeium-csrf-token": csrf,
        },
        method="POST",
    )
    # Bypass proxies AND disable redirects strictly for validated loopback traffic.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw_bytes = resp.read(_MAX_LS_RESPONSE_BYTES + 1)
            if len(raw_bytes) > _MAX_LS_RESPONSE_BYTES:
                return None, "unavailable", "Language Server GetAllPlugins response exceeded 32 MB safety cap."
            parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except (
        urllib.error.URLError,
        urllib.error.HTTPError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        ValueError,
        json.JSONDecodeError,
    ) as exc:
        return None, "unavailable", f"Language Server RPC unavailable ({exc})."

    raw_plugins = parsed.get("plugins") if isinstance(parsed, dict) else None
    if not isinstance(raw_plugins, list):
        return [], "ok", "Connected to Language Server (0 plugins returned)."

    projected: list[LsPluginInfo] = []
    for item in raw_plugins:
        if not isinstance(item, dict):
            continue
        p_path = str(item.get("path", ""))
        normalized_path = p_path.replace("\\", "/").rstrip("/")
        dir_name = normalized_path.split("/")[-1] if normalized_path else ""
        agents_raw = item.get("agents") or []
        projected.append(
            LsPluginInfo(
                name=str(item.get("name") or dir_name),
                dir_name=dir_name,
                path=p_path,
                disabled=bool(item.get("disabled", False)),
                is_global=bool(item.get("isGlobal", False)),
                skills_count=len(item.get("skills") or []),
                rules_count=len(item.get("rules") or []),
                agents_count=len(agents_raw) if isinstance(agents_raw, list) else 0,
                mcp_count=len(item.get("mcpServers") or []),
                has_hooks=bool(item.get("hooksJson")),
            )
        )
    return projected, "ok", f"Connected to Language Server ({len(projected)} plugins reported)."


def discover_environment(
    *,
    gemini_home: Path | None = None,
    workspace_path: Path | None = None,
    global_only: bool = False,
    offline: bool = False,
) -> EnvironmentSnapshot:
    """Discover all global, built-in, and workspace Antigravity customizations."""
    home_dir = Path.home()
    resolved_gemini_home = (gemini_home or (home_dir / ".gemini")).expanduser().resolve()
    config_root = resolved_gemini_home / "config"

    resolved_workspace: Path | None = None
    repo_root: Path | None = None
    ancestors: list[Path] = []
    if not global_only and workspace_path is not None:
        resolved_workspace = workspace_path.expanduser().resolve()
        ancestors, repo_root = find_workspace_ancestors(resolved_workspace)

    snapshot = EnvironmentSnapshot(
        gemini_home=resolved_gemini_home,
        config_root=config_root,
        workspace_path=resolved_workspace,
        repo_root=repo_root,
        global_only=global_only,
        workspace_ancestors=ancestors,
    )

    seen_plugin_dirs: set[str] = set()
    seen_skill_files: set[str] = set()
    seen_rule_files: set[str] = set()

    # 0. Read ~/.gemini/config/config.json (strictly read-only, plugins map only)
    config_json_path = config_root / "config.json"
    snapshot.config_json_path = config_json_path
    cfg_plugins, cfg_err = _read_config_json_plugins(config_json_path)
    snapshot.config_json_plugins = cfg_plugins
    snapshot.config_json_error = cfg_err
    if safe_exists(config_json_path):
        snapshot.json_configs.append(
            JsonConfigRecord(
                path=config_json_path,
                kind="config.json",
                scope="global",
                source_name="~/.gemini/config",
                is_enabled=True,
                data={"plugins": cfg_plugins} if cfg_err is None else None,
                parse_error=cfg_err,
            )
        )

    # 1. Workspace discovery (Priority 1: hierarchical, Priority 2: workspace JSON manifests)
    for depth, ancestor in enumerate(ancestors):
        for rule_fname in RULE_FILENAMES:
            rule_path = ancestor / rule_fname
            if safe_is_file(rule_path):
                rkey = canonical_key(rule_path)
                if rkey not in seen_rule_files:
                    seen_rule_files.add(rkey)
                    rec = load_rule_record(rule_path, scope="workspace", source_name=str(ancestor))
                    if rec is not None:
                        snapshot.rules.append(rec)

        present_dotdirs: list[Path] = []
        for dotname in WORKSPACE_DOTDIRS:
            dotdir = ancestor / dotname
            if not safe_is_dir(dotdir):
                continue
            present_dotdirs.append(dotdir)

            _scan_rules_dir(
                dotdir / "rules",
                scope="workspace",
                source_name=str(dotdir),
                snapshot=snapshot,
                seen_rule_files=seen_rule_files,
            )
            rules_json = dotdir / "rules.json"
            if safe_is_file(rules_json):
                rdata, rempty, rerr = _parse_json_file(rules_json, allow_empty=False)
                snapshot.json_configs.append(
                    JsonConfigRecord(
                        path=rules_json,
                        kind="rules.json",
                        scope="workspace",
                        source_name=str(dotdir),
                        is_enabled=True,
                        is_empty=rempty,
                        data=rdata,
                        parse_error=rerr,
                    )
                )

            _scan_skills_dir(
                dotdir / "skills",
                scope="workspace",
                source_name=str(dotdir),
                priority_rank=1,
                ancestor_depth=depth,
                is_builtin=False,
                target_list=snapshot.loose_skills,
                seen_skill_files=seen_skill_files,
            )
            _scan_plugins_dir(
                dotdir / "plugins",
                scope="workspace",
                priority_rank=1,
                ancestor_depth=depth,
                is_builtin=False,
                snapshot=snapshot,
                seen_plugin_dirs=seen_plugin_dirs,
                seen_skill_files=seen_skill_files,
                seen_rule_files=seen_rule_files,
            )

            ws_hooks = dotdir / "hooks.json"
            if safe_is_file(ws_hooks):
                _load_hooks_file(
                    ws_hooks,
                    scope="workspace",
                    source_name=str(dotdir),
                    source_key=canonical_key(dotdir),
                    is_enabled=True,
                    is_misplaced=False,
                    snapshot=snapshot,
                )

            ws_skills_json = dotdir / "skills.json"
            if safe_is_file(ws_skills_json):
                process_collection_manifest(
                    ws_skills_json,
                    kind="skills.json",
                    scope="workspace_json",
                    priority_rank=2,
                    ancestor_depth=depth,
                    home_dir=home_dir,
                    dotdir_parent=ancestor,
                    repo_root=repo_root,
                    config_root=config_root,
                    snapshot=snapshot,
                    visited=set(),
                    seen_plugin_dirs=seen_plugin_dirs,
                    seen_skill_files=seen_skill_files,
                    seen_rule_files=seen_rule_files,
                )
            ws_plugins_json = dotdir / "plugins.json"
            if safe_is_file(ws_plugins_json):
                process_collection_manifest(
                    ws_plugins_json,
                    kind="plugins.json",
                    scope="workspace_json",
                    priority_rank=2,
                    ancestor_depth=depth,
                    home_dir=home_dir,
                    dotdir_parent=ancestor,
                    repo_root=repo_root,
                    config_root=config_root,
                    snapshot=snapshot,
                    visited=set(),
                    seen_plugin_dirs=seen_plugin_dirs,
                    seen_skill_files=seen_skill_files,
                    seen_rule_files=seen_rule_files,
                )

        if present_dotdirs:
            snapshot.workspace_dotdirs_by_ancestor[ancestor] = present_dotdirs

    # 2. Global discovery (Priority 3: ~/.gemini/config/)
    if safe_is_dir(config_root):
        for rule_fname in RULE_FILENAMES:
            rule_path = config_root / rule_fname
            if safe_is_file(rule_path):
                rkey = canonical_key(rule_path)
                if rkey not in seen_rule_files:
                    seen_rule_files.add(rkey)
                    rec = load_rule_record(rule_path, scope="global", source_name="~/.gemini/config")
                    if rec is not None:
                        snapshot.rules.append(rec)

        _scan_rules_dir(
            config_root / "rules",
            scope="global",
            source_name="~/.gemini/config/rules",
            snapshot=snapshot,
            seen_rule_files=seen_rule_files,
        )
        global_rules_json = config_root / "rules.json"
        if safe_is_file(global_rules_json):
            rdata, rempty, rerr = _parse_json_file(global_rules_json, allow_empty=False)
            snapshot.json_configs.append(
                JsonConfigRecord(
                    path=global_rules_json,
                    kind="rules.json",
                    scope="global",
                    source_name="~/.gemini/config",
                    is_enabled=True,
                    is_empty=rempty,
                    data=rdata,
                    parse_error=rerr,
                )
            )

        _scan_skills_dir(
            config_root / "skills",
            scope="global",
            source_name="~/.gemini/config/skills",
            priority_rank=3,
            ancestor_depth=0,
            is_builtin=False,
            target_list=snapshot.loose_skills,
            seen_skill_files=seen_skill_files,
        )
        _scan_plugins_dir(
            config_root / "plugins",
            scope="global",
            priority_rank=3,
            ancestor_depth=0,
            is_builtin=False,
            snapshot=snapshot,
            seen_plugin_dirs=seen_plugin_dirs,
            seen_skill_files=seen_skill_files,
            seen_rule_files=seen_rule_files,
        )

        global_mcp = config_root / "mcp_config.json"
        if safe_is_file(global_mcp):
            _load_mcp_file(
                global_mcp,
                scope="global",
                source_name="~/.gemini/config",
                source_key=canonical_key(config_root),
                is_enabled=True,
                allow_empty=True,  # 0-byte global mcp_config.json is normal on default installs
                snapshot=snapshot,
            )

        global_hooks = config_root / "hooks.json"
        if safe_is_file(global_hooks):
            _load_hooks_file(
                global_hooks,
                scope="global",
                source_name="~/.gemini/config",
                source_key=canonical_key(config_root),
                is_enabled=True,
                is_misplaced=False,
                snapshot=snapshot,
            )

    # 3. Built-in discovery (Priority 4: ~/.gemini/antigravity/builtin/)
    builtin_root = resolved_gemini_home / "antigravity" / "builtin"
    if safe_is_dir(builtin_root):
        _scan_plugins_dir(
            builtin_root / "plugins",
            scope="builtin",
            priority_rank=4,
            ancestor_depth=0,
            is_builtin=True,
            snapshot=snapshot,
            seen_plugin_dirs=seen_plugin_dirs,
            seen_skill_files=seen_skill_files,
            seen_rule_files=seen_rule_files,
        )
        _scan_skills_dir(
            builtin_root / "skills",
            scope="builtin",
            source_name="builtin/skills",
            priority_rank=4,
            ancestor_depth=0,
            is_builtin=True,
            target_list=snapshot.builtin_skills,
            seen_skill_files=seen_skill_files,
        )
        _scan_skills_dir(
            builtin_root / "contrib" / "skills",
            scope="builtin",
            source_name="builtin/contrib/skills",
            priority_rank=4,
            ancestor_depth=0,
            is_builtin=True,
            target_list=snapshot.builtin_skills,
            seen_skill_files=seen_skill_files,
        )

    # 4. Global declared JSON configs (Priority 5: ~/.gemini/config/{plugins,skills}.json)
    if safe_is_dir(config_root):
        global_skills_json = config_root / "skills.json"
        if safe_is_file(global_skills_json):
            process_collection_manifest(
                global_skills_json,
                kind="skills.json",
                scope="global_json",
                priority_rank=5,
                ancestor_depth=0,
                home_dir=home_dir,
                dotdir_parent=None,
                repo_root=None,
                config_root=config_root,
                snapshot=snapshot,
                visited=set(),
                seen_plugin_dirs=seen_plugin_dirs,
                seen_skill_files=seen_skill_files,
                seen_rule_files=seen_rule_files,
            )
        global_plugins_json = config_root / "plugins.json"
        if safe_is_file(global_plugins_json):
            process_collection_manifest(
                global_plugins_json,
                kind="plugins.json",
                scope="global_json",
                priority_rank=5,
                ancestor_depth=0,
                home_dir=home_dir,
                dotdir_parent=None,
                repo_root=None,
                config_root=config_root,
                snapshot=snapshot,
                visited=set(),
                seen_plugin_dirs=seen_plugin_dirs,
                seen_skill_files=seen_skill_files,
                seen_rule_files=seen_rule_files,
            )

    # 5. CLI settings (~/.gemini/antigravity-cli/settings.json)
    cli_settings = resolved_gemini_home / "antigravity-cli" / "settings.json"
    snapshot.cli_settings_path = cli_settings
    if safe_is_file(cli_settings):
        snapshot.cli_settings_exists = True
        sdata, sempty, serr = _parse_json_file(cli_settings, allow_empty=False)
        snapshot.cli_settings_error = serr
        snapshot.json_configs.append(
            JsonConfigRecord(
                path=cli_settings,
                kind="settings.json",
                scope="cli",
                source_name="~/.gemini/antigravity-cli",
                is_enabled=True,
                is_empty=sempty,
                data=sdata,
                parse_error=serr,
            )
        )

    # 6. Optional read-only Language Server parity snapshot
    if not offline:
        ls_plugins, ls_status, ls_note = fetch_ls_plugins(
            workspace_path=resolved_workspace,
            global_only=global_only,
        )
        snapshot.ls_plugins = ls_plugins
        snapshot.ls_status = ls_status
        snapshot.ls_note = ls_note

    return snapshot
