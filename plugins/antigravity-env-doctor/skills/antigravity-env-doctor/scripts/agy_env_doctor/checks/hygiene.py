"""Configuration hygiene checks (HYG-001 through HYG-004)."""

from __future__ import annotations

from pathlib import Path

from agy_env_doctor.models import AuditConfig, EnvironmentSnapshot, Finding, Severity


def run_hygiene_checks(snapshot: EnvironmentSnapshot, config: AuditConfig) -> list[Finding]:
    findings: list[Finding] = []
    findings.extend(_check_config_json_orphans(snapshot))
    findings.extend(_check_legacy_paths(snapshot))
    findings.extend(_check_mixed_workspace_dotdirs(snapshot))
    findings.extend(_check_egm_companion_plugin(snapshot))
    return findings


def _check_config_json_orphans(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """HYG-001: Read-only check for config.json plugin entries absent from discovered plugins."""
    findings: list[Finding] = []
    if snapshot.config_json_error or not snapshot.config_json_plugins:
        return findings

    discovered_dirs = {p.dir_name for p in snapshot.plugins}
    config_path_str = str(snapshot.config_json_path) if snapshot.config_json_path else "~/.gemini/config/config.json"

    for key, meta in sorted(snapshot.config_json_plugins.items()):
        if key in discovered_dirs:
            continue
        has_provenance = bool(meta.get("hasProvenance"))
        if has_provenance:
            findings.append(
                Finding(
                    check_id="HYG-001",
                    severity=Severity.WARNING,
                    category="hygiene",
                    title=f"Orphaned plugin entry `{key}` in `config.json`",
                    message=(
                        f"`config.json` contains a tracked Marketplace/global plugin entry `{key}`, "
                        "but no corresponding plugin directory was discovered on disk."
                    ),
                    paths=(config_path_str,),
                    remediation=(
                        "Do NOT hand-edit `config.json` (owned atomically by Antigravity's Language Server). "
                        "Manage or uninstall plugins through Antigravity's Customizations UI."
                    ),
                    evidence={"configKey": key, "hasProvenance": True},
                )
            )
        else:
            findings.append(
                Finding(
                    check_id="HYG-001",
                    severity=Severity.INFO,
                    category="hygiene",
                    title=f"Unmatched `config.json` plugin entry `{key}`",
                    message=(
                        f"`config.json` records state for `{key}`, which is not present in the currently audited "
                        "global or workspace plugin roots (it may belong to a workspace-scoped plugin in another repository)."
                    ),
                    paths=(config_path_str,),
                    remediation="Informational only; never hand-edit `config.json`.",
                    evidence={"configKey": key, "hasProvenance": False},
                )
            )
    return findings


def _check_legacy_paths(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """HYG-002: Strictly Antigravity-scoped legacy paths (never `.github/workflows/`)."""
    findings: list[Finding] = []
    gemini_home = snapshot.gemini_home
    config_root = snapshot.config_root

    global_legacy_candidates: list[tuple[Path, str]] = [
        (config_root / "global_workflows", "legacy global workflows directory"),
        (config_root / "workflows", "legacy global workflows directory"),
        (config_root / "workflows.json", "legacy global workflows manifest"),
        (gemini_home / "antigravity" / "global_skills", "legacy global skills directory"),
        (gemini_home / "antigravity" / "skills", "legacy skills directory"),
        (gemini_home / "antigravity" / "global_workflows", "legacy global workflows directory"),
    ]

    for cand, label in global_legacy_candidates:
        try:
            exists = cand.exists()
        except OSError:
            exists = False
        if not exists:
            continue
        is_workflow = "workflow" in label
        remedy = (
            "Migrate legacy workflows to modern skills using the built-in `migrate-workflows` skill."
            if is_workflow
            else "Migrate loose legacy skills into `~/.gemini/config/skills/` or a plugin under `~/.gemini/config/plugins/`."
        )
        findings.append(
            Finding(
                check_id="HYG-002",
                severity=Severity.WARNING,
                category="hygiene",
                title=f"Legacy Antigravity path detected: `{cand.name}`",
                message=f"Found {label} at `{cand}`.",
                paths=(str(cand),),
                remediation=remedy,
                evidence={"legacyKind": label},
            )
        )

    # Workspace-scoped legacy workflows strictly inside Antigravity dot-dirs (NEVER .github/workflows/)
    for dotdirs in snapshot.workspace_dotdirs_by_ancestor.values():
        for dotdir in dotdirs:
            for sub_name in ("workflows", "workflows.json"):
                cand = dotdir / sub_name
                try:
                    exists = cand.exists()
                except OSError:
                    exists = False
                if not exists:
                    continue
                findings.append(
                    Finding(
                        check_id="HYG-002",
                        severity=Severity.WARNING,
                        category="hygiene",
                        title=f"Legacy workspace workflows path `{dotdir.name}/{sub_name}`",
                        message=f"Found legacy workspace workflow configuration at `{cand}`.",
                        paths=(str(cand),),
                        remediation="Migrate legacy workflows to `.agents/skills/` using the built-in `migrate-workflows` skill.",
                        evidence={"legacyKind": "workspace_workflows"},
                    )
                )

    return findings


def _check_mixed_workspace_dotdirs(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """HYG-003: Multiple dot-dir aliases (.agents/.agent/_agents/_agent) in the same directory."""
    findings: list[Finding] = []
    for ancestor, dotdirs in snapshot.workspace_dotdirs_by_ancestor.items():
        if len(dotdirs) < 2:
            continue
        names = [d.name for d in dotdirs]
        findings.append(
            Finding(
                check_id="HYG-003",
                severity=Severity.INFO,
                category="hygiene",
                title=f"Mixed Antigravity dot-directories in `{ancestor.name or str(ancestor)}`",
                message=(
                    f"Directory `{ancestor}` contains multiple Antigravity customization folder aliases "
                    f"({', '.join(names)})."
                ),
                paths=tuple(str(d) for d in dotdirs),
                remediation="Consolidate workspace customizations into the canonical `.agents/` directory.",
                evidence={"directory": str(ancestor), "dotdirs": names},
            )
        )
    return findings


def _check_egm_companion_plugin(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """HYG-004: Check the enabled EGM installation and any required Lite review skill."""
    egm_rules = [
        r
        for r in snapshot.all_rules(include_builtin=False, enabled_only=True)
        if "/egm:egm-" in r.normalized_body.lower()
    ]
    if not egm_rules:
        return []

    egm_plugins = [
        p
        for p in snapshot.plugins
        if p.effective_name.lower() == "egm"
    ]
    lite_rules = [r for r in egm_rules if "/egm:egm-lite" in r.normalized_body.lower()]
    # DUP-004: a shadowed provider cannot supply skills to the winning namespace.
    if lite_rules:
        egm_plugins = egm_plugins[:1]
    enabled = [p for p in egm_plugins if p.enabled]
    if enabled:
        if not lite_rules or any(
            skill.is_enabled and skill.name == "egm-lite" and skill.description and not skill.frontmatter_error
            for plugin in enabled
            for skill in plugin.skills
        ):
            return []
        return [
            Finding(
                check_id="HYG-004",
                severity=Severity.WARNING,
                category="hygiene",
                title="Enabled Google EGM lacks a usable egm-lite skill",
                message="Active rules require diff review, but the active EGM plugin lacks valid egm-lite metadata.",
                paths=tuple(str(r.path) for r in lite_rules) + tuple(str(p.root_path) for p in enabled),
                remediation=(
                    "Upgrade or repair Google EGM. Confirm egm-lite can review a diff before retiring the previous reviewer."
                ),
                evidence={"state": "missing-lite", "pluginDirs": [p.dir_name for p in enabled]},
            )
        ]

    rule_paths = tuple(str(r.path) for r in egm_rules)
    if egm_plugins:
        plural = len(egm_plugins) > 1
        links = ", ".join(
            f"[Elephant-Goldfish Model (`{p.dir_name}`)](customization://{p.dir_name})"
            if plural
            else f"[Elephant-Goldfish Model](customization://{p.dir_name})"
            for p in egm_plugins
        )
        title = (
            f"{len(egm_plugins)} companion `egm` plugins are disabled while active rules route to `/egm:egm-*`"
            if plural
            else "Companion `egm` plugin is disabled while active rules route to `/egm:egm-*`"
        )
        plugin_phrase = (
            f"{len(egm_plugins)} installed `egm` plugins are disabled"
            if plural
            else "the installed `egm` plugin is disabled"
        )
        return [
            Finding(
                check_id="HYG-004",
                severity=Severity.WARNING,
                category="hygiene",
                title=title,
                message=(
                    f"{len(egm_rules)} active rule file(s) route work to official Google EGM (`/egm:egm-*`), "
                    f"but {plugin_phrase}."
                ),
                paths=rule_paths + tuple(str(p.root_path) for p in egm_plugins),
                remediation=f"Enable `Elephant-Goldfish Model` in Antigravity Customizations via {links}.",
                evidence={
                    "state": "disabled",
                    "pluginDirs": [p.dir_name for p in egm_plugins],
                },
            )
        ]

    return [
        Finding(
            check_id="HYG-004",
            severity=Severity.WARNING,
            category="hygiene",
            title="Companion `egm` plugin missing while active rules route to `/egm:egm-*`",
            message=(
                f"{len(egm_rules)} active rule file(s) route work to official Google EGM (`/egm:egm-*`), "
                "but no `egm` plugin was discovered in global or workspace plugins."
            ),
            paths=rule_paths,
            remediation=(
                "Install `Elephant-Goldfish Model` (`antigravity-plugins-official/plugin/egm`) from the "
                "Antigravity Marketplace (or run `agy plugin install https://github.com/google/elephant-goldfish-model` on agy CLI >= 1.4.8)."
            ),
            evidence={"state": "missing", "catalogId": "antigravity-plugins-official/plugin/egm"},
        )
    ]
