"""Manifest, schema, and targeted file validation checks (MAN-001 through MAN-007)."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

from agy_env_doctor.agy_cli import find_agy_binary, validate_plugin_with_agy
from agy_env_doctor.checks.budget import RULE_MAX_BYTES, RULE_WARN_BYTES
from agy_env_doctor.discovery import (
    WORKSPACE_DOTDIRS,
    canonical_key,
    find_plugin_manifest,
    find_workspace_ancestors,
    is_absolute_config_path,
    load_rule_record,
    load_skill_record,
    process_collection_manifest,
    safe_is_dir,
    safe_is_file,
    safe_iterdir,
    safe_read_text,
)
from agy_env_doctor.jsonc import loads_jsonc
from agy_env_doctor.models import (
    AuditConfig,
    EnvironmentSnapshot,
    Finding,
    JsonConfigRecord,
    PluginRecord,
    RuleRecord,
    Severity,
    SkillRecord,
)

OFFICIAL_PLUGIN_FIELDS = frozenset(
    {
        "name",
        "description",
        "logo",
        "suggestedPrompts",
        "displayName",
        "version",
        "author",
        "homepage",
        "repository",
        "disabled",
    }
)
OFFICIAL_AUTHOR_FIELDS = frozenset({"name", "url"})
VALID_LOGO_EXTENSIONS = frozenset({".png", ".svg", ".jpg", ".jpeg", ".webp"})
KEBAB_CASE_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

GROUPED_HOOK_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
FLAT_HOOK_EVENTS = frozenset({"SessionStart", "PreInvocation", "PostInvocation", "Stop"})
ALL_HOOK_EVENTS = GROUPED_HOOK_EVENTS | FLAT_HOOK_EVENTS

_SECRET_VALUE_PREFIXES = (
    "AIza",
    "sk-",
    "ghp_",
    "gho_",
    "github_pat_",
    "xoxb-",
    "xoxp-",
    "AKIA",
    "ya29.",
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?:^|[_-])(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE_KEY|ACCESS_KEY|AUTH_KEY|CLIENT_SECRET|AUTHORIZATION)(?:$|[_-])",
    re.IGNORECASE,
)
_PATH_LIKE_KEY_RE = re.compile(r"(?:_PATH|_FILE|_DIR|_LOCATION)$", re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(
    r"^(?:\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|%[A-Za-z_][A-Za-z0-9_]*%|<[^>]+>|YOUR_[A-Z0-9_]+|CHANGE_ME|REPLACE_ME|TODO)$",
    re.IGNORECASE,
)


def _is_valid_https_url(raw: Any) -> bool:
    if not isinstance(raw, str):
        return False
    parsed = urllib.parse.urlparse(raw.strip())
    return parsed.scheme == "https" and bool(parsed.netloc)


def run_manifest_checks(snapshot: EnvironmentSnapshot, config: AuditConfig) -> list[Finding]:
    findings: list[Finding] = []

    # Include MAN-004 errors recorded during plugins.json / skills.json traversal.
    findings.extend(snapshot.discovery_findings)

    # MAN-001: JSON / JSONC parse errors across discovered config files
    for cfg in snapshot.json_configs:
        if not cfg.is_enabled and not config.include_disabled:
            continue
        if cfg.parse_error:
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid JSON/JSONC in {cfg.kind}",
                    message=f"Failed to parse `{cfg.path}`: {cfg.parse_error}",
                    paths=(str(cfg.path),),
                    remediation=f"Fix the JSON/JSONC syntax error in `{cfg.path.name}`.",
                    evidence={"kind": cfg.kind, "scope": cfg.scope},
                )
            )

    # MAN-002: plugin.json validation
    for plugin in snapshot.plugins:
        if not plugin.enabled and not config.include_disabled:
            continue
        findings.extend(validate_plugin_record(plugin))

    # MAN-003: SKILL.md frontmatter validation
    skills_to_check = snapshot.all_skills(
        include_builtin=True,
        enabled_only=not config.include_disabled,
    )
    for skill in skills_to_check:
        findings.extend(validate_skill_record(skill))

    # MAN-004 (broken local rule includes)
    for rule in snapshot.all_rules(include_builtin=True, enabled_only=not config.include_disabled):
        if rule.broken_includes:
            findings.append(
                Finding(
                    check_id="MAN-004",
                    severity=Severity.WARNING,
                    category="manifests",
                    title=f"Broken local include(s) in rule `{rule.path.name}`",
                    message=(
                        f"Rule `{rule.path}` references {len(rule.broken_includes)} missing local include path(s): "
                        f"{', '.join(rule.broken_includes[:5])}."
                    ),
                    paths=(str(rule.path),),
                    remediation="Update or remove broken `@[label](path)` references in the rule file.",
                    evidence={"brokenIncludes": rule.broken_includes},
                )
            )

    # MAN-005: Portability checks on plugins.json / skills.json paths
    home_norm = os.path.normcase(os.path.realpath(str(Path.home())))
    for cfg in snapshot.json_configs:
        if cfg.kind not in ("plugins.json", "skills.json") or cfg.parse_error or not isinstance(cfg.data, dict):
            continue
        findings.extend(_check_collection_portability(cfg, home_norm))

    # MAN-006: hooks.json placement and structure
    for plugin in snapshot.plugins:
        if not plugin.enabled and not config.include_disabled:
            continue
        if plugin.misplaced_hooks_path is not None:
            if plugin.hooks_path is None:
                findings.append(
                    Finding(
                        check_id="MAN-006",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Misplaced `hooks/hooks.json` in native plugin `{plugin.dir_name}`",
                        message=(
                            f"Native plugin `{plugin.dir_name}` defines `{plugin.misplaced_hooks_path}` without a root "
                            "`hooks.json`. Runtime native plugin discovery strictly loads `<plugin_dir>/hooks.json` "
                            "and silently ignores `hooks/hooks.json`."
                        ),
                        paths=(str(plugin.misplaced_hooks_path),),
                        remediation="Move `hooks/hooks.json` to `<plugin_dir>/hooks.json` (and update relative script paths).",
                        evidence={"pluginDir": plugin.dir_name},
                    )
                )
            else:
                findings.append(
                    Finding(
                        check_id="MAN-006",
                        severity=Severity.WARNING,
                        category="manifests",
                        title=f"Redundant `hooks/hooks.json` alongside root `hooks.json` in `{plugin.dir_name}`",
                        message=(
                            f"Plugin `{plugin.dir_name}` contains both root `hooks.json` and `hooks/hooks.json`. "
                            "Only root `hooks.json` is loaded for native Antigravity plugins."
                        ),
                        paths=(str(plugin.hooks_path), str(plugin.misplaced_hooks_path)),
                        remediation="Remove the unused `hooks/hooks.json` copy to avoid confusion.",
                        evidence={"pluginDir": plugin.dir_name},
                    )
                )

    for hf in snapshot.hook_files:
        if not hf.is_enabled and not config.include_disabled:
            continue
        if hf.parse_error:
            continue
        findings.extend(validate_hooks_dict(hf.data, hf.path))

    # MAN-007: mcp_config.json validation
    for cfg in snapshot.json_configs:
        if cfg.kind != "mcp_config.json":
            continue
        if not cfg.is_enabled and not config.include_disabled:
            continue
        if cfg.parse_error or cfg.is_empty:
            continue
        findings.extend(validate_mcp_config_data(cfg.data, cfg.path))

    return findings


def validate_plugin_record(plugin: PluginRecord) -> list[Finding]:
    """Validate a plugin's manifest (`MAN-001` / `MAN-002`)."""
    findings: list[Finding] = []
    manifest_str = str(plugin.manifest_path or plugin.root_path)

    if plugin.manifest_error:
        findings.append(
            Finding(
                check_id="MAN-001",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Invalid `plugin.json` in `{plugin.dir_name}`",
                message=f"Failed to parse `{manifest_str}`: {plugin.manifest_error}",
                paths=(manifest_str,),
                remediation="Fix the JSONC syntax or ensure the manifest root is a JSON object.",
            )
        )
        return findings

    data = plugin.manifest_data
    if not isinstance(data, dict):
        return findings

    for str_field in ("name", "description", "displayName", "version", "logo", "homepage"):
        if str_field in data and not isinstance(data[str_field], str):
            findings.append(
                Finding(
                    check_id="MAN-002",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `{str_field}` type in `plugin.json`",
                    message=f"`{str_field}` in `{manifest_str}` must be a string.",
                    paths=(manifest_str,),
                    remediation=f"Set `{str_field}` to a string value.",
                )
            )

    if "disabled" in data and not isinstance(data["disabled"], bool):
        findings.append(
            Finding(
                check_id="MAN-002",
                severity=Severity.ERROR,
                category="manifests",
                title="Invalid `disabled` type in `plugin.json`",
                message=f"`disabled` in `{manifest_str}` must be a boolean (`true` or `false`).",
                paths=(manifest_str,),
                remediation="Set `disabled` to a JSON boolean.",
            )
        )

    if (
        isinstance(data.get("name"), str)
        and data["name"].strip()
        and not plugin.is_builtin
        and not plugin.is_marketplace
        and not KEBAB_CASE_RE.match(data["name"].strip())
    ):
        findings.append(
            Finding(
                check_id="MAN-002",
                severity=Severity.INFO,
                category="manifests",
                title=f"Plugin name `{data['name']}` is not lowercase kebab-case",
                message=f"`name` in `{manifest_str}` does not follow recommended lowercase kebab-case.",
                paths=(manifest_str,),
                remediation="Use lowercase letters, digits, and hyphens (e.g., `my-plugin`).",
            )
        )

    if isinstance(data.get("homepage"), str) and not _is_valid_https_url(data["homepage"]):
        findings.append(
            Finding(
                check_id="MAN-002",
                severity=Severity.ERROR,
                category="manifests",
                title="Invalid `homepage` URL in `plugin.json`",
                message=f"`homepage` in `{manifest_str}` must be a valid `https://` URL with host.",
                paths=(manifest_str,),
                remediation="Use a valid `https://` URL for `homepage`.",
            )
        )

    if "repository" in data:
        repo = data["repository"]
        repo_ok = _is_valid_https_url(repo) or (
            isinstance(repo, dict) and _is_valid_https_url(repo.get("url"))
        )
        if not repo_ok:
            findings.append(
                Finding(
                    check_id="MAN-002",
                    severity=Severity.ERROR,
                    category="manifests",
                    title="Invalid `repository` in `plugin.json`",
                    message=(
                        f"`repository` in `{manifest_str}` must be a valid `https://` URL "
                        "or `{\"type\": \"git\", \"url\": \"https://...\"}`."
                    ),
                    paths=(manifest_str,),
                    remediation="Update `repository` to a valid `https://` URL string or object.",
                )
            )

    unknown_nested: list[str] = []
    if "author" in data:
        author = data["author"]
        if isinstance(author, str):
            pass
        elif isinstance(author, dict):
            if not isinstance(author.get("name"), str) or not author["name"].strip():
                findings.append(
                    Finding(
                        check_id="MAN-002",
                        severity=Severity.ERROR,
                        category="manifests",
                        title="Missing `author.name` in `plugin.json`",
                        message=f"`author` object in `{manifest_str}` requires a non-empty string `name`.",
                        paths=(manifest_str,),
                        remediation="Add a `name` string inside `author`.",
                    )
                )
            if "url" in author and not _is_valid_https_url(author["url"]):
                findings.append(
                    Finding(
                        check_id="MAN-002",
                        severity=Severity.ERROR,
                        category="manifests",
                        title="Invalid `author.url` in `plugin.json`",
                        message=f"`author.url` in `{manifest_str}` must be a valid `https://` URL with host.",
                        paths=(manifest_str,),
                        remediation="Use a valid `https://` URL for `author.url`.",
                    )
                )
            for k in sorted(set(author.keys()) - OFFICIAL_AUTHOR_FIELDS):
                unknown_nested.append(f"author.{k}")
        else:
            findings.append(
                Finding(
                    check_id="MAN-002",
                    severity=Severity.ERROR,
                    category="manifests",
                    title="Invalid `author` type in `plugin.json`",
                    message=f"`author` in `{manifest_str}` must be a string or an object with `name`.",
                    paths=(manifest_str,),
                    remediation="Set `author` to a string or `{\"name\": \"...\"}`.",
                )
            )

    if isinstance(data.get("logo"), str) and data["logo"].strip():
        logo = data["logo"].strip()
        if logo.startswith(("http://", "https://")):
            sev = Severity.INFO if plugin.is_marketplace else Severity.WARNING
            findings.append(
                Finding(
                    check_id="MAN-002",
                    severity=sev,
                    category="manifests",
                    title=f"Remote URL `logo` in `{plugin.dir_name}/plugin.json`",
                    message=(
                        f"`logo` is set to a URL (`{logo}`). Antigravity's local plugin loader silently rejects "
                        "URLs and absolute paths, expecting a plugin-relative file path such as `assets/logo.svg`."
                    ),
                    paths=(manifest_str,),
                    remediation="Bundle a local relative asset (e.g., `assets/logo.svg`) inside the plugin directory.",
                )
            )
        elif is_absolute_config_path(logo):
            findings.append(
                Finding(
                    check_id="MAN-002",
                    severity=Severity.WARNING,
                    category="manifests",
                    title=f"Absolute path `logo` in `{plugin.dir_name}/plugin.json`",
                    message=f"`logo` (`{logo}`) is an absolute path, which the Antigravity loader silently rejects.",
                    paths=(manifest_str,),
                    remediation="Use a path relative to the plugin root (e.g., `assets/logo.svg`).",
                )
            )
        else:
            logo_file = plugin.root_path / logo
            escaped_root = False
            try:
                escaped_root = not logo_file.resolve().is_relative_to(plugin.root_path.resolve())
            except (OSError, ValueError):
                escaped_root = True

            if escaped_root:
                findings.append(
                    Finding(
                        check_id="MAN-002",
                        severity=Severity.WARNING,
                        category="manifests",
                        title=f"`logo` path escapes plugin directory in `{plugin.dir_name}`",
                        message=f"`logo` (`{logo}`) traverses outside `{plugin.root_path}`.",
                        paths=(manifest_str,),
                        remediation="Place the logo inside the plugin directory (e.g., `assets/logo.svg`).",
                    )
                )
            else:
                ext = Path(logo).suffix.lower()
                if ext not in VALID_LOGO_EXTENSIONS:
                    findings.append(
                        Finding(
                            check_id="MAN-002",
                            severity=Severity.WARNING,
                            category="manifests",
                            title=f"Unsupported `logo` extension `{ext}` in `{plugin.dir_name}`",
                            message=f"`logo` (`{logo}`) should end in one of: {', '.join(sorted(VALID_LOGO_EXTENSIONS))}.",
                            paths=(manifest_str,),
                            remediation="Convert the logo asset to `.svg`, `.png`, `.jpg`, `.jpeg`, or `.webp`.",
                        )
                    )
                elif not safe_is_file(logo_file):
                    findings.append(
                        Finding(
                            check_id="MAN-002",
                            severity=Severity.WARNING,
                            category="manifests",
                            title=f"Missing `logo` asset in `{plugin.dir_name}`",
                            message=f"`logo` points to `{logo}`, but `{logo_file}` does not exist.",
                            paths=(manifest_str, str(logo_file)),
                            remediation="Add the referenced logo file or remove the `logo` field.",
                        )
                    )

    if "suggestedPrompts" in data:
        prompts = data["suggestedPrompts"]
        if not isinstance(prompts, list) or not all(isinstance(p, str) for p in prompts):
            findings.append(
                Finding(
                    check_id="MAN-002",
                    severity=Severity.ERROR,
                    category="manifests",
                    title="Invalid `suggestedPrompts` in `plugin.json`",
                    message=f"`suggestedPrompts` in `{manifest_str}` must be an array of strings.",
                    paths=(manifest_str,),
                    remediation="Set `suggestedPrompts` to an array of up to 3 non-empty prompt strings.",
                )
            )
        else:
            if len(prompts) > 3:
                findings.append(
                    Finding(
                        check_id="MAN-002",
                        severity=Severity.INFO,
                        category="manifests",
                        title=f"`suggestedPrompts` has {len(prompts)} entries in `{plugin.dir_name}`",
                        message=(
                            f"`suggestedPrompts` in `{manifest_str}` contains {len(prompts)} entries; "
                            "Antigravity ignores prompts beyond the first 3."
                        ),
                        paths=(manifest_str,),
                        remediation="Trim `suggestedPrompts` to 3 entries for predictable UI cards.",
                    )
                )
            if any(not p.strip() for p in prompts):
                findings.append(
                    Finding(
                        check_id="MAN-002",
                        severity=Severity.INFO,
                        category="manifests",
                        title=f"Empty string in `suggestedPrompts` in `{plugin.dir_name}`",
                        message=f"`suggestedPrompts` in `{manifest_str}` includes empty string(s) that are skipped.",
                        paths=(manifest_str,),
                        remediation="Remove empty strings from `suggestedPrompts`.",
                    )
                )

    unknown_top = sorted(set(data.keys()) - OFFICIAL_PLUGIN_FIELDS)
    unknown_all = unknown_top + unknown_nested
    if unknown_all:
        findings.append(
            Finding(
                check_id="MAN-002",
                severity=Severity.INFO,
                category="manifests",
                title=f"Unsupported `plugin.json` field(s) in `{plugin.dir_name}`",
                message=(
                    f"`{manifest_str}` contains field(s) outside Antigravity's documented manifest schema "
                    f"({', '.join(unknown_all)}). These are silently discarded by the loader."
                ),
                paths=(manifest_str,),
                remediation="For local Antigravity plugins, remove unsupported keys to keep manifests clean.",
                evidence={"pluginDir": plugin.dir_name, "unknownFields": unknown_all},
            )
        )

    return findings


