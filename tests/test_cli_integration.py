"""Integration tests for CLI subcommands, exit codes, reporters, and self-validation."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.cli import _normalize_argv, main

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCTOR_SCRIPT = (
    REPO_ROOT
    / "plugins"
    / "antigravity-env-doctor"
    / "skills"
    / "antigravity-env-doctor"
    / "scripts"
    / "agy_doctor.py"
)
SELF_PLUGIN_DIR = REPO_ROOT / "plugins" / "antigravity-env-doctor"


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class TestCliIntegration(unittest.TestCase):
    def test_argv_normalization_handles_flag_values_matching_subcommand_names(self) -> None:
        self.assertEqual(_normalize_argv([]), ["audit"])
        self.assertEqual(_normalize_argv(["--workspace", "validate"]), ["audit", "--workspace", "validate"])
        self.assertEqual(_normalize_argv(["--version"]), ["--version"])
        self.assertEqual(_normalize_argv(["-h"]), ["-h"])
        self.assertEqual(_normalize_argv(["budget", "--format", "json"]), ["budget", "--format", "json"])
        self.assertEqual(_normalize_argv(["bogus"]), ["bogus"])

    def test_version_and_invalid_category_exit_codes(self) -> None:
        code, out, _ = _run_main(["--version"])
        self.assertEqual(code, 0)
        self.assertIn("agy-env-doctor", out)

        code_bad, _, err_bad = _run_main(["audit", "--only", "not_a_category"])
        self.assertEqual(code_bad, 2)
        self.assertIn("Unknown category", err_bad)

        code_missing, _, err_missing = _run_main(["validate", "/definitely/does/not/exist/12345"])
        self.assertEqual(code_missing, 2)
        self.assertIn("does not exist", err_missing)

    def test_fail_on_evaluated_before_min_severity_display_filter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"
            cfg.mkdir(parents=True)
            # Legacy path triggers HYG-002 WARNING (0 errors)
            (gem / "antigravity" / "global_skills").mkdir(parents=True)

            # Hide WARNING from display via --min-severity error, yet --fail-on warning MUST still exit 1!
            code, out, _ = _run_main(
                [
                    "--gemini-home",
                    str(gem),
                    "--global-only",
                    "--offline",
                    "--no-agy-validate",
                    "--only",
                    "hygiene",
                    "--format",
                    "json",
                    "--min-severity",
                    "error",
                    "--fail-on",
                    "warning",
                ]
            )
            self.assertEqual(code, 1)
            payload = json.loads(out)
            self.assertEqual(payload["summary"]["warnings"], 1)
            self.assertEqual(payload["summary"]["displayedFindings"], 0)
            self.assertEqual(payload["findings"], [])

            # With --fail-on none -> exit 0
            code_zero, _, _ = _run_main(
                [
                    "audit",
                    "--gemini-home",
                    str(gem),
                    "--global-only",
                    "--offline",
                    "--no-agy-validate",
                    "--only",
                    "hygiene",
                    "--fail-on",
                    "none",
                ]
            )
            self.assertEqual(code_zero, 0)

    def test_cli_validates_positive_thresholds_workspace_dir_and_targets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Non-positive threshold -> exit 2
            code_neg, _, err_neg = _run_main(["audit", "--skill-warn-threshold", "0"])
            self.assertEqual(code_neg, 2)
            self.assertIn("positive integer", err_neg)

            # Passing a regular file as --workspace -> exit 2
            f = tmp / "file.txt"
            f.write_text("hi", encoding="utf-8")
            code_file_ws, _, err_file_ws = _run_main(["audit", "--workspace", str(f), "--offline"])
            self.assertEqual(code_file_ws, 2)
            self.assertIn("not an existing directory", err_file_ws)

            # Validate .agents/ directory including rules/*.md (DUP-002) and plugins.json missing target (MAN-004)
            dot = tmp / ".agents"
            (dot / "rules").mkdir(parents=True)
            (dot / "rules" / "AGENTS.md").write_text("# A\n", encoding="utf-8")
            (dot / "rules" / "GEMINI.md").write_text("# G\n", encoding="utf-8")
            (dot / "plugins.json").write_text(
                json.dumps({"entries": [{"path": "does-not-exist"}]}), encoding="utf-8"
            )
            code_dot, out_dot, _ = _run_main(["validate", str(dot), "--format", "json", "--no-agy-validate"])
            self.assertEqual(code_dot, 1)
            dot_payload = json.loads(out_dot)
            check_ids = {item["checkId"] for item in dot_payload["findings"]}
            self.assertIn("DUP-002", check_ids)
            self.assertIn("MAN-004", check_ids)

            # Validate empty non-global mcp_config.json -> MAN-001 ERROR (exit 1)
            empty_mcp = tmp / "mcp_config.json"
            empty_mcp.write_text("", encoding="utf-8")
            code_mcp, _, _ = _run_main(["validate", str(empty_mcp), "--no-agy-validate"])
            self.assertEqual(code_mcp, 1)

    def test_inventory_and_budget_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            (gem / "config").mkdir(parents=True)

            code_inv, out_inv, _ = _run_main(
                ["inventory", "--gemini-home", str(gem), "--global-only", "--offline", "--format", "json"]
            )
            self.assertEqual(code_inv, 0)
            inv_data = json.loads(out_inv)
            self.assertEqual(inv_data["command"], "inventory")
            self.assertIn("plugins", inv_data["inventory"])

            code_bud, out_bud, _ = _run_main(
                ["budget", "--gemini-home", str(gem), "--global-only", "--offline", "--format", "markdown"]
            )
            self.assertEqual(code_bud, 0)
            self.assertIn("# Antigravity Environment Doctor (`budget`)", out_bud)

    def test_self_dogfooding_validate_plugin_zero_findings(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_SCRIPT),
                "validate",
                str(SELF_PLUGIN_DIR),
                "--format",
                "json",
                "--fail-on",
                "warning",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Self-validation failed:\n{proc.stdout}\n{proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["summary"]["totalFindings"], 0, f"Expected 0 findings on self plugin: {payload}")


if __name__ == "__main__":
    unittest.main()
