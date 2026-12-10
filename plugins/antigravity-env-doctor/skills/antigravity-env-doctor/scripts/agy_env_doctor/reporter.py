"""Text (ASCII-safe), JSON, and Markdown reporters for Antigravity Environment Doctor."""

from __future__ import annotations

import json
from typing import Any

from agy_env_doctor.models import AuditReport, Finding, Severity

_SEV_TAGS = {
    Severity.ERROR: "[ERR]",
    Severity.WARNING: "[WARN]",
    Severity.INFO: "[INFO]",
}


def _md_cell(value: str) -> str:
    return value.replace("|", r"\|").replace("\n", " ")


def render_report(report: AuditReport, fmt: str, *, min_severity: Severity = Severity.INFO) -> str:
    if fmt == "json":
        return json.dumps(report.to_dict(min_severity=min_severity), indent=2, ensure_ascii=True)
    if fmt == "markdown":
        return _render_markdown(report, min_severity=min_severity)
    return _render_text(report, min_severity=min_severity)


def _render_text(report: AuditReport, *, min_severity: Severity) -> str:
    lines: list[str] = []
    counts = report.counts()
    shown = report.filtered_findings(min_severity)

    lines.append(f"Antigravity Environment Doctor ({report.command})")
    lines.append("=" * 60)
    if report.target:
        lines.append(f"Target   : {report.target}")

    if report.command == "inventory":
        _append_inventory_text(lines, report.inventory, report.metrics.get("runtime"))
        return "\n".join(lines)

    if report.command == "budget":
        _append_budget_text(lines, report.metrics.get("budget", {}))
        lines.append("")

    if report.command == "audit" and "budget" in report.metrics:
        b = report.metrics["budget"]
        r = b.get("rules", {})
        s = b.get("skills", {})
        m = b.get("mcp", {})
        lines.append(
            f"Summary  : {counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} info(s)"
        )
        lines.append(
            f"Rules    : {r.get('alwaysOnNonBuiltinCount', 0)} always-on (~{r.get('estimatedTokens', 0):,} / "
            f"{r.get('tokenBudget', 20000):,} tokens, {r.get('budgetUsedPct', 0)}%), "
            f"{r.get('conditionalNonBuiltinCount', 0)} conditional, {r.get('builtinCount', 0)} built-in"
        )
        lines.append(
            f"Skills   : {s.get('enabledNonBuiltinCount', 0)} enabled non-builtin "
            f"({s.get('metadataBytes', 0):,} metadata bytes), {s.get('builtinOnDiskCount', 0)} built-in on disk"
        )
        lines.append(
            f"MCP      : {m.get('activeServersCount', 0)} active server(s)"
        )
        lines.append("")
    elif report.command in ("validate", "budget"):
        lines.append(
            f"Summary  : {counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} info(s)"
        )
        lines.append("")

    if not shown:
        if report.findings:
            lines.append(f"[OK] No findings at or above severity '{min_severity.value}' ({len(report.findings)} lower-severity hidden).")
        else:
            lines.append("[OK] No issues detected.")
        return "\n".join(lines)

    for finding in shown:
        _append_finding_text(lines, finding)

    return "\n".join(lines).rstrip()


def _append_finding_text(lines: list[str], finding: Finding) -> None:
    tag = _SEV_TAGS[finding.severity]
    lines.append(f"{tag} {finding.check_id} ({finding.category}): {finding.title}")
    lines.append(f"  Detail : {finding.message}")
    if finding.paths:
        for p in finding.paths[:5]:
            lines.append(f"  Path   : {p}")
        if len(finding.paths) > 5:
            lines.append(f"  Path   : ... (+{len(finding.paths) - 5} more)")
    if finding.remediation:
        lines.append(f"  Fix    : {finding.remediation}")
    lines.append("")