def validate_skill_record(skill: SkillRecord) -> list[Finding]:
    """Validate a SKILL.md record (`MAN-003`)."""
    findings: list[Finding] = []
    path_str = str(skill.skill_md_path)

    if skill.frontmatter_error:
        findings.append(
            Finding(
                check_id="MAN-003",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Invalid YAML frontmatter in `{skill.dir_name}/SKILL.md`",
                message=f"`{path_str}` frontmatter parse failed: {skill.frontmatter_error}",
                paths=(path_str,),
                remediation="Ensure `SKILL.md` begins with valid YAML frontmatter delimited by `---` lines.",
            )
        )
        return findings

    if not skill.frontmatter_present:
        findings.append(
            Finding(
                check_id="MAN-003",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Missing YAML frontmatter in `{skill.dir_name}/SKILL.md`",
                message=f"`{path_str}` is missing the required leading `---` YAML frontmatter block.",
                paths=(path_str,),
                remediation="Add leading YAML frontmatter with `name` and `description` fields.",
            )
        )
        return findings

    missing = []
    if not skill.name:
        missing.append("name")
    if not skill.description:
        missing.append("description")
    if missing:
        findings.append(
            Finding(
                check_id="MAN-003",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Missing required field(s) in `{skill.dir_name}/SKILL.md`",
                message=f"`{path_str}` is missing required frontmatter field(s): {', '.join(missing)}.",
                paths=(path_str,),
                remediation="Provide non-empty `name` and `description` fields in `SKILL.md` frontmatter.",
                evidence={"missingFields": missing},
            )
        )
        return findings

    if (
        skill.name
        and not skill.is_builtin
        and not skill.is_marketplace
        and not KEBAB_CASE_RE.match(skill.name)
    ):
        findings.append(
            Finding(
                check_id="MAN-003",
                severity=Severity.WARNING,
                category="manifests",
                title=f"Skill name `{skill.name}` is not lowercase kebab-case",
                message=f"`name: {skill.name}` in `{path_str}` should be lowercase and hyphenated.",
                paths=(path_str,),
                remediation="Rename `name` to lowercase kebab-case (e.g., `my-skill`).",
            )
        )

    return findings


