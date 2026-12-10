"""Unit tests for DUP-001 through DUP-005."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.checks.duplicates import run_duplicate_checks
from agy_env_doctor.discovery import discover_environment
from agy_env_doctor.models import AuditConfig, Severity


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestDuplicateChecks(unittest.TestCase):
    def test_dup001_exact_containment_and_dup002_colocated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"

            part_a = (
                "# Pre-Coding Protocol\n\n"
                "Always evaluate technologies, inspect local and public skills, confirm repository "
                "creation before initializing git, draft design.md and implementation.md, and run a "
                "dual-pass review before coding.\n"
            )
            part_b = (
                "# Code Review Protocol\n\n"
                "Before declaring any implementation complete, invoke the Goldfish and Elephant "
                "subagent to inspect macro architectural drift, security boundaries, edge cases, "
                "hygiene, and test assertion quality.\n"
            )
            # Global GEMINI.md concatenates BOTH protocols
            _write(cfg / "GEMINI.md", f"{part_a}\n---\n\n{part_b}")

            # Plugin 1 has BOTH AGENTS.md and GEMINI.md with part_a (exact dup + DUP-002!)
            p1 = cfg / "plugins" / "prep-plug"
            _write(p1 / "plugin.json", json.dumps({"name": "prep-plug"}))
            _write(p1 / "rules" / "AGENTS.md", part_a)
            _write(p1 / "rules" / "GEMINI.md", part_a)

            # Plugin 2 has AGENTS.md with part_b (containment dup with global GEMINI.md!)
            p2 = cfg / "plugins" / "review-plug"
            _write(p2 / "plugin.json", json.dumps({"name": "review-plug"}))
            _write(p2 / "rules" / "AGENTS.md", part_b)

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings = run_duplicate_checks(snap, AuditConfig())

            dup001 = [f for f in findings if f.check_id == "DUP-001"]
            match_types = [f.evidence.get("matchType") for f in dup001]
            self.assertIn("exact", match_types)
            self.assertEqual(match_types.count("containment"), 2)

            dup002 = [f for f in findings if f.check_id == "DUP-002"]
            self.assertEqual(len(dup002), 1)

    def test_dup001_shared_section_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"
            shared_sec = (
                "## Security Baseline\n\n"
                "Never commit plaintext credentials, always sanitize inputs at system boundaries, "
                "validate URL schemes strictly, and use parameterized SQL queries for every database call.\n"
            )
            _write(cfg / "GEMINI.md", f"# Global Rules\n\n{shared_sec}\n## Unique A\nShort.\n")
            p1 = cfg / "plugins" / "sec-plug"
            _write(p1 / "plugin.json", json.dumps({"name": "sec-plug"}))
            _write(p1 / "rules" / "AGENTS.md", f"# Plugin Rules\n\n{shared_sec}\n## Unique B\nOther text.\n")

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings = run_duplicate_checks(snap, AuditConfig())
            sec_findings = [f for f in findings if f.check_id == "DUP-001" and f.evidence.get("matchType") == "section"]
            self.assertEqual(len(sec_findings), 1)
            self.assertIn("Security Baseline", sec_findings[0].evidence["sharedHeadings"])

    def test_dup003_skill_collisions_and_dup004_plugin_collision_and_dup005_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            repo = tmp / "repo"
            (repo / ".git").mkdir(parents=True)

            # Workspace skill (rank 1) colliding with global skill (rank 3) -> true cross-tier!
            _write(
                repo / ".agents" / "skills" / "my-skill" / "SKILL.md",
                "---\nname: shared-skill\ndescription: Workspace copy.\n---\n",
            )
            _write(
                cfg / "skills" / "my-skill" / "SKILL.md",
                "---\nname: shared-skill\ndescription: Global copy.\n---\n",
            )
            p1 = cfg / "plugins" / "alpha"
            _write(p1 / "plugin.json", json.dumps({"name": "colliding-name"}))
            _write(p1 / "skills" / "s2" / "SKILL.md", "---\nname: peer-skill\ndescription: Peer 1.\n---\n")
            _write(
                p1 / "mcp_config.json",
                json.dumps({"mcpServers": {"db": {"command": "python"}, "alphabet": {"command": "python"}}}),
            )

            p2 = cfg / "plugins" / "beta"
            _write(p2 / "plugin.json", json.dumps({"name": "colliding-name"}))
            _write(p2 / "skills" / "s2" / "SKILL.md", "---\nname: peer-skill\ndescription: Peer 2.\n---\n")
            _write(
                p2 / "mcp_config.json",
                json.dumps({"mcpServers": {"db": {"command": "python"}}}),
            )

            # Built-in-only duplicate skill names on disk (mounted selectively by agent config) must NOT warn
            _write(
                gem / "antigravity" / "builtin" / "skills" / "native_a" / "SKILL.md",
                "---\nname: internal-only\ndescription: Variant A.\n---\n",
            )
            _write(
                gem / "antigravity" / "builtin" / "skills" / "native_b" / "SKILL.md",
                "---\nname: internal-only\ndescription: Variant B.\n---\n",
            )

            snap = discover_environment(gemini_home=gem, workspace_path=repo, offline=True)
            findings = run_duplicate_checks(snap, AuditConfig())

            dup003 = {f.evidence["skillName"]: f for f in findings if f.check_id == "DUP-003"}
            self.assertIn("shared-skill", dup003)
            self.assertEqual(dup003["shared-skill"].evidence["collisionKind"], "cross_tier")
            self.assertNotIn("internal-only", dup003)
            self.assertEqual(dup003["peer-skill"].evidence["collisionKind"], "same_tier")
            self.assertIn("customization://alpha", dup003["peer-skill"].remediation)

            dup004 = [f for f in findings if f.check_id == "DUP-004"]
            self.assertEqual(len(dup004), 1)
            self.assertEqual(dup004[0].severity, Severity.ERROR)

            dup005_err = [f for f in findings if f.check_id == "DUP-005" and f.severity == Severity.ERROR]
            dup005_info = [f for f in findings if f.check_id == "DUP-005" and f.severity == Severity.INFO]
            self.assertEqual(len(dup005_err), 1)
            # `alphabet` does NOT match prefix `alpha` without separator boundary -> both `db` and `alphabet` flagged!
            alpha_info = next(f for f in dup005_info if f.evidence["pluginDir"] == "alpha")
            self.assertEqual(alpha_info.evidence["unprefixedServers"], ["alphabet", "db"])
            self.assertEqual(len(dup005_info), 2)


if __name__ == "__main__":
    unittest.main()