def _append_inventory_text(
    lines: list[str],
    inv: dict[str, Any],
    runtime_info: dict[str, Any] | None,
) -> None:
    lines.append(f"Config   : {inv.get('configRoot', '')}")
    if inv.get("workspace"):
        lines.append(f"Workspace: {inv['workspace']}")
    if inv.get("repoRoot"):
        lines.append(f"Repo Root: {inv['repoRoot']}")
    lines.append("")

    plugins = inv.get("plugins", [])
    lines.append(f"Plugins ({len(plugins)}):")
    if not plugins:
        lines.append("  (none)")
    else:
        for p in plugins:
            state = "enabled" if p["enabled"] else "disabled"
            kind = "builtin" if p["isBuiltin"] else ("marketplace" if p["isMarketplace"] else p["scope"])
            lines.append(
                f"  - {p['name']} [dir={p['dir']}, {state}, {kind}] "
                f"skills={p['skillsCount']} rules={p['rulesCount']} agents={p['agentsCount']} "
                f"sidecars={p['sidecarsCount']} mcp={'yes' if p['hasMcp'] else 'no'} "
                f"hooks={'yes' if p['hasHooks'] else 'no'} link={p['customizationLink']}"
            )
    lines.append("")

    loose = inv.get("looseSkills", [])
    lines.append(f"Loose Skills ({len(loose)}):")
    if not loose:
        lines.append("  (none)")
    else:
        for s in loose:
            lines.append(f"  - {s['name'] or s['dirName']} [{s['scope']}] ({s['path']})")
    lines.append(f"Built-in Skills on Disk: {inv.get('builtinSkillsOnDiskCount', 0)}")
    lines.append("")

    rules = inv.get("rules", [])
    lines.append(f"Rules ({len(rules)}):")
    if not rules:
        lines.append("  (none)")
    else:
        for r in rules:
            lines.append(
                f"  - {r['sourceName']} [{r['scope']}, trigger={r['trigger']}, "
                f"{r['expandedBytes']:,}B / ~{r['estimatedTokens']:,} tok] ({r['path']})"
            )
    if runtime_info:
        lines.append("")
        rts = runtime_info.get("runtimes", {})
        found = [k for k, v in rts.items() if v.get("available")]
        missing = [k for k, v in rts.items() if not v.get("available")]
        lines.append(f"Runtimes : available=[{', '.join(found)}] missing=[{', '.join(missing)}]")
        lines.append(f"CLI Cfg  : {runtime_info.get('cliSettingsStatus', 'unknown')}")
        lines.append(f"LS Parity: {runtime_info.get('lsStatus', 'skipped')} ({runtime_info.get('lsNote', '')})")


def _append_budget_text(lines: list[str], budget: dict[str, Any]) -> None:
    r = budget.get("rules", {})
    s = budget.get("skills", {})
    m = budget.get("mcp", {})
    lines.append(
        f"Always-On Non-Builtin Rules : {r.get('alwaysOnNonBuiltinCount', 0)} file(s), "
        f"{r.get('expandedBytes', 0):,} bytes (~{r.get('estimatedTokens', 0):,} / "
        f"{r.get('tokenBudget', 20000):,} tokens, {r.get('budgetUsedPct', 0)}%)"
    )
    lines.append(
        f"Conditional Rules           : {r.get('conditionalNonBuiltinCount', 0)} file(s) "
        f"(excluded from always-on rules cap)"
    )
    for item in r.get("breakdown", [])[:10]:
        lines.append(
            f"  - {item['sourceName']}: {item['expandedBytes']:,} bytes (~{item['estimatedTokens']:,} tok) [{item['path']}]"
        )
    lines.append("")
    lines.append(
        f"Enabled Non-Builtin Skills  : {s.get('enabledNonBuiltinCount', 0)} "
        f"(warn > {s.get('warnThreshold', 60)}), {s.get('metadataBytes', 0):,} metadata bytes "
        f"(warn > {s.get('metadataBytesThreshold', 32000):,})"
    )
    lines.append(f"Built-in Skills on Disk     : {s.get('builtinOnDiskCount', 0)}")
    top_plugins = [p for p in s.get("topPlugins", []) if p.get("skillsCount", 0) > 0][:10]
    if top_plugins:
        lines.append("Top Skill-Contributing Plugins:")
        for p in top_plugins:
            lines.append(
                f"  - {p['name']} (dir={p['dir']}): {p['skillsCount']} skill(s), "
                f"{p['metadataBytes']:,}B metadata, {p['mcpCount']} MCP -> {p['customizationLink']}"
            )
    lines.append("")
    lines.append(
        f"Active MCP Servers          : {m.get('activeServersCount', 0)} "
        f"(warn > {m.get('warnThreshold', 10)})"
    )
    for item in m.get("bySource", [])[:10]:
        lines.append(f"  - {item['source']}: {item['count']} server(s)")