def _check_collection_portability(cfg: JsonConfigRecord, home_norm: str) -> list[Finding]:
    """MAN-005: Check for hardcoded OS-specific absolute paths in plugins.json / skills.json."""
    findings: list[Finding] = []
    data = cfg.data
    if not isinstance(data, dict):
        return findings

    is_workspace = cfg.scope in ("workspace", "workspace_json")
    home_prefix = home_norm.rstrip(os.sep) + os.sep

    for section in ("entries", "inherits"):
        items = data.get(section)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            raw_path = item["path"].strip()
            if not is_absolute_config_path(raw_path):
                continue

            under_home = False
            if not (os.name == "nt" and raw_path.startswith("/") and not raw_path.startswith("//")):
                try:
                    resolved_norm = os.path.normcase(os.path.realpath(raw_path))
                    under_home = resolved_norm == home_norm or resolved_norm.startswith(home_prefix)
                except (OSError, ValueError):
                    under_home = False

            if is_workspace:
                findings.append(
                    Finding(
                        check_id="MAN-005",
                        severity=Severity.WARNING,
                        category="manifests",
                        title=f"Hardcoded absolute path in workspace `{cfg.path.name}`",
                        message=(
                            f"`{section}[{idx}].path` ({raw_path!r}) in `{cfg.path}` is a machine-specific "
                            "absolute path that will break on other machines or for teammates."
                        ),
                        paths=(str(cfg.path),),
                        remediation="Replace with a workspace-relative path (resolved relative to the `.agents/` parent or repo root).",
                        evidence={"field": f"{section}[{idx}].path", "rawPath": raw_path},
                    )
                )
            elif under_home:
                findings.append(
                    Finding(
                        check_id="MAN-005",
                        severity=Severity.WARNING,
                        category="manifests",
                        title=f"Hardcoded home path in `{cfg.path.name}`",
                        message=(
                            f"`{section}[{idx}].path` ({raw_path!r}) in `{cfg.path}` points inside your home "
                            "directory using a hardcoded absolute path."
                        ),
                        paths=(str(cfg.path),),
                        remediation="Use a portable home-relative `~/...` path instead.",
                        evidence={"field": f"{section}[{idx}].path", "rawPath": raw_path},
                    )
                )
            else:
                findings.append(
                    Finding(
                        check_id="MAN-005",
                        severity=Severity.INFO,
                        category="manifests",
                        title=f"Machine-specific absolute path in global `{cfg.path.name}`",
                        message=(
                            f"`{section}[{idx}].path` ({raw_path!r}) in `{cfg.path}` points outside `$HOME` "
                            "with an OS-specific absolute path, reducing portability across machines."
                        ),
                        paths=(str(cfg.path),),
                        remediation=(
                            "Acceptable for a single machine; if syncing configs across machines, store shared "
                            "plugins under `~/` (using `~/...`) or install them into `~/.gemini/config/plugins/`."
                        ),
                        evidence={"field": f"{section}[{idx}].path", "rawPath": raw_path},
                    )
                )
    return findings


