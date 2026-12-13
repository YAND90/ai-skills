"""Security, sanitization, turn grouping, and consolidation contract tests."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _bootstrap  # noqa: F401
from portable_memory import dream, git_ops, sanitizer, store


def _git_init_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    ok, err = git_ops.init_memory_repo(str(repo_dir), branch="main")
    assert ok, err
    return git_ops.get_head_sha(str(repo_dir)) or ""


class TestSanitizerRules(unittest.TestCase):
    def test_all_secret_pii_and_blocklist_rules_plus_exemptions(self) -> None:
        blocklist = ["AcmeSecretProject", "555-0199"]
        # Generate synthetic strings dynamically so test source stays free of static prefixes where helpful,
        # while verifying exact regex matching and false-positive exclusions.
        pem = "-----BEGIN " + "PRIVATE KEY-----\nMIIEowIBAAKCAQEAtest\n-----END PRIVATE KEY-----"
        google_tok = "AIza" + "SyA1234567890abcdef"
        jwt_tok = "eyJ" + "hbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0NTY3In0." + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"
        luhn_digits = "4111-1111-1111-1111"  # valid Luhn card test number
        iban_str = "DE89 3704 0044 0532 0130 00"
        ssn_text = "SSN: 123-45-6789"
        url_secret = "https://alice:hunter2pass@db.internal.example/app"
        safe_localhost = "http://dev:localpass@localhost:8080/api"
        kv_real = "DB_PASSWORD=myRealSecret99"
        kv_placeholder = "DB_PASSWORD=${DB_PASSWORD}"
        already_redacted = "<REDACTED:SEC-TOKEN-PREFIX>"
        safe_sha = "commit a1b2c3d4e5f67890123456789012345678901234"
        safe_iso = "date 2026-12-12T03:00:00Z"
        safe_rfc2606 = "contact phone help@example.com or passport info on example.org"
        keyword_phone = "passport number AB1234567 and phone +1 415 890 2345"

        sample = "\n".join(
            [
                pem,
                google_tok,
                jwt_tok,
                luhn_digits,
                iban_str,
                ssn_text,
                url_secret,
                safe_localhost,
                kv_real,
                kv_placeholder,
                already_redacted,
                safe_sha,
                safe_iso,
                safe_rfc2606,
                keyword_phone,
                "Working on AcmeSecretProject and dialing 555 0199 today.",
                "Short blocklist xx ignored.",
            ]
        )
        sanitized, findings = sanitizer.sanitize_text(sample, blocklist=blocklist + ["xx"])
        rule_ids = {f.rule_id for f in findings}
        for expected in (
            "SEC-PEM-BLOCK",
            "SEC-TOKEN-PREFIX",
            "SEC-JWT",
            "PII-LUHN-CARD",
            "PII-IBAN",
            "PII-US-SSN",
            "SEC-AUTH-HEADER",
            "SEC-KV-ASSIGNMENT",
            "PII-KEYWORD-ID",
            "BLK-EXACT",
        ):
            self.assertIn(expected, rule_ids, f"Missing rule {expected} in {rule_ids}")

        # Verify zero raw secret leakage in findings or sanitized text
        for secret in ("MIIEowIBAAKCAQEAtest", "hunter2pass", "myRealSecret99", "AcmeSecretProject", "123-45-6789"):
            self.assertNotIn(secret, sanitized)
        for f in findings:
            self.assertTrue(f.redacted_preview.startswith("<REDACTED:"))

        # Verify exclusions stayed unredacted
        self.assertIn("localhost:8080", sanitized)
        self.assertIn("${DB_PASSWORD}", sanitized)
        self.assertIn("<REDACTED:SEC-TOKEN-PREFIX>", sanitized)
        self.assertIn("a1b2c3d4e5f67890123456789012345678901234", sanitized)
        self.assertIn("2026-12-12T03:00:00Z", sanitized)
        self.assertIn("example.com", sanitized)


class TestDreamPipelineCore(unittest.TestCase):
    def _setup_env(self, td: Path) -> tuple[Path, Path, dict]:
        cfg_dir = td / "cfg"
        cfg_dir.mkdir()
        mem_dir = td / "mem"
        _git_init_repo(mem_dir)
        cfg = {
            "schemaVersion": 1,
            "memoryDir": str(mem_dir),
            "storageMode": "local",
            "remoteName": "origin",
            "allowNonGithubRemote": False,
            "injectGlobalBytes": 4096,
            "injectProjectBytes": 6144,
            "quietWindowMinutes": 15,
            "maxSessionPacketBytes": 20480,
            "maxRunPacketBytes": 102400,
            "missedRunNoticeHours": 24,
            "excludedProjects": [],
        }
        (cfg_dir / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (cfg_dir / "pii_blocklist.txt").write_text("# comment\nAcmeSecret\n", encoding="utf-8")
        return cfg_dir, mem_dir, cfg

    def test_turn_grouping_maintenance_filters_and_truncation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir, mem_dir, cfg = self._setup_env(root)
            repo_ws = root / "work-repo"
            (repo_ws / ".git").mkdir(parents=True)
            (repo_ws / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/acme/demo.git\n', encoding="utf-8")

            transcript = root / "transcript.jsonl"
            records = [
                # Leading orphan before any USER_INPUT
                {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T00:00:00Z", "content": "orphan"},
                # Non-explicit USER_INPUT dropped with its reply
                {"type": "USER_INPUT", "source": "SYSTEM_AUTO", "created_at": "2026-12-12T00:01:00Z", "content": "auto event"},
                {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T00:01:05Z", "content": "auto reply"},
                # Maintenance slash command turn dropped
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:02:00Z", "content": "/memory-dream run"},
                {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T00:02:05Z", "content": "running dream"},
                # Subagent audit prompt turn dropped
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:03:00Z", "content": "Mode: REVIEW\nInspect diff"},
                {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T00:03:05Z", "content": "review findings"},
                # Turn writing inside mem_dir dropped
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:04:00Z", "content": "edit memory directly"},
                {
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "created_at": "2026-12-12T00:04:05Z",
                    "content": "edited",
                    "tool_calls": [{"name": "write_file", "args": {"Path": str(mem_dir / "MEMORY.md")}}],
                },
                # Valid turn with read-only read_file inside mem_dir + unittest run + merged planner responses + redacted AcmeSecret
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:05:00Z", "content": "Always keep retries=2 for AcmeSecret service."},
                {"type": "GENERIC", "source": "SYSTEM", "created_at": "2026-12-12T00:05:01Z", "content": "tool stdout noise"},
                {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T00:05:02Z", "content": "Part one", "thinking": "secret chain", "tool_calls": [{"name": "read_file", "args": {"Path": str(mem_dir / "topics" / "x.md")}}]},
                {"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T00:05:04Z", "content": "Part two", "tool_calls": [{"name": "run_command", "args": {"CommandLine": "python -m unittest tests/test_pm.py"}}]},
                # Trailing turn with solo USER_INPUT and huge body (for include_active boundary check)
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:06:00Z", "content": "Trailing active message"},
            ]
            raw_text = "\n".join(json.dumps(r) for r in records) + "\n"
            # Add partial trailing line without newline
            raw_bytes = raw_text.encode("utf-8") + b'{"type":"PLANNER_RESPONSE","partial":'
            transcript.write_bytes(raw_bytes)
            old_mtime = 1_700_000_000.0
            os.utime(transcript, (old_mtime, old_mtime))

            res = dream.extract_transcript_turns(
                transcript_path=str(transcript),
                byte_offset=0,
                memory_dir=str(mem_dir),
                state_dir=str(cfg_dir / "state"),
                blocklist=["AcmeSecret"],
                quiet_window_seconds=900,
                include_active=True,
                now_ts=old_mtime + 60,  # active! stops before trailing USER_INPUT
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["unknownTypes"], {})
            self.assertFalse(res["zeroRecognizedOnNonEmpty"])
            turns = res["turns"]
            self.assertEqual(len(turns), 2)
            self.assertEqual(turns[0]["role"], "user_explicit")
            self.assertIn("<REDACTED:BLK-EXACT>", turns[0]["text"])
            self.assertNotIn("AcmeSecret", turns[0]["text"])
            self.assertEqual(turns[1]["role"], "assistant")
            self.assertEqual(turns[1]["text"], "Part one\n\nPart two")
            self.assertLess(res["nextByteOffset"], len(raw_text.encode("utf-8")))

            # Now simulate quiet window passed (trailing solo USER_INPUT closes; partial tail waits cleanly!)
            res_closed = dream.extract_transcript_turns(
                transcript_path=str(transcript),
                byte_offset=res["nextByteOffset"],
                memory_dir=str(mem_dir),
                state_dir=str(cfg_dir / "state"),
                blocklist=["AcmeSecret"],
                quiet_window_seconds=900,
                include_active=False,
                now_ts=old_mtime + 1000,
            )
            self.assertEqual(res_closed["status"], "ok")
            self.assertEqual(len(res_closed["turns"]), 1)
            self.assertEqual(res_closed["turns"][0]["role"], "user_explicit")
            self.assertEqual(res_closed["turns"][0]["text"], "Trailing active message")
            self.assertEqual(res_closed["nextByteOffset"], len(raw_text.encode("utf-8")))

    def test_dead_letter_two_strike_corrupt_jsonl_and_dual_tier_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir, mem_dir, _ = self._setup_env(root)
            state_dir = cfg_dir / "state"
            sess_dir = state_dir / "sessions"
            sess_dir.mkdir(parents=True)

            bad_tx = root / "bad.jsonl"
            bad_tx.write_text('{"type":"USER_INPUT","source":"USER_EXPLICIT","content":"ok"}\n{corrupt_json\n', encoding="utf-8")
            old_t = 1_700_000_000.0
            os.utime(bad_tx, (old_t, old_t))
            (sess_dir / "bad-conv.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "conversationId": "bad-conv",
                        "transcriptPath": str(bad_tx),
                        "cwd": "",
                        "workspacePaths": [],
                        "projectIds": [],
                        "remoteKeys": {},
                        "registeredAt": "2023-11-14T22:13:20Z",
                    }
                ),
                encoding="utf-8",
            )

            # 2 strikes quarantine conversation into deadLetter
            for expected_strikes in (1, 2):
                out = dream.prepare(str(cfg_dir), tier="all", now_ts=old_t + 2000)
                self.assertEqual(out["status"], "IDLE")
                ds = store.load_dream_state(str(state_dir))
                self.assertEqual(ds["deadLetter"]["bad-conv"]["failures"], expected_strikes)
            self.assertTrue(ds["deadLetter"]["bad-conv"]["quarantined"])

            # Clear via retry_dead_letter
            dream.retry_dead_letter(str(cfg_dir), conv_id="bad-conv")
            ds_after = store.load_dream_state(str(state_dir))
            self.assertEqual(ds_after["deadLetter"], {})

    def test_dual_tier_candidates_total_quarantine_local_cursor_and_trailer_adoption(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir, mem_dir, _ = self._setup_env(root)
            state_dir = cfg_dir / "state"
            sess_dir = state_dir / "sessions"
            sess_dir.mkdir(parents=True)

            local_ws = root / "finances"
            local_ws.mkdir()
            synced_ws = root / "synced-app"
            (synced_ws / ".git").mkdir(parents=True)
            (synced_ws / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/acme/synced-app.git\n', encoding="utf-8")

            old_t = 1_700_000_000.0
            tx1 = root / "tx_local.jsonl"
            tx1.write_text(
                json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T01:00:00Z", "content": "Track tax deduction receipt."}) + "\n",
                encoding="utf-8",
            )
            os.utime(tx1, (old_t, old_t))
            (sess_dir / "c-local.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "conversationId": "c-local",
                        "transcriptPath": str(tx1),
                        "cwd": str(local_ws),
                        "workspacePaths": [str(local_ws)],
                        "projectIds": [],
                        "remoteKeys": {},
                        "registeredAt": "2026-12-12T01:00:00Z",
                    }
                ),
                encoding="utf-8",
            )

            # Prepare local-only run and verify total-quarantine does NOT advance cursors or clear lease
            prep = dream.prepare(str(cfg_dir), tier="local-only", now_ts=old_t + 2000)
            self.assertEqual(prep["status"], "READY")
            run_id = prep["runId"]
            local_pkt_id = prep["packets"][0]["packetId"]
            local_pid = prep["packets"][0]["projectId"]
            bad_cands = Path(state_dir) / "runs" / run_id / "candidates.json"
            # Deliberately violate tier policy (promote_global from local-only -> total quarantine!)
            bad_cands.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "runId": run_id,
                        "operations": [
                            {
                                "packetId": local_pkt_id,
                                "op": "promote_global",
                                "projectId": local_pid,
                                "slug": "leak-attempt",
                                "title": "Leak",
                                "summary": "Should quarantine",
                                "anchors": [],
                                "bodyMarkdown": "blocked",
                                "provenance": "user_explicit",
                                "sourceTurnIds": ["t1"],
                            }
                        ],
                        "proposals": [],
                    }
                ),
                encoding="utf-8",
            )
            rc, apply_bad = dream.apply(str(cfg_dir), run_id=run_id, now_ts=old_t + 2010)
            self.assertEqual(rc, 1)
            self.assertEqual(apply_bad["status"], "TOTAL_QUARANTINE")
            self.assertTrue((state_dir / "active_run.json").is_file())
            self.assertTrue((state_dir / "runs" / run_id).is_dir())
            ds_bad = store.load_dream_state(str(state_dir))
            self.assertEqual(ds_bad["health"]["lastStatus"], "error")
            self.assertNotIn("c-local", ds_bad["cursors"])

            # Now write valid local-only upsert_topic and apply -> cursorHistory records local-only modification!
            bad_cands.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "runId": run_id,
                        "operations": [
                            {
                                "packetId": local_pkt_id,
                                "op": "upsert_topic",
                                "projectId": local_pid,
                                "slug": "tax-notes",
                                "title": "Tax Notes",
                                "summary": "Keep receipts archived yearly.",
                                "anchors": [],
                                "bodyMarkdown": "## Notes\n\n- Archive receipts.\n",
                                "provenance": "user_explicit",
                                "sourceTurnIds": ["t1"],
                            }
                        ],
                        "proposals": [],
                    }
                ),
                encoding="utf-8",
            )
            rc_ok, apply_ok = dream.apply(str(cfg_dir), run_id=run_id, now_ts=old_t + 2020)
            self.assertEqual(rc_ok, 0)
            self.assertTrue(apply_ok["localApplied"])
            self.assertTrue((mem_dir / "local-projects" / local_pid / "tax-notes.md").is_file())
            ds_ok = store.load_dream_state(str(state_dir))
            self.assertEqual(ds_ok["health"]["lastStatus"], "ok")
            self.assertEqual(len(ds_ok["cursorHistory"]), 1)
            self.assertEqual(ds_ok["cursorHistory"][0]["runId"], run_id)

            # Register synced session too -> test dual-tier completeness + promote_global + trailer adoption
            tx2 = root / "tx_synced.jsonl"
            tx2.write_text(
                json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T02:00:00Z", "content": "Always format Python diffs as LF."}) + "\n"
                + json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "created_at": "2026-12-12T02:00:05Z", "content": "Verified LF test."}) + "\n",
                encoding="utf-8",
            )
            tx1.write_text(
                json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T02:10:00Z", "content": "Note 2."}) + "\n",
                encoding="utf-8",
            )
            os.utime(tx1, (old_t + 3000, old_t + 3000))
            os.utime(tx2, (old_t + 3000, old_t + 3000))
            (sess_dir / "c-synced.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "conversationId": "c-synced",
                        "transcriptPath": str(tx2),
                        "cwd": str(synced_ws),
                        "workspacePaths": [str(synced_ws)],
                        "projectIds": [],
                        "remoteKeys": {},
                        "registeredAt": "2026-12-12T02:00:00Z",
                    }
                ),
                encoding="utf-8",
            )
            prep2 = dream.prepare(str(cfg_dir), tier="all", now_ts=old_t + 5000)
            self.assertEqual(prep2["status"], "READY")
            run2 = prep2["runId"]
            run2_dir = state_dir / "runs" / run2
            self.assertEqual({p["tier"] for p in prep2["packets"]}, {"synced", "local-only"})
            s_pkt = next(p for p in prep2["packets"] if p["tier"] == "synced")
            l_pkt = next(p for p in prep2["packets"] if p["tier"] == "local-only")
            s_json = json.loads((run2_dir / s_pkt["packetPath"]).read_text(encoding="utf-8"))
            s_u_turn = next(t["turnId"] for t in s_json["sessions"][0]["turns"] if t["role"] == "user_explicit")
            s_a_turn = next(t["turnId"] for t in s_json["sessions"][0]["turns"] if t["role"] == "assistant")
            l_json = json.loads((run2_dir / l_pkt["packetPath"]).read_text(encoding="utf-8"))
            l_turn = l_json["sessions"][0]["turns"][0]["turnId"]

            # Combined candidates.json rejected on dual-tier run (exit 2)
            (run2_dir / "candidates.json").write_text(json.dumps({"schemaVersion": 1, "runId": run2, "operations": [], "proposals": []}), encoding="utf-8")
            rc_comb, _ = dream.apply(str(cfg_dir), run_id=run2, now_ts=old_t + 5010)
            self.assertEqual(rc_comb, 2)
            (run2_dir / "candidates.json").unlink()

            # Missing candidates-local-only.json rejected on dual-tier run (exit 2)
            (run2_dir / "candidates-synced.json").write_text(
                json.dumps({"schemaVersion": 1, "runId": run2, "operations": [], "proposals": []}), encoding="utf-8"
            )
            rc_half, _ = dream.apply(str(cfg_dir), run_id=run2, now_ts=old_t + 5010)
            self.assertEqual(rc_half, 2)

            # Mixed candidates.json + per-tier files rejected (exit 2)
            (run2_dir / "candidates.json").write_text("{}", encoding="utf-8")
            (run2_dir / "candidates-local-only.json").write_text(
                json.dumps({"schemaVersion": 1, "runId": run2, "operations": [], "proposals": []}), encoding="utf-8"
            )
            rc_mix, _ = dream.apply(str(cfg_dir), run_id=run2, now_ts=old_t + 5010)
            self.assertEqual(rc_mix, 2)
            (run2_dir / "candidates.json").unlink()

            # Test promote_global requires user_explicit + synced, and verify Memory-Run-Id trailer adoption
            (run2_dir / "candidates-synced.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "runId": run2,
                        "operations": [
                            {
                                "packetId": s_pkt["packetId"],
                                "op": "promote_global",
                                "projectId": s_pkt["projectId"],
                                "slug": "bad-prov",
                                "title": "Bad",
                                "summary": "Should fail provenance",
                                "anchors": [],
                                "bodyMarkdown": "Nope",
                                "provenance": "verified_outcome",
                                "sourceTurnIds": [s_a_turn],
                            },
                            {
                                "packetId": s_pkt["packetId"],
                                "op": "promote_global",
                                "projectId": s_pkt["projectId"],
                                "slug": "lf-rule",
                                "title": "LF Endings",
                                "summary": "Format Python diffs as LF.",
                                "anchors": [],
                                "bodyMarkdown": "- Enforce LF.\n",
                                "provenance": "user_explicit",
                                "sourceTurnIds": [s_u_turn],
                            },
                        ],
                        "proposals": [],
                    }
                ),
                encoding="utf-8",
            )
            (run2_dir / "candidates-local-only.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "runId": run2,
                        "operations": [
                            {
                                "packetId": l_pkt["packetId"],
                                "op": "upsert_topic",
                                "projectId": l_pkt["projectId"],
                                "slug": "note-two",
                                "title": "Note Two",
                                "summary": "Second local note.",
                                "anchors": [],
                                "bodyMarkdown": "Local detail.\n",
                                "provenance": "user_explicit",
                                "sourceTurnIds": [l_turn],
                            }
                        ],
                        "proposals": [],
                    }
                ),
                encoding="utf-8",
            )
            # Simulate crash window: pre-commit with matching Memory-Run-Id trailer before lease updated!
            (mem_dir / "topics" / "lf-rule.md").write_text(
                store.render_topic_markdown("LF Endings", {"schema_version": 1, "scope": "global", "updated": "2026-12-12", "status": "active", "summary": "Format Python diffs as LF.", "anchors": []}, "- Enforce LF.\n"),
                encoding="utf-8",
            )
            pre_sha, pre_err = git_ops.stage_and_commit_paths(
                str(mem_dir),
                ["topics/lf-rule.md"],
                git_ops.format_dream_commit_message(run_id=run2, sessions_processed=2, topics_updated=["topics/lf-rule.md"]),
            )
            self.assertIsNone(pre_err)
            rc_adopt, adopt_res = dream.apply(str(cfg_dir), run_id=run2, now_ts=old_t + 5020)
            self.assertEqual(rc_adopt, 0, adopt_res)
            self.assertEqual(adopt_res["committedSha"], pre_sha)
            self.assertEqual(adopt_res["quarantinedOps"], 1)  # bad-prov quarantined while valid ops applied
            self.assertTrue((mem_dir / "local-projects" / l_pkt["projectId"] / "note-two.md").is_file())

    def test_filesize_rewind_multi_turn_packet_slicing_and_retirement_reactivation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir, mem_dir, _ = self._setup_env(root)
            cfg_data = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
            cfg_data["maxSessionPacketBytes"] = 600
            (cfg_dir / "config.json").write_text(json.dumps(cfg_data), encoding="utf-8")

            tx = root / "multi.jsonl"
            t_records = [
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:00:00Z", "content": "Turn 1 " + ("A" * 350)},
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:01:00Z", "content": "Turn 2 " + ("B" * 350)},
            ]
            tx.write_text("\n".join(json.dumps(r) for r in t_records) + "\n", encoding="utf-8")
            old_t = 1_700_000_000.0
            os.utime(tx, (old_t, old_t))
            sess_dir = cfg_dir / "state" / "sessions"
            sess_dir.mkdir(parents=True)
            (sess_dir / "c-slice.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "conversationId": "c-slice",
                        "transcriptPath": str(tx),
                        "cwd": "",
                        "workspacePaths": [],
                        "projectIds": [],
                        "remoteKeys": {},
                        "registeredAt": "2023-11-14T22:13:20Z",
                    }
                ),
                encoding="utf-8",
            )
            p1 = dream.prepare(str(cfg_dir), now_ts=old_t + 2000)
            self.assertEqual(p1["status"], "READY")
            self.assertEqual(p1["backlogSessions"], 1)
            ds_p1 = store.load_dream_state(str(cfg_dir / "state"))
            self.assertEqual(ds_p1["health"]["oldestPendingAt"], "2023-11-14T22:13:20Z")
            pkt1 = json.loads((cfg_dir / "state" / "runs" / p1["runId"] / p1["packets"][0]["packetPath"]).read_text(encoding="utf-8"))
            self.assertEqual(len(pkt1["sessions"][0]["turns"]), 1)
            self.assertIn("Turn 1", pkt1["sessions"][0]["turns"][0]["text"])
            (cfg_dir / "state" / "runs" / p1["runId"] / "candidates.json").write_text(
                json.dumps({"schemaVersion": 1, "runId": p1["runId"], "operations": [], "proposals": []}), encoding="utf-8"
            )
            rc1, _ = dream.apply(str(cfg_dir), run_id=p1["runId"], now_ts=old_t + 2010)
            self.assertEqual(rc1, 0)

            # Second prepare packs Turn 2 and clears oldestPendingAt!
            p2 = dream.prepare(str(cfg_dir), now_ts=old_t + 2020)
            self.assertEqual(p2["status"], "READY")
            self.assertEqual(p2["backlogSessions"], 0)
            ds_p2 = store.load_dream_state(str(cfg_dir / "state"))
            self.assertIsNone(ds_p2["health"]["oldestPendingAt"])
            pkt2 = json.loads((cfg_dir / "state" / "runs" / p2["runId"] / p2["packets"][0]["packetPath"]).read_text(encoding="utf-8"))
            self.assertIn("Turn 2", pkt2["sessions"][0]["turns"][0]["text"])
            (cfg_dir / "state" / "runs" / p2["runId"] / "candidates.json").write_text(
                json.dumps({"schemaVersion": 1, "runId": p2["runId"], "operations": [], "proposals": []}), encoding="utf-8"
            )
            dream.apply(str(cfg_dir), run_id=p2["runId"], now_ts=old_t + 2030)

            # fileSize < byteOffset rewind resets offset to 0 cleanly
            tx.write_text(
                json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:02:00Z", "content": "Rewound content"}) + "\n",
                encoding="utf-8",
            )
            os.utime(tx, (old_t + 2500, old_t + 2500))
            p3 = dream.prepare(str(cfg_dir), now_ts=old_t + 4000)
            self.assertEqual(p3["status"], "READY")
            pkt3 = json.loads((cfg_dir / "state" / "runs" / p3["runId"] / p3["packets"][0]["packetPath"]).read_text(encoding="utf-8"))
            self.assertEqual(pkt3["sessions"][0]["startByteOffset"], 0)
            (cfg_dir / "state" / "runs" / p3["runId"] / "candidates.json").write_text(
                json.dumps({"schemaVersion": 1, "runId": p3["runId"], "operations": [], "proposals": []}), encoding="utf-8"
            )
            dream.apply(str(cfg_dir), run_id=p3["runId"], now_ts=old_t + 4010)

            # 30-day inactivity retires session & unlinks sessions/<id>.json; recreating session file reactivates!
            idle_retire = dream.prepare(str(cfg_dir), now_ts=old_t + 40_000_000)
            self.assertEqual(idle_retire["status"], "IDLE")
            self.assertFalse((sess_dir / "c-slice.json").exists())
            ds_ret = store.load_dream_state(str(cfg_dir / "state"))
            self.assertTrue(ds_ret["cursors"]["c-slice"]["retired"])

            # Recreate session file after new transcript write -> retired flips back to False
            tx.write_text(tx.read_text(encoding="utf-8") + json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:05:00Z", "content": "Resumed chat"}) + "\n", encoding="utf-8")
            os.utime(tx, (old_t + 40_000_100, old_t + 40_000_100))
            (sess_dir / "c-slice.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "conversationId": "c-slice",
                        "transcriptPath": str(tx),
                        "cwd": "",
                        "workspacePaths": [],
                        "projectIds": [],
                        "remoteKeys": {},
                        "registeredAt": "2023-11-15T00:00:00Z",
                    }
                ),
                encoding="utf-8",
            )
            p4 = dream.prepare(str(cfg_dir), now_ts=old_t + 40_001_500)
            self.assertEqual(p4["status"], "READY")
            (cfg_dir / "state" / "runs" / p4["runId"] / "candidates.json").write_text(
                json.dumps({"schemaVersion": 1, "runId": p4["runId"], "operations": [], "proposals": []}), encoding="utf-8"
            )
            dream.apply(str(cfg_dir), run_id=p4["runId"], now_ts=old_t + 40_001_510)
            ds_resumed = store.load_dream_state(str(cfg_dir / "state"))
            self.assertFalse(ds_resumed["cursors"]["c-slice"]["retired"])

    def test_sanitizer_review_bypasses_ipv6_dates_and_quarantine_sanitization(self) -> None:
        text = "\n".join(
            [
                "API_KEY=<REDACTED:A>realSecret123",
                "Cookie: <REDACTED:A> session=realSecret123",
                "Authorization: Bearer <REDACTED:A>realSecret",
                "Updated 2024-01-01 by user",
                "Visa notification dated 2026-12-12",
                "https://user:pass@[::1]:8080/db",
                "contact phone owner@my-example.com +1 415 555 0100",
            ]
        )
        sanitized, findings = sanitizer.sanitize_text(text, blocklist=["User2024"])
        self.assertNotIn("realSecret123", sanitized)
        self.assertNotIn("realSecret", sanitized)
        self.assertIn("2024-01-01", sanitized)
        self.assertIn("Visa notification dated 2026-12-12", sanitized)
        self.assertIn("[::1]:8080", sanitized)
        self.assertNotIn("415 555 0100", sanitized)

        with tempfile.TemporaryDirectory() as td:
            sanitizer.append_quarantine_entries(
                td,
                [{"operation": "op\ninjected: API_KEY=rawSecret999", "ruleId": "POLICY\nBAD", "category": "policy", "redactedPreview": "line1\nrawSecret888"}],
                now_iso="2026-12-12T00:00:00Z",
            )
            qtxt = (Path(td) / "quarantine.md").read_text(encoding="utf-8")
            self.assertNotIn("rawSecret999", qtxt)
            self.assertNotIn("rawSecret888", qtxt)
            data_lines = [ln for ln in qtxt.splitlines() if ln.startswith("- [")]
            self.assertEqual(len(data_lines), 1)

    def test_max_run_bytes_no_double_count_zero_rec_cross_session_ttl_adoption_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir, mem_dir, _ = self._setup_env(root)
            cfg_data = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
            cfg_data["maxRunPacketBytes"] = 1000
            (cfg_dir / "config.json").write_text(json.dumps(cfg_data), encoding="utf-8")
            sess_dir = cfg_dir / "state" / "sessions"
            sess_dir.mkdir(parents=True)
            old_t = 1_700_000_000.0

            # Three 300B turns = 900B <= 1000B in one session: ALL 3 must pack without double-counting sess_bytes!
            tx_multi = root / "pack3.jsonl"
            lines_3 = [
                json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:00:00Z", "content": f"M{i} " + ("X" * 290)})
                for i in range(3)
            ]
            tx_multi.write_text("\n".join(lines_3) + "\n", encoding="utf-8")
            os.utime(tx_multi, (old_t, old_t))
            (sess_dir / "c-m3.json").write_text(
                json.dumps({"schemaVersion": 1, "conversationId": "c-m3", "transcriptPath": str(tx_multi), "cwd": "", "workspacePaths": [], "projectIds": [], "remoteKeys": {}, "registeredAt": "2026-12-12T00:00:00Z"}),
                encoding="utf-8",
            )
            p_pack = dream.prepare(str(cfg_dir), now_ts=old_t + 2000)
            self.assertEqual(p_pack["status"], "READY")
            self.assertEqual(p_pack["backlogSessions"], 0)
            pkt_m3 = json.loads((cfg_dir / "state" / "runs" / p_pack["runId"] / p_pack["packets"][0]["packetPath"]).read_text(encoding="utf-8"))
            self.assertEqual(len(pkt_m3["sessions"][0]["turns"]), 3)
            dream.abort_run(str(cfg_dir), run_id=p_pack["runId"])

            # abort --run <nonexistent> exits 2 when no active lease exists
            rc_ab_missing, _ = dream.abort_run(str(cfg_dir), run_id="missing-id")
            self.assertEqual(rc_ab_missing, 2)

            # Session 1 with unrecognized type + Session 2 valid keeps zeroRecognizedOnNonEmpty=True!
            tx_unk = root / "unk.jsonl"
            tx_unk.write_text(json.dumps({"type": "NEW_EVENT_V99", "foo": 1}) + "\n", encoding="utf-8")
            os.utime(tx_unk, (old_t, old_t))
            (sess_dir / "a-unk.json").write_text(
                json.dumps({"schemaVersion": 1, "conversationId": "a-unk", "transcriptPath": str(tx_unk), "cwd": "", "workspacePaths": [], "projectIds": [], "remoteKeys": {}, "registeredAt": "2026-12-12T00:00:00Z"}),
                encoding="utf-8",
            )
            local_ws = root / "visa-local"
            local_ws.mkdir()
            tx_loc = root / "loc.jsonl"
            tx_loc.write_text(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:00:00Z", "content": "Local pending turn."}) + "\n", encoding="utf-8")
            os.utime(tx_loc, (old_t + 1950, old_t + 1950))  # inside quiet window!
            (sess_dir / "z-loc.json").write_text(
                json.dumps({"schemaVersion": 1, "conversationId": "z-loc", "transcriptPath": str(tx_loc), "cwd": str(local_ws), "workspacePaths": [str(local_ws)], "projectIds": [], "remoteKeys": {}, "registeredAt": "2026-12-12T00:10:00Z"}),
                encoding="utf-8",
            )
            p_mixed = dream.prepare(str(cfg_dir), tier="synced", now_ts=old_t + 2000)
            ds_mixed = store.load_dream_state(str(cfg_dir / "state"))
            self.assertTrue(ds_mixed["health"]["zeroRecognizedOnNonEmpty"])
            self.assertEqual(ds_mixed["health"]["oldestPendingAt"], "2026-12-12T00:10:00Z")

            # Crash-window Memory-Run-Id trailer adoption past 2h TTL + collect_expired_runs keeps lease!
            run_id = p_mixed["runId"]
            pkt_s = p_mixed["packets"][0]
            s_turn = json.loads((cfg_dir / "state" / "runs" / run_id / pkt_s["packetPath"]).read_text(encoding="utf-8"))["sessions"][0]["turns"][0]["turnId"]
            (cfg_dir / "state" / "runs" / run_id / "candidates.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "runId": run_id,
                        "operations": [
                            {"packetId": pkt_s["packetId"], "op": "upsert_topic", "projectId": pkt_s["projectId"], "slug": "ttl-topic", "title": "TTL Topic", "summary": "S.", "anchors": [], "bodyMarkdown": "- Body.\n", "provenance": "user_explicit", "sourceTurnIds": [s_turn]}
                        ],
                        "proposals": [],
                    }
                ),
                encoding="utf-8",
            )
            (mem_dir / "topics" / "ttl-topic.md").write_text(
                store.render_topic_markdown("TTL Topic", {"schema_version": 1, "scope": "global", "updated": "2026-12-12", "status": "active", "summary": "S.", "anchors": []}, "- Body.\n"),
                encoding="utf-8",
            )
            pre_sha, _ = git_ops.stage_and_commit_paths(
                str(mem_dir),
                ["topics/ttl-topic.md"],
                git_ops.format_dream_commit_message(run_id=run_id, sessions_processed=1, topics_updated=["topics/ttl-topic.md"]),
            )
            # Even 5h past TTL (old_t + 25000), collect_expired_runs and dream.prepare MUST NOT wipe it, and apply succeeds!
            p_blocked = dream.prepare(str(cfg_dir), now_ts=old_t + 25000)
            self.assertEqual(p_blocked["exitCode"], 2)
            rc_ttl, res_ttl = dream.apply(str(cfg_dir), run_id=run_id, now_ts=old_t + 25010)
            self.assertEqual(rc_ttl, 0, res_ttl)
            self.assertEqual(res_ttl["committedSha"], pre_sha)

            # Stale ProcessLock recovery with dead PID
            lock_path = cfg_dir / "state" / "dream.proc.lock"
            lock_path.write_text(json.dumps({"pid": 99999999, "acquiredAt": "2026-12-12T00:00:00Z"}), encoding="utf-8")
            with dream.ProcessLock(str(cfg_dir / "state")):
                self.assertTrue(lock_path.is_file())

            # archive_topic (existing succeeds + missing quarantines as POLICY-MISSING-TARGET)
            with open(tx_multi, "a", encoding="utf-8") as af:
                af.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "created_at": "2026-12-12T00:20:00Z", "content": "Archive ttl topic please."}) + "\n")
            os.utime(tx_multi, (old_t, old_t))
            p_arch = dream.prepare(str(cfg_dir), tier="synced", now_ts=old_t + 26000)
            self.assertEqual(p_arch["status"], "READY")
            run_a = p_arch["runId"]
            t_id_a = json.loads((cfg_dir / "state" / "runs" / run_a / p_arch["packets"][0]["packetPath"]).read_text(encoding="utf-8"))["sessions"][0]["turns"][0]["turnId"]
            (cfg_dir / "state" / "runs" / run_a / "candidates.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "runId": run_a,
                        "operations": [
                            {"packetId": p_arch["packets"][0]["packetId"], "op": "archive_topic", "projectId": "_global", "slug": "ttl-topic", "provenance": "user_explicit", "sourceTurnIds": [t_id_a]},
                            {"packetId": p_arch["packets"][0]["packetId"], "op": "archive_topic", "projectId": "_global", "slug": "nonexistent", "provenance": "user_explicit", "sourceTurnIds": [t_id_a]},
                        ],
                        "proposals": [],
                    }
                ),
                encoding="utf-8",
            )
            rc_a, res_a = dream.apply(str(cfg_dir), run_id=run_a, now_ts=old_t + 26010)
            self.assertEqual(rc_a, 0, res_a)
            self.assertEqual(res_a["appliedOps"], 1)
            self.assertEqual(res_a["quarantinedOps"], 1)
            self.assertIn("status: archived", (mem_dir / "topics" / "ttl-topic.md").read_text(encoding="utf-8"))

    def test_project_bind_promote_migrate_validation_and_rollback_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_dir, mem_dir, _ = self._setup_env(root)

            # Invalid IDs rejected
            for bad_id in ("../topics", "_global", "con", "BadCase"):
                rc_b, _ = dream.project_bind(str(cfg_dir), bad_id, str(root / "dir"))
                self.assertEqual(rc_b, 2, bad_id)

            rc_same, _ = dream.project_migrate(str(cfg_dir), "demo-111111", "demo-111111")
            self.assertEqual(rc_same, 2)

            # project_promote commit failure leaves local-projects/<id> intact!
            lp = mem_dir / "local-projects" / "fin-111111"
            lp.mkdir(parents=True)
            (lp / "tax.md").write_text(
                store.render_topic_markdown("Tax", {"schema_version": 1, "scope": "project", "updated": "2026-12-12", "status": "active", "summary": "S", "anchors": []}, "Keep me.\n"),
                encoding="utf-8",
            )
            with mock.patch("portable_memory.git_ops.stage_and_commit_paths", return_value=(None, "simulated commit err")):
                rc_fail, _ = dream.project_promote(str(cfg_dir), "fin-111111")
                self.assertEqual(rc_fail, 2)
            self.assertTrue((lp / "tax.md").is_file())
            self.assertFalse((mem_dir / "projects" / "fin-111111").exists())

            # Clean promote succeeds, then project_migrate commit failure leaves Plane 2 config untouched!
            rc_ok, _ = dream.project_promote(str(cfg_dir), "fin-111111")
            self.assertEqual(rc_ok, 0)
            dream.project_exclude(str(cfg_dir), "fin-111111")
            with mock.patch("portable_memory.git_ops.stage_and_commit_paths", return_value=(None, "simulated migrate err")):
                rc_mf, _ = dream.project_migrate(str(cfg_dir), "fin-111111", "fin-222222")
                self.assertEqual(rc_mf, 2)
            self.assertTrue((mem_dir / "projects" / "fin-111111" / "tax.md").is_file())
            cfg_after = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg_after["excludedProjects"], ["fin-111111"])


if __name__ == "__main__":
    unittest.main()
