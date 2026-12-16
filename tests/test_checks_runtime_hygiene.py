"""Unit tests for RUN-001..RUN-005 and HYG-001..HYG-004."""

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

    def test_hyg004_lite_must_belong_to_an_enabled_egm_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / ".gemini"
            plugins = home / "config/plugins"
            _write(plugins / "router/plugin.json", '{"name":"router"}')
            rule = _write(plugins / "router/rules/AGENTS.md", "Use /egm:egm-review and /egm:egm-lite.")
            _write(plugins / "123/plugin.json", '{"name":"egm"}')
            _write(plugins / "123/skills/egm-review/SKILL.md", "---\nname: egm-review\ndescription: Design\n---\n")
            lite = "---\nname: egm-lite\ndescription: Review a diff\n---\n"
            _write(plugins / "router/skills/egm-lite/SKILL.md", lite)
            _write(plugins / "old/plugin.json", '{"name":"egm","disabled":true}')
            _write(plugins / "old/skills/egm-lite/SKILL.md", lite)

            def check():
                snapshot = discover_environment(gemini_home=home, global_only=True, offline=True)
                return [f for f in run_hygiene_checks(snapshot, AuditConfig()) if f.check_id == "HYG-004"]

            findings = check()
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0].severity, Severity.WARNING)
            self.assertEqual(findings[0].evidence["state"], "missing-lite")
            self.assertIn(str(rule.resolve()), findings[0].paths)
            self.assertIn("egm-lite", findings[0].remediation)
            skill = plugins / "123/skills/egm-lite/SKILL.md"
            _write(skill, "broken skill")
            self.assertEqual(check()[0].evidence["state"], "missing-lite")
            _write(skill, lite.replace("name: egm-lite", "name: unrelated"))
            self.assertEqual(check()[0].evidence["state"], "missing-lite")
            _write(skill, lite)
            self.assertEqual(check(), [])

    def test_hyg004_lite_uses_the_winning_plugin_namespace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / ".gemini"
            plugins = home / "config/plugins"
            _write(plugins / "router/plugin.json", '{"name":"router"}')
            _write(plugins / "router/rules/AGENTS.md", "Use /egm:egm-lite.")
            lite = "---\nname: egm-lite\ndescription: Review a diff\n---\n"
            _write(plugins / "egm/plugin.json", '{"name":"other"}')
            _write(plugins / "egm/skills/egm-lite/SKILL.md", lite)
            snapshot = discover_environment(gemini_home=home, global_only=True, offline=True)
            self.assertEqual([f.evidence["state"] for f in run_hygiene_checks(snapshot, AuditConfig())
                              if f.check_id == "HYG-004"], ["missing"])

            _write(plugins / "first/plugin.json", '{"name":"egm"}')
            _write(plugins / "second/plugin.json", '{"name":"egm"}')
            _write(plugins / "second/skills/egm-lite/SKILL.md", lite)
            snapshot = discover_environment(gemini_home=home, global_only=True, offline=True)
            snapshot.plugins.sort(key=lambda p: p.dir_name)
            findings = [f for f in run_hygiene_checks(snapshot, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual([f.evidence["state"] for f in findings], ["missing-lite"])
            self.assertEqual(findings[0].evidence["pluginDirs"], ["first"])

    def test_hyg004_egm_companion_plugin_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td).resolve()

            # Case 1: Enabled rule references /egm:egm-* (mixed-case) and no egm plugin is installed -> WARNING
            gem1 = tmp / "case1" / ".gemini"
            cfg1 = gem1 / "config"
            _write(cfg1 / "plugins" / "router" / "plugin.json", json.dumps({"name": "router"}))
            rule1 = _write(
                cfg1 / "plugins" / "router" / "rules" / "AGENTS.md",
                "# Router\nUse `/EGM:EGM-Brainstorm` for Tier 3 specs.\n",
            )
            snap1 = discover_environment(gemini_home=gem1, global_only=True, offline=True)
            f1 = [f for f in run_hygiene_checks(snap1, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual(len(f1), 1)
            self.assertEqual(f1[0].severity, Severity.WARNING)
            self.assertEqual(f1[0].category, "hygiene")
            self.assertEqual(f1[0].paths, (str(rule1),))
            self.assertEqual(
                f1[0].evidence,
                {"state": "missing", "catalogId": "antigravity-plugins-official/plugin/egm"},
            )
            self.assertIn("antigravity-plugins-official/plugin/egm", f1[0].remediation)

            # Case 2: EGM installed under numeric/custom directory name (`egm-num-dir`, uppercase `name`) and disabled -> WARNING with dir link
            gem2 = tmp / "case2" / ".gemini"
            cfg2 = gem2 / "config"
            _write(cfg2 / "plugins" / "router" / "plugin.json", json.dumps({"name": "router"}))
            rule2 = _write(
                cfg2 / "plugins" / "router" / "rules" / "AGENTS.md",
                "# Router\nUse `/egm:egm-brainstorm` for Tier 3 specs.\n",
            )
            egm_num_dir = _write(cfg2 / "plugins" / "egm-num-dir" / "plugin.json", json.dumps({"name": "EGM"})).parent
            _write(
                cfg2 / "config.json",
                json.dumps({"plugins": {"egm-num-dir": {"enabled": False}}}),
            )
            snap2 = discover_environment(gemini_home=gem2, global_only=True, offline=True)
            f2 = [f for f in run_hygiene_checks(snap2, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual(len(f2), 1)
            self.assertEqual(f2[0].severity, Severity.WARNING)
            self.assertEqual(f2[0].paths, (str(rule2), str(egm_num_dir)))
            self.assertEqual(f2[0].evidence, {"state": "disabled", "pluginDirs": ["egm-num-dir"]})
            self.assertIn("customization://egm-num-dir", f2[0].remediation)

            # Case 3: EGM installed & enabled -> 0 HYG-004 findings
            _write(
                cfg2 / "config.json",
                json.dumps({"plugins": {"egm-num-dir": {"enabled": True}}}),
            )
            snap3 = discover_environment(gemini_home=gem2, global_only=True, offline=True)
            f3 = [f for f in run_hygiene_checks(snap3, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual(f3, [])

            # Case 4: Multiple disabled EGM plugins -> 1 pluralized finding listing both dirs & links; 1 enabled + 1 disabled -> 0
            egm_dir2 = _write(cfg2 / "plugins" / "egm" / "plugin.json", json.dumps({"name": "egm", "disabled": True})).parent
            _write(
                cfg2 / "config.json",
                json.dumps({"plugins": {"egm-num-dir": {"enabled": False}}}),
            )
            snap4a = discover_environment(gemini_home=gem2, global_only=True, offline=True)
            f4a = [f for f in run_hygiene_checks(snap4a, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual(len(f4a), 1)
            self.assertIn("2 companion `egm` plugins are disabled", f4a[0].title)
            self.assertEqual(set(f4a[0].evidence["pluginDirs"]), {"egm", "egm-num-dir"})
            self.assertIn(f"customization://{egm_dir2.name}", f4a[0].remediation)
            self.assertIn("customization://egm-num-dir", f4a[0].remediation)

            _write(cfg2 / "config.json", json.dumps({"plugins": {"egm-num-dir": {"enabled": True}}}))
            snap4b = discover_environment(gemini_home=gem2, global_only=True, offline=True)
            self.assertEqual([f for f in run_hygiene_checks(snap4b, AuditConfig()) if f.check_id == "HYG-004"], [])

            # Case 5: EGM disabled strictly via plugin.json (`disabled: true`) without config.json -> WARNING
            gem5 = tmp / "case5" / ".gemini"
            cfg5 = gem5 / "config"
            _write(cfg5 / "plugins" / "router" / "plugin.json", json.dumps({"name": "router"}))
            _write(cfg5 / "plugins" / "router" / "rules" / "AGENTS.md", "# Router\n`/egm:egm-brainstorm`\n")
            _write(cfg5 / "plugins" / "egm" / "plugin.json", json.dumps({"name": "egm", "disabled": True}))
            snap5 = discover_environment(gemini_home=gem5, global_only=True, offline=True)
            f5 = [f for f in run_hygiene_checks(snap5, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual(len(f5), 1)
            self.assertEqual(f5[0].evidence, {"state": "disabled", "pluginDirs": ["egm"]})

            # Case 6: No false positives for (a) non-EGM rules, (b) disabled router plugin, (c) built-in rule mentioning /egm:egm-
            gem6 = tmp / "case6" / ".gemini"
            cfg6 = gem6 / "config"
            _write(cfg6 / "plugins" / "plain" / "plugin.json", json.dumps({"name": "plain"}))
            _write(cfg6 / "plugins" / "plain" / "rules" / "AGENTS.md", "# Plain rules\nNo EGM mention.\n")
            _write(cfg6 / "plugins" / "disabled-router" / "plugin.json", json.dumps({"name": "disabled-router", "disabled": True}))
            _write(cfg6 / "plugins" / "disabled-router" / "rules" / "AGENTS.md", "# Disabled\n`/egm:egm-brainstorm`\n")
            _write(
                gem6 / "antigravity" / "builtin" / "plugins" / "builtin-egm-doc" / "plugin.json",
                json.dumps({"name": "builtin-egm-doc"}),
            )
            _write(
                gem6 / "antigravity" / "builtin" / "plugins" / "builtin-egm-doc" / "rules" / "AGENTS.md",
                "# Built-in\nUse `/egm:egm-brainstorm`.\n",
            )
            snap6 = discover_environment(gemini_home=gem6, global_only=True, offline=True)
            self.assertEqual([f for f in run_hygiene_checks(snap6, AuditConfig()) if f.check_id == "HYG-004"], [])

            # Case 7: Loose workspace rule (.agents/rules/AGENTS.md) triggers HYG-004 when egm missing
            ws7 = tmp / "ws7"
            ws_rule = _write(ws7 / ".agents" / "rules" / "AGENTS.md", "# WS\nUse `/egm:egm-draft`.\n")
            snap7 = discover_environment(gemini_home=gem6, workspace_path=ws7, offline=True)
            f7 = [f for f in run_hygiene_checks(snap7, AuditConfig()) if f.check_id == "HYG-004"]
            self.assertEqual(len(f7), 1)
            self.assertEqual(f7[0].paths, (str(ws_rule),))


if __name__ == "__main__":
    unittest.main()