def validate_hooks_dict(data: Any, path: Path) -> list[Finding]:
    """Validate parsed hooks.json structure (`MAN-006`)."""
    findings: list[Finding] = []
    path_str = str(path)

    if not isinstance(data, dict):
        findings.append(
            Finding(
                check_id="MAN-006",
                severity=Severity.ERROR,
                category="manifests",
                title="Invalid `hooks.json` root type",
                message=f"`{path_str}` root must be a JSON object mapping hook names to event specs.",
                paths=(path_str,),
                remediation="Wrap hook definitions in a top-level JSON object.",
            )
        )
        return findings

    for hook_name, spec in data.items():
        if not isinstance(spec, dict):
            findings.append(
                Finding(
                    check_id="MAN-006",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid hook spec `{hook_name}`",
                    message=f"Hook `{hook_name}` in `{path_str}` must be a JSON object.",
                    paths=(path_str,),
                    remediation=f"Define `{hook_name}` as an object containing lifecycle event arrays.",
                )
            )
            continue

        if "enabled" in spec and not isinstance(spec["enabled"], bool):
            findings.append(
                Finding(
                    check_id="MAN-006",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `enabled` flag on hook `{hook_name}`",
                    message=f"`enabled` on hook `{hook_name}` in `{path_str}` must be a boolean.",
                    paths=(path_str,),
                    remediation="Set `enabled` to `true` or `false`.",
                )
            )

        for event_name, event_val in spec.items():
            if event_name == "enabled":
                continue
            if event_name not in ALL_HOOK_EVENTS:
                findings.append(
                    Finding(
                        check_id="MAN-006",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Unknown hook event `{event_name}` in `{hook_name}`",
                        message=(
                            f"Event `{event_name}` in `{path_str}` is not a supported Antigravity hook event "
                            f"(valid: {', '.join(sorted(ALL_HOOK_EVENTS))})."
                        ),
                        paths=(path_str,),
                        remediation="Use one of the supported lifecycle event names.",
                    )
                )
                continue

            if not isinstance(event_val, list):
                findings.append(
                    Finding(
                        check_id="MAN-006",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Hook event `{event_name}` must be an array",
                        message=f"`{hook_name}.{event_name}` in `{path_str}` must be a JSON array.",
                        paths=(path_str,),
                        remediation=f"Change `{event_name}` to an array of handler/matcher objects.",
                    )
                )
                continue

            if event_name in GROUPED_HOOK_EVENTS:
                for idx, grp in enumerate(event_val):
                    if not isinstance(grp, dict) or not isinstance(grp.get("hooks"), list):
                        findings.append(
                            Finding(
                                check_id="MAN-006",
                                severity=Severity.ERROR,
                                category="manifests",
                                title=f"`{event_name}` requires grouped `matcher` + `hooks` structure",
                                message=(
                                    f"`{hook_name}.{event_name}[{idx}]` in `{path_str}` must be an object "
                                    "containing a `hooks` array (and optional `matcher` regex)."
                                ),
                                paths=(path_str,),
                                remediation=f"Wrap `{event_name}` handlers inside `{{\"matcher\": \"*\", \"hooks\": [...]}}`.",
                            )
                        )
                        continue
                    matcher = grp.get("matcher", "")
                    if not isinstance(matcher, str):
                        findings.append(
                            Finding(
                                check_id="MAN-006",
                                severity=Severity.ERROR,
                                category="manifests",
                                title=f"Invalid `matcher` type in `{hook_name}.{event_name}[{idx}]`",
                                message=f"`matcher` in `{path_str}` must be a string.",
                                paths=(path_str,),
                                remediation="Set `matcher` to `\"*\"`, `\"\"`, or a valid regex string.",
                            )
                        )
                    elif matcher not in ("*", ""):
                        try:
                            re.compile(matcher)
                        except re.error as exc:
                            findings.append(
                                Finding(
                                    check_id="MAN-006",
                                    severity=Severity.ERROR,
                                    category="manifests",
                                    title=f"Invalid regex `matcher` in `{hook_name}.{event_name}[{idx}]`",
                                    message=f"`matcher` ({matcher!r}) in `{path_str}` is not a valid regex: {exc}",
                                    paths=(path_str,),
                                    remediation="Fix the regular expression or use `\"*\"` to match all tools.",
                                )
                            )
                    for h_idx, handler in enumerate(grp["hooks"]):
                        findings.extend(
                            _validate_hook_handler(handler, f"{hook_name}.{event_name}[{idx}].hooks[{h_idx}]", path_str)
                        )
            else:
                for h_idx, handler in enumerate(event_val):
                    if isinstance(handler, dict) and "hooks" in handler and "command" not in handler:
                        findings.append(
                            Finding(
                                check_id="MAN-006",
                                severity=Severity.ERROR,
                                category="manifests",
                                title=f"`{event_name}` uses flat handler list, not grouped `hooks`",
                                message=(
                                    f"`{hook_name}.{event_name}[{h_idx}]` in `{path_str}` uses a grouped `hooks` wrapper, "
                                    f"but `{event_name}` expects handler objects directly."
                                ),
                                paths=(path_str,),
                                remediation=f"Place `{{\"type\": \"command\", \"command\": \"...\"}}` objects directly in `{event_name}`.",
                            )
                        )
                        continue
                    findings.extend(
                        _validate_hook_handler(handler, f"{hook_name}.{event_name}[{h_idx}]", path_str)
                    )

    return findings


