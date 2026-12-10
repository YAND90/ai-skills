"""Command-line interface for Antigravity Environment Doctor."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from agy_env_doctor import __version__
from agy_env_doctor.agy_cli import probe_runtimes
from agy_env_doctor.checks import build_inventory_summary, run_audit
from agy_env_doctor.checks.budget import run_budget_checks
from agy_env_doctor.checks.manifests import validate_target_path
from agy_env_doctor.discovery import discover_environment, safe_exists, safe_is_dir
from agy_env_doctor.models import ALL_CATEGORIES, AuditConfig, AuditReport, Severity
from agy_env_doctor.reporter import render_report

SUBCOMMANDS = frozenset({"audit", "inventory", "budget", "validate"})


def _positive_int(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Expected a positive integer, got {raw!r}.") from exc
    if val <= 0:
        raise argparse.ArgumentTypeError(f"Value must be a positive integer (> 0), got {val}.")
    return val


def _normalize_argv(argv: Sequence[str]) -> list[str]:
    """Default cleanly to `audit` when no explicit subcommand is supplied.

    Inspects only the leading token so flag values like `--workspace validate`
    are never mistaken for a subcommand.
    """
    args = list(argv)
    if not args:
        return ["audit"]
    first = args[0]
    if first in SUBCOMMANDS or first in ("-h", "--help", "-V", "--version"):
        return args
    if first.startswith("-"):
        return ["audit", *args]
    return args


def _add_env_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="Workspace directory to audit (defaults to current working directory).",
    )
    parser.add_argument(
        "--global-only",
        action="store_true",
        help="Audit global ~/.gemini configuration only (skip workspace walk-up).",
    )
    parser.add_argument(
        "--gemini-home",
        type=Path,
        default=None,
        help="Override ~/.gemini directory (useful for custom installs or testing).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip optional read-only Language Server RPC parity check.",
    )


def _add_output_flags(parser: argparse.ArgumentParser, *, include_fail_on: bool = True) -> None:
    parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument(
        "--min-severity",
        choices=("info", "warning", "error"),
        default="info",
        help="Minimum severity level to display (default: info).",
    )
    if include_fail_on:
        parser.add_argument(
            "--fail-on",
            choices=("none", "warning", "error"),
            default="error",
            help="Exit 1 if any active finding meets or exceeds this severity (default: error).",
        )


def _add_budget_threshold_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--skill-warn-threshold",
        type=_positive_int,
        default=60,
        help="Warn when enabled non-builtin skills exceed this count (default: 60).",
    )
    parser.add_argument(
        "--skill-metadata-bytes-threshold",
        type=_positive_int,
        default=32_000,
        help="Warn when combined enabled skill metadata exceeds this UTF-8 byte count (default: 32000).",
    )
    parser.add_argument(
        "--mcp-warn-threshold",
        type=_positive_int,
        default=10,
        help="Warn when active MCP servers exceed this count (default: 10).",
    )
    parser.add_argument(
        "--rules-token-budget",
        type=_positive_int,
        default=20_000,
        help="Aggregate non-builtin always-on rules token budget (default: 20000).",
    )


def _parse_category_csv(raw: str | None, parser: argparse.ArgumentParser, flag_name: str) -> set[str] | None:
    if raw is None:
        return None
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not parts:
        parser.error(f"{flag_name} requires at least one category ({', '.join(ALL_CATEGORIES)}).")
    unknown = [p for p in parts if p not in ALL_CATEGORIES]
    if unknown:
        parser.error(
            f"Unknown category for {flag_name}: {', '.join(unknown)}. "
            f"Valid categories: {', '.join(ALL_CATEGORIES)}."
        )
    return set(parts)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agy-env-doctor",
        description="Read-only environment auditor and doctor for Google Antigravity configurations.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # audit
    p_audit = subparsers.add_parser("audit", help="Run full Antigravity environment doctor audit (default).")
    _add_env_flags(p_audit)
    _add_output_flags(p_audit, include_fail_on=True)
    _add_budget_threshold_flags(p_audit)
    p_audit.add_argument(
        "--only",
        type=str,
        default=None,
        help=f"Comma-separated categories to run ({','.join(ALL_CATEGORIES)}).",
    )
    p_audit.add_argument(
        "--skip",
        type=str,
        default=None,
        help=f"Comma-separated categories to skip ({','.join(ALL_CATEGORIES)}).",
    )
    p_audit.add_argument(
        "--include-disabled",
        action="store_true",
        help="Also run manifest and `agy plugin validate` checks on disabled plugins.",
    )
    p_audit.add_argument(
        "--no-agy-validate",
        action="store_true",
        help="Skip shelling out to `agy plugin validate`.",
    )

    # inventory
    p_inv = subparsers.add_parser("inventory", help="Print compact inventory of plugins, skills, rules, and runtimes.")
    _add_env_flags(p_inv)
    _add_output_flags(p_inv, include_fail_on=False)
    inv_group = p_inv.add_mutually_exclusive_group()
    inv_group.add_argument(
        "--include-disabled",
        dest="include_disabled",
        action="store_true",
        default=True,
        help="Include disabled plugins in inventory (default).",
    )
    inv_group.add_argument(
        "--enabled-only",
        dest="include_disabled",
        action="store_false",
        help="Show only enabled plugins and active rules in inventory.",
    )

    # budget
    p_bud = subparsers.add_parser("budget", help="Inspect rule token budget, skill metadata load, and MCP counts.")
    _add_env_flags(p_bud)
    _add_output_flags(p_bud, include_fail_on=True)
    _add_budget_threshold_flags(p_bud)

    # validate
    p_val = subparsers.add_parser(
        "validate",
        help="Validate a single plugin directory, SKILL.md, rule file, .agents/ dir, or config JSON file.",
    )
    p_val.add_argument("target", type=Path, help="Path to plugin dir, SKILL.md, rule .md, .agents/ dir, or JSON config.")
    p_val.add_argument(
        "--gemini-home",
        type=Path,
        default=None,
        help="Override ~/.gemini directory (used to locate fallback `agy` binary).",
    )
    _add_output_flags(p_val, include_fail_on=True)
    p_val.add_argument(
        "--no-agy-validate",
        action="store_true",
        help="Skip shelling out to `agy plugin validate`.",
    )

    return parser


def _safe_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        print(text.encode(enc, errors="replace").decode(enc))


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    normalized = _normalize_argv(raw_argv)
    parser = build_parser()
    ns = parser.parse_args(normalized)

    cmd = ns.command
    min_severity = Severity(ns.min_severity)

    try:
        if cmd == "validate":
            target: Path = ns.target.expanduser()
            if not safe_exists(target):
                print(f"Error: target path does not exist or is unreadable: {target}", file=sys.stderr)
                return 2
            gemini_home = (ns.gemini_home or (Path.home() / ".gemini")).expanduser().resolve()
            findings, meta = validate_target_path(
                target,
                gemini_home=gemini_home,
                run_agy_validate=not ns.no_agy_validate,
            )
            findings.sort(key=lambda f: (-f.severity.rank, f.check_id, f.paths, f.title))
            report = AuditReport(
                command="validate",
                findings=findings,
                metrics={"validation": meta},
                target=str(target.resolve()),
            )
            _safe_print(render_report(report, ns.format, min_severity=min_severity))
            return 1 if report.exceeds_fail_on(ns.fail_on) else 0

        workspace_path: Path | None = None
        if not ns.global_only:
            workspace_path = (ns.workspace or Path.cwd()).expanduser()
            if not safe_is_dir(workspace_path):
                print(f"Error: workspace path is not an existing directory: {workspace_path}", file=sys.stderr)
                return 2

        snapshot = discover_environment(
            gemini_home=ns.gemini_home,
            workspace_path=workspace_path,
            global_only=ns.global_only,
            offline=ns.offline,
        )

        if cmd == "inventory":
            inv = build_inventory_summary(snapshot, include_disabled=ns.include_disabled)
            cli_status = (
                "invalid"
                if snapshot.cli_settings_error
                else ("configured" if snapshot.cli_settings_exists else "not configured")
            )
            runtime_info = {
                "runtimes": probe_runtimes(snapshot.gemini_home),
                "cliSettingsStatus": cli_status,
                "lsStatus": snapshot.ls_status,
                "lsNote": snapshot.ls_note,
            }
            report = AuditReport(
                command="inventory",
                findings=[],
                metrics={"runtime": runtime_info},
                inventory=inv,
                target=str(snapshot.workspace_path or snapshot.config_root),
            )
            _safe_print(render_report(report, ns.format, min_severity=min_severity))
            return 0

        if cmd == "budget":
            cfg = AuditConfig(
                skill_warn_threshold=ns.skill_warn_threshold,
                skill_metadata_bytes_threshold=ns.skill_metadata_bytes_threshold,
                mcp_warn_threshold=ns.mcp_warn_threshold,
                rules_token_budget=ns.rules_token_budget,
                offline=ns.offline,
            )
            b_findings, b_metrics = run_budget_checks(snapshot, cfg)
            b_findings.sort(key=lambda f: (-f.severity.rank, f.check_id, f.paths, f.title))
            report = AuditReport(
                command="budget",
                findings=b_findings,
                metrics={"budget": b_metrics},
                inventory=build_inventory_summary(snapshot, include_disabled=True),
                target=str(snapshot.workspace_path or snapshot.config_root),
            )
            _safe_print(render_report(report, ns.format, min_severity=min_severity))
            return 1 if report.exceeds_fail_on(ns.fail_on) else 0

        # cmd == "audit"
        only_cats = _parse_category_csv(ns.only, parser, "--only")
        skip_cats = _parse_category_csv(ns.skip, parser, "--skip")
        cfg = AuditConfig(
            skill_warn_threshold=ns.skill_warn_threshold,
            skill_metadata_bytes_threshold=ns.skill_metadata_bytes_threshold,
            mcp_warn_threshold=ns.mcp_warn_threshold,
            rules_token_budget=ns.rules_token_budget,
            include_disabled=ns.include_disabled,
            run_agy_validate=not ns.no_agy_validate,
            offline=ns.offline,
            only_categories=only_cats,
            skip_categories=skip_cats,
        )
        report = run_audit(snapshot, cfg, command="audit")
        _safe_print(render_report(report, ns.format, min_severity=min_severity))
        return 1 if report.exceeds_fail_on(ns.fail_on) else 0
    except OSError as exc:
        print(f"Error: filesystem error during `{cmd}`: {exc}", file=sys.stderr)
        return 2
