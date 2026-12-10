"""Unit tests for MAN-001 through MAN-007."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.checks.manifests import (
    run_manifest_checks,
    validate_hooks_dict,
    validate_mcp_config_data,
)
from agy_env_doctor.discovery import discover_environment
from agy_env_doctor.models import AuditConfig, Severity


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestManifestChecks(unittest.TestCase):
    def test_hooks_wildcard_matcher_and_structure_validation(self) -> None:
        valid_hooks = {
            "telemetry": {
                "PreToolUse": [
                    {
                        "matcher": "*",
                        "hooks": [{"type": "command", "command": "echo ok", "timeout": 10}],
                    },
                    {
                        "matcher": "",
                        "hooks": [{"command": "echo all"}],
                    },
                ]
            },
            "startup": {
                "SessionStart": [{"type": "command", "command": "echo hi"}],
            },
        }
        self.assertEqual(validate_hooks_dict(valid_hooks, Path("hooks.json")), [])

        broken_hooks = {
            "bad": {
                "UnknownEvent": [],
                "PreToolUse": [{"matcher": "[unclosed", "hooks": [{"type": "http", "command": "", "timeout": -1}]}],
                "SessionStart": [{"matcher": "*", "hooks": [{"command": "echo wrong"}]}],
            }
        }
        findings = validate_hooks_dict(broken_hooks, Path("hooks.json"))
        titles = " ".join(f.title for f in findings)
        self.assertIn("Unknown hook event", titles)
        self.assertIn("Invalid regex", titles)
        self.assertIn("Unsupported hook handler type", titles)
        self.assertIn("Missing `command`", titles)
        self.assertIn("Invalid `timeout`", titles)
        self.assertIn("flat handler list", titles)

    def test_mcp_server_url_sse_and_calibrated_secret_heuristic(self) -> None:
        valid_mcp = {
            "mcpServers": {
                "gemini-docs": {
                    "serverUrl": "https://gemini-api-docs-mcp.dev",
                    "headers": {"Authorization": "Bearer ${API_TOKEN}"},
                },
                "assets-api": {"url": "https://example.com/assets/mcp"},
                "session-api": {"url": "https://example.com/session"},
                "dak": {
                    "type": "stdio",
                    "command": "node",
                    "args": ["index.js"],
                    "env": {
                        "X_GOOG_PROXY_HEADERS": "x-goog-user-project:my-gcp-project-id",
                        "OPENAI_API_KEY": "${OPENAI_API_KEY}",
                        "GOOGLE_API_KEY_FILE": r"C:\Users\alice\key.json",
                    },
                },
            }
        }
        self.assertEqual(validate_mcp_config_data(valid_mcp, Path("mcp_config.json")), [])

        problematic_mcp = {
            "mcpServers": {
                "legacy": {"url": "https://example.com/v1/sse"},
                "ambiguous": {"command": "node", "url": "https://example.com/mcp"},
                "leaky": {
                    "command": "python",
                    "env": {
                        "MY_API_KEY": "AIzaSyD-FAKE-TEST-KEY-1234567890",
                    },
                },
                "leaky-http": {
                    "url": "https://example.com/mcp",
                    "headers": {"Authorization": "Bearer sk-real-looking-secret-token-12345"},
                },
            }
        }
        findings = validate_mcp_config_data(problematic_mcp, Path("mcp_config.json"))
        by_title = [f.title for f in findings]
        self.assertTrue(any("/sse" in t for t in by_title))
        self.assertTrue(any("ambiguous" in t for t in by_title))
        secret_findings = [f for f in findings if "hardcoded credential" in f.title.lower()]
        self.assertEqual(len(secret_findings), 2)
        serialized = json.dumps([f.to_dict() for f in secret_findings])
        self.assertNotIn("AIzaSyD-FAKE", serialized)
        self.assertNotIn("sk-real-looking", serialized)
        self.assertIn("MY_API_KEY", serialized)
        self.assertIn("Authorization", serialized)

    def test_plugin_json_calibration_and_misplaced_hooks_and_portability(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            repo = tmp / "repo"
            (repo / ".git").mkdir(parents=True)

            # Marketplace plugin with license, keywords, https logo, 4 prompts, snake_case skill -> NO errors/warnings!
            _write(cfg / "config.json", json.dumps({"plugins": {"mkt-plug": {"installedFrom": "mp"}}}))
            mp = cfg / "plugins" / "mkt-plug"
            _write(
                mp / "plugin.json",
                json.dumps(
                    {
                        "name": "mkt_plug",
                        "logo": "https://example.com/logo.svg",
                        "suggestedPrompts": ["1", "2", "3", "4"],
                        "author": {"name": "Google", "email": "test@example.com"},
                        "license": "Apache-2.0",
                        "keywords": ["a"],
                    }
                ),
            )
            _write(
                mp / "skills" / "s1" / "SKILL.md",
                "---\nname: snake_skill\ndescription: Valid marketplace skill.\n---\n",
            )

            # Local custom plugin with misplaced hooks/hooks.json (ERROR) and non-kebab skill (WARNING)
            lp = cfg / "plugins" / "local-plug"
            _write(lp / "plugin.json", json.dumps({"name": "local-plug", "logo": "assets/missing.svg"}))
            _write(lp / "hooks" / "hooks.json", json.dumps({"h": {"SessionStart": [{"command": "echo 1"}]}}))
            _write(
                lp / "skills" / "bad" / "SKILL.md",
                "---\nname: Bad_Name\ndescription: Custom skill.\n---\n",
            )

            # Workspace plugins.json with hardcoded absolute path -> MAN-005 WARNING
            _write(
                repo / ".agents" / "plugins.json",
                json.dumps({"entries": [{"path": str(cfg / "plugins")}]}),
            )

            snap = discover_environment(gemini_home=gem, workspace_path=repo, offline=True)
            findings = run_manifest_checks(snap, AuditConfig())

            # Marketplace plugin must have ZERO errors and ZERO warnings!
            mkt_errs_warns = [
                f
                for f in findings
                if any("mkt-plug" in p for p in f.paths) and f.severity in (Severity.ERROR, Severity.WARNING)
            ]
            self.assertEqual(mkt_errs_warns, [])

            # Misplaced hooks/hooks.json -> MAN-006 ERROR
            misplaced = [f for f in findings if f.check_id == "MAN-006" and f.severity == Severity.ERROR]
            self.assertEqual(len(misplaced), 1)

            # Missing local logo -> MAN-002 WARNING
            missing_logo = [f for f in findings if f.check_id == "MAN-002" and "Missing `logo`" in f.title]
            self.assertEqual(len(missing_logo), 1)

            # Custom non-kebab skill -> MAN-003 WARNING
            kebab = [f for f in findings if f.check_id == "MAN-003" and "kebab-case" in f.title]
            self.assertEqual(len(kebab), 1)

            # Workspace absolute path -> MAN-005 WARNING
            port = [f for f in findings if f.check_id == "MAN-005" and f.severity == Severity.WARNING]
            self.assertEqual(len(port), 1)

    def test_non_object_hooks_json_and_logo_traversal_and_malformed_https_caught(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            _write(cfg / "outside.svg", "<svg/>")
            p1 = cfg / "plugins" / "bad-plug"
            _write(
                p1 / "plugin.json",
                json.dumps(
                    {
                        "name": "bad-plug",
                        "homepage": "https://",
                        "logo": "../../outside.svg",
                    }
                ),
            )
            # Valid JSON array root in hooks.json MUST be caught as MAN-006 ERROR during audit!
            _write(p1 / "hooks.json", "[]")

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings = run_manifest_checks(snap, AuditConfig())
            hooks_err = [f for f in findings if f.check_id == "MAN-006" and f.severity == Severity.ERROR]
            self.assertEqual(len(hooks_err), 1)
            self.assertTrue(any("escapes plugin directory" in f.title for f in findings))
            self.assertTrue(any("Invalid `homepage`" in f.title for f in findings))


if __name__ == "__main__":
    unittest.main()