def _validate_hook_handler(handler: Any, label: str, path_str: str) -> list[Finding]:
    findings: list[Finding] = []
    if not isinstance(handler, dict):
        findings.append(
            Finding(
                check_id="MAN-006",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Invalid hook handler `{label}`",
                message=f"Handler `{label}` in `{path_str}` must be a JSON object.",
                paths=(path_str,),
                remediation="Define each handler as `{\"type\": \"command\", \"command\": \"...\"}`.",
            )
        )
        return findings

    h_type = handler.get("type", "command")
    if h_type != "command":
        findings.append(
            Finding(
                check_id="MAN-006",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Unsupported hook handler type `{h_type}`",
                message=f"Handler `{label}` in `{path_str}` sets `type` to {h_type!r}; only `\"command\"` is supported.",
                paths=(path_str,),
                remediation="Set `type` to `\"command\"` or omit it.",
            )
        )

    cmd = handler.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        findings.append(
            Finding(
                check_id="MAN-006",
                severity=Severity.ERROR,
                category="manifests",
                title=f"Missing `command` in hook handler `{label}`",
                message=f"Handler `{label}` in `{path_str}` requires a non-empty string `command`.",
                paths=(path_str,),
                remediation="Provide a shell command string in `command`.",
            )
        )

    if "timeout" in handler:
        timeout = handler["timeout"]
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            findings.append(
                Finding(
                    check_id="MAN-006",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `timeout` in hook handler `{label}`",
                    message=f"`timeout` ({timeout!r}) in `{path_str}` must be a positive integer (seconds).",
                    paths=(path_str,),
                    remediation="Set `timeout` to a positive integer such as `10` or `30`.",
                )
            )
    return findings


def _looks_like_hardcoded_secret(key: str, value: Any) -> bool:
    """Calibrated hardcoded-secret heuristic; never returns or logs the secret value."""
    if not isinstance(value, str):
        return False
    val = value.strip()
    if len(val) < 8 or val.lower() in ("true", "false", "null", "none"):
        return False
    if _PLACEHOLDER_RE.match(val):
        return False

    # Handle `Bearer <token>` specifically: ignore `Bearer ${VAR}` / `Bearer $TOKEN` placeholders.
    if val.lower().startswith("bearer "):
        token_part = val[7:].strip()
        if not token_part or _PLACEHOLDER_RE.match(token_part):
            return False
        if len(token_part) >= 10 and " " not in token_part:
            return True
        return False

    if any(val.startswith(prefix) for prefix in _SECRET_VALUE_PREFIXES):
        return True

    if _PATH_LIKE_KEY_RE.search(key):
        return False

    if _SENSITIVE_KEY_RE.search(key):
        if (
            not is_absolute_config_path(val)
            and not val.startswith(("./", "../", "~/", "~\\", "http://", "https://"))
            and len(val) >= 12
            and " " not in val
        ):
            return True
    return False


def validate_mcp_config_data(data: Any, path: Path) -> list[Finding]:
    """Validate parsed mcp_config.json (`MAN-007`)."""
    findings: list[Finding] = []
    path_str = str(path)

    if not isinstance(data, dict):
        findings.append(
            Finding(
                check_id="MAN-007",
                severity=Severity.ERROR,
                category="manifests",
                title="Invalid `mcp_config.json` root type",
                message=f"`{path_str}` must be a JSON object containing `mcpServers`.",
                paths=(path_str,),
                remediation="Define `{\"mcpServers\": { ... }}`.",
            )
        )
        return findings

    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        findings.append(
            Finding(
                check_id="MAN-007",
                severity=Severity.ERROR,
                category="manifests",
                title="Missing or invalid `mcpServers` object",
                message=f"`{path_str}` must contain an object at `mcpServers`.",
                paths=(path_str,),
                remediation="Add an `\"mcpServers\": {}` object to `mcp_config.json`.",
            )
        )
        return findings

    for srv_name, cfg in servers.items():
        if not isinstance(cfg, dict):
            findings.append(
                Finding(
                    check_id="MAN-007",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid MCP server entry `{srv_name}`",
                    message=f"Server `{srv_name}` in `{path_str}` must be a JSON object.",
                    paths=(path_str,),
                    remediation="Configure each server with either Stdio (`command`) or Streamable HTTP (`url`).",
                )
            )
            continue

        has_cmd = isinstance(cfg.get("command"), str) and bool(cfg["command"].strip())
        raw_url = cfg.get("url") if "url" in cfg else cfg.get("serverUrl")
        has_url = isinstance(raw_url, str) and bool(raw_url.strip())

        if not has_cmd and not has_url:
            findings.append(
                Finding(
                    check_id="MAN-007",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"MCP server `{srv_name}` missing transport",
                    message=f"Server `{srv_name}` in `{path_str}` must specify either `command` (Stdio) or `url`/`serverUrl` (Streamable HTTP).",
                    paths=(path_str,),
                    remediation="Add a `command` for Stdio transport or a `url` for Streamable HTTP.",
                )
            )
        elif has_cmd and has_url:
            findings.append(
                Finding(
                    check_id="MAN-007",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"MCP server `{srv_name}` declares ambiguous transports",
                    message=f"Server `{srv_name}` in `{path_str}` defines both `command` and `url`/`serverUrl`.",
                    paths=(path_str,),
                    remediation="Use either Stdio (`command`) OR Streamable HTTP (`url`), not both.",
                )
            )

        if has_url and isinstance(raw_url, str):
            parsed = urllib.parse.urlparse(raw_url.strip())
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                findings.append(
                    Finding(
                        check_id="MAN-007",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Invalid MCP server URL for `{srv_name}`",
                        message=f"Server `{srv_name}` in `{path_str}` has invalid HTTP(S) URL `{raw_url}`.",
                        paths=(path_str,),
                        remediation="Provide a valid `https://` or `http://` Streamable HTTP endpoint.",
                    )
                )
            elif parsed.path.rstrip("/").lower().endswith("/sse"):
                findings.append(
                    Finding(
                        check_id="MAN-007",
                        severity=Severity.WARNING,
                        category="manifests",
                        title=f"Legacy `/sse` MCP transport detected for `{srv_name}`",
                        message=(
                            f"Server `{srv_name}` in `{path_str}` points to `{raw_url}`. "
                            "Antigravity does not support legacy HTTP+SSE transport (MCP 2024-11-05)."
                        ),
                        paths=(path_str,),
                        remediation="Point `url` to the Streamable HTTP endpoint (usually `/mcp`) or wrap with `mcp-remote` over Stdio.",
                    )
                )

        if "args" in cfg and (not isinstance(cfg["args"], list) or not all(isinstance(a, str) for a in cfg["args"])):
            findings.append(
                Finding(
                    check_id="MAN-007",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `args` for MCP server `{srv_name}`",
                    message=f"`args` for `{srv_name}` in `{path_str}` must be an array of strings.",
                    paths=(path_str,),
                    remediation="Change `args` to a JSON array of strings.",
                )
            )

        for map_field, label in (("env", "env"), ("headers", "header")):
            sec_map = cfg.get(map_field)
            if sec_map is None:
                continue
            if not isinstance(sec_map, dict):
                findings.append(
                    Finding(
                        check_id="MAN-007",
                        severity=Severity.ERROR,
                        category="manifests",
                        title=f"Invalid `{map_field}` for MCP server `{srv_name}`",
                        message=f"`{map_field}` for `{srv_name}` in `{path_str}` must be a JSON object.",
                        paths=(path_str,),
                        remediation=f"Define `{map_field}` as a map of string keys to string values.",
                    )
                )
                continue
            flagged_keys = sorted(
                k for k, v in sec_map.items() if isinstance(k, str) and _looks_like_hardcoded_secret(k, v)
            )
            if flagged_keys:
                findings.append(
                    Finding(
                        check_id="MAN-007",
                        severity=Severity.WARNING,
                        category="manifests",
                        title=f"Potential hardcoded credential in MCP server `{srv_name}`",
                        message=(
                            f"Server `{srv_name}` in `{path_str}` appears to contain literal secret/token value(s) "
                            f"for {label} key(s): {', '.join(flagged_keys)} (values intentionally omitted)."
                        ),
                        paths=(path_str,),
                        remediation="Avoid committing plaintext secrets in `mcp_config.json`; pass credentials via environment or secure secret stores.",
                        evidence={"serverName": srv_name, "field": map_field, "keys": flagged_keys},
                    )
                )

    return findings


