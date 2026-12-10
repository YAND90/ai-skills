"""Typed data models for Antigravity Environment Doctor."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @property
    def rank(self) -> int:
        return {
            Severity.INFO: 0,
            Severity.WARNING: 1,
            Severity.ERROR: 2,
        }[self]


ALL_CATEGORIES: tuple[str, ...] = (
    "duplicates",
    "budget",
    "manifests",
    "runtime",
    "hygiene",
)


@dataclass(frozen=True)
class Finding:
    check_id: str
    severity: Severity
    category: str
    title: str
    message: str
    paths: tuple[str, ...] = ()
    remediation: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checkId": self.check_id,
            "severity": self.severity.value,
            "category": self.category,
            "title": self.title,
            "message": self.message,
            "paths": list(self.paths),
            "remediation": self.remediation,
            "evidence": self.evidence,
        }


@dataclass
class RuleRecord:
    path: Path
    scope: str  # global | workspace | plugin | builtin_plugin
    source_name: str
    trigger: str  # always_on | glob | model_decision | manual | unknown
    raw_bytes: int
    expanded_bytes: int
    estimated_tokens: int
    content_hash: str
    normalized_body: str
    section_hashes: dict[str, str] = field(default_factory=dict)
    broken_includes: list[str] = field(default_factory=list)
    is_builtin: bool = False
    is_enabled: bool = True

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "scope": self.scope,
            "sourceName": self.source_name,
            "trigger": self.trigger,
            "rawBytes": self.raw_bytes,
            "expandedBytes": self.expanded_bytes,
            "estimatedTokens": self.estimated_tokens,
            "isBuiltin": self.is_builtin,
            "isEnabled": self.is_enabled,
        }


@dataclass
class SkillRecord:
    name: str | None
    dir_name: str
    skill_md_path: Path
    description: str
    metadata_bytes: int
    scope: str  # workspace | workspace_json | global | builtin | global_json | plugin | builtin_plugin
    source_name: str
    priority_rank: int  # 1=workspace, 2=workspace_json, 3=global, 4=builtin, 5=global_json
    ancestor_depth: int = 0
    is_builtin: bool = False
    is_marketplace: bool = False
    is_enabled: bool = True
    frontmatter_present: bool = False
    frontmatter_error: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "dirName": self.dir_name,
            "path": str(self.skill_md_path),
            "scope": self.scope,
            "sourceName": self.source_name,
            "priorityRank": self.priority_rank,
            "metadataBytes": self.metadata_bytes,
            "isBuiltin": self.is_builtin,
            "isEnabled": self.is_enabled,
        }


@dataclass
class McpServerRecord:
    name: str
    config_path: Path
    scope: str  # global | plugin | builtin_plugin
    source_name: str
    is_enabled: bool
    raw_config: dict[str, Any]
    source_key: str = ""


@dataclass
class HookFileRecord:
    path: Path
    scope: str  # global | workspace | plugin | builtin_plugin
    source_name: str
    is_enabled: bool
    is_misplaced: bool = False
    data: Any = None
    parse_error: str | None = None
    source_key: str = ""


@dataclass
class JsonConfigRecord:
    path: Path
    kind: str  # plugins.json | skills.json | rules.json | mcp_config.json | hooks.json | settings.json | config.json
    scope: str  # global | workspace | plugin | cli
    source_name: str
    is_enabled: bool = True
    is_empty: bool = False
    data: Any = None
    parse_error: str | None = None
    issues: list[Finding] = field(default_factory=list)


@dataclass
class PluginRecord:
    dir_name: str
    manifest_name: str | None
    effective_name: str
    root_path: Path
    manifest_path: Path | None
    scope: str  # workspace | workspace_json | global | builtin | global_json
    priority_rank: int
    enabled: bool
    enabled_source: str  # config.json | plugin.json | default
    is_builtin: bool
    is_marketplace: bool
    skills: list[SkillRecord] = field(default_factory=list)
    rules: list[RuleRecord] = field(default_factory=list)
    agents: list[Path] = field(default_factory=list)
    sidecars: list[Path] = field(default_factory=list)
    mcp_config_path: Path | None = None
    hooks_path: Path | None = None
    misplaced_hooks_path: Path | None = None
    manifest_data: dict[str, Any] | None = None
    manifest_error: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "name": self.effective_name,
            "dir": self.dir_name,
            "customizationLink": f"customization://{self.dir_name}",
            "path": str(self.root_path),
            "scope": self.scope,
            "enabled": self.enabled,
            "enabledSource": self.enabled_source,
            "isBuiltin": self.is_builtin,
            "isMarketplace": self.is_marketplace,
            "skillsCount": len(self.skills),
            "rulesCount": len(self.rules),
            "agentsCount": len(self.agents),
            "sidecarsCount": len(self.sidecars),
            "hasMcp": self.mcp_config_path is not None,
            "hasHooks": self.hooks_path is not None,
        }


@dataclass
class LsPluginInfo:
    name: str
    dir_name: str
    path: str
    disabled: bool
    is_global: bool
    skills_count: int
    rules_count: int
    agents_count: int
    mcp_count: int
    has_hooks: bool


@dataclass
class EnvironmentSnapshot:
    gemini_home: Path
    config_root: Path
    workspace_path: Path | None
    repo_root: Path | None
    global_only: bool
    workspace_ancestors: list[Path] = field(default_factory=list)
    workspace_dotdirs_by_ancestor: dict[Path, list[Path]] = field(default_factory=dict)
    rules: list[RuleRecord] = field(default_factory=list)
    loose_skills: list[SkillRecord] = field(default_factory=list)
    builtin_skills: list[SkillRecord] = field(default_factory=list)
    plugins: list[PluginRecord] = field(default_factory=list)
    mcp_servers: list[McpServerRecord] = field(default_factory=list)
    hook_files: list[HookFileRecord] = field(default_factory=list)
    json_configs: list[JsonConfigRecord] = field(default_factory=list)
    config_json_plugins: dict[str, dict[str, Any]] = field(default_factory=dict)
    config_json_path: Path | None = None
    config_json_error: str | None = None
    cli_settings_path: Path | None = None
    cli_settings_exists: bool = False
    cli_settings_error: str | None = None
    discovery_findings: list[Finding] = field(default_factory=list)
    ls_plugins: list[LsPluginInfo] | None = None
    ls_status: str = "skipped"  # ok | skipped | unavailable | rejected
    ls_note: str = ""

    def all_skills(self, include_builtin: bool = False, enabled_only: bool = True) -> list[SkillRecord]:
        items: list[SkillRecord] = []
        for s in self.loose_skills:
            if not enabled_only or s.is_enabled:
                items.append(s)
        for p in self.plugins:
            if enabled_only and not p.enabled:
                continue
            if not include_builtin and p.is_builtin:
                continue
            for s in p.skills:
                if not enabled_only or s.is_enabled:
                    items.append(s)
        if include_builtin:
            items.extend(self.builtin_skills)
        return items

    def all_rules(self, include_builtin: bool = True, enabled_only: bool = True) -> list[RuleRecord]:
        items: list[RuleRecord] = []
        for r in self.rules:
            if enabled_only and not r.is_enabled:
                continue
            if not include_builtin and r.is_builtin:
                continue
            items.append(r)
        for p in self.plugins:
            if enabled_only and not p.enabled:
                continue
            if not include_builtin and p.is_builtin:
                continue
            for r in p.rules:
                if not enabled_only or r.is_enabled:
                    items.append(r)
        return items


@dataclass
class AuditConfig:
    skill_warn_threshold: int = 60
    skill_metadata_bytes_threshold: int = 32_000
    mcp_warn_threshold: int = 10
    rules_token_budget: int = 20_000
    include_disabled: bool = False
    run_agy_validate: bool = True
    offline: bool = False
    only_categories: set[str] | None = None
    skip_categories: set[str] | None = None


@dataclass
class AuditReport:
    command: str
    findings: list[Finding]
    metrics: dict[str, Any] = field(default_factory=dict)
    inventory: dict[str, Any] = field(default_factory=dict)
    target: str = ""

    def counts(self) -> dict[str, int]:
        out = {"error": 0, "warning": 0, "info": 0}
        for f in self.findings:
            out[f.severity.value] += 1
        return out

    def filtered_findings(self, min_severity: Severity) -> list[Finding]:
        return [f for f in self.findings if f.severity.rank >= min_severity.rank]

    def exceeds_fail_on(self, fail_on: str) -> bool:
        if fail_on == "none":
            return False
        threshold = Severity(fail_on)
        return any(f.severity.rank >= threshold.rank for f in self.findings)

    def to_dict(self, min_severity: Severity = Severity.INFO) -> dict[str, Any]:
        counts = self.counts()
        shown = self.filtered_findings(min_severity)
        return {
            "schemaVersion": "1.0",
            "command": self.command,
            "target": self.target,
            "summary": {
                "totalFindings": len(self.findings),
                "displayedFindings": len(shown),
                "errors": counts["error"],
                "warnings": counts["warning"],
                "infos": counts["info"],
            },
            "metrics": self.metrics,
            "inventory": self.inventory,
            "findings": [f.to_dict() for f in shown],
        }
