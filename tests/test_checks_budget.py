"""Unit tests for BUD-001 through BUD-005."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.checks.budget import run_budget_checks
from agy_env_doctor.discovery import discover_environment
from agy_env_doctor.models import AuditConfig, Severity


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestBudgetChecks(unittest.TestCase):
    def test_utf8_byte_cap_and_conditional_rules_excluded_from_always_on_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"

            # 7,000 4-byte emoji chars = 28,000 UTF-8 bytes (> 24,000 cap!) even though len(str) == 7,000
            _write(cfg / "GEMINI.md", "\U0001f680" * 7_000)

            # Conditional rule with trigger: glob (large, ~5,000 bytes, must NOT count toward always-on budget)
            p1 = cfg / "plugins" / "cond-plug"
            _write(p1 / "plugin.json", json.dumps({"name": "cond-plug"}))
            _write(p1 / "rules" / "glob.md", "---\ntrigger: glob\nglobs: '*.py'\n---\n" + ("x" * 20_000))

            # Built-in plugin rule (exempt from BUD-003)
            bp = gem / "antigravity" / "builtin" / "plugins" / "bplug"
            _write(bp / "plugin.json", json.dumps({"name": "bplug"}))
            _write(bp / "rules" / "AGENTS.md", "b" * 10_000)

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings, metrics = run_budget_checks(snap, AuditConfig(rules_token_budget=5_000))

            bud001 = [f for f in findings if f.check_id == "BUD-001"]
            bud002 = [f for f in findings if f.check_id == "BUD-002"]
            bud003 = [f for f in findings if f.check_id == "BUD-003"]

            self.assertEqual(len(bud001), 1)  # GEMINI.md > 24,000 UTF-8 bytes
            self.assertEqual(len(bud002), 1)  # cond-plug/rules/glob.md > 19,200 bytes
            self.assertEqual(len(bud003), 1)
            self.assertEqual(bud003[0].severity, Severity.ERROR)
            # Only GEMINI.md counted toward always-on non-builtin rules (28,000 bytes = 7,000 tokens)
            self.assertEqual(metrics["rules"]["alwaysOnNonBuiltinCount"], 1)
            self.assertEqual(metrics["rules"]["conditionalNonBuiltinCount"], 1)
            self.assertEqual(metrics["rules"]["builtinCount"], 1)
            self.assertEqual(metrics["rules"]["estimatedTokens"], 7_000)

    def test_bud004_skill_count_and_bud005_mcp_count_exclude_builtins(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"

            # Add 5 built-in skills (must NOT trigger threshold=3!)
            for i in range(5):
                _write(
                    gem / "antigravity" / "builtin" / "skills" / f"bi-{i}" / "SKILL.md",
                    f"---\nname: bi_{i}\ndescription: Built-in {i}.\n---\n",
                )

            # Add 4 enabled non-builtin skills + 3 MCP servers
            p1 = cfg / "plugins" / "heavy-plug"
            _write(p1 / "plugin.json", json.dumps({"name": "heavy-display"}))
            for i in range(4):
                _write(
                    p1 / "skills" / f"sk-{i}" / "SKILL.md",
                    f"---\nname: sk-{i}\ndescription: Skill {i}.\n---\n",
                )
            _write(
                p1 / "mcp_config.json",
                json.dumps(
                    {
                        "mcpServers": {
                            "heavy-a": {"command": "python"},
                            "heavy-b": {"command": "python"},
                            "heavy-c": {"command": "python"},
                        }
                    }
                ),
            )

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings, metrics = run_budget_checks(
                snap,
                AuditConfig(skill_warn_threshold=3, mcp_warn_threshold=2),
            )

            bud004 = [f for f in findings if f.check_id == "BUD-004"]
            bud005 = [f for f in findings if f.check_id == "BUD-005"]
            self.assertEqual(len(bud004), 1)
            self.assertIn("customization://heavy-plug", bud004[0].remediation)
            self.assertEqual(metrics["skills"]["enabledNonBuiltinCount"], 4)
            self.assertEqual(metrics["skills"]["builtinOnDiskCount"], 5)
            self.assertEqual(len(bud005), 1)
            self.assertEqual(metrics["mcp"]["activeServersCount"], 3)

    def test_bud003_warning_band_and_bud004_loose_skills_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"
            # 3,200 bytes = 800 tokens -> 80% of 1,000-token budget (WARNING band 75-100%)
            _write(cfg / "GEMINI.md", "a" * 3_200)
            # Only 1 loose skill, no plugins, with bulky metadata (> 200 bytes)
            _write(
                cfg / "skills" / "bulky" / "SKILL.md",
                f"---\nname: bulky-skill\ndescription: {'d' * 300}\n---\n",
            )
            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings, _ = run_budget_checks(
                snap,
                AuditConfig(rules_token_budget=1_000, skill_warn_threshold=10, skill_metadata_bytes_threshold=200),
            )
            bud003 = [f for f in findings if f.check_id == "BUD-003"]
            bud004 = [f for f in findings if f.check_id == "BUD-004"]
            self.assertEqual(len(bud003), 1)
            self.assertEqual(bud003[0].severity, Severity.WARNING)
            self.assertEqual(len(bud004), 1)
            self.assertIn("Large skill metadata footprint", bud004[0].title)
            self.assertNotIn("Top contributors: .", bud004[0].message)
            self.assertNotIn("Customizations: .", bud004[0].remediation)


if __name__ == "__main__":
    unittest.main()