def _validate_rule_budget_and_includes(rule: RuleRecord) -> list[Finding]:
    findings: list[Finding] = []
    if rule.expanded_bytes > RULE_MAX_BYTES:
        findings.append(
            Finding(
                check_id="BUD-001",
                severity=Severity.ERROR,
                category="budget",
                title=f"Rule file exceeds 24,000-byte cap ({rule.expanded_bytes:,} bytes)",
                message=f"`{rule.path}` is {rule.expanded_bytes:,} UTF-8 bytes and will be truncated.",
                paths=(str(rule.path),),
                remediation="Trim the rule file below 24,000 bytes.",
            )
        )
    elif rule.expanded_bytes > RULE_WARN_BYTES:
        findings.append(
            Finding(
                check_id="BUD-002",
                severity=Severity.WARNING,
                category="budget",
                title=f"Rule file approaching 24,000-byte cap ({rule.expanded_bytes:,} bytes)",
                message=f"`{rule.path}` uses {rule.expanded_bytes:,} / {RULE_MAX_BYTES:,} UTF-8 bytes.",
                paths=(str(rule.path),),
                remediation="Consider moving bulky examples or procedures into a progressive-disclosure skill.",
            )
        )
    if rule.broken_includes:
        findings.append(
            Finding(
                check_id="MAN-004",
                severity=Severity.WARNING,
                category="manifests",
                title=f"Broken local include(s) in `{rule.path.name}`",
                message=f"`{rule.path}` references missing include(s): {', '.join(rule.broken_includes)}.",
                paths=(str(rule.path),),
                remediation="Fix or remove broken `@[label](path)` links.",
            )
        )
    return findings


def _validate_rules_directory(rules_dir: Path, source_name: str, scope: str) -> list[Finding]:
    findings: list[Finding] = []
    md_files = [c for c in safe_iterdir(rules_dir) if safe_is_file(c) and c.suffix.lower() == ".md"]
    names_lower = {f.name.lower(): f for f in md_files}
    if "agents.md" in names_lower and "gemini.md" in names_lower:
        findings.append(
            Finding(
                check_id="DUP-002",
                severity=Severity.WARNING,
                category="duplicates",
                title=f"Both AGENTS.md and GEMINI.md exist in `{rules_dir.name}/`",
                message=f"`{rules_dir}` contains both `AGENTS.md` and `GEMINI.md`.",
                paths=(str(names_lower["agents.md"]), str(names_lower["gemini.md"])),
                remediation="Consolidate into a single `AGENTS.md` file.",
            )
        )
    for mf in md_files:
        rec = load_rule_record(mf, scope=scope, source_name=source_name)
        if rec is not None:
            findings.extend(_validate_rule_budget_and_includes(rec))
    return findings


