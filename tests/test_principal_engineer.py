"""Regression tests for plugins/principal-engineer and init-workspace scripts."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.checks.duplicates import run_duplicate_checks
from agy_env_doctor.discovery import discover_environment
from agy_env_doctor.frontmatter import parse_frontmatter
from agy_env_doctor.models import AuditConfig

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
PE_PLUGIN_DIR = REPO_ROOT / "plugins" / "principal-engineer"


def _find_bash() -> str | None:
    on_path = shutil.which("bash")
    if on_path:
        return on_path
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if git_bash.is_file():
        return str(git_bash)
    return None


class TestPrincipalEngineerPlugin(unittest.TestCase):
    def test_validate_principal_engineer_plugin_zero_findings(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(DOCTOR_SCRIPT),
                "validate",
                str(PE_PLUGIN_DIR),
                "--format",
                "json",
                "--fail-on",
                "warning",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Validation failed:\n{proc.stdout}\n{proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["summary"]["totalFindings"], 0, f"Unexpected findings: {payload}")

    def test_budget_caps_and_agent_exact_least_privilege_allowlist(self) -> None:
        rules_path = PE_PLUGIN_DIR / "rules" / "AGENTS.md"
        rules_text = rules_path.read_text(encoding="utf-8")
        rules_bytes = len(rules_text.encode("utf-8"))
        self.assertLessEqual(rules_bytes, 3_500, f"rules/AGENTS.md exceeded 3500 bytes: {rules_bytes}")
        fm_rules = parse_frontmatter(rules_text)
        self.assertFalse(fm_rules.has_frontmatter, "Plugin rules/AGENTS.md should be plain Markdown without frontmatter.")

        skill_path = PE_PLUGIN_DIR / "skills" / "verification-before-completion" / "SKILL.md"
        fm_skill = parse_frontmatter(skill_path.read_text(encoding="utf-8"))
        self.assertIsNone(fm_skill.error)
        self.assertEqual(fm_skill.data.get("name"), "verification-before-completion")
        desc = str(fm_skill.data.get("description", "")).strip()
        self.assertGreater(len(desc), 0)
        self.assertLessEqual(len(desc.encode("utf-8")), 220, f"Skill description exceeded 220 bytes: {len(desc.encode('utf-8'))}")

        agent_path = PE_PLUGIN_DIR / "agents" / "principal-architect.md"
        fm_agent = parse_frontmatter(agent_path.read_text(encoding="utf-8"))
        self.assertIsNone(fm_agent.error)
        self.assertEqual(fm_agent.data.get("name"), "principal-architect")
        self.assertIs(fm_agent.data.get("mainAgent"), False)
        self.assertIs(fm_agent.data.get("subagent"), True)
        self.assertNotEqual(fm_agent.data.get("commandExecutionPolicy"), "auto")
        tools = fm_agent.data.get("tools") or []
        self.assertEqual(set(tools), {"read_file", "run_command", "search_web", "send_message"})

    def test_zero_duplication_across_all_repo_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gem = Path(td) / ".gemini"
            cfg = gem / "config"
            cfg.mkdir(parents=True)
            (cfg / "plugins.json").write_text(
                json.dumps({"entries": [{"path": str(REPO_ROOT / "plugins")}]}),
                encoding="utf-8",
            )
            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            findings = run_duplicate_checks(snap, AuditConfig())
            dup_findings = [f for f in findings if f.check_id in ("DUP-001", "DUP-002", "DUP-003", "DUP-004")]
            self.assertEqual(dup_findings, [], f"Unexpected duplicate findings across repo plugins: {dup_findings}")

    def test_init_workspace_powershell_utf8_backslash_json_and_guards(self) -> None:
        ps_exe = shutil.which("powershell") or shutil.which("pwsh")
        if not ps_exe:
            self.skipTest("PowerShell not available on this platform.")

        script = REPO_ROOT / "init-workspace.ps1"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Case 1: Clean HOME -> writes BOM-less UTF-8 .cursorrules, .clauderules, .agents/rules/AGENTS.md without mojibake
            fake_home_clean = tmp / "home_clean"
            fake_home_clean.mkdir()
            ws1 = tmp / "ws1"
            ws1.mkdir()
            env1 = dict(os.environ, USERPROFILE=str(fake_home_clean), HOME=str(fake_home_clean))
            proc1 = subprocess.run(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "all", "-TargetDir", str(ws1)],
                capture_output=True,
                text=True,
                env=env1,
                check=False,
            )
            self.assertEqual(proc1.returncode, 0, f"init-workspace failed:\n{proc1.stdout}\n{proc1.stderr}")

            for rel in (".cursorrules", ".clauderules", ".agents/rules/AGENTS.md"):
                out_file = ws1 / rel
                self.assertTrue(out_file.is_file(), f"Missing {rel}")
                raw_bytes = out_file.read_bytes()
                self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"), f"{rel} must be BOM-less UTF-8")
                content = raw_bytes.decode("utf-8")
                # Verify real UTF-8 symbols preserved (no Windows-1252 mojibake!)
                self.assertIn("\u2014", content)  # em-dash
                self.assertIn("\U0001f418", content)  # elephant emoji
                self.assertIn("\U0001f41f", content)  # fish emoji
                self.assertNotIn("\u00e2\u20ac\u201d", content)  # mojibake em-dash
                self.assertNotIn("\u00f0\u0178", content)  # mojibake emoji prefix
                idx_pe = content.find("# Principal Engineer")
                idx_prep = content.find("Pre-Coding")
                idx_rev = content.find("Code Review")
                self.assertTrue(0 <= idx_pe < idx_prep < idx_rev)
                self.assertIn("\n\n---\n\n", content)

            # Case 2: Raw Windows backslash JSON-escaped plugins.json (C:\\...) -> MUST trigger guard!
            fake_home_bs = tmp / "home_backslash"
            cfg_dir = fake_home_bs / ".gemini" / "config"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "plugins.json").write_text(
                json.dumps({"entries": [{"path": str(REPO_ROOT / "plugins")}]}),
                encoding="utf-8",
            )
            ws2 = tmp / "ws2"
            ws2.mkdir()
            env2 = dict(os.environ, USERPROFILE=str(fake_home_bs), HOME=str(fake_home_bs))
            proc2 = subprocess.run(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws2)],
                capture_output=True,
                text=True,
                env=env2,
                check=False,
            )
            self.assertEqual(proc2.returncode, 0, f"init-workspace guard failed:\n{proc2.stdout}\n{proc2.stderr}")
            self.assertFalse((ws2 / ".agents" / "rules" / "AGENTS.md").exists(), "Backslash plugins.json must skip .agents/rules/AGENTS.md")

            # Case 3: With -ForceAgyFallback -> emits .agents/rules/AGENTS.md
            proc3 = subprocess.run(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws2), "-ForceAgyFallback"],
                capture_output=True,
                text=True,
                env=env2,
                check=False,
            )
            self.assertEqual(proc3.returncode, 0)
            self.assertTrue((ws2 / ".agents" / "rules" / "AGENTS.md").is_file())

            # Case 4: Installed plugin fallback branch (~/.gemini/config/plugins/principal-engineer/plugin.json) + single-tool isolation
            fake_home_plug = tmp / "home_plug"
            p_dir = fake_home_plug / ".gemini" / "config" / "plugins" / "principal-engineer"
            p_dir.mkdir(parents=True)
            (p_dir / "plugin.json").write_text('{"name":"principal-engineer"}', encoding="utf-8")
            ws3 = tmp / "ws3"
            ws3.mkdir()
            env3 = dict(os.environ, USERPROFILE=str(fake_home_plug), HOME=str(fake_home_plug))
            proc4 = subprocess.run(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "cursor", "-TargetDir", str(ws3)],
                capture_output=True,
                text=True,
                env=env3,
                check=False,
            )
            self.assertEqual(proc4.returncode, 0)
            self.assertTrue((ws3 / ".cursorrules").is_file())
            self.assertFalse((ws3 / ".agents").exists())
            proc5 = subprocess.run(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws3)],
                capture_output=True,
                text=True,
                env=env3,
                check=False,
            )
            self.assertEqual(proc5.returncode, 0)
            self.assertFalse((ws3 / ".agents" / "rules" / "AGENTS.md").exists())

    def test_init_workspace_bash_parity_args_and_windows_guard(self) -> None:
        bash_exe = _find_bash()
        if not bash_exe:
            self.skipTest("Bash not available on this platform.")

        ps_exe = shutil.which("powershell") or shutil.which("pwsh")
        sh_script = REPO_ROOT / "init-workspace.sh"
        ps_script = REPO_ROOT / "init-workspace.ps1"

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_home = tmp / "home_clean"
            fake_home.mkdir()
            ws_sh = tmp / "ws_sh"
            ws_sh.mkdir()
            env_clean = dict(os.environ, HOME=str(fake_home), USERPROFILE=str(fake_home))

            # Clean run generates exact UTF-8 BOM-less output matching init-workspace.ps1 byte-for-byte
            proc_sh = subprocess.run(
                [bash_exe, str(sh_script), "all", str(ws_sh)],
                capture_output=True,
                text=True,
                env=env_clean,
                check=False,
            )
            self.assertEqual(proc_sh.returncode, 0, f"init-workspace.sh failed:\n{proc_sh.stdout}\n{proc_sh.stderr}")
            sh_bytes = (ws_sh / ".agents" / "rules" / "AGENTS.md").read_bytes()
            sh_text = sh_bytes.decode("utf-8")
            self.assertIn("\n\n---\n\n", sh_text)
            self.assertNotIn("\n\n\n---", sh_text)
            self.assertFalse(sh_text.endswith("\n\n"))
            self.assertIn("\U0001f418", sh_text)

            if ps_exe:
                ws_ps = tmp / "ws_ps"
                ws_ps.mkdir()
                subprocess.run(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Tool", "all", "-TargetDir", str(ws_ps)],
                    capture_output=True,
                    text=True,
                    env=env_clean,
                    check=True,
                )
                ps_bytes = (ws_ps / ".agents" / "rules" / "AGENTS.md").read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(sh_bytes.replace(b"\r\n", b"\n"), ps_bytes, "Bash and PowerShell outputs must match byte-for-byte")

            # Guard with Windows backslash plugins.json -> must skip .agents/rules/AGENTS.md!
            fake_home_global = tmp / "home_global"
            cfg_dir = fake_home_global / ".gemini" / "config"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "plugins.json").write_text(
                json.dumps({"entries": [{"path": str(REPO_ROOT / "plugins")}]}),
                encoding="utf-8",
            )
            ws_guard = tmp / "ws_guard"
            ws_guard.mkdir()
            env_global = dict(os.environ, HOME=str(fake_home_global), USERPROFILE=str(fake_home_global))
            proc_guard = subprocess.run(
                [bash_exe, str(sh_script), "agy", str(ws_guard)],
                capture_output=True,
                text=True,
                env=env_global,
                check=False,
            )
            self.assertEqual(proc_guard.returncode, 0, f"Bash guard run failed:\n{proc_guard.stdout}\n{proc_guard.stderr}")
            self.assertFalse((ws_guard / ".agents" / "rules" / "AGENTS.md").exists(), "Bash guard failed to detect Windows plugins.json")

            # With --force-agy-fallback -> writes .agents/rules/AGENTS.md
            proc_force = subprocess.run(
                [bash_exe, str(sh_script), "agy", str(ws_guard), "--force-agy-fallback"],
                capture_output=True,
                text=True,
                env=env_global,
                check=False,
            )
            self.assertEqual(proc_force.returncode, 0)
            self.assertTrue((ws_guard / ".agents" / "rules" / "AGENTS.md").is_file())

            # Target directory literally named `all` with tool `cursor` must NOT hijack TOOL=all!
            dir_all = tmp / "all"
            dir_all.mkdir()
            proc_named_all = subprocess.run(
                [bash_exe, str(sh_script), "cursor", str(dir_all)],
                capture_output=True,
                text=True,
                env=env_clean,
                check=False,
            )
            self.assertEqual(proc_named_all.returncode, 0)
            self.assertTrue((dir_all / ".cursorrules").is_file())
            self.assertFalse((dir_all / ".agents").exists())

            # Invalid tool and extra positional args must exit 2
            proc_bad_tool = subprocess.run(
                [bash_exe, str(sh_script), "windsurf", str(ws_guard)],
                capture_output=True,
                text=True,
                env=env_clean,
                check=False,
            )
            self.assertEqual(proc_bad_tool.returncode, 2)

            proc_extra = subprocess.run(
                [bash_exe, str(sh_script), "claude", str(ws_guard), str(dir_all)],
                capture_output=True,
                text=True,
                env=env_clean,
                check=False,
            )
            self.assertEqual(proc_extra.returncode, 2)

            # --help exits 0
            proc_help = subprocess.run(
                [bash_exe, str(sh_script), "--help"],
                capture_output=True,
                text=True,
                env=env_clean,
                check=False,
            )
            self.assertEqual(proc_help.returncode, 0)


if __name__ == "__main__":
    unittest.main()
