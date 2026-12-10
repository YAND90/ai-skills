"""Check orchestrator running active check categories in deterministic order."""

from __future__ import annotations

from typing import Any

from agy_env_doctor.checks.budget import compute_budget_metrics, run_budget_checks
from agy_env_doctor.checks.duplicates import run_duplicate_checks
from agy_env_doctor.checks.hygiene import run_hygiene_checks
from agy_env_doctor.checks.manifests import run_manifest_checks
from agy_env_doctor.checks.runtime import run_runtime_checks
from agy_env_doctor.models import ALL_CATEGORIES, AuditConfig, AuditReport, EnvironmentSnapshot, Finding


def active_categories(config: AuditConfig) -> list[str]:
    cats = list(ALL_CATEGORIES)
    if config.only_categories is not None:
        cats = [c for c in cats if c in config.only_categories]
    if config.skip_categories is not None:
        cats = [c for c in cats if c not in config.skip_categories]
    return cats


def build_inventory_summary(snapshot: EnvironmentSnapshot, include_disabled: bool = True) -> dict[str, Any]:
    plugins = [
        p.to_summary_dict()
        for p in sorted(snapshot.plugins, key=lambda p: (p.is_builtin, not p.enabled, p.dir_name.lower()))
        if include_disabled or p.enabled
    ]
    loose_skills = [
        s.to_summary_dict()
        for s in sorted(snapshot.loose_skills, key=lambda s: (s.priority_rank, (s.name or s.dir_name).lower()))
    ]
    rules = [
        r.to_summary_dict()
        for r in sorted(snapshot.all_rules(include_builtin=True, enabled_only=not include_disabled), key=lambda r: (r.scope, str(r.path)))
    ]
    builtin_plugin_skills = sum(len(p.skills) for p in snapshot.plugins if p.is_builtin)
    return {
        "geminiHome": str(snapshot.gemini_home),
        "configRoot": str(snapshot.config_root),
        "workspace": str(snapshot.workspace_path) if snapshot.workspace_path else None,
        "repoRoot": str(snapshot.repo_root) if snapshot.repo_root else None,
        "plugins": plugins,
        "looseSkills": loose_skills,
        "builtinSkillsOnDiskCount": len(snapshot.builtin_skills) + builtin_plugin_skills,
        "rules": rules,
        "activeMcpServersCount": sum(1 for m in snapshot.mcp_servers if m.is_enabled),
        "hookFilesCount": sum(1 for h in snapshot.hook_files if h.is_enabled and not h.is_misplaced),
    }


def run_audit(snapshot: EnvironmentSnapshot, config: AuditConfig, *, command: str = "audit") -> AuditReport:
    cats = active_categories(config)
    findings: list[Finding] = []
    metrics: dict[str, Any] = {}

    if "duplicates" in cats:
        findings.extend(run_duplicate_checks(snapshot, config))

    if "budget" in cats:
        b_findings, b_metrics = run_budget_checks(snapshot, config)
        findings.extend(b_findings)
        metrics["budget"] = b_metrics
    else:
        metrics["budget"] = compute_budget_metrics(snapshot, config)

    if "manifests" in cats:
        findings.extend(run_manifest_checks(snapshot, config))

    if "runtime" in cats:
        r_findings, r_info = run_runtime_checks(snapshot, config)
        findings.extend(r_findings)
        metrics["runtime"] = r_info

    if "hygiene" in cats:
        findings.extend(run_hygiene_checks(snapshot, config))

    # Deterministic ordering: highest severity first, then check_id, then paths
    findings.sort(key=lambda f: (-f.severity.rank, f.check_id, f.paths, f.title))

    inventory = build_inventory_summary(snapshot, include_disabled=True)
    target = str(snapshot.workspace_path) if snapshot.workspace_path else str(snapshot.config_root)
    return AuditReport(
        command=command,
        findings=findings,
        metrics=metrics,
        inventory=inventory,
        target=target,
    )