def validate_target_path(
    target: Path,
    *,
    gemini_home: Path,
    run_agy_validate: bool = True,
) -> tuple[list[Finding], dict[str, Any]]:
    """Targeted validator for `agy-env-doctor validate <target_path>`."""
    findings: list[Finding] = []
    resolved = target.expanduser().resolve()
    home_norm = os.path.normcase(os.path.realpath(str(Path.home())))

    if safe_is_dir(resolved):
        manifest = find_plugin_manifest(resolved)
        if manifest is not None:
            findings.extend(_validate_single_plugin_dir(resolved, manifest, gemini_home, run_agy_validate))
            return findings, {"targetType": "plugin_dir", "path": str(resolved)}

        if safe_is_file(resolved / "SKILL.md"):
            skill = load_skill_record(
                resolved / "SKILL.md",
                scope="workspace",
                source_name=resolved.name,
                priority_rank=1,
            )
            findings.extend(validate_skill_record(skill))
            return findings, {"targetType": "skill_dir", "path": str(resolved)}

        if resolved.name in WORKSPACE_DOTDIRS:
            findings.extend(_validate_dotdir(resolved, gemini_home, run_agy_validate))
            return findings, {"targetType": "workspace_dotdir", "path": str(resolved)}

        findings.append(
            Finding(
                check_id="MAN-004",
                severity=Severity.ERROR,
                category="manifests",
                title="Unrecognized Antigravity directory target",
                message=(
                    f"`{resolved}` does not contain a plugin manifest (`plugin.json`), `SKILL.md`, "
                    "or a workspace customization folder (`.agents/`)."
                ),
                paths=(str(resolved),),
                remediation="Point `validate` at a plugin folder, skill folder, `.agents/` folder, or config file.",
            )
        )
        return findings, {"targetType": "unknown_dir", "path": str(resolved)}

    fname = resolved.name.lower()
    if fname == "skill.md":
        skill = load_skill_record(
            resolved,
            scope="workspace",
            source_name=resolved.parent.name,
            priority_rank=1,
        )
        findings.extend(validate_skill_record(skill))
        return findings, {"targetType": "skill_md", "path": str(resolved)}

    if fname == "plugin.json":
        plugin_root = resolved.parent
        if plugin_root.name in (".antigravity-plugin", ".gemini-plugin"):
            plugin_root = plugin_root.parent
        findings.extend(_validate_single_plugin_dir(plugin_root, resolved, gemini_home, run_agy_validate))
        return findings, {"targetType": "plugin_json", "path": str(resolved)}

    if fname in ("plugins.json", "skills.json"):
        findings.extend(_validate_collection_file(resolved, fname, gemini_home, home_norm))
        return findings, {"targetType": fname, "path": str(resolved)}

    if fname in ("hooks.json", "mcp_config.json", "rules.json", "settings.json"):
        text, read_err = safe_read_text(resolved)
        if read_err is not None or text is None:
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Unreadable `{resolved.name}`",
                    message=f"Could not read `{resolved}`: {read_err}",
                    paths=(str(resolved),),
                    remediation="Check file permissions and size.",
                )
            )
            return findings, {"targetType": fname, "path": str(resolved)}

        if not text.strip():
            is_global_mcp = fname == "mcp_config.json" and (
                canonical_key(resolved) == canonical_key(gemini_home / "config" / "mcp_config.json")
            )
            if is_global_mcp:
                return findings, {"targetType": fname, "path": str(resolved)}
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Empty `{resolved.name}` file",
                    message=f"`{resolved}` is empty.",
                    paths=(str(resolved),),
                    remediation=f"Add valid JSON content to `{resolved.name}`.",
                )
            )
            return findings, {"targetType": fname, "path": str(resolved)}

        try:
            data = loads_jsonc(text)
        except json.JSONDecodeError as exc:
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid JSON/JSONC in `{resolved.name}`",
                    message=f"Parse error in `{resolved}` at line {exc.lineno}, col {exc.colno}: {exc.msg}",
                    paths=(str(resolved),),
                    remediation="Fix the JSON/JSONC syntax error.",
                )
            )
            return findings, {"targetType": fname, "path": str(resolved)}

        if fname == "hooks.json":
            findings.extend(validate_hooks_dict(data, resolved))
        elif fname == "mcp_config.json":
            findings.extend(validate_mcp_config_data(data, resolved))
        elif not isinstance(data, dict):
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid `{resolved.name}` root type",
                    message=f"`{resolved}` root must be a JSON object.",
                    paths=(str(resolved),),
                    remediation="Ensure the root JSON value is an object.",
                )
            )
        return findings, {"targetType": fname, "path": str(resolved)}

    if resolved.suffix.lower() == ".md":
        rule = load_rule_record(resolved, scope="workspace", source_name=str(resolved.parent))
        if rule is not None:
            findings.extend(_validate_rule_budget_and_includes(rule))
        return findings, {"targetType": "rule_md", "path": str(resolved)}

    findings.append(
        Finding(
            check_id="MAN-004",
            severity=Severity.ERROR,
            category="manifests",
            title=f"Unsupported validation target `{resolved.name}`",
            message=f"`{resolved}` is not a recognized Antigravity plugin, skill, rule, or config file.",
            paths=(str(resolved),),
            remediation="Pass a plugin directory, `SKILL.md`, rule `.md`, `plugin.json`, `plugins.json`, `skills.json`, `hooks.json`, `mcp_config.json`, or `.agents/` folder.",
        )
    )
    return findings, {"targetType": "unknown_file", "path": str(resolved)}


def _validate_collection_file(
    manifest_path: Path,
    kind: str,
    gemini_home: Path,
    home_norm: str,
) -> list[Finding]:
    """Validate plugins.json / skills.json including syntax, paths, regexes, cycles, and portability."""
    is_workspace = manifest_path.parent.name in WORKSPACE_DOTDIRS
    dotdir_parent = manifest_path.parent.parent if is_workspace else None
    repo_root = None
    if dotdir_parent is not None:
        _, repo_root = find_workspace_ancestors(dotdir_parent)

    scratch = EnvironmentSnapshot(
        gemini_home=gemini_home,
        config_root=manifest_path.parent,
        workspace_path=dotdir_parent,
        repo_root=repo_root,
        global_only=not is_workspace,
    )
    process_collection_manifest(
        manifest_path,
        kind=kind,
        scope="workspace_json" if is_workspace else "global_json",
        priority_rank=2 if is_workspace else 5,
        ancestor_depth=0,
        home_dir=Path.home(),
        dotdir_parent=dotdir_parent,
        repo_root=repo_root,
        config_root=manifest_path.parent,
        snapshot=scratch,
        visited=set(),
        seen_plugin_dirs=set(),
        seen_skill_files=set(),
        seen_rule_files=set(),
    )

    findings: list[Finding] = list(scratch.discovery_findings)
    for cfg in scratch.json_configs:
        if cfg.kind != kind:
            continue
        if cfg.parse_error:
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Invalid JSON/JSONC in `{cfg.path.name}`",
                    message=f"Failed to parse `{cfg.path}`: {cfg.parse_error}",
                    paths=(str(cfg.path),),
                    remediation="Fix the JSON/JSONC syntax error.",
                )
            )
        elif isinstance(cfg.data, dict):
            findings.extend(_check_collection_portability(cfg, home_norm))
    return findings


def _validate_hooks_file_content(hooks_path: Path) -> list[Finding]:
    text, read_err = safe_read_text(hooks_path)
    if read_err is not None or text is None:
        return [
            Finding(
                check_id="MAN-001",
                severity=Severity.ERROR,
                category="manifests",
                title="Unreadable `hooks.json`",
                message=f"Could not read `{hooks_path}`: {read_err}",
                paths=(str(hooks_path),),
                remediation="Check file permissions and size.",
            )
        ]
    if not text.strip():
        return [
            Finding(
                check_id="MAN-001",
                severity=Severity.ERROR,
                category="manifests",
                title="Empty `hooks.json`",
                message=f"`{hooks_path}` is empty.",
                paths=(str(hooks_path),),
                remediation="Add valid hook definitions or remove the empty file.",
            )
        ]
    try:
        hdata = loads_jsonc(text)
    except json.JSONDecodeError as exc:
        return [
            Finding(
                check_id="MAN-001",
                severity=Severity.ERROR,
                category="manifests",
                title="Invalid JSON/JSONC in `hooks.json`",
                message=f"Parse error in `{hooks_path}` at line {exc.lineno}, col {exc.colno}: {exc.msg}",
                paths=(str(hooks_path),),
                remediation="Fix JSONC syntax in `hooks.json`.",
            )
        ]
    return validate_hooks_dict(hdata, hooks_path)


