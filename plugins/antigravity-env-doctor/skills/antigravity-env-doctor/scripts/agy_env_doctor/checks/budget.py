"""Context budget checks (BUD-001 through BUD-005) and budget metrics."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from agy_env_doctor.discovery import canonical_key
from agy_env_doctor.models import AuditConfig, EnvironmentSnapshot, Finding, Severity

RULE_MAX_BYTES = 24_000
RULE_WARN_BYTES = int(RULE_MAX_BYTES * 0.80)  # 19,200 bytes


def compute_budget_metrics(snapshot: EnvironmentSnapshot, config: AuditConfig) -> dict[str, Any]:
    """Compute deterministic context-budget metrics across rules, skills, and MCP servers."""
    active_rules = snapshot.all_rules(include_builtin=True, enabled_only=True)
    always_on_non_builtin = [
        r for r in active_rules if not r.is_builtin and r.trigger == "always_on"
    ]
    conditional_rules = [
        r for r in active_rules if not r.is_builtin and r.trigger != "always_on"
    ]
    builtin_rules = [r for r in active_rules if r.is_builtin]

    rules_total_bytes = sum(r.expanded_bytes for r in always_on_non_builtin)
    rules_total_tokens = sum(r.estimated_tokens for r in always_on_non_builtin)
    rules_pct = round((rules_total_tokens / config.rules_token_budget) * 100.0, 1) if config.rules_token_budget > 0 else 0.0

    enabled_non_builtin_skills = snapshot.all_skills(include_builtin=False, enabled_only=True)
    skill_metadata_bytes = sum(s.metadata_bytes for s in enabled_non_builtin_skills)

    # Top skill contributors (plugins + loose skill scopes), keyed by canonical path
    plugin_skill_stats: list[dict[str, Any]] = []
    for p in snapshot.plugins:
        if not p.enabled or p.is_builtin:
            continue
        meta_bytes = sum(s.metadata_bytes for s in p.skills)
        pkey = canonical_key(p.root_path)
        mcp_count = sum(
            1
            for m in snapshot.mcp_servers
            if m.is_enabled
            and m.scope == "plugin"
            and ((m.source_key and m.source_key == pkey) or (not m.source_key and m.source_name == p.dir_name))
        )
        plugin_skill_stats.append(
            {
                "name": p.effective_name,
                "dir": p.dir_name,
                "customizationLink": f"customization://{p.dir_name}",
                "skillsCount": len(p.skills),
                "metadataBytes": meta_bytes,
                "rulesCount": len(p.rules),
                "mcpCount": mcp_count,
            }
        )
    plugin_skill_stats.sort(key=lambda x: (-x["skillsCount"], -x["metadataBytes"], x["dir"]))

    builtin_plugin_skills = sum(len(p.skills) for p in snapshot.plugins if p.is_builtin)
    builtin_total = len(snapshot.builtin_skills) + builtin_plugin_skills

    active_mcp = [m for m in snapshot.mcp_servers if m.is_enabled]
    mcp_by_source: dict[str, int] = defaultdict(int)
    for srv in active_mcp:
        mcp_by_source[srv.source_name] += 1
    top_mcp = [
        {"source": src, "count": cnt}
        for src, cnt in sorted(mcp_by_source.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    rule_breakdown = [
        {
            "path": str(r.path),
            "sourceName": r.source_name,
            "scope": r.scope,
            "trigger": r.trigger,
            "expandedBytes": r.expanded_bytes,
            "estimatedTokens": r.estimated_tokens,
        }
        for r in sorted(always_on_non_builtin, key=lambda r: (-r.expanded_bytes, str(r.path)))
    ]

    return {
        "rules": {
            "alwaysOnNonBuiltinCount": len(always_on_non_builtin),
            "conditionalNonBuiltinCount": len(conditional_rules),
            "builtinCount": len(builtin_rules),
            "expandedBytes": rules_total_bytes,
            "estimatedTokens": rules_total_tokens,
            "tokenBudget": config.rules_token_budget,
            "budgetUsedPct": rules_pct,
            "perFileMaxBytes": RULE_MAX_BYTES,
            "breakdown": rule_breakdown,
        },
        "skills": {
            "enabledNonBuiltinCount": len(enabled_non_builtin_skills),
            "looseSkillsCount": sum(1 for s in snapshot.loose_skills if s.is_enabled),
            "builtinOnDiskCount": builtin_total,
            "metadataBytes": skill_metadata_bytes,
            "warnThreshold": config.skill_warn_threshold,
            "metadataBytesThreshold": config.skill_metadata_bytes_threshold,
            "topPlugins": plugin_skill_stats,
        },
        "mcp": {
            "activeServersCount": len(active_mcp),
            "warnThreshold": config.mcp_warn_threshold,
            "bySource": top_mcp,
        },
    }


def run_budget_checks(snapshot: EnvironmentSnapshot, config: AuditConfig) -> tuple[list[Finding], dict[str, Any]]:
    findings: list[Finding] = []
    metrics = compute_budget_metrics(snapshot, config)

    active_rules = snapshot.all_rules(include_builtin=True, enabled_only=True)
    for rule in active_rules:
        if rule.expanded_bytes > RULE_MAX_BYTES:
            findings.append(
                Finding(
                    check_id="BUD-001",
                    severity=Severity.ERROR,
                    category="budget",
                    title=f"Rule file exceeds 24,000-byte cap ({rule.expanded_bytes:,} bytes)",
                    message=(
                        f"Active rule `{rule.path.name}` ({rule.source_name}) is {rule.expanded_bytes:,} UTF-8 bytes "
                        f"(raw: {rule.raw_bytes:,} bytes), exceeding Antigravity's {RULE_MAX_BYTES:,}-byte per-file limit. "
                        "Lines past the cap will be truncated."
                    ),
                    paths=(str(rule.path),),
                    remediation=(
                        "Trim the rule file under 24,000 bytes or move procedural details into an on-demand `SKILL.md` "
                        "with `references/` files."
                    ),
                    evidence={
                        "rawBytes": rule.raw_bytes,
                        "expandedBytes": rule.expanded_bytes,
                        "maxBytes": RULE_MAX_BYTES,
                    },
                )
            )
        elif rule.expanded_bytes > RULE_WARN_BYTES:
            findings.append(
                Finding(
                    check_id="BUD-002",
                    severity=Severity.WARNING,
                    category="budget",
                    title=f"Rule file approaching 24,000-byte cap ({rule.expanded_bytes:,} bytes)",
                    message=(
                        f"Active rule `{rule.path.name}` ({rule.source_name}) uses {rule.expanded_bytes:,} / "
                        f"{RULE_MAX_BYTES:,} UTF-8 bytes ({round(rule.expanded_bytes / RULE_MAX_BYTES * 100, 1)}%)."
                    ),
                    paths=(str(rule.path),),
                    remediation="Consider moving bulky examples or procedures into a progressive-disclosure skill.",
                    evidence={
                        "rawBytes": rule.raw_bytes,
                        "expandedBytes": rule.expanded_bytes,
                        "maxBytes": RULE_MAX_BYTES,
                    },
                )
            )

    # BUD-003: Aggregate non-builtin always-on rules budget (20,000 tokens)
    r_metrics = metrics["rules"]
    est_tokens = r_metrics["estimatedTokens"]
    budget = r_metrics["tokenBudget"]
    if budget > 0 and est_tokens > budget:
        findings.append(
            Finding(
                check_id="BUD-003",
                severity=Severity.ERROR,
                category="budget",
                title=f"Aggregate always-on rules exceed ~{budget:,}-token budget (~{est_tokens:,} tokens)",
                message=(
                    f"{r_metrics['alwaysOnNonBuiltinCount']} active non-builtin always-on rule file(s) total "
                    f"{r_metrics['expandedBytes']:,} bytes (~{est_tokens:,} tokens, {r_metrics['budgetUsedPct']}% of "
                    f"Antigravity's {budget:,}-token `defaultRulesBudget`). Over-budget rules are demoted to file path pointers."
                ),
                paths=tuple(item["path"] for item in r_metrics["breakdown"][:5]),
                remediation=(
                    "Deduplicate rules, switch scoped guidelines to `trigger: model_decision` or `trigger: glob`, "
                    "or migrate workflows into on-demand skills."
                ),
                evidence={
                    "estimatedTokens": est_tokens,
                    "tokenBudget": budget,
                    "budgetUsedPct": r_metrics["budgetUsedPct"],
                    "topRules": r_metrics["breakdown"][:5],
                },
            )
        )
    elif budget > 0 and est_tokens > int(budget * 0.75):
        findings.append(
            Finding(
                check_id="BUD-003",
                severity=Severity.WARNING,
                category="budget",
                title=f"Aggregate always-on rules approaching ~{budget:,}-token budget (~{est_tokens:,} tokens)",
                message=(
                    f"{r_metrics['alwaysOnNonBuiltinCount']} active non-builtin always-on rule file(s) total "
                    f"~{est_tokens:,} tokens ({r_metrics['budgetUsedPct']}% of the {budget:,}-token budget)."
                ),
                paths=tuple(item["path"] for item in r_metrics["breakdown"][:5]),
                remediation="Trim duplicate rules or move non-essential always-on guidelines into on-demand skills.",
                evidence={
                    "estimatedTokens": est_tokens,
                    "tokenBudget": budget,
                    "budgetUsedPct": r_metrics["budgetUsedPct"],
                },
            )
        )

    # BUD-004: Enabled non-builtin skill count & metadata footprint pressure
    s_metrics = metrics["skills"]
    skill_count = s_metrics["enabledNonBuiltinCount"]
    meta_bytes = s_metrics["metadataBytes"]
    count_exceeded = skill_count > config.skill_warn_threshold
    bytes_exceeded = meta_bytes > config.skill_metadata_bytes_threshold
    if count_exceeded or bytes_exceeded:
        top_plugins = [p for p in s_metrics["topPlugins"] if p["skillsCount"] > 0][:6]
        if count_exceeded:
            title = f"High active skill count ({skill_count} non-builtin skills; {meta_bytes:,} metadata bytes)"
        else:
            title = f"Large skill metadata footprint ({meta_bytes:,} UTF-8 bytes across {skill_count} skills)"

        if top_plugins:
            top_summary = ", ".join(f"{p['name']} ({p['skillsCount']})" for p in top_plugins)
            links = ", ".join(f"[{p['name']}]({p['customizationLink']})" for p in top_plugins)
            contrib_note = f" Top contributors: {top_summary}."
            remediation = (
                f"Disable plugins you are not actively using via Antigravity Customizations: {links}. "
                "(In standalone CLI sessions outside Antigravity App/IDE, you can also run `agy plugin disable <dir>`.)"
            )
        else:
            contrib_note = f" Contributed by {s_metrics['looseSkillsCount']} loose skill(s)."
            remediation = (
                "Trim lengthy `SKILL.md` descriptions (move bulky docs to `references/`) or remove unused "
                "loose skills from `~/.gemini/config/skills/` or `.agents/skills/`."
            )

        findings.append(
            Finding(
                check_id="BUD-004",
                severity=Severity.WARNING,
                category="budget",
                title=title,
                message=(
                    f"{skill_count} non-builtin skills are currently enabled ({meta_bytes:,} UTF-8 bytes of "
                    f"skill names/descriptions; thresholds: {config.skill_warn_threshold} skills / "
                    f"{config.skill_metadata_bytes_threshold:,} bytes). High skill load pushes skills past "
                    f"Antigravity's customization context budget.{contrib_note}"
                ),
                remediation=remediation,
                evidence={
                    "enabledNonBuiltinSkills": skill_count,
                    "metadataBytes": meta_bytes,
                    "skillWarnThreshold": config.skill_warn_threshold,
                    "metadataBytesThreshold": config.skill_metadata_bytes_threshold,
                    "topPlugins": top_plugins,
                },
            )
        )

    # BUD-005: Active MCP server footprint
    m_metrics = metrics["mcp"]
    if m_metrics["activeServersCount"] > config.mcp_warn_threshold:
        top_sources = m_metrics["bySource"][:5]
        plugin_dirs = {p.dir_name: p for p in snapshot.plugins}
        links = [
            f"[{plugin_dirs[item['source']].effective_name}](customization://{item['source']})"
            for item in top_sources
            if item["source"] in plugin_dirs
        ]
        summary = ", ".join(f"{item['source']} ({item['count']})" for item in top_sources)
        remedy = (
            f"Disable unused MCP-heavy plugins in Customizations: {', '.join(links)}."
            if links
            else "Disable or remove unused MCP servers from `~/.gemini/config/mcp_config.json`."
        )
        findings.append(
            Finding(
                check_id="BUD-005",
                severity=Severity.WARNING,
                category="budget",
                title=f"High active MCP server count ({m_metrics['activeServersCount']} servers)",
                message=(
                    f"{m_metrics['activeServersCount']} active MCP servers configured "
                    f"(threshold: {config.mcp_warn_threshold}). Top sources: {summary}."
                ),
                remediation=remedy,
                evidence={
                    "activeMcpServers": m_metrics["activeServersCount"],
                    "mcpWarnThreshold": config.mcp_warn_threshold,
                    "bySource": top_sources,
                },
            )
        )

    return findings, metrics
