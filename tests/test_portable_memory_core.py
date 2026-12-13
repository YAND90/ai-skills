"""Core unit tests for portable-memory _hotpath, store, and extractor agent contract."""

from __future__ import annotations

import ast
import datetime
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _bootstrap  # noqa: F401
from agy_env_doctor.frontmatter import parse_frontmatter
from portable_memory import SCHEMA_VERSION, SCANNER_VERSION, _hotpath, store


def _rmtree_readonly(path: Path) -> None:
    import shutil
    import stat

    def _onexc(func, target, exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if path.exists():
        shutil.rmtree(path, onexc=_onexc)


class TestHotpathContract(unittest.TestCase):
    def test_hotpath_imports_strictly_minimal_stdlib(self) -> None:
        hotpath_file = Path(_hotpath.__file__)
        tree = ast.parse(hotpath_file.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported, {"__future__", "hashlib", "json", "os", "sys", "time"})
        self.assertEqual(SCHEMA_VERSION, 1)
        self.assertRegex(SCANNER_VERSION, r"^\d+\.\d+\.\d+$")

    def test_utc_iso_roundtrip_matches_stdlib_datetime(self) -> None:
        samples = [
            "1970-01-01T00:00:00Z",
            "2026-02-28T23:59:59Z",
            "2024-02-29T12:34:56.789Z",
            "2026-12-12T03:02:10+00:00",
        ]
        for raw in samples:
            expected = datetime.datetime.fromisoformat(raw).timestamp()
            parsed = _hotpath.parse_utc_iso(raw)
            self.assertIsNotNone(parsed, raw)
            self.assertAlmostEqual(parsed, expected, places=3)
        self.assertIsNone(_hotpath.parse_utc_iso("not-a-timestamp"))
        self.assertRegex(_hotpath.format_utc_iso(0.0), r"^1970-01-01T00:00:00Z$")

    def test_config_resolution_and_budget_clamping_vs_strict_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            custom_cfg = Path(td) / "sub" / "custom-config.json"
            with mock.patch.dict(os.environ, {"PORTABLE_MEMORY_CONFIG": str(custom_cfg)}):
                cfg_path, state_parent = _hotpath.resolve_config_path()
                self.assertEqual(Path(cfg_path), custom_cfg.resolve())
                self.assertEqual(Path(state_parent), custom_cfg.resolve().parent)

        self.assertEqual(_hotpath.clamp_inject_budgets({}), (4096, 6144))
        self.assertEqual(
            _hotpath.clamp_inject_budgets({"injectGlobalBytes": True, "injectProjectBytes": 6144}),
            (4096, 6144),
        )
        self.assertEqual(
            _hotpath.clamp_inject_budgets({"injectGlobalBytes": 200, "injectProjectBytes": 200}),
            (1024, 7168),
        )
        self.assertEqual(
            _hotpath.clamp_inject_budgets({"injectGlobalBytes": 9000, "injectProjectBytes": 9000}),
            (9000, 3288),
        )

        ok, err = _hotpath.validate_inject_budgets_strict(4096, 6144)
        self.assertTrue(ok)
        self.assertIsNone(err)
        for bad_g, bad_p in ((512, 8000), (4096, 2000), (8192, 8192), (True, 8192)):
            ok, err = _hotpath.validate_inject_budgets_strict(bad_g, bad_p)
            self.assertFalse(ok)
            self.assertIsNotNone(err)

    def test_path_canonicalization_and_rootless_cwd_predicate(self) -> None:
        if os.name == "nt":
            c1 = _hotpath.canonicalize_path(r"\\?\C:\Users\Example\Repo\\")
            c2 = _hotpath.canonicalize_path("c:/users/example/repo")
            self.assertEqual(c1, c2)
            self.assertFalse(c1.startswith("\\\\?\\"))

        self.assertTrue(_hotpath.is_rootless_cwd(""))
        self.assertTrue(_hotpath.is_rootless_cwd(None))
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does-not-exist"
            self.assertTrue(_hotpath.is_rootless_cwd(str(missing)))
            home_dir = Path(td) / "home_dir"
            home_dir.mkdir()
            work_dir = home_dir / "finances"
            work_dir.mkdir()
            with mock.patch.dict(os.environ, {"HOME": str(home_dir), "USERPROFILE": str(home_dir)}):
                self.assertTrue(_hotpath.is_rootless_cwd(str(home_dir)))
                self.assertFalse(_hotpath.is_rootless_cwd(str(work_dir)))
        root_probe = "C:/" if os.name == "nt" else "/"
        self.assertTrue(_hotpath.is_rootless_cwd(root_probe))

    def test_stateless_git_remote_parsing_worktree_and_host_bindings(self) -> None:
        rk, pid = _hotpath.parse_git_remote_url("https://token@github.com:443/Acme/Api.git")
        self.assertEqual(rk, "github.com/acme/api")
        expected_hash = hashlib.sha256(b"github.com/acme/api").hexdigest()[:6]
        self.assertEqual(pid, f"acme-api-{expected_hash}")

        rk_ssh, pid_ssh = _hotpath.parse_git_remote_url("git@gitlab.com:Group/SubGroup/Repo.git")
        self.assertEqual(rk_ssh, "gitlab.com/group/subgroup/repo")
        self.assertTrue(pid_ssh.startswith("subgroup-repo-"))

        rk_nonascii, pid_nonascii = _hotpath.parse_git_remote_url("ssh://git@host.local:2222/!!!/con.git")
        self.assertEqual(rk_nonascii, "host.local/!!!/con")
        self.assertTrue(pid_nonascii.startswith("p-con-"))

        _, pid_empty_slug = _hotpath.parse_git_remote_url("https://host.example/@@/%%%.git")
        self.assertTrue(pid_empty_slug.startswith("project-"))

        rk_local, pid_local = _hotpath.parse_git_remote_url("C:/tmp/bare-repo.git")
        self.assertIsNone(rk_local)
        self.assertIsNone(pid_local)

        td = Path(tempfile.mkdtemp())
        try:
            # Main repo + linked worktree resolving to same project-id
            main_repo = td / "my-repo"
            git_dir = main_repo / ".git"
            git_dir.mkdir(parents=True)
            (git_dir / "config").write_text('[remote "origin"]\n\turl = https://github.com/acme/api.git\n', encoding="utf-8")
            wt_dir = td / "my-repo-wt"
            wt_dir.mkdir()
            wt_git_meta = git_dir / "worktrees" / "wt1"
            wt_git_meta.mkdir(parents=True)
            (wt_git_meta / "commondir").write_text("../..\n", encoding="utf-8")
            (wt_dir / ".git").write_text(f"gitdir: {wt_git_meta}\n", encoding="utf-8")

            id_main, tier_main, rk1 = _hotpath.resolve_project_id(str(main_repo), {}, {}, None)
            id_wt, tier_wt, rk2 = _hotpath.resolve_project_id(str(wt_dir), {}, {}, None)
            self.assertEqual((id_main, tier_main, rk1), (id_wt, tier_wt, rk2))
            self.assertEqual(tier_main, "synced")

            # Remote-less repo fallback
            local_git = td / "scratch-git"
            (local_git / ".git").mkdir(parents=True)
            (local_git / ".git" / "config").write_text("[core]\n\tbare = false\n", encoding="utf-8")
            id_nolink, tier_nolink, rk_nolink = _hotpath.resolve_project_id(str(local_git), {}, {}, None)
            self.assertEqual(tier_nolink, "synced")
            self.assertIsNone(rk_nolink)
            self.assertTrue(id_nolink.startswith("scratch-git-"))

            # Non-Git folder + host_projects binding override
            fin_dir = td / "finances-v2"
            fin_dir.mkdir()
            canon_fin = _hotpath.canonicalize_path(str(fin_dir))
            id_fin, tier_fin, _ = _hotpath.resolve_project_id(
                str(fin_dir), {canon_fin: "finances-a1b2c3"}, {}, None
            )
            self.assertEqual(id_fin, "finances-a1b2c3")
            self.assertEqual(tier_fin, "local-only")

            # Promoted non-Git folder becomes synced
            id_fin2, tier_fin2, _ = _hotpath.resolve_project_id(
                str(fin_dir),
                {canon_fin: "finances-a1b2c3"},
                {"finances-a1b2c3": {"tier": "synced", "remoteKey": None}},
                None,
            )
            self.assertEqual(id_fin2, "finances-a1b2c3")
            self.assertEqual(tier_fin2, "synced")
        finally:
            _rmtree_readonly(td)

    def test_session_roots_dedup_excluded_and_recursion_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            mem = tmp / "mem"
            (mem / "sub").mkdir(parents=True)
            ws1 = tmp / "finances"
            ws2 = tmp / "visa"
            ws3 = tmp / "env"
            ws4 = tmp / "notes"
            for d in (ws1, ws2, ws3, ws4):
                d.mkdir()
            cfg = {"memoryDir": str(mem), "excludedProjects": []}

            status, roots = _hotpath.resolve_session_roots(str(mem / "sub"), [], cfg, {}, {})
            self.assertEqual(status, "skip_recursion")
            self.assertEqual(roots, [])

            # Multi-root cwd-first ordering + deduplication + max 3 roots
            status_ok, roots_ok = _hotpath.resolve_session_roots(
                str(ws3), [str(ws1), str(ws2), str(ws3), str(ws4), str(ws1)], cfg, {}, {}
            )
            self.assertEqual(status_ok, "ok")
            self.assertEqual(len(roots_ok), 3)
            self.assertTrue(roots_ok[0]["projectId"].startswith("env-"))

            # Single-root excludedProjects skips session
            single_id = roots_ok[0]["projectId"]
            status_ex1, _ = _hotpath.resolve_session_roots(
                str(ws3), [], {"memoryDir": str(mem), "excludedProjects": [single_id]}, {}, {}
            )
            self.assertEqual(status_ex1, "skip_excluded")

            # Primary cwd excluded in multi-root skips entire session
            status_ex2, _ = _hotpath.resolve_session_roots(
                str(ws3), [str(ws1), str(ws3)], {"memoryDir": str(mem), "excludedProjects": [single_id]}, {}, {}
            )
            self.assertEqual(status_ex2, "skip_excluded")

    def test_sanitize_conv_id_delimiters_truncation_and_retry_write(self) -> None:
        self.assertEqual(_hotpath.sanitize_conv_id("abc-123_XYZ"), "abc-123_XYZ")
        self.assertEqual(len(_hotpath.sanitize_conv_id("con")), 32)
        self.assertEqual(len(_hotpath.sanitize_conv_id("a" * 129)), 32)
        self.assertEqual(len(_hotpath.sanitize_conv_id("bad/id")), 32)

        escaped = _hotpath.escape_memory_delimiters(
            "a <PORTABLE_MEMORY_REFERENCE> b </PoRtAbLe_MeMoRy_ReFeReNcE>"
        )
        self.assertNotIn("<portable_memory_reference", escaped.lower())
        self.assertNotIn("</portable_memory_reference", escaped.lower())
        self.assertIn("&lt;PORTABLE_MEMORY_REFERENCE>", escaped)

        sample = "- [Alpha](./a.md) — café\n- [Beta](./b.md) — résumé with much longer summary text\n"
        max_b = len("- [Alpha](./a.md) — café\n<!-- truncated: see MEMORY.md -->\n".encode("utf-8")) + 4
        out = _hotpath.truncate_utf8_markdown(sample, max_b)
        self.assertLessEqual(len(out.encode("utf-8")), max_b)
        self.assertIn("<!-- truncated: see MEMORY.md -->", out)
        self.assertNotIn("Beta", out)

        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "atomic.json"
            calls = {"n": 0}
            real_replace = os.replace

            def flaky_replace(src, dst):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError("locked by antivirus")
                real_replace(src, dst)

            with mock.patch("portable_memory._hotpath.os.replace", side_effect=flaky_replace):
                _hotpath.atomic_write_text(str(target), '{"ok":1}\n')
            self.assertEqual(calls["n"], 3)
            self.assertEqual(target.read_bytes(), b'{"ok":1}\n')


class TestStoreAndAgentContracts(unittest.TestCase):
    def test_slug_validation_frontmatter_and_duplicate_h1_strip(self) -> None:
        self.assertIsNone(store.validate_slug("auth-flow-2"))
        for bad in ("", "BadCase", "memory", "index-archive", "con", "lpt1", "a--b", "-abc", "a" * 65):
            self.assertIsNotNone(store.validate_slug(bad), bad)

        fm_meta = {
            "schema_version": 1,
            "scope": "project",
            "updated": "2026-12-12",
            "status": "active",
            "summary": "true # edge: 'quoted' [x]",
            "anchors": ["src/a.py", "tests/t.py"],
        }
        rendered = store.render_topic_markdown(
            "Auth Flow",
            fm_meta,
            "# Auth Flow\n\n## Decisions\n\n- Keep retry=1.\n",
        )
        self.assertEqual(rendered.count("# Auth Flow"), 1)
        parsed_meta, body = store.parse_markdown_frontmatter(rendered)
        self.assertEqual(parsed_meta["summary"], fm_meta["summary"])
        self.assertEqual(parsed_meta["anchors"], fm_meta["anchors"])
        self.assertIn("## Decisions", body)

    def test_index_eviction_links_and_shrink_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mem_dir = Path(td) / "memory"
            mem_dir.mkdir()
            topics = {}
            for i in range(6):
                slug = f"topic-{i:02d}"
                topics[slug] = {
                    "slug": slug,
                    "title": f"Topic Number {i:02d}",
                    "summary": "S" * 180,
                    "updated": f"2026-12-0{i + 1}",
                    "status": "active",
                }
            topics["old-archived"] = {
                "slug": "old-archived",
                "title": "Old Archived",
                "summary": "Retired topic",
                "updated": "2026-11-01",
                "status": "archived",
            }
            projects = {}
            for i in range(27):
                pid = f"proj-{i:02d}-aaaaaa"
                projects[pid] = {
                    "projectId": pid,
                    "updated": f"2026-11-{min(i + 1, 30):02d}",
                }

            g_idx, g_arch = store.render_global_indexes(
                topics=topics, projects=projects, max_bytes=1200, updated="2026-12-12"
            )
            self.assertLessEqual(len(g_idx.encode("utf-8")), 1200)
            self.assertLessEqual(g_idx.count("./projects/"), 25)
            self.assertIn("## Overflow Topics", g_arch)
            self.assertIn("## Archived Topics", g_arch)
            self.assertIn("## Overflow Projects", g_arch)
            self.assertIn("(../projects/", g_arch)
            self.assertNotIn("(./projects/", g_arch)
            self.assertIn("./old-archived.md", g_arch)

            p_idx, p_arch = store.render_project_indexes(
                project_id="proj-00-aaaaaa", topics=topics, max_bytes=800, updated="2026-12-12"
            )
            self.assertLessEqual(len(p_idx.encode("utf-8")), 800)
            self.assertIn("[Index Archive](./index-archive.md)", p_idx)
            self.assertIn("## Overflow Topics", p_arch)
            self.assertIn("## Archived Topics", p_arch)

            # Shrink guard triggers only when existing >= 512 B shrinks by > 50% without force
            err = store.check_shrink_guard(existing_bytes=1000, new_bytes=400, force=False, target_label="MEMORY.md")
            self.assertIsNotNone(err)
            self.assertIsNone(store.check_shrink_guard(existing_bytes=1000, new_bytes=400, force=True, target_label="MEMORY.md"))
            self.assertIsNone(store.check_shrink_guard(existing_bytes=400, new_bytes=100, force=False, target_label="MEMORY.md"))

    def test_dream_state_health_cursor_history_backups_and_events_rotation(self) -> None:
        state = store.default_dream_state()
        for i in range(55):
            run_id = f"20261212T00{i:02d}00Z-aaaaaa"
            store.record_cursor_history(
                state,
                run_id=run_id,
                applied_at="2026-12-12T01:00:00Z",
                previous_offsets={"conv-a": i * 100},
            )
        self.assertEqual(len(state["cursorHistory"]), 50)
        state["cursors"]["conv-a"] = {
            "transcriptPath": "/tmp/a.jsonl",
            "byteOffset": 5500,
            "lastSeenAt": "2026-12-12T01:00:00Z",
            "lastTranscriptMtime": 100.0,
            "retired": False,
        }
        ok_rw, rewound = store.rewind_cursors(state, since=state["cursorHistory"][47]["runId"])
        self.assertTrue(ok_rw)
        self.assertEqual(state["cursors"]["conv-a"]["byteOffset"], 5200)
        self.assertEqual(len(state["cursorHistory"]), 47)
        self.assertIn("conv-a", rewound["rewoundConversations"])

        # Health lifecycle transitions
        store.update_health_on_apply(state, run_id="r1", now_iso="2026-12-12T02:00:00Z", ok=True)
        self.assertEqual(state["health"]["lastStatus"], "ok")
        store.update_health_on_prepare(
            state, outcome="ready", now_iso="2026-12-12T03:00:00Z", oldest_pending_at="2026-12-12T02:10:00Z"
        )
        self.assertEqual(state["health"]["lastStatus"], "ok")
        self.assertEqual(state["health"]["oldestPendingAt"], "2026-12-12T02:10:00Z")
        store.update_health_on_prepare(state, outcome="idle", now_iso="2026-12-12T04:00:00Z", oldest_pending_at=None)
        self.assertEqual(state["health"]["lastStatus"], "idle")
        self.assertIsNone(state["health"]["lastRunId"])
        store.update_health_on_apply(state, run_id="r2", now_iso="2026-12-12T05:00:00Z", ok=False, error_msg="shrink")
        self.assertEqual(state["health"]["lastStatus"], "error")
        self.assertEqual(state["health"]["lastError"], "shrink")

        with tempfile.TemporaryDirectory() as td:
            state_dir = Path(td) / "state"
            mem_dir = Path(td) / "mem"
            local_proj = mem_dir / "local-projects" / "fin-123456"
            local_proj.mkdir(parents=True)
            (local_proj / "MEMORY.md").write_text("old memory\n", encoding="utf-8")

            # Backup preserves existing directory without overwriting if already created
            for r in range(12):
                run_id = f"20261212T00{r:02d}00Z-111111"
                store.backup_local_projects(str(state_dir), str(mem_dir), run_id, ["fin-123456"])
            b_dir = state_dir / "backups" / "local-projects"
            kept = sorted(p.name for p in b_dir.iterdir())
            self.assertEqual(len(kept), 10)
            self.assertNotIn("20261212T000000Z-111111", kept)

            # Event log 1 MB rotation
            ev_path = state_dir / "events.jsonl"
            ev_path.write_bytes(b"{}\n" * 400_000)
            self.assertTrue(store.rotate_file_if_needed(str(ev_path), max_bytes=1_048_576))
            self.assertTrue((state_dir / "events.jsonl.1").is_file())
            self.assertFalse(ev_path.exists())

    def test_memory_extractor_agent_least_privilege_frontmatter(self) -> None:
        agent_path = (
            Path(__file__).resolve().parent.parent
            / "plugins"
            / "portable-memory"
            / "agents"
            / "memory-extractor.md"
        )
        self.assertTrue(agent_path.is_file(), f"Missing {agent_path}")
        fm = parse_frontmatter(agent_path.read_text(encoding="utf-8"))
        self.assertIsNone(fm.error)
        self.assertEqual(fm.data.get("name"), "memory-extractor")
        self.assertIs(fm.data.get("mainAgent"), False)
        self.assertIs(fm.data.get("subagent"), True)
        self.assertEqual(set(fm.data.get("tools") or []), {"read_file", "write_file", "send_message"})


class TestPhase2GovernanceAndContracts(unittest.TestCase):
    def test_governance_proposal_id_caps_dedup_no_reopen_and_changelog_rollover(self) -> None:
        from portable_memory import governance

        norm1 = governance.normalize_learn_command("  Use   pytest -q\n  after edits ")
        self.assertEqual(norm1, "/learn use pytest -q after edits")
        norm2 = governance.normalize_learn_command("/LEARN   use pytest -q after edits")
        self.assertEqual(norm1, norm2)
        expected_id = hashlib.sha256(f"skill|{norm1}".encode("utf-8")).hexdigest()[:12]
        self.assertEqual(governance.compute_proposal_id("Skill", "use pytest -q after edits"), expected_id)

        with tempfile.TemporaryDirectory() as td:
            mem_dir = Path(td) / "mem"
            (mem_dir / "governance").mkdir(parents=True)

            # Zero synced topics + no proposals -> zero writes
            w_empty, _ = governance.apply_governance(
                str(mem_dir),
                run_id="20261212T010000Z-aaaaaa",
                today="2026-12-12",
                sessions_processed=2,
                synced_topics_updated=[],
                proposals=[],
            )
            self.assertEqual(w_empty, {})

            # Seed 2025 CHANGELOG entry + 55 open & 52 closed proposals edge check
            (mem_dir / "governance" / "CHANGELOG.md").write_text(
                store.format_frontmatter(
                    {"schema_version": 1, "scope": "governance", "updated": "2025-12-30", "status": "active"}
                )
                + "\n\n# Memory Changelog\n\n## [20251230T010000Z-old111] 2025-12-30 — 3 sessions, 1 topics updated: old-topic\n",
                encoding="utf-8",
            )
            w_roll, _ = governance.apply_governance(
                str(mem_dir),
                run_id="20261212T020000Z-bbbbbb",
                today="2026-12-12",
                sessions_processed=4,
                synced_topics_updated=["topics/auth-flow.md"],
                proposals=[
                    {
                        "target": "rule",
                        "_projectId": "acme-123456",
                        "rationale": "Avoid stale lockfiles",
                        "learnCommand": "Always unlink stale locks",
                    }
                ],
            )
            self.assertIn("governance/CHANGELOG.md", w_roll)
            self.assertIn("governance/archive/CHANGELOG-2025.md", w_roll)
            self.assertIn("governance/PROPOSALS.md", w_roll)
            self.assertIn("## [20261212T020000Z-bbbbbb] 2026-12-12 — 4 sessions, 1 topics updated: auth-flow", w_roll["governance/CHANGELOG.md"])
            self.assertNotIn("20251230T010000Z-old111", w_roll["governance/CHANGELOG.md"])
            self.assertIn("20251230T010000Z-old111", w_roll["governance/archive/CHANGELOG-2025.md"])
            fm_cl, _ = store.parse_markdown_frontmatter(w_roll["governance/CHANGELOG.md"])
            self.assertEqual(fm_cl["scope"], "governance")
            self.assertEqual(fm_cl["status"], "active")

            # Write PROPOSALS.md with 52 accepted + 51 open and check independent 50+50 caps and no-reopen
            seed_entries = []
            for i in range(52):
                cmd = f"/learn accepted rule {i}"
                pid = governance.compute_proposal_id("rule", cmd)
                seed_entries.append(
                    {
                        "id": pid,
                        "status": "accepted",
                        "target": "rule",
                        "project": "acme-123456",
                        "updated": f"2026-11-{(i % 28) + 1:02d}",
                        "rationale": f"Closed rationale {i}",
                        "command": cmd,
                    }
                )
            for i in range(51):
                cmd = f"/learn open skill {i}"
                pid = governance.compute_proposal_id("skill", cmd)
                seed_entries.append(
                    {
                        "id": pid,
                        "status": "open",
                        "target": "skill",
                        "project": "acme-123456",
                        "updated": "2026-12-01",
                        "rationale": f"Open rationale {i}",
                        "command": cmd,
                    }
                )
            (mem_dir / "governance" / "PROPOSALS.md").write_text(
                governance.render_proposals_markdown(seed_entries, updated="2026-12-12"),
                encoding="utf-8",
            )
            parsed = governance.parse_proposals_markdown((mem_dir / "governance" / "PROPOSALS.md").read_text(encoding="utf-8"))
            self.assertEqual(sum(1 for e in parsed if e["status"] == "open"), 50)
            self.assertEqual(sum(1 for e in parsed if e["status"] == "accepted"), 50)

            # Re-proposing an accepted command and updating an open command
            closed_cmd = "/learn accepted rule 0"
            closed_id = governance.compute_proposal_id("rule", closed_cmd)
            open_cmd = "/learn open skill 0"
            open_id = governance.compute_proposal_id("skill", open_cmd)
            w_p2, _ = governance.apply_governance(
                str(mem_dir),
                run_id="20261212T030000Z-cccccc",
                today="2026-12-13",
                sessions_processed=1,
                synced_topics_updated=[],
                proposals=[
                    {"target": "rule", "_projectId": "acme-123456", "rationale": "Try reopen", "learnCommand": closed_cmd},
                    {"target": "skill", "_projectId": "acme-123456", "rationale": "Refined open rationale", "learnCommand": open_cmd},
                ],
            )
            parsed2 = governance.parse_proposals_markdown(w_p2["governance/PROPOSALS.md"])
            by_id = {e["id"]: e for e in parsed2}
            self.assertEqual(by_id[closed_id]["status"], "accepted")
            self.assertEqual(by_id[open_id]["status"], "open")
            self.assertEqual(by_id[open_id]["rationale"], "Refined open rationale")
            self.assertEqual(sum(1 for e in parsed2 if e["id"] == open_id), 1)

            # Backtick substitution (` -> '), newline flattening, archive dedup, 51st-open eviction, and set_proposal_status 50-closed trim
            self.assertEqual(governance.normalize_learn_command("use `git diff`  always"), "/learn use 'git diff' always")
            (mem_dir / "governance" / "PROPOSALS.md").write_text(w_p2["governance/PROPOSALS.md"], encoding="utf-8")
            (mem_dir / "governance" / "archive").mkdir(parents=True, exist_ok=True)
            (mem_dir / "governance" / "archive" / "CHANGELOG-2025.md").write_text(
                w_roll["governance/archive/CHANGELOG-2025.md"], encoding="utf-8"
            )
            (mem_dir / "governance" / "CHANGELOG.md").write_text(
                w_roll["governance/CHANGELOG.md"]
                + "\n## [20251230T010000Z-old111] 2025-12-30 — 3 sessions, 1 topics updated: old-topic\n"
                + "\n## [20251231T010000Z-old222] 2025-12-31 — 2 sessions, 1 topics updated: older-topic\n",
                encoding="utf-8",
            )
            w_51, meta_51 = governance.apply_governance(
                str(mem_dir),
                run_id="20261213T040000Z-dddddd",
                today="2026-12-14",
                sessions_processed=1,
                synced_topics_updated=["projects/acme-123456/new-t.md"],
                proposals=[
                    {"target": "rule", "_projectId": "proj\nline", "rationale": "Line 1\nLine 2 with `tick`", "learnCommand": "/learn new `51st` rule"},
                    {"target": "rule", "_projectId": "acme-123456", "rationale": "Duplicate closed", "learnCommand": closed_cmd},
                ],
            )
            self.assertEqual(meta_51["appliedProposalsCount"], 1)
            arch_sections = governance.parse_changelog_sections(w_51["governance/archive/CHANGELOG-2025.md"])
            self.assertEqual([s["run_id"] for s in arch_sections].count("20251230T010000Z-old111"), 1)
            self.assertIn("20251231T010000Z-old222", w_51["governance/archive/CHANGELOG-2025.md"])
            parsed_51 = governance.parse_proposals_markdown(w_51["governance/PROPOSALS.md"])
            self.assertEqual(sum(1 for e in parsed_51 if e["status"] == "open"), 50)
            self.assertIn("new '51st' rule", parsed_51[0]["command"])
            self.assertNotIn("\n", parsed_51[0]["project"])
            self.assertNotIn("\n", parsed_51[0]["rationale"])

            # Real Git repo set_proposal_status transitions + 50 closed trim + dismissed never reopened
            from portable_memory import git_ops

            repo2 = Path(td) / "repo2"
            cfg2 = Path(td) / "cfg2"
            cfg2.mkdir()
            (cfg2 / "config.json").write_text(json.dumps({"schemaVersion": 1, "memoryDir": str(repo2), "storageMode": "local"}), encoding="utf-8")
            git_ops.init_memory_repo(str(repo2))
            (repo2 / "governance").mkdir(parents=True, exist_ok=True)
            (repo2 / "governance" / "PROPOSALS.md").write_text(w_51["governance/PROPOSALS.md"], encoding="utf-8")
            git_ops.stage_and_commit_paths(str(repo2), ["governance/PROPOSALS.md"], "seed 50+50 proposals")
            newest_open_id = parsed_51[0]["id"]
            rc_dis, res_dis = governance.set_proposal_status(str(cfg2), newest_open_id, new_status="dismissed")
            self.assertEqual(rc_dis, 0, res_dis)
            after_dis = governance.parse_proposals_markdown((repo2 / "governance" / "PROPOSALS.md").read_text(encoding="utf-8"))
            self.assertEqual(sum(1 for e in after_dis if e["status"] in ("accepted", "dismissed")), 50)
            w_reopen, meta_reopen = governance.apply_governance(
                str(repo2),
                run_id="20261214T050000Z-eeeeee",
                today="2026-12-14",
                sessions_processed=1,
                synced_topics_updated=[],
                proposals=[{"target": "rule", "_projectId": "acme-123456", "rationale": "Try reopen dismissed", "learnCommand": parsed_51[0]["command"]}],
            )
            self.assertEqual(w_reopen, {})
            self.assertEqual(meta_reopen["appliedProposalsCount"], 0)


if __name__ == "__main__":
    unittest.main()