def _validate_single_plugin_dir(
    plugin_dir: Path,
    manifest_path: Path,
    gemini_home: Path,
    run_agy_validate: bool,
) -> list[Finding]:
    findings: list[Finding] = []
    text, read_err = safe_read_text(manifest_path)
    manifest_data = None
    manifest_error = None
    if read_err is not None or text is None:
        manifest_error = f"Unreadable file: {read_err}"
    elif not text.strip():
        manifest_error = "File is empty (expected JSON object)."
    else:
        try:
            parsed = loads_jsonc(text)
            if isinstance(parsed, dict):
                manifest_data = parsed
            else:
                manifest_error = "Root of plugin.json must be a JSON object."
        except json.JSONDecodeError as exc:
            manifest_error = f"JSON/JSONC parse error at line {exc.lineno}, col {exc.colno}: {exc.msg}"

    raw_name = manifest_data.get("name") if manifest_data else None
    manifest_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None

    plugin = PluginRecord(
        dir_name=plugin_dir.name,
        manifest_name=manifest_name,
        effective_name=manifest_name or plugin_dir.name,
        root_path=plugin_dir,
        manifest_path=manifest_path,
        scope="workspace",
        priority_rank=1,
        enabled=True,
        enabled_source="default",
        is_builtin=False,
        is_marketplace=False,
        manifest_data=manifest_data,
        manifest_error=manifest_error,
    )
    findings.extend(validate_plugin_record(plugin))

    skills_dir = plugin_dir / "skills"
    if safe_is_dir(skills_dir):
        direct = skills_dir / "SKILL.md"
        if safe_is_file(direct):
            findings.extend(
                validate_skill_record(
                    load_skill_record(direct, scope="plugin", source_name=plugin.dir_name, priority_rank=1)
                )
            )
        for child in safe_iterdir(skills_dir):
            if safe_is_dir(child) and safe_is_file(child / "SKILL.md"):
                findings.extend(
                    validate_skill_record(
                        load_skill_record(
                            child / "SKILL.md", scope="plugin", source_name=plugin.dir_name, priority_rank=1
                        )
                    )
                )

    rules_dir = plugin_dir / "rules"
    if safe_is_dir(rules_dir):
        findings.extend(_validate_rules_directory(rules_dir, plugin.dir_name, "plugin"))

    root_hooks = plugin_dir / "hooks.json"
    misplaced_hooks = plugin_dir / "hooks" / "hooks.json"
    has_root_hooks = safe_is_file(root_hooks)
    has_misplaced_hooks = safe_is_file(misplaced_hooks)
    if has_misplaced_hooks:
        if not has_root_hooks:
            findings.append(
                Finding(
                    check_id="MAN-006",
                    severity=Severity.ERROR,
                    category="manifests",
                    title=f"Misplaced `hooks/hooks.json` in native plugin `{plugin.dir_name}`",
                    message="Native plugins strictly load `<plugin_dir>/hooks.json` and ignore `hooks/hooks.json`.",
                    paths=(str(misplaced_hooks),),
                    remediation="Move `hooks/hooks.json` to the plugin root.",
                )
            )
        else:
            findings.append(
                Finding(
                    check_id="MAN-006",
                    severity=Severity.WARNING,
                    category="manifests",
                    title=f"Redundant `hooks/hooks.json` in `{plugin.dir_name}`",
                    message="Both root `hooks.json` and `hooks/hooks.json` exist; only root `hooks.json` loads.",
                    paths=(str(root_hooks), str(misplaced_hooks)),
                    remediation="Remove `hooks/hooks.json`.",
                )
            )
        findings.extend(_validate_hooks_file_content(misplaced_hooks))

    if has_root_hooks:
        findings.extend(_validate_hooks_file_content(root_hooks))

    mcp_file = plugin_dir / "mcp_config.json"
    if safe_is_file(mcp_file):
        text_m, read_err_m = safe_read_text(mcp_file)
        if read_err_m is not None or text_m is None:
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title="Unreadable `mcp_config.json`",
                    message=f"Could not read `{mcp_file}`: {read_err_m}",
                    paths=(str(mcp_file),),
                    remediation="Check file permissions and size.",
                )
            )
        elif not text_m.strip():
            findings.append(
                Finding(
                    check_id="MAN-001",
                    severity=Severity.ERROR,
                    category="manifests",
                    title="Empty `mcp_config.json`",
                    message=f"`{mcp_file}` is empty.",
                    paths=(str(mcp_file),),
                    remediation="Add `{\"mcpServers\": {}}` or remove the empty file.",
                )
            )
        else:
            try:
                mdata = loads_jsonc(text_m)
                findings.extend(validate_mcp_config_data(mdata, mcp_file))
            except json.JSONDecodeError as exc:
                findings.append(
                    Finding(
                        check_id="MAN-001",
                        severity=Severity.ERROR,
                        category="manifests",
                        title="Invalid JSON/JSONC in `mcp_config.json`",
                        message=f"Parse error in `{mcp_file}` at line {exc.lineno}, col {exc.colno}: {exc.msg}",
                        paths=(str(mcp_file),),
                        remediation="Fix JSONC syntax in `mcp_config.json`.",
                    )
                )

    if run_agy_validate:
        agy_path, _ = find_agy_binary(gemini_home)
        if agy_path is not None:
            res = validate_plugin_with_agy(agy_path, plugin_dir)
            if not res.ok:
                if res.kind == "mcp_node_path":
                    sev = Severity.INFO
                elif res.kind in ("mcp_other_path", "timeout", "exec_error"):
                    sev = Severity.WARNING
                else:
                    sev = Severity.ERROR
                findings.append(
                    Finding(
                        check_id="RUN-003",
                        severity=sev,
                        category="runtime",
                        title=f"`agy plugin validate` reported an issue on `{plugin.dir_name}`",
                        message=res.message,
                        paths=(str(plugin_dir),),
                        remediation="Resolve the issue reported by `agy plugin validate`.",
                        evidence={"kind": res.kind, "returncode": res.returncode},
                    )
                )

    return findings


def _validate_dotdir(
    dotdir: Path,
    gemini_home: Path,
    run_agy_validate: bool,
) -> list[Finding]:
    findings: list[Finding] = []
    for fname in ("hooks.json", "plugins.json", "skills.json", "rules.json"):
        cand = dotdir / fname
        if safe_is_file(cand):
            sub_findings, _ = validate_target_path(
                cand, gemini_home=gemini_home, run_agy_validate=run_agy_validate
            )
            findings.extend(sub_findings)

    rules_dir = dotdir / "rules"
    if safe_is_dir(rules_dir):
        findings.extend(_validate_rules_directory(rules_dir, str(dotdir), "workspace"))

    skills_dir = dotdir / "skills"
    for child in safe_iterdir(skills_dir):
        if safe_is_dir(child) and safe_is_file(child / "SKILL.md"):
            findings.extend(
                validate_skill_record(
                    load_skill_record(child / "SKILL.md", scope="workspace", source_name=str(dotdir), priority_rank=1)
                )
            )

    plugins_dir = dotdir / "plugins"
    for child in safe_iterdir(plugins_dir):
        if safe_is_dir(child):
            m = find_plugin_manifest(child)
            if m is not None:
                findings.extend(_validate_single_plugin_dir(child, m, gemini_home, run_agy_validate))
    return findings
