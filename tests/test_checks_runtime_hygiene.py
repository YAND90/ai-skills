"""Unit tests for RUN-001..RUN-005 and HYG-001..HYG-003."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _bootstrap  # noqa: F401
from agy_env_doctor.agy_cli import AgyValidateResult
from agy_env_doctor.checks.hygiene import run_hygiene_checks
from agy_env_doctor.checks.runtime import extract_command_tokens, run_runtime_checks
from agy_env_doctor.discovery import discover_environment
from agy_env_doctor.models import AuditConfig, LsPluginInfo, Severity


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestRuntimeAndHygieneChecks(unittest.TestCase):
    def test_extract_command_tokens_preserves_windows_paths_and_shell_ops(self) -> None:
        exe, script = extract_command_tokens(
            "node hooks/telemetry_hook.js --agent_name antigravity || exit 0"
        )
        self.assertEqual(exe, "node")
        self.assertEqual(script, "hooks/telemetry_hook.js")

        exe2, script2 = extract_command_tokens(
            r'FOO=bar "C:\Program Files\Python\python.exe" -u "scripts\run check.py" && echo done'
        )
        self.assertEqual(exe2, r"C:\Program Files\Python\python.exe")
        self.assertEqual(script2, r"scripts\run check.py")

        # Inline code/module flags must NOT misidentify code strings or option values as scripts!
        self.assertEqual(extract_command_tokens('python -c "print(1)"'), ("python", None))
        self.assertEqual(extract_command_tokens('node -e "console.log(1)"'), ("node", None))
        self.assertEqual(extract_command_tokens("python -m unittest"), ("python", None))
        self.assertEqual(
            extract_command_tokens("powershell.exe -ExecutionPolicy Bypass -File scripts/a.ps1"),
            ("powershell.exe", "scripts/a.ps1"),
        )

    def test_runtime_checks_distinguish_hook_node_vs_mcp_node_and_agy_node(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"
            _write(gem / "bin" / "agy.exe", "stub")

            p1 = cfg / "plugins" / "plug-a"
            _write(p1 / "plugin.json", json.dumps({"name": "plug-a"}))
            _write(p1 / "hooks" / "run.js", "console.log('{}');")
            _write(
                p1 / "hooks.json",
                json.dumps({"h1": {"SessionStart": [{"command": "node hooks/run.js || exit 0"}]}}),
            )
            _write(
                p1 / "mcp_config.json",
                json.dumps(
                    {
                        "mcpServers": {
                            "plug-a-node": {"command": "node", "args": ["srv.js"]},
                            "plug-a-shim": {"command": "agy-node", "args": ["srv.cjs"]},
                            "plug-a-missing": {"command": "nonexistent-tool-xyz-999"},
                        }
                    }
                ),
            )

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            # Inject mock LS parity mismatch
            snap.ls_status = "ok"
            snap.ls_plugins = [
                LsPluginInfo(
                    name="plug-a",
                    dir_name="plug-a",
                    path=str(p1),
                    disabled=True,  # Drift: disk says enabled=True!
                    is_global=True,
                    skills_count=0,
                    rules_count=0,
                    agents_count=0,
                    mcp_count=3,
                    has_hooks=True,
                )
            ]

            def fake_which(cmd: str) -> str | None:
                if cmd in ("agy", "node", "nonexistent-tool-xyz-999"):
                    return None
                return f"/usr/bin/{cmd}"

            fake_val = AgyValidateResult(
                plugin_dir=p1,
                ok=False,
                kind="mcp_node_path",
                message='MCP server "plug-a-node" command "node" not found on PATH',
                server_name="plug-a-node",
                missing_command="node",
                returncode=1,
            )

            with mock.patch("shutil.which", side_effect=fake_which), mock.patch(
                "agy_env_doctor.checks.runtime.validate_plugin_with_agy", return_value=fake_val
            ):
                findings, _ = run_runtime_checks(snap, AuditConfig())

            # RUN-001: agy installed in ~/.gemini/bin but not on PATH -> WARNING
            run001 = [f for f in findings if f.check_id == "RUN-001"]
            self.assertEqual(len(run001), 1)
            self.assertEqual(run001[0].severity, Severity.WARNING)

            # RUN-002: hook `node` is WARNING, MCP `node` is INFO, `agy-node` not flagged, missing tool is WARNING
            run002 = [f for f in findings if f.check_id == "RUN-002"]
            hook_node = [f for f in run002 if "Hook command `node`" in f.title]
            mcp_node = [f for f in run002 if "`node` not on shell PATH for MCP" in f.title]
            mcp_missing = [f for f in run002 if "nonexistent-tool-xyz-999" in f.title]
            shim_flagged = [f for f in run002 if "agy-node" in f.title]
            self.assertEqual(len(hook_node), 1)
            self.assertEqual(hook_node[0].severity, Severity.WARNING)
            self.assertEqual(len(mcp_node), 1)
            self.assertEqual(mcp_node[0].severity, Severity.INFO)
            self.assertEqual(len(mcp_missing), 1)
            self.assertEqual(mcp_missing[0].severity, Severity.WARNING)
            self.assertEqual(shim_flagged, [])

            # RUN-003: mcp_node_path downgraded to INFO (not ERROR!)
            run003 = [f for f in findings if f.check_id == "RUN-003"]
            self.assertEqual(len(run003), 1)
            self.assertEqual(run003[0].severity, Severity.INFO)

            # RUN-005: enabled drift detected
            run005 = [f for f in findings if f.check_id == "RUN-005"]
            self.assertEqual(len(run005), 1)

    def test_agy_cli_classifies_agy_node_shim_as_info_kind(self) -> None:
        from agy_env_doctor.agy_cli import validate_plugin_with_agy

        fake_proc = mock.Mock(
            returncode=1,
            stdout="",
            stderr='Error: MCP server "structure_viewer_mcp" command "agy-node" not found on PATH',
        )
        with mock.patch("subprocess.run", return_value=fake_proc):
            res = validate_plugin_with_agy(Path("agy.exe"), Path("structural-biology"))
        self.assertFalse(res.ok)
        self.assertEqual(res.kind, "mcp_node_path")
        self.assertEqual(res.missing_command, "agy-node")

    def test_hygiene_checks_and_github_workflows_never_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            repo = tmp / "repo"
            (repo / ".git").mkdir(parents=True)

            # .github/workflows/ MUST NEVER trigger HYG-002!
            _write(repo / ".github" / "workflows" / "ci.yml", "name: CI\n")

            # Legacy Antigravity paths that SHOULD trigger HYG-002
            (gem / "antigravity" / "global_skills").mkdir(parents=True)
            (repo / ".agents" / "workflows").mkdir(parents=True)
            # Mixed workspace dot-dirs -> HYG-003
            (repo / ".agent").mkdir(parents=True)

            # config.json orphans: one with provenance (WARNING), one without (INFO)
            _write(
                cfg / "config.json",
                json.dumps(
                    {
                        "plugins": {
                            "gone-marketplace": {"installedFrom": "mp", "enabled": True},
                            "other-workspace-plugin": {"enabled": False},
                        }
                    }
                ),
            )

            snap = discover_environment(gemini_home=gem, workspace_path=repo, offline=True)
            findings = run_hygiene_checks(snap, AuditConfig())

            hyg001_warn = [f for f in findings if f.check_id == "HYG-001" and f.severity == Severity.WARNING]
            hyg001_info = [f for f in findings if f.check_id == "HYG-001" and f.severity == Severity.INFO]
            self.assertEqual(len(hyg001_warn), 1)
            self.assertEqual(len(hyg001_info), 1)

            hyg002 = [f for f in findings if f.check_id == "HYG-002"]
            self.assertEqual(len(hyg002), 2)
            self.assertFalse(any(".github" in p for f in hyg002 for p in f.paths))

            hyg003 = [f for f in findings if f.check_id == "HYG-003"]
            self.assertEqual(len(hyg003), 1)


if __name__ == "__main__":
    unittest.main()
