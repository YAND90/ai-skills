"""Duplicate detection checks (DUP-001 through DUP-005)."""

from __future__ import annotations

from collections import defaultdict

from agy_env_doctor.discovery import canonical_key
from agy_env_doctor.models import AuditConfig, EnvironmentSnapshot, Finding, RuleRecord, Severity, SkillRecord

_MIN_CONTAINMENT_CHARS = 150
_MIN_EXACT_BODY_CHARS = 20

_PRIORITY_LABELS = {
    1: "workspace",
    2: "workspace JSON manifest",
    3: "global (~/.gemini/config)",
    4: "built-in",
    5: "global JSON manifest",
}


def run_duplicate_checks(snapshot: EnvironmentSnapshot, config: AuditConfig) -> list[Finding]:
    findings: list[Finding] = []
    findings.extend(_check_rule_duplicates(snapshot))
    findings.extend(_check_colocated_rule_files(snapshot))
    findings.extend(_check_skill_duplicates(snapshot))
    findings.extend(_check_plugin_name_collisions(snapshot))
    findings.extend(_check_mcp_collisions(snapshot))
    return findings


def _check_rule_duplicates(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """DUP-001: Exact, embedded/subset containment, and shared-section rule duplication."""
    findings: list[Finding] = []
    active_rules = [
        r
        for r in snapshot.all_rules(include_builtin=True, enabled_only=True)
        if len(r.normalized_body) >= _MIN_EXACT_BODY_CHARS
    ]
    if len(active_rules) < 2:
        return findings

    # 1. Exact normalized-body duplicates
    by_hash: dict[str, list[RuleRecord]] = defaultdict(list)
    for rule in active_rules:
        by_hash[rule.content_hash].append(rule)

    exact_pairs: set[tuple[str, str]] = set()
    representatives: list[tuple[RuleRecord, list[RuleRecord]]] = []

    for h, group in by_hash.items():
        representatives.append((group[0], group))
        if len(group) >= 2:
            paths = tuple(str(r.path) for r in group)
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    a, b = sorted((canonical_key(group[i].path), canonical_key(group[j].path)))
                    exact_pairs.add((a, b))
            findings.append(
                Finding(
                    check_id="DUP-001",
                    severity=Severity.WARNING,
                    category="duplicates",
                    title="Identical active rule content duplicated across files",
                    message=(
                        f"{len(group)} active rule files contain identical normalized instructions "
                        f"({group[0].raw_bytes} bytes each), wasting rules context budget."
                    ),
                    paths=paths,
                    remediation=(
                        "Keep a single authoritative rule file (prefer a plugin's `rules/AGENTS.md` "
                        "or workspace `.agents/rules/AGENTS.md`) and remove the duplicate copy."
                    ),
                    evidence={
                        "matchType": "exact",
                        "contentHash": h[:12],
                        "copyCount": len(group),
                        "bytesPerCopy": group[0].raw_bytes,
                    },
                )
            )

    # 2. Embedded / subset containment duplicates (e.g., global GEMINI.md concatenating plugin rules)
    containment_pairs: set[tuple[str, str]] = set()
    # Sort representatives by normalized_body length ascending so smaller comes before larger.
    reps_sorted = sorted(representatives, key=lambda pair: len(pair[0].normalized_body))
    for idx_small, (small_rep, small_group) in enumerate(reps_sorted):
        if len(small_rep.normalized_body) < _MIN_CONTAINMENT_CHARS:
            continue
        for idx_large in range(idx_small + 1, len(reps_sorted)):
            large_rep, large_group = reps_sorted[idx_large]
            if len(large_rep.normalized_body) <= len(small_rep.normalized_body):
                continue
            if small_rep.normalized_body in large_rep.normalized_body:
                for sr in small_group:
                    for lr in large_group:
                        pair_key = tuple(sorted((canonical_key(sr.path), canonical_key(lr.path))))
                        containment_pairs.add(pair_key)
                all_paths = tuple(
                    [str(r.path) for r in large_group] + [str(r.path) for r in small_group]
                )
                extra_note = (
                    f" (and {len(small_group) - 1} identical copy)"
                    if len(small_group) == 2
                    else (f" (and {len(small_group) - 1} identical copies)" if len(small_group) > 2 else "")
                )
                findings.append(
                    Finding(
                        check_id="DUP-001",
                        severity=Severity.WARNING,
                        category="duplicates",
                        title="Rule content is embedded inside another active rule file",
                        message=(
                            f"The full body of `{small_rep.path.name}` ({small_rep.source_name}){extra_note} "
                            f"is already contained verbatim inside `{large_rep.path.name}` ({large_rep.source_name}), "
                            f"causing the same instructions to be injected multiple times."
                        ),
                        paths=all_paths,
                        remediation=(
                            "Remove the duplicated section from the consolidated rule file "
                            "(or disable the redundant plugin/file) so each protocol is injected once."
                        ),
                        evidence={
                            "matchType": "containment",
                            "containedSource": small_rep.source_name,
                            "containerSource": large_rep.source_name,
                            "containedBytes": small_rep.raw_bytes,
                            "containerBytes": large_rep.raw_bytes,
                            "totalInjections": len(small_group) + len(large_group),
                        },
                    )
                )

    # 3. Shared substantial H1/H2 sections between distinct representative rules.
    reported_section_pairs: set[tuple[str, str]] = set()
    for i in range(len(representatives)):
        r1, _ = representatives[i]
        if not r1.section_hashes:
            continue
        for j in range(i + 1, len(representatives)):
            r2, _ = representatives[j]
            if not r2.section_hashes:
                continue
            pair_key = tuple(sorted((canonical_key(r1.path), canonical_key(r2.path))))
            if pair_key in exact_pairs or pair_key in containment_pairs or pair_key in reported_section_pairs:
                continue
            shared = set(r1.section_hashes.keys()) & set(r2.section_hashes.keys())
            if shared:
                reported_section_pairs.add(pair_key)
                headings = sorted({r1.section_hashes[h] for h in shared})
                findings.append(
                    Finding(
                        check_id="DUP-001",
                        severity=Severity.WARNING,
                        category="duplicates",
                        title="Duplicate Markdown section shared across active rule files",
                        message=(
                            f"Active rules `{r1.path.name}` ({r1.source_name}) and `{r2.path.name}` "
                            f"({r2.source_name}) duplicate {len(headings)} substantial section(s): "
                            f"{', '.join(headings[:3])}."
                        ),
                        paths=(str(r1.path), str(r2.path)),
                        remediation="Consolidate shared rule sections into a single file to prevent drift and token waste.",
                        evidence={
                            "matchType": "section",
                            "sharedHeadings": headings,
                        },
                    )
                )

    return findings


def _check_colocated_rule_files(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """DUP-002: Both AGENTS.md and GEMINI.md in the same directory or plugin rules/ folder."""
    findings: list[Finding] = []
    by_dir: dict[str, list[RuleRecord]] = defaultdict(list)
    for rule in snapshot.all_rules(include_builtin=True, enabled_only=True):
        by_dir[canonical_key(rule.path.parent)].append(rule)

    for group in by_dir.values():
        names_lower = {r.path.name.lower(): r for r in group}
        if "agents.md" in names_lower and "gemini.md" in names_lower:
            a_rule = names_lower["agents.md"]
            g_rule = names_lower["gemini.md"]
            findings.append(
                Finding(
                    check_id="DUP-002",
                    severity=Severity.WARNING,
                    category="duplicates",
                    title="Both AGENTS.md and GEMINI.md exist in the same directory",
                    message=(
                        f"Directory `{a_rule.path.parent}` contains both `AGENTS.md` and `GEMINI.md`. "
                        "Antigravity loads both files, risking duplicate rule injection."
                    ),
                    paths=(str(a_rule.path), str(g_rule.path)),
                    remediation=(
                        "Consolidate into a single `AGENTS.md` file (recommended for plugins and workspaces) "
                        "or `GEMINI.md` and remove the redundant sibling."
                    ),
                    evidence={"directory": str(a_rule.path.parent), "source": a_rule.source_name},
                )
            )
    return findings


def _check_skill_duplicates(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """DUP-003: Duplicate active skill names across sources."""
    findings: list[Finding] = []
    active_skills = snapshot.all_skills(include_builtin=True, enabled_only=True)
    by_name: dict[str, list[SkillRecord]] = defaultdict(list)
    for skill in active_skills:
        if skill.name:
            by_name[skill.name].append(skill)

    for skill_name, group in sorted(by_name.items()):
        if len(group) < 2:
            continue
        # Built-in skills on disk are selectively mounted by agent config; ignore built-in-only pairs.
        if all(s.is_builtin for s in group):
            continue
        ordered = sorted(group, key=lambda s: (s.priority_rank, s.ancestor_depth, str(s.skill_md_path)))
        ranks = {(s.priority_rank, s.ancestor_depth) for s in ordered}
        paths = tuple(str(s.skill_md_path) for s in ordered)
        sources = [f"{s.source_name} ({s.scope})" for s in ordered]

        if len(ranks) == 1:
            collision_kind = "same_tier"
            message = (
                f"Skill `{skill_name}` is defined {len(ordered)} times at the same precedence tier "
                f"({', '.join(sources)}). Co-equal collisions can cause ambiguous activation and extra prompt overhead."
            )
            plugin_links = sorted(
                {f"[{s.source_name}](customization://{s.source_name})" for s in ordered if s.scope == "plugin"}
            )
            if plugin_links:
                remediation = (
                    f"Disable overlapping plugin(s) in Antigravity Customizations ({', '.join(plugin_links)}) "
                    "or rename the custom skill."
                )
            else:
                remediation = "Rename or remove one of the duplicate skills."
        else:
            collision_kind = "cross_tier"
            winner = ordered[0]
            winner_label = _PRIORITY_LABELS.get(winner.priority_rank, winner.scope)
            message = (
                f"Skill `{skill_name}` is defined {len(ordered)} times across scopes ({', '.join(sources)}). "
                f"By Antigravity precedence, `{winner.source_name}` ({winner_label}) takes priority, "
                "though duplicate loose and plugin skills can still both appear in the prompt and waste budget."
            )
            remediation = (
                "Remove the redundant loose skill copy (e.g., from `~/.gemini/config/skills/`) "
                "if it is already provided by an enabled plugin."
            )

        findings.append(
            Finding(
                check_id="DUP-003",
                severity=Severity.WARNING,
                category="duplicates",
                title=f"Duplicate active skill name `{skill_name}`",
                message=message,
                paths=paths,
                remediation=remediation,
                evidence={
                    "skillName": skill_name,
                    "collisionKind": collision_kind,
                    "count": len(ordered),
                    "sources": sources,
                },
            )
        )
    return findings


def _check_plugin_name_collisions(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """DUP-004: Global plugin `name` collision (second plugin is silently dropped)."""
    findings: list[Finding] = []
    by_name: dict[str, list[str]] = defaultdict(list)
    by_name_dirs: dict[str, list[str]] = defaultdict(list)
    for plugin in snapshot.plugins:
        by_name[plugin.effective_name].append(str(plugin.root_path))
        by_name_dirs[plugin.effective_name].append(plugin.dir_name)

    for name, paths in sorted(by_name.items()):
        if len(paths) < 2:
            continue
        findings.append(
            Finding(
                check_id="DUP-004",
                severity=Severity.ERROR,
                category="duplicates",
                title=f"Global plugin name collision `{name}`",
                message=(
                    f"{len(paths)} discovered plugins claim the same global name `{name}`. "
                    "Antigravity uses a single global plugin namespace: the first discovered wins "
                    "and subsequent plugins with the same name are dropped silently."
                ),
                paths=tuple(paths),
                remediation=f"Give each plugin a unique lowercase kebab-case `name` in `plugin.json` or remove the duplicate copy.",
                evidence={"pluginName": name, "directories": by_name_dirs[name]},
            )
        )
    return findings


def _check_mcp_collisions(snapshot: EnvironmentSnapshot) -> list[Finding]:
    """DUP-005: Raw MCP server name collisions + per-plugin unprefixed server INFO."""
    findings: list[Finding] = []
    active_mcp = [m for m in snapshot.mcp_servers if m.is_enabled]

    by_name: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for srv in active_mcp:
        by_name[srv.name].append((srv.source_name, str(srv.config_path)))

    for srv_name, entries in sorted(by_name.items()):
        if len(entries) < 2:
            continue
        findings.append(
            Finding(
                check_id="DUP-005",
                severity=Severity.ERROR,
                category="duplicates",
                title=f"Duplicate active MCP server name `{srv_name}`",
                message=(
                    f"MCP server `{srv_name}` is declared in {len(entries)} active configurations "
                    f"({', '.join(src for src, _ in entries)}). MCP server names share a global namespace."
                ),
                paths=tuple(p for _, p in entries),
                remediation="Prefix plugin MCP server names with the plugin name or remove the duplicate server entry.",
                evidence={"serverName": srv_name, "sources": [src for src, _ in entries]},
            )
        )

    # Group unprefixed plugin MCP server names once per plugin (keyed by canonical plugin path)
    unprefixed_by_plugin: dict[str, tuple[str, str, list[str]]] = {}
    plugin_by_key = {canonical_key(p.root_path): p for p in snapshot.plugins}
    plugin_by_dir = {p.dir_name: p for p in snapshot.plugins}
    for srv in active_mcp:
        if srv.scope != "plugin":
            continue
        plugin = plugin_by_key.get(srv.source_key) if srv.source_key else plugin_by_dir.get(srv.source_name)
        if plugin is None or plugin.is_builtin:
            continue
        prefixes = {
            plugin.dir_name.lower(),
            plugin.dir_name.lower().replace("-", "_"),
            plugin.effective_name.lower(),
            plugin.effective_name.lower().replace("-", "_"),
        }
        low_name = srv.name.lower()
        has_prefix = any(
            low_name == pref or low_name.startswith((f"{pref}-", f"{pref}_", f"{pref}.", f"{pref}/"))
            for pref in prefixes
            if pref
        )
        if not has_prefix:
            pkey = canonical_key(plugin.root_path)
            p_dir, cfg_str, names = unprefixed_by_plugin.get(pkey, (plugin.dir_name, str(srv.config_path), []))
            names.append(srv.name)
            unprefixed_by_plugin[pkey] = (p_dir, cfg_str, names)

    for _, (plugin_dir, cfg_str, names) in sorted(unprefixed_by_plugin.items(), key=lambda kv: kv[1][0]):
        findings.append(
            Finding(
                check_id="DUP-005",
                severity=Severity.INFO,
                category="duplicates",
                title=f"Unprefixed MCP server names in plugin `{plugin_dir}`",
                message=(
                    f"Plugin `{plugin_dir}` declares {len(names)} MCP server(s) without a `{plugin_dir}` prefix "
                    f"({', '.join(sorted(names)[:5])}{'...' if len(names) > 5 else ''}). "
                    "While Antigravity namespaces plugin servers at runtime, prefixing avoids future global collisions."
                ),
                paths=(cfg_str,),
                remediation="For custom plugins you author, prefix MCP server keys with the plugin name.",
                evidence={"pluginDir": plugin_dir, "unprefixedServers": sorted(names)},
            )
        )
    return findings