def _render_markdown(report: AuditReport, *, min_severity: Severity) -> str:
    lines: list[str] = []
    counts = report.counts()
    shown = report.filtered_findings(min_severity)

    lines.append(f"# Antigravity Environment Doctor (`{report.command}`)")
    lines.append("")
    if report.target:
        lines.append(f"- **Target**: `{report.target}`")

    if report.command == "inventory":
        _append_inventory_md(lines, report.inventory, report.metrics.get("runtime"))
        return "\n".join(lines).rstrip()

    lines.append(
        f"- **Findings**: **{counts['error']}** error(s), **{counts['warning']}** warning(s), **{counts['info']}** info(s)"
    )

    if "budget" in report.metrics and report.command in ("audit", "budget"):
        b = report.metrics["budget"]
        r = b.get("rules", {})
        s = b.get("skills", {})
        m = b.get("mcp", {})
        lines.append(
            f"- **Always-On Rules**: {r.get('alwaysOnNonBuiltinCount', 0)} file(s), "
            f"{r.get('expandedBytes', 0):,} bytes (~{r.get('estimatedTokens', 0):,} / "
            f"{r.get('tokenBudget', 20000):,} tokens, {r.get('budgetUsedPct', 0)}%)"
        )
        lines.append(
            f"- **Enabled Non-Builtin Skills**: {s.get('enabledNonBuiltinCount', 0)} "
            f"({s.get('metadataBytes', 0):,} metadata bytes) | Built-in on disk: {s.get('builtinOnDiskCount', 0)}"
        )
        lines.append(f"- **Active MCP Servers**: {m.get('activeServersCount', 0)}")
        lines.append("")

        if report.command == "budget":
            top_plugins = [p for p in s.get("topPlugins", []) if p.get("skillsCount", 0) > 0]
            if top_plugins:
                lines.append("## Top Skill-Contributing Plugins")
                lines.append("")
                lines.append("| Plugin | Skills | Metadata Bytes | MCP Servers | Manage |")
                lines.append("| :--- | ---: | ---: | ---: | :--- |")
                for p in top_plugins[:15]:
                    pname = _md_cell(str(p["name"]))
                    lines.append(
                        f"| `{pname}` | {p['skillsCount']} | {p['metadataBytes']:,} | {p['mcpCount']} | "
                        f"[{pname}]({p['customizationLink']}) |"
                    )
                lines.append("")

            r_rows = r.get("breakdown", [])
            if r_rows:
                lines.append("## Active Always-On Non-Builtin Rules")
                lines.append("")
                lines.append("| Source | Scope | Bytes | Est. Tokens | Path |")
                lines.append("| :--- | :--- | ---: | ---: | :--- |")
                for row in r_rows[:15]:
                    lines.append(
                        f"| `{_md_cell(str(row['sourceName']))}` | {_md_cell(str(row['scope']))} | {row['expandedBytes']:,} | "
                        f"~{row['estimatedTokens']:,} | `{_md_cell(str(row['path']))}` |"
                    )
                lines.append("")
    else:
        lines.append("")

    if not shown:
        lines.append("No issues detected at or above the selected severity threshold.")
        return "\n".join(lines).rstrip()

    lines.append("## Findings")
    lines.append("")
    for f in shown:
        lines.append(f"### `{f.check_id}` [{f.severity.value.upper()}] {f.title}")
        lines.append(f"- **Category**: `{f.category}`")
        lines.append(f"- **Detail**: {f.message}")
        if f.paths:
            formatted_paths = ", ".join(f"`{p}`" for p in f.paths[:5])
            if len(f.paths) > 5:
                formatted_paths += f" (+{len(f.paths) - 5} more)"
            lines.append(f"- **Paths**: {formatted_paths}")
        if f.remediation:
            lines.append(f"- **Remediation**: {f.remediation}")
        lines.append("")

    return "\n".join(lines).rstrip()


def _append_inventory_md(
    lines: list[str],
    inv: dict[str, Any],
    runtime_info: dict[str, Any] | None,
) -> None:
    lines.append(f"- **Config Root**: `{inv.get('configRoot', '')}`")
    if inv.get("workspace"):
        lines.append(f"- **Workspace**: `{inv['workspace']}`")
    if inv.get("repoRoot"):
        lines.append(f"- **Repo Root**: `{inv['repoRoot']}`")
    lines.append("")

    plugins = inv.get("plugins", [])
    lines.append(f"## Plugins ({len(plugins)})")
    lines.append("")
    if plugins:
        lines.append("| Plugin | State | Scope | Skills | Rules | Agents | MCP | Hooks | Manage |")
        lines.append("| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- | :--- |")
        for p in plugins:
            state = "enabled" if p["enabled"] else "disabled"
            scope = "builtin" if p["isBuiltin"] else ("marketplace" if p["isMarketplace"] else p["scope"])
            pname = _md_cell(str(p["name"]))
            lines.append(
                f"| `{pname}` | {state} | {_md_cell(str(scope))} | {p['skillsCount']} | {p['rulesCount']} | "
                f"{p['agentsCount']} | {'yes' if p['hasMcp'] else 'no'} | {'yes' if p['hasHooks'] else 'no'} | "
                f"[{pname}]({p['customizationLink']}) |"
            )
    else:
        lines.append("_No plugins discovered._")
    lines.append("")

    loose = inv.get("looseSkills", [])
    lines.append(f"## Loose Skills ({len(loose)})")
    lines.append("")
    if loose:
        for s in loose:
            lines.append(f"- `{s['name'] or s['dirName']}` ({s['scope']}): `{s['path']}`")
    else:
        lines.append("_No loose skills discovered._")
    lines.append(f"\n- **Built-in Skills on Disk**: {inv.get('builtinSkillsOnDiskCount', 0)}")
    lines.append("")

    rules = inv.get("rules", [])
    lines.append(f"## Active Rules ({len(rules)})")
    lines.append("")
    if rules:
        for r in rules:
            lines.append(
                f"- `{r['sourceName']}` ({r['scope']}, `trigger: {r['trigger']}`, "
                f"{r['expandedBytes']:,}B / ~{r['estimatedTokens']:,} tok): `{r['path']}`"
            )
    else:
        lines.append("_No active rules discovered._")

    if runtime_info:
        lines.append("")
        lines.append("## Runtime Status")
        lines.append("")
        lines.append(f"- **CLI Settings**: `{runtime_info.get('cliSettingsStatus', 'unknown')}`")
        lines.append(f"- **Language Server Parity**: `{runtime_info.get('lsStatus', 'skipped')}` — {runtime_info.get('lsNote', '')}")
