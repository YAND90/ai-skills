"""Unit tests for agy_env_doctor.discovery."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _bootstrap  # noqa: F401
from agy_env_doctor.discovery import (
    _parse_loopback_ls_url,
    discover_environment,
    fetch_ls_plugins,
    find_workspace_ancestors,
)


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestDiscovery(unittest.TestCase):
    def test_workspace_walkup_handles_git_file_worktree_and_non_git(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Non-git directory should NOT walk up to filesystem root
            non_git = root / "plain" / "sub"
            non_git.mkdir(parents=True)
            anc, repo = find_workspace_ancestors(non_git)
            self.assertIsNone(repo)
            self.assertEqual(anc, [non_git.resolve()])

            # Worktree where .git is a regular FILE
            wt = root / "worktree"
            sub = wt / "a" / "b"
            sub.mkdir(parents=True)
            _write(wt / ".git", "gitdir: ../main/.git/worktrees/wt\n")
            anc_wt, repo_wt = find_workspace_ancestors(sub)
            self.assertEqual(repo_wt, wt.resolve())
            self.assertEqual(anc_wt[0], sub.resolve())
            self.assertEqual(anc_wt[-1], wt.resolve())
            self.assertEqual(len(anc_wt), 3)

    def test_full_discovery_fidelity_and_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            ws_repo = tmp / "repo"
            ws_sub = ws_repo / "pkg"
            (ws_repo / ".git").mkdir(parents=True)
            ws_sub.mkdir(parents=True)

            # Empty 0-byte global mcp_config.json (must NOT error)
            _write(cfg / "mcp_config.json", "")

            # config.json with plugin entry WITHOUT `enabled` key (must fall back to plugin.json `disabled: true`)
            _write(
                cfg / "config.json",
                json.dumps(
                    {
                        "plugins": {
                            "ship-disabled": {"installedFrom": "marketplace"},
                            "explicit-off": {"enabled": False},
                        },
                        "userSettings": {"secretToken": "do-not-read"},
                    }
                ),
            )

            # Plugin 1: disabled by plugin.json despite presence in config.json (no `enabled` bool)
            p1 = cfg / "plugins" / "ship-disabled"
            _write(p1 / "plugin.json", json.dumps({"name": "ship-disabled", "disabled": True}))
            _write(p1 / "skills" / "SKILL.md", "---\nname: direct-skill\ndescription: Direct layout.\n---\n")

            # Plugin 2: enabled by default, has .md rule (glob trigger) + Cursor .mdc (must be ignored!)
            p2 = cfg / "plugins" / "active-plug"
            _write(p2 / ".antigravity-plugin" / "plugin.json", json.dumps({"name": "active-plug"}))
            _write(p2 / "rules" / "scoped.md", "---\ntrigger: glob\nglobs: '**/*.py'\n---\nScoped rule.\n")
            _write(p2 / "rules" / "scoped.mdc", "---\nalwaysApply: false\n---\nCursor rule ignored.\n")
            _write(p2 / "agents" / "helper.md", "# Agent\n")
            (p2 / "sidecars" / "viewer").mkdir(parents=True)

            # Plugin 3: explicitly disabled in config.json
            p3 = cfg / "plugins" / "explicit-off"
            _write(p3 / "plugin.json", json.dumps({"name": "explicit-off"}))

            # Built-in skills
            _write(
                gem / "antigravity" / "builtin" / "skills" / "builtin-one" / "SKILL.md",
                "---\nname: builtin_one\ndescription: Built-in.\n---\n",
            )
            _write(
                gem / "antigravity" / "builtin" / "contrib" / "skills" / "contrib-one" / "SKILL.md",
                "---\nname: contrib-one\ndescription: Contrib.\n---\n",
            )

            # Workspace rule with local include + broken include
            _write(ws_repo / "extra.md", "Included rule details.\n")
            _write(
                ws_repo / "GEMINI.md",
                "# Root Rule\n@[extra](extra.md)\n@[missing](nope.md)\n",
            )
            # Workspace .agents/rules/*.md and plugins.json resolving relative to repo root fallback
            _write(ws_repo / ".agents" / "rules" / "local.md", "# Local always-on rule\n")
            shared_plugins = ws_repo / "shared_plugins"
            _write(shared_plugins / "team-plug" / "plugin.json", json.dumps({"name": "team-plug"}))
            _write(
                ws_sub / ".agents" / "plugins.json",
                json.dumps({"entries": [{"path": "shared_plugins"}]}),
            )

            snap = discover_environment(gemini_home=gem, workspace_path=ws_sub, offline=True)

            # Verify config.json never leaks userSettings
            self.assertNotIn("userSettings", snap.config_json_plugins)

            # Verify empty global mcp_config.json parsed cleanly
            mcp_cfgs = [c for c in snap.json_configs if c.kind == "mcp_config.json"]
            self.assertEqual(len(mcp_cfgs), 1)
            self.assertIsNone(mcp_cfgs[0].parse_error)
            self.assertTrue(mcp_cfgs[0].is_empty)

            # Verify plugin enablement resolution + alternative manifest + direct skills/SKILL.md + .mdc ignored
            by_dir = {p.dir_name: p for p in snap.plugins}
            self.assertFalse(by_dir["ship-disabled"].enabled)
            self.assertEqual(by_dir["ship-disabled"].enabled_source, "plugin.json")
            self.assertTrue(by_dir["ship-disabled"].is_marketplace)
            self.assertEqual(len(by_dir["ship-disabled"].skills), 1)
            self.assertEqual(by_dir["ship-disabled"].skills[0].name, "direct-skill")

            self.assertTrue(by_dir["active-plug"].enabled)
            self.assertEqual(len(by_dir["active-plug"].rules), 1)  # .mdc ignored!
            self.assertEqual(by_dir["active-plug"].rules[0].trigger, "glob")
            self.assertEqual(len(by_dir["active-plug"].agents), 1)
            self.assertEqual(len(by_dir["active-plug"].sidecars), 1)

            self.assertFalse(by_dir["explicit-off"].enabled)
            self.assertEqual(by_dir["explicit-off"].enabled_source, "config.json")

            # Verify workspace plugins.json fallback to repo_root found team-plug
            self.assertIn("team-plug", by_dir)

            # Verify built-in skills scanned
            self.assertEqual(len(snap.builtin_skills), 2)

            # Verify rule include expansion + broken include tracking
            root_rule = next(r for r in snap.rules if r.path.name == "GEMINI.md")
            self.assertGreater(root_rule.expanded_bytes, root_rule.raw_bytes)
            self.assertEqual(root_rule.broken_includes, ["nope.md"])

    def test_plugins_json_inherits_cycle_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            a_path = cfg / "plugins.json"
            b_path = cfg / "b.json"
            _write(a_path, json.dumps({"inherits": [{"path": "b.json"}]}))
            _write(b_path, json.dumps({"inherits": [{"path": "plugins.json"}]}))

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            cycle_findings = [f for f in snap.discovery_findings if f.check_id == "MAN-004" and "cycle" in f.title.lower()]
            self.assertEqual(len(cycle_findings), 1)

    def test_ls_rpc_rejects_non_loopback_host(self) -> None:
        url, err = _parse_loopback_ls_url("evil.example.com:5387")
        self.assertIsNone(url)
        self.assertIn("non-loopback", err or "")

        # Malformed port, userinfo, and CR/LF must be rejected cleanly
        for bad_addr in ("http://127.0.0.1:notaport", "http://user@127.0.0.1:5387", "localhost:5387\r\nX: y"):
            u_bad, e_bad = _parse_loopback_ls_url(bad_addr)
            self.assertIsNone(u_bad, f"Expected rejection for {bad_addr!r}")
            self.assertIsNotNone(e_bad)

        url_ok, err_ok = _parse_loopback_ls_url("http://127.0.0.1:5387")
        self.assertIsNone(err_ok)
        self.assertTrue(url_ok and url_ok.startswith("http://127.0.0.1:5387/"))

        url_v6, err_v6 = _parse_loopback_ls_url("http://[::1]:5387")
        self.assertIsNone(err_v6)
        self.assertTrue(url_v6 and url_v6.startswith("http://[::1]:5387/"))

        with mock.patch.dict(
            os.environ,
            {"ANTIGRAVITY_LS_ADDRESS": "https://attacker.invalid:443", "ANTIGRAVITY_CSRF_TOKEN": "secret-token"},
        ):
            with mock.patch("urllib.request.build_opener") as mock_opener:
                plugins, status, _ = fetch_ls_plugins(workspace_path=None, global_only=True)
                self.assertIsNone(plugins)
                self.assertEqual(status, "rejected")
                mock_opener.assert_not_called()

    def test_ls_rpc_happy_path_and_no_redirect_and_http_exception(self) -> None:
        import http.client

        class _FakeResp:
            def __init__(self, data: bytes) -> None:
                self._data = data

            def read(self, n: int = -1) -> bytes:
                return self._data[:n] if n >= 0 else self._data

            def __enter__(self) -> _FakeResp:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        payload = json.dumps(
            {
                "plugins": [
                    {
                        "name": "demo",
                        "path": "file:///c:/plugins/demo",
                        "disabled": False,
                        "isGlobal": True,
                        "skills": [{"name": "s1", "content": "huge"}],
                        "agents": [{"agent": {"name": "a1"}}],
                    }
                ]
            }
        ).encode("utf-8")

        fake_opener = mock.MagicMock()
        fake_opener.open.return_value = _FakeResp(payload)
        with mock.patch.dict(
            os.environ,
            {"ANTIGRAVITY_LS_ADDRESS": "localhost:5387", "ANTIGRAVITY_CSRF_TOKEN": "tok"},
        ), mock.patch("urllib.request.build_opener", return_value=fake_opener) as mock_build:
            plugins, status, _ = fetch_ls_plugins(workspace_path=None, global_only=True)
            self.assertEqual(status, "ok")
            self.assertIsNotNone(plugins)
            assert plugins is not None
            self.assertEqual(len(plugins), 1)
            self.assertEqual(plugins[0].dir_name, "demo")
            self.assertEqual(plugins[0].agents_count, 1)
            # Verify both ProxyHandler and _NoRedirectHandler were installed on opener
            handlers = mock_build.call_args.args
            self.assertEqual(len(handlers), 2)

        # HTTPException (e.g. RemoteDisconnected) degrades cleanly to unavailable
        fake_opener.open.side_effect = http.client.RemoteDisconnected("closed")
        with mock.patch.dict(
            os.environ,
            {"ANTIGRAVITY_LS_ADDRESS": "localhost:5387", "ANTIGRAVITY_CSRF_TOKEN": "tok"},
        ), mock.patch("urllib.request.build_opener", return_value=fake_opener):
            plugins2, status2, _ = fetch_ls_plugins(workspace_path=None, global_only=True)
            self.assertIsNone(plugins2)
            self.assertEqual(status2, "unavailable")

    def test_nested_include_only_intersects_and_code_blocks_not_treated_as_rule_includes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            gem = tmp / ".gemini"
            cfg = gem / "config"
            shared = tmp / "shared"
            _write(shared / "plugs" / "alpha" / "plugin.json", json.dumps({"name": "alpha"}))
            _write(shared / "plugs" / "beta" / "plugin.json", json.dumps({"name": "beta"}))
            _write(
                shared / "base.json",
                json.dumps({"entries": [{"path": "plugs", "include_only": ["^alpha$", "^beta$"]}]}),
            )
            _write(
                cfg / "plugins.json",
                json.dumps({"inherits": [{"path": str(shared / "base.json"), "include_only": ["^alpha$"]}]}),
            )

            # Rule with @[label](path) inside inline backticks and fenced code block -> must NOT be broken include!
            _write(
                cfg / "GEMINI.md",
                "# Docs\nDo not use `@[label](fake.md)`.\n```md\n@[fence](also-fake.md)\n```\n",
            )

            snap = discover_environment(gemini_home=gem, global_only=True, offline=True)
            dirs = [p.dir_name for p in snap.plugins]
            self.assertEqual(dirs, ["alpha"])  # beta excluded by parent include_only intersection!
            rule = snap.rules[0]
            self.assertEqual(rule.broken_includes, [])


if __name__ == "__main__":
    unittest.main()
