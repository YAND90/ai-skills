"""Regression tests for workflow plugins, contracts, and init-workspace scripts."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from agy_env_doctor.checks.duplicates import run_duplicate_checks
from agy_env_doctor.checks.manifests import OFFICIAL_PLUGIN_FIELDS
from agy_env_doctor.discovery import discover_environment
from agy_env_doctor.frontmatter import parse_frontmatter
from agy_env_doctor.models import AuditConfig

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGINS_ROOT = REPO_ROOT / "plugins"
DOCTOR_SCRIPT = (
    PLUGINS_ROOT
    / "antigravity-env-doctor"
    / "skills"
    / "antigravity-env-doctor"
    / "scripts"
    / "agy_doctor.py"
)
PE_PLUGIN_DIR = PLUGINS_ROOT / "principal-engineer"
_INVOKE_SUBAGENT_RE = re.compile(r"invoke_subagent\(\s*(\{.*?\})\s*\)", re.DOTALL)


def _find_bash() -> str | None:
    on_path = shutil.which("bash")
    if on_path:
        return on_path
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if git_bash.is_file():
        return str(git_bash)
    return None


def _run_cmd(
    cmd: list[str],
    *,
    env: dict[str, str] | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=check,
    )


def _extract_invoke_subagent_calls(markdown_text: str) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []
    for match in _INVOKE_SUBAGENT_RE.finditer(markdown_text):
        parsed = json.loads(match.group(1))
        assert isinstance(parsed, dict)
        calls.append(parsed)
    return calls


class TestPrincipalEngineerPlugin(unittest.TestCase):
    def test_budget_caps_and_agent_exact_least_privilege_allowlist(self) -> None:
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
                json.dumps({"entries": [{"path": str(PLUGINS_ROOT)}]}),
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
            # Case 1: Clean HOME -> -Tool all writes .cursorrules (with prep fallback), CLAUDE.md & .agents/rules/AGENTS.md (EGM bundle), never root AGENTS.md or .clauderules
            fake_home_clean = tmp / "home_clean"
            fake_home_clean.mkdir()
            ws1 = tmp / "ws1"
            ws1.mkdir()
            env1 = dict(os.environ, USERPROFILE=str(fake_home_clean), HOME=str(fake_home_clean))
            proc1 = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "all", "-TargetDir", str(ws1)],
                env=env1,
            )
            self.assertEqual(proc1.returncode, 0, f"init-workspace failed:\n{proc1.stdout}\n{proc1.stderr}")
            self.assertIn("antigravity-plugins-official/plugin/egm", proc1.stdout)
            self.assertIn("claude plugin install egm@egm", proc1.stdout)
            self.assertFalse((ws1 / "AGENTS.md").exists(), "-Tool all must not create root AGENTS.md alongside .agents/rules/AGENTS.md")
            self.assertFalse((ws1 / ".clauderules").exists(), "Deprecated .clauderules must not be created")

            for rel in (".cursorrules", "CLAUDE.md", ".agents/rules/AGENTS.md"):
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
                idx_rev = content.find("Code Review")
                self.assertIn("\n\n---\n\n", content)
                if rel == ".cursorrules":
                    idx_prep = content.find("Pre-Coding")
                    self.assertTrue(0 <= idx_pe < idx_prep < idx_rev)
                else:
                    self.assertNotIn("Pre-Coding", content, f"{rel} should rely on EGM instead of universal/pre-coding-prep.md")
                    self.assertTrue(0 <= idx_pe < idx_rev)

            # Case 1b: Explicit -Tool codex -> writes root AGENTS.md (EGM bundle) only
            ws_codex = tmp / "ws_codex"
            ws_codex.mkdir()
            proc_codex = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "codex", "-TargetDir", str(ws_codex)],
                env=env1,
            )
            self.assertEqual(proc_codex.returncode, 0, f"init-workspace codex failed:\n{proc_codex.stdout}\n{proc_codex.stderr}")
            self.assertIn("codex plugin add egm@egm", proc_codex.stdout)
            codex_file = ws_codex / "AGENTS.md"
            self.assertTrue(codex_file.is_file())
            codex_bytes = codex_file.read_bytes()
            self.assertFalse(codex_bytes.startswith(b"\xef\xbb\xbf"))
            codex_text = codex_bytes.decode("utf-8")
            self.assertNotIn("Pre-Coding", codex_text)
            self.assertTrue(0 <= codex_text.find("# Principal Engineer") < codex_text.find("Code Review"))
            self.assertFalse((ws_codex / ".cursorrules").exists())
            self.assertFalse((ws_codex / "CLAUDE.md").exists())
            self.assertFalse((ws_codex / ".clauderules").exists())
            self.assertFalse((ws_codex / ".agents").exists())

            # Case 2: Raw Windows backslash JSON-escaped plugins.json (C:\\...) -> MUST trigger guard!
            fake_home_bs = tmp / "home_backslash"
            cfg_dir = fake_home_bs / ".gemini" / "config"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "plugins.json").write_text(
                json.dumps({"entries": [{"path": str(PLUGINS_ROOT)}]}),
                encoding="utf-8",
            )
            ws2 = tmp / "ws2"
            ws2.mkdir()
            env2 = dict(os.environ, USERPROFILE=str(fake_home_bs), HOME=str(fake_home_bs))
            proc2 = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws2)],
                env=env2,
            )
            self.assertEqual(proc2.returncode, 0, f"init-workspace guard failed:\n{proc2.stdout}\n{proc2.stderr}")
            self.assertFalse((ws2 / ".agents" / "rules" / "AGENTS.md").exists(), "Backslash plugins.json must skip .agents/rules/AGENTS.md")

            # Case 3: With -ForceAgyFallback -> emits .agents/rules/AGENTS.md
            proc3 = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws2), "-ForceAgyFallback"],
                env=env2,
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
            proc4 = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "cursor", "-TargetDir", str(ws3)],
                env=env3,
            )
            self.assertEqual(proc4.returncode, 0)
            self.assertTrue((ws3 / ".cursorrules").is_file())
            self.assertFalse((ws3 / ".agents").exists())
            proc5 = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws3)],
                env=env3,
            )
            self.assertEqual(proc5.returncode, 0)
            self.assertFalse((ws3 / ".agents" / "rules" / "AGENTS.md").exists())
            self.assertIn("antigravity-plugins-official/plugin/egm", proc5.stdout)

            # Case 5: Numeric Marketplace directory (`-1870732469773246571`) with disabled vs enabled EGM state
            egm_num = fake_home_plug / ".gemini" / "config" / "plugins" / "-1870732469773246571"
            egm_num.mkdir(parents=True)
            (egm_num / "plugin.json").write_text('{"name":"egm"}', encoding="utf-8")
            (fake_home_plug / ".gemini" / "config" / "config.json").write_text(
                json.dumps({"plugins": {"-1870732469773246571": {"enabled": False}}}),
                encoding="utf-8",
            )
            proc5b = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws3)],
                env=env3,
            )
            self.assertEqual(proc5b.returncode, 0)
            self.assertIn("installed (-1870732469773246571) but disabled", proc5b.stdout)
            self.assertIn("customization://-1870732469773246571", proc5b.stdout)

            (fake_home_plug / ".gemini" / "config" / "config.json").write_text(
                json.dumps({"plugins": {"-1870732469773246571": {"enabled": True}}}),
                encoding="utf-8",
            )
            proc6 = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws3)],
                env=env3,
            )
            self.assertEqual(proc6.returncode, 0)
            self.assertNotIn("not detected", proc6.stdout)
            self.assertNotIn("but disabled", proc6.stdout)

            # Case 6: Directory named `-weird` and `all` + cross-tool root AGENTS.md / .agents collision warnings
            ws_weird_ps = tmp / "-weird-ps"
            ws_weird_ps.mkdir()
            proc_weird_ps = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "codex", "-TargetDir", str(ws_weird_ps)],
                env=env1,
            )
            self.assertEqual(proc_weird_ps.returncode, 0)
            self.assertTrue((ws_weird_ps / "AGENTS.md").is_file())
            proc_agy_collide = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "agy", "-TargetDir", str(ws_weird_ps)],
                env=env1,
            )
            self.assertEqual(proc_agy_collide.returncode, 0)
            self.assertIn("Root AGENTS.md already exists", proc_agy_collide.stdout)

            proc_codex_collide = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "codex", "-TargetDir", str(ws1)],
                env=env1,
            )
            self.assertEqual(proc_codex_collide.returncode, 0)
            self.assertIn("Antigravity workspace rules already exist", proc_codex_collide.stdout)

            ws_named_all = tmp / "all"
            ws_named_all.mkdir(exist_ok=True)
            proc_ps_all_dir = _run_cmd(
                [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Tool", "cursor", "-TargetDir", str(ws_named_all)],
                env=env1,
            )
            self.assertEqual(proc_ps_all_dir.returncode, 0)
            self.assertTrue((ws_named_all / ".cursorrules").is_file())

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
            proc_sh = _run_cmd([bash_exe, str(sh_script), "all", str(ws_sh)], env=env_clean)
            self.assertEqual(proc_sh.returncode, 0, f"init-workspace.sh failed:\n{proc_sh.stdout}\n{proc_sh.stderr}")
            self.assertIn("antigravity-plugins-official/plugin/egm", proc_sh.stdout)
            self.assertIn("claude plugin install egm@egm", proc_sh.stdout)
            self.assertFalse((ws_sh / "AGENTS.md").exists())
            self.assertFalse((ws_sh / ".clauderules").exists())
            self.assertTrue((ws_sh / "CLAUDE.md").is_file())

            sh_bytes = (ws_sh / ".agents" / "rules" / "AGENTS.md").read_bytes()
            sh_text = sh_bytes.decode("utf-8")
            self.assertIn("\n\n---\n\n", sh_text)
            self.assertNotIn("\n\n\n---", sh_text)
            self.assertFalse(sh_text.endswith("\n\n"))
            self.assertIn("\U0001f418", sh_text)
            self.assertNotIn("Pre-Coding", sh_text)
            self.assertNotIn("Pre-Coding", (ws_sh / "CLAUDE.md").read_text(encoding="utf-8"))
            self.assertIn("Pre-Coding", (ws_sh / ".cursorrules").read_text(encoding="utf-8"))

            ws_claude_sh = tmp / "ws_claude_sh"
            ws_claude_sh.mkdir()
            proc_claude_sh = _run_cmd([bash_exe, str(sh_script), "claude", str(ws_claude_sh)], env=env_clean)
            self.assertEqual(proc_claude_sh.returncode, 0)
            self.assertTrue((ws_claude_sh / "CLAUDE.md").is_file())
            self.assertFalse((ws_claude_sh / ".clauderules").exists())
            self.assertFalse((ws_claude_sh / ".cursorrules").exists())
            self.assertFalse((ws_claude_sh / "AGENTS.md").exists())
            self.assertFalse((ws_claude_sh / ".agents").exists())

            ws_codex_sh = tmp / "ws_codex_sh"
            ws_codex_sh.mkdir()
            proc_codex_sh = _run_cmd([bash_exe, str(sh_script), "codex", str(ws_codex_sh)], env=env_clean)
            self.assertEqual(proc_codex_sh.returncode, 0, f"init-workspace.sh codex failed:\n{proc_codex_sh.stdout}\n{proc_codex_sh.stderr}")
            self.assertIn("codex plugin add egm@egm", proc_codex_sh.stdout)
            self.assertTrue((ws_codex_sh / "AGENTS.md").is_file())

            if ps_exe:
                ws_ps = tmp / "ws_ps"
                ws_ps.mkdir()
                _run_cmd(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Tool", "all", "-TargetDir", str(ws_ps)],
                    env=env_clean,
                    check=True,
                )
                for rel in (".cursorrules", "CLAUDE.md", ".agents/rules/AGENTS.md"):
                    sh_out = (ws_sh / rel).read_bytes().replace(b"\r\n", b"\n")
                    ps_out = (ws_ps / rel).read_bytes().replace(b"\r\n", b"\n")
                    self.assertEqual(sh_out, ps_out, f"Bash and PowerShell {rel} outputs must match byte-for-byte")
                self.assertFalse((ws_sh / ".clauderules").exists(), "Bash all must not emit deprecated .clauderules")

                ws_codex_ps = tmp / "ws_codex_ps"
                ws_codex_ps.mkdir()
                _run_cmd(
                    [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Tool", "codex", "-TargetDir", str(ws_codex_ps)],
                    env=env_clean,
                    check=True,
                )
                self.assertEqual(
                    (ws_codex_sh / "AGENTS.md").read_bytes().replace(b"\r\n", b"\n"),
                    (ws_codex_ps / "AGENTS.md").read_bytes().replace(b"\r\n", b"\n"),
                    "Bash and PowerShell codex AGENTS.md outputs must match byte-for-byte",
                )

                # Isolated single-tool parity for `claude` and `agy`
                for isolated_tool, out_rel in (("claude", "CLAUDE.md"), ("agy", ".agents/rules/AGENTS.md")):
                    iso_sh = tmp / f"iso_{isolated_tool}_sh"
                    iso_ps = tmp / f"iso_{isolated_tool}_ps"
                    iso_sh.mkdir()
                    iso_ps.mkdir()
                    _run_cmd([bash_exe, str(sh_script), isolated_tool, str(iso_sh)], env=env_clean, check=True)
                    _run_cmd(
                        [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Tool", isolated_tool, "-TargetDir", str(iso_ps)],
                        env=env_clean,
                        check=True,
                    )
                    self.assertEqual(
                        (iso_sh / out_rel).read_bytes().replace(b"\r\n", b"\n"),
                        (iso_ps / out_rel).read_bytes().replace(b"\r\n", b"\n"),
                        f"Isolated `{isolated_tool}` parity mismatch on {out_rel}",
                    )

            # Guard with Windows backslash plugins.json -> must skip .agents/rules/AGENTS.md!
            fake_home_global = tmp / "home_global"
            cfg_dir = fake_home_global / ".gemini" / "config"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "plugins.json").write_text(
                json.dumps({"entries": [{"path": str(PLUGINS_ROOT)}]}),
                encoding="utf-8",
            )
            ws_guard = tmp / "ws_guard"
            ws_guard.mkdir()
            env_global = dict(os.environ, HOME=str(fake_home_global), USERPROFILE=str(fake_home_global))
            proc_guard = _run_cmd([bash_exe, str(sh_script), "agy", str(ws_guard)], env=env_global)
            self.assertEqual(proc_guard.returncode, 0, f"Bash guard run failed:\n{proc_guard.stdout}\n{proc_guard.stderr}")
            self.assertFalse((ws_guard / ".agents" / "rules" / "AGENTS.md").exists(), "Bash guard failed to detect Windows plugins.json")

            # With --force-agy-fallback -> writes .agents/rules/AGENTS.md
            proc_force = _run_cmd([bash_exe, str(sh_script), "agy", str(ws_guard), "--force-agy-fallback"], env=env_global)
            self.assertEqual(proc_force.returncode, 0)
            self.assertTrue((ws_guard / ".agents" / "rules" / "AGENTS.md").is_file())

            # Target directory literally named `all` with tool `cursor` must NOT hijack TOOL=all!
            dir_all = tmp / "all"
            dir_all.mkdir()
            proc_named_all = _run_cmd([bash_exe, str(sh_script), "cursor", str(dir_all)], env=env_clean)
            self.assertEqual(proc_named_all.returncode, 0)
            self.assertTrue((dir_all / ".cursorrules").is_file())
            self.assertFalse((dir_all / ".agents").exists())

            # Invalid tool and extra positional args must exit 2
            proc_bad_tool = _run_cmd([bash_exe, str(sh_script), "windsurf", str(ws_guard)], env=env_clean)
            self.assertEqual(proc_bad_tool.returncode, 2)

            proc_extra = _run_cmd([bash_exe, str(sh_script), "claude", str(ws_guard), str(dir_all)], env=env_clean)
            self.assertEqual(proc_extra.returncode, 2)

            # --help exits 0
            proc_help = _run_cmd([bash_exe, str(sh_script), "--help"], env=env_clean)
            self.assertEqual(proc_help.returncode, 0)

            # With installed numeric Marketplace folder + disabled vs enabled state
            egm_sh_num = fake_home / ".gemini" / "config" / "plugins" / "-1870732469773246571"
            egm_sh_num.mkdir(parents=True)
            (egm_sh_num / "plugin.json").write_text('{"name":"egm","disabled":true}', encoding="utf-8")
            proc_egm_disabled = _run_cmd([bash_exe, str(sh_script), "agy", str(ws_guard)], env=env_clean)
            self.assertEqual(proc_egm_disabled.returncode, 0)
            self.assertIn("installed (-1870732469773246571) but disabled", proc_egm_disabled.stdout)

            (egm_sh_num / "plugin.json").write_text('{"name":"egm"}', encoding="utf-8")
            proc_with_egm = _run_cmd([bash_exe, str(sh_script), "agy", str(ws_guard)], env=env_clean)
            self.assertEqual(proc_with_egm.returncode, 0)
            self.assertNotIn("not detected", proc_with_egm.stdout)
            self.assertNotIn("but disabled", proc_with_egm.stdout)

            # Edge cases: `-- -weird` dir and CDPATH hijacking defense
            cdpath_root = tmp / "cdpath_root"
            (cdpath_root / "rel_target").mkdir(parents=True)
            cwd_target = tmp / "cwd_work" / "rel_target"
            cwd_target.mkdir(parents=True)
            env_cdpath = dict(env_clean, CDPATH=str(cdpath_root))
            proc_cdpath = subprocess.run(
                [bash_exe, str(sh_script), "cursor", "rel_target"],
                cwd=str(tmp / "cwd_work"),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env_cdpath,
                check=False,
            )
            self.assertEqual(proc_cdpath.returncode, 0)
            self.assertTrue((cwd_target / ".cursorrules").is_file(), "CDPATH hijacked relative target_dir")
            self.assertFalse((cdpath_root / "rel_target" / ".cursorrules").exists())

            weird_sh = tmp / "-weird-sh"
            weird_sh.mkdir()
            proc_weird_sh = subprocess.run(
                [bash_exe, str(sh_script), "cursor", "--", "-weird-sh"],
                cwd=str(tmp),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env_clean,
                check=False,
            )
            self.assertEqual(proc_weird_sh.returncode, 0)
            self.assertTrue((weird_sh / ".cursorrules").is_file())

            # Cross-tool warning parity in Bash
            proc_sh_collide = _run_cmd([bash_exe, str(sh_script), "codex", str(ws_sh)], env=env_clean)
            self.assertEqual(proc_sh_collide.returncode, 0)
            self.assertIn("Antigravity workspace rules already exist", proc_sh_collide.stdout)


class TestWorkflowPluginsContracts(unittest.TestCase):
    EXPECTED_PLUGINS = {
        "antigravity-env-doctor",
        "code-review-protocol",
        "portable-memory",
        "principal-engineer",
    }
    CHARTER_PLUGINS = ("principal-engineer", "code-review-protocol")

    def test_all_discovered_plugins_validate_and_have_strict_manifests(self) -> None:
        self.assertFalse((PLUGINS_ROOT / "pre-coding-prep").exists(), "plugins/pre-coding-prep should be retired in favor of EGM")
        discovered_dirs = sorted(p for p in PLUGINS_ROOT.iterdir() if p.is_dir())
        self.assertEqual({p.name for p in discovered_dirs}, self.EXPECTED_PLUGINS)

        for plugin_dir in discovered_dirs:
            proc = _run_cmd(
                [
                    sys.executable,
                    str(DOCTOR_SCRIPT),
                    "validate",
                    str(plugin_dir),
                    "--format",
                    "json",
                    "--fail-on",
                    "warning",
                ]
            )
            self.assertEqual(proc.returncode, 0, f"Validation failed for {plugin_dir.name}:\n{proc.stdout}\n{proc.stderr}")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["summary"]["totalFindings"], 0, f"Findings in {plugin_dir.name}: {payload}")

            manifest_path = plugin_dir / "plugin.json"
            raw = manifest_path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{manifest_path} must not have UTF-8 BOM")
            manifest = json.loads(raw.decode("utf-8"))
            self.assertEqual(manifest.get("name"), plugin_dir.name)
            self.assertRegex(str(manifest.get("version", "")), r"^\d+\.\d+\.\d+$")
            if plugin_dir.name in self.CHARTER_PLUGINS:
                self.assertEqual(manifest.get("version"), "1.1.0")
            self.assertTrue(str(manifest.get("description", "")).strip(), f"Empty description in {manifest_path}")
            self.assertTrue(set(manifest.keys()).issubset(OFFICIAL_PLUGIN_FIELDS), f"Unexpected fields in {manifest_path}")
            author = manifest.get("author") or {}
            repo = manifest.get("repository") or {}
            self.assertTrue(str(author.get("name", "")).strip())
            self.assertTrue(str(repo.get("url", "")).strip())
            if "suggestedPrompts" in manifest:
                self.assertLessEqual(len(manifest["suggestedPrompts"]), 3)

    def test_all_rules_and_markdown_files_bomless_and_within_caps(self) -> None:
        bomless_files = (
            list(PLUGINS_ROOT.rglob("*.md"))
            + list((REPO_ROOT / "universal").glob("*.md"))
            + [REPO_ROOT / "README.md", REPO_ROOT / "init-workspace.ps1", REPO_ROOT / "init-workspace.sh"]
        )
        for path in bomless_files:
            raw = path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{path} must not have UTF-8 BOM")

        for plugin_name in self.CHARTER_PLUGINS:
            rule_path = PLUGINS_ROOT / plugin_name / "rules" / "AGENTS.md"
            raw = rule_path.read_bytes()
            self.assertLessEqual(len(raw), 3_500, f"{plugin_name} rules/AGENTS.md exceeded 3500 bytes: {len(raw)}")
            fm = parse_frontmatter(raw.decode("utf-8"))
            self.assertFalse(fm.has_frontmatter, f"{plugin_name} rules/AGENTS.md must be plain Markdown without frontmatter")

    def test_all_discovered_skills_valid_and_charter_skills_within_220_bytes(self) -> None:
        skill_paths = sorted(PLUGINS_ROOT.glob("*/skills/*/SKILL.md"))
        self.assertGreaterEqual(len(skill_paths), 5)

        for skill_path in skill_paths:
            plugin_name = skill_path.parents[2].name
            skill_dir_name = skill_path.parent.name
            text = skill_path.read_text(encoding="utf-8")
            fm = parse_frontmatter(text)
            self.assertIsNone(fm.error, f"Frontmatter error in {skill_path}: {fm.error}")
            self.assertEqual(fm.data.get("name"), skill_dir_name)
            desc = str(fm.data.get("description", "")).strip()
            self.assertGreater(len(desc), 0, f"Empty skill description in {skill_path}")
            if plugin_name in self.CHARTER_PLUGINS:
                desc_bytes = len(desc.encode("utf-8"))
                self.assertLessEqual(desc_bytes, 220, f"{skill_path} description exceeded 220 bytes: {desc_bytes}")

        # Verify principal-engineer skill set, substance, and notices
        pe_skill_dirs = sorted(p.name for p in (PE_PLUGIN_DIR / "skills").iterdir() if p.is_dir())
        self.assertEqual(
            pe_skill_dirs,
            ["systematic-debugging", "test-driven-development", "verification-before-completion"],
        )

        tdd_text = (PE_PLUGIN_DIR / "skills" / "test-driven-development" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("obra/superpowers", tdd_text)
        self.assertIn("RED", tdd_text)
        self.assertIn("GREEN", tdd_text)
        self.assertIn("REFACTOR", tdd_text)
        self.assertIn("Explicit Practical Exceptions", tdd_text)

        dbg_text = (PE_PLUGIN_DIR / "skills" / "systematic-debugging" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("obra/superpowers", dbg_text)
        for phase in ("Phase 1", "Phase 2", "Phase 3", "Phase 4"):
            self.assertIn(phase, dbg_text)
        self.assertIn("3-Fix Circuit Breaker", dbg_text)
        self.assertIn("test-driven-development", dbg_text)
        self.assertIn("verification-before-completion", dbg_text)

        rules_text = (PE_PLUGIN_DIR / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        for skill_dir_name in pe_skill_dirs:
            self.assertIn(skill_dir_name, rules_text)
        for marker in (
            "Primary Coding Agent Only",
            "ignore when acting as any subagent",
            "Tier 1",
            "Tier 2",
            "Tier 3",
            "egm-*",
            "invoke_subagent",
            '<plugin-card catalog-id="antigravity-plugins-official/plugin/egm"></plugin-card>',
            "/egm:egm-brainstorm",
            "/egm:egm-draft",
            "/egm:egm-review",
            "/egm:egm-resolve",
            "NO COMPLETION",
            "IDENTIFY",
            "RUN",
            "READ",
            "VERIFY",
            "CLAIM",
            "principal-architect",
        ):
            self.assertIn(marker, rules_text, f"Missing {marker} in principal-engineer rules/AGENTS.md")
        self.assertIn("require user slash commands", rules_text.lower())

        notices_text = (PE_PLUGIN_DIR / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        for skill_dir_name in pe_skill_dirs:
            self.assertIn(f"skills/{skill_dir_name}/SKILL.md", notices_text)

    def test_code_review_protocol_cadence_read_only_and_flat_schema(self) -> None:
        rev_dir = PLUGINS_ROOT / "code-review-protocol"
        rules_text = (rev_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        skill_text = (rev_dir / "skills" / "code-review-protocol" / "SKILL.md").read_text(encoding="utf-8")

        for doc_name, text in (("rules/AGENTS.md", rules_text), ("SKILL.md", skill_text)):
            self.assertIn("principal-architect", text, f"Missing principal-architect in {doc_name}")
            self.assertIn("read-only", text.lower(), f"Missing read-only guidance in {doc_name}")
            self.assertIn("per-milestone", text.lower(), f"Missing per-milestone cadence in {doc_name}")
            self.assertIn("spec compliance", text.lower(), f"Missing spec compliance in {doc_name}")
            self.assertIn("workspace: inherit", text.replace('"', "").lower(), f"Missing Workspace: inherit in {doc_name}")
            self.assertIn("fail without the fix", text.lower(), f"Missing regression test rigor in {doc_name}")
            self.assertIn("iron law", text.lower(), f"Missing Iron-Law re-verification in {doc_name}")
            self.assertIn("pure doc", text.lower(), f"Missing pure-doc skip scope in {doc_name}")
            self.assertIn("EGM spec", text, f"Missing EGM spec alignment in {doc_name}")

        self.assertIn("/egm:egm-drift-report", skill_text)

        self.assertIn("alongside `self`", skill_text)
        self.assertNotIn('"subagents"', skill_text.lower())
        calls = _extract_invoke_subagent_calls(skill_text)
        self.assertEqual(len(calls), 2, "Expected self + principal-architect invoke_subagent examples")
        types = {c["TypeName"] for c in calls}
        self.assertEqual(types, {"self", "principal-architect"})
        for call in calls:
            self.assertEqual(set(call.keys()), {"TypeName", "Role", "Prompt"})
        self_call = next(c for c in calls if c["TypeName"] == "self")
        self.assertIn("do not edit files", str(self_call["Prompt"]).lower())

    def test_universal_prompts_stay_in_sync_with_plugin_contracts(self) -> None:
        univ_dir = REPO_ROOT / "universal"
        pe_univ = (univ_dir / "principal-engineer.md").read_text(encoding="utf-8")
        self.assertIn("Objective Task-Sizing Router", pe_univ)
        for marker in (
            "Tier 1",
            "Tier 2",
            "Tier 3",
            "EGM",
            "/egm:egm-brainstorm",
            "/egm:egm-draft",
            "/egm:egm-review",
            "/egm:egm-resolve",
        ):
            self.assertIn(marker, pe_univ)
        self.assertIn("Red-Green-Refactor TDD", pe_univ)
        self.assertIn("Systematic Root-Cause Debugging", pe_univ)

        prep_univ = (univ_dir / "pre-coding-prep.md").read_text(encoding="utf-8")
        self.assertIn("Fallback for Non-EGM Tools", prep_univ)
        self.assertIn("Cursor", prep_univ)
        for marker in ("Tier 1", "Tier 2", "Tier 3", "ADDED", "MODIFIED", "REMOVED", "archive"):
            self.assertIn(marker, prep_univ)
        self.assertIn("TDD/debugging and code review", prep_univ)

        rev_univ = (univ_dir / "code-review.md").read_text(encoding="utf-8")
        self.assertIn("EGM spec", rev_univ)
        for marker in ("per-milestone", "spec compliance", "fail without the fix", "re-run the full verification"):
            self.assertIn(marker, rev_univ.lower())


if __name__ == "__main__":
    unittest.main()
