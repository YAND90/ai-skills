"""Standalone CLI entrypoint for portable-memory (Section B contract)."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

sys.dont_write_bytecode = True

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from portable_memory import dream, exporters, git_ops, governance, sanitizer, store  # noqa: E402
from portable_memory._hotpath import (  # noqa: E402
    DEFAULT_CONFIG,
    SCHEMA_VERSION,
    atomic_write_json,
    atomic_write_text,
    canonicalize_fs_path,
    load_config,
    load_json_dict,
    reconfigure_stdio_utf8,
    resolve_config_path,
    validate_inject_budgets_strict,
)


def _emit(payload: dict[str, Any], fmt: str) -> None:
    if fmt == "json":
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        return
    status = payload.get("status", "")
    lines = [f"[{status}]" if status else "[portable-memory]"]
    if payload.get("error"):
        lines.append(f"Error: {payload['error']}")
    for k, v in payload.items():
        if k in ("status", "error", "exitCode"):
            continue
        lines.append(f"  {k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}")
    sys.stdout.write("\n".join(lines) + "\n")


def _cmd_setup(args: argparse.Namespace) -> int:
    if sys.version_info < (3, 12):
        _emit({"status": "ERROR", "error": "Python >= 3.12 is required."}, args.format)
        return 2

    cfg_path, cfg_dir = resolve_config_path()
    if os.path.exists(cfg_path) and not args.force:
        _emit({"status": "ERROR", "error": f"config.json already exists at {cfg_path}; pass --force to overwrite."}, args.format)
        return 2

    existing_cfg = load_config(cfg_path) if os.path.exists(cfg_path) else None
    mem_dir_raw = args.memory_dir or (existing_cfg.get("memoryDir") if existing_cfg else "") or os.path.expanduser("~/portable-memory")
    mem_dir = canonicalize_fs_path(mem_dir_raw)

    mode = args.mode
    remote_url = args.remote
    if mode == "private-git":
        if not remote_url:
            _emit({"status": "ERROR", "error": "--mode private-git requires --remote <url>."}, args.format)
            return 2
        ok_priv, _, err_priv = git_ops.check_remote_privacy_url(
            remote_url, allow_non_github=args.allow_non_github_remote
        )
        if not ok_priv:
            _emit({"status": "ERROR", "error": err_priv}, args.format)
            return 2
    elif remote_url:
        ok_priv, _, err_priv = git_ops.check_remote_privacy_url(
            remote_url, allow_non_github=args.allow_non_github_remote
        )
        if not ok_priv:
            _emit({"status": "ERROR", "error": err_priv}, args.format)
            return 2

    new_cfg = dict(existing_cfg or DEFAULT_CONFIG)
    new_cfg["schemaVersion"] = SCHEMA_VERSION
    new_cfg["memoryDir"] = mem_dir
    new_cfg["storageMode"] = mode
    new_cfg["allowNonGithubRemote"] = bool(args.allow_non_github_remote)
    ok_b, err_b = validate_inject_budgets_strict(new_cfg["injectGlobalBytes"], new_cfg["injectProjectBytes"])
    if not ok_b:
        _emit({"status": "ERROR", "error": err_b}, args.format)
        return 2

    state_dir = os.path.join(cfg_dir, "state")
    try:
        with dream.ProcessLock(state_dir):
            ok_repo, err_repo = git_ops.init_memory_repo(
                mem_dir, remote_url=remote_url, remote_name=str(new_cfg.get("remoteName", "origin")), branch="main"
            )
            if not ok_repo:
                _emit({"status": "ERROR", "error": err_repo}, args.format)
                return 2

            os.makedirs(cfg_dir, exist_ok=True)
            atomic_write_json(cfg_path, new_cfg)
            store.apply_user_only_acl(cfg_path)

            blk_path = os.path.join(cfg_dir, "pii_blocklist.txt")
            if not os.path.exists(blk_path):
                atomic_write_text(
                    blk_path,
                    "# Local PII blocklist terms (exact substrings, minimum 4 chars, one per line)\n",
                )
            ok_acl, acl_err = store.apply_user_only_acl(blk_path)
            payload: dict[str, Any] = {
                "status": "CONFIGURED",
                "configPath": cfg_path,
                "memoryDir": mem_dir,
                "storageMode": mode,
                "blocklistPath": blk_path,
                "aclApplied": ok_acl,
            }
            if acl_err:
                payload["aclWarning"] = acl_err
            _emit(payload, args.format)
            return 0
    except dream.LockContentionError as exc:
        _emit({"status": "ERROR", "error": str(exc)}, args.format)
        return 2


def _load_mem_ctx(args: argparse.Namespace) -> tuple[dict[str, Any] | None, str, str, str]:
    """Load config.json and verify memoryDir exists on disk; returns (cfg_or_None, cfg_dir, state_dir, mem_dir)."""
    cfg_path, cfg_dir = resolve_config_path()
    cfg = load_config(cfg_path)
    if not cfg or not cfg.get("memoryDir"):
        _emit({"status": "ERROR", "error": "Missing config.json; run setup first."}, args.format)
        return None, cfg_dir, "", ""
    mem_dir = canonicalize_fs_path(str(cfg["memoryDir"]))
    if not os.path.isdir(mem_dir):
        _emit({"status": "ERROR", "error": f"memoryDir does not exist: {mem_dir}"}, args.format)
        return None, cfg_dir, "", mem_dir
    return cfg, cfg_dir, os.path.join(cfg_dir, "state"), mem_dir


def _cmd_review(args: argparse.Namespace) -> int:
    cfg, cfg_dir, state_dir, mem_dir = _load_mem_ctx(args)
    if cfg is None:
        return 2
    blocklist = sanitizer.load_blocklist(os.path.join(cfg_dir, "pii_blocklist.txt"))
    remote = args.remote or str(cfg.get("remoteName") or "origin")
    branch = args.branch

    if args.squash:
        try:
            with dream.ProcessLock(state_dir):
                blocking, reason = dream.is_lease_blocking(dream.read_active_lease(state_dir), memory_dir=mem_dir)
                if blocking:
                    _emit({"status": "ERROR", "error": reason}, args.format)
                    return 2
                rc, res = git_ops.squash_unpushed_commits(
                    mem_dir, remote_name=remote, branch=branch, blocklist=blocklist
                )
                _emit(res, args.format)
                return rc
        except dream.LockContentionError as exc:
            _emit({"status": "ERROR", "error": str(exc)}, args.format)
            return 2

    _, shas, mode = git_ops.list_unpushed_range(mem_dir, remote, branch)
    findings = git_ops.scan_commit_shas(mem_dir, shas, blocklist)
    ds = store.load_dream_state(state_dir)
    q_path = os.path.join(state_dir, "quarantine.md")
    q_count = 0
    if os.path.isfile(q_path):
        try:
            with open(q_path, "r", encoding="utf-8", errors="replace") as f:
                q_count = sum(1 for ln in f if ln.startswith("- ["))
        except OSError:
            pass
    payload = {
        "status": "FINDINGS" if findings else "CLEAN",
        "rangeMode": mode,
        "unpushedCommits": len(shas),
        "findings": findings,
        "quarantineEntries": q_count,
        "openProposals": governance.count_open_proposals(mem_dir),
        "deadLetter": ds.get("deadLetter") or {},
    }
    _emit(payload, args.format)
    return 1 if findings else 0


def _cmd_push(args: argparse.Namespace) -> int:
    cfg, cfg_dir, state_dir, mem_dir = _load_mem_ctx(args)
    if cfg is None:
        return 2
    if cfg.get("storageMode") == "local":
        _emit({"status": "ERROR", "error": "Cannot push when storageMode is 'local'."}, args.format)
        return 2

    blocklist = sanitizer.load_blocklist(os.path.join(cfg_dir, "pii_blocklist.txt"))
    remote = args.remote or str(cfg.get("remoteName") or "origin")
    branch = args.branch

    try:
        with dream.ProcessLock(state_dir):
            blocking, reason = dream.is_lease_blocking(dream.read_active_lease(state_dir), memory_dir=mem_dir)
            if blocking:
                _emit({"status": "ERROR", "error": reason}, args.format)
                return 2
            cur_branch = git_ops.get_current_branch(mem_dir)
            if cur_branch != branch:
                _emit({"status": "ERROR", "error": f"Current branch {cur_branch!r} != {branch!r}."}, args.format)
                return 2
            clean, dirty = git_ops.is_clean_tree(mem_dir)
            if not clean:
                _emit({"status": "ERROR", "error": f"Working tree is dirty: {dirty}"}, args.format)
                return 2

            ok_priv, _, err_priv = git_ops.verify_push_urls_private(
                mem_dir,
                remote,
                allow_non_github=bool(cfg.get("allowNonGithubRemote", False)),
                offline=False,
            )
            if not ok_priv:
                _emit({"status": "ERROR", "error": err_priv}, args.format)
                return 2

            _, shas, mode = git_ops.list_unpushed_range(mem_dir, remote, branch)
            if mode.endswith("_diverged"):
                _emit({"status": "ERROR", "error": "Local history has diverged from remote branch."}, args.format)
                return 2
            hits = git_ops.scan_commit_shas(mem_dir, shas, blocklist)
            if hits:
                _emit({"status": "FINDINGS", "unpushedCommits": len(shas), "findings": hits}, args.format)
                return 1

            if args.dry_run:
                _emit({"status": "DRY_RUN", "remote": remote, "branch": branch, "unpushedCommits": len(shas)}, args.format)
                return 0

            p_push = git_ops.run_git(mem_dir, ["push", "-u", remote, branch], timeout=60)
            if p_push.returncode != 0:
                _emit({"status": "ERROR", "error": p_push.stderr.strip() or p_push.stdout.strip() or "git push failed"}, args.format)
                return 2
            _emit({"status": "PUSHED", "remote": remote, "branch": branch, "unpushedCommits": len(shas)}, args.format)
            return 0
    except dream.LockContentionError as exc:
        _emit({"status": "ERROR", "error": str(exc)}, args.format)
        return 2


def _cmd_status(args: argparse.Namespace) -> int:
    cfg, cfg_dir, state_dir, mem_dir = _load_mem_ctx(args)
    if cfg is None:
        return 2
    ds = store.load_dream_state(state_dir)
    health = ds.get("health") or {}
    blocklist = sanitizer.load_blocklist(os.path.join(cfg_dir, "pii_blocklist.txt"))

    # Latency p95 from events.jsonl
    durations: list[float] = []
    ev_path = os.path.join(state_dir, "events.jsonl")
    if os.path.isfile(ev_path):
        try:
            with open(ev_path, "r", encoding="utf-8", errors="replace") as f:
                for raw in f:
                    try:
                        rec = json.loads(raw)
                        if rec.get("event") == "session_start" and isinstance(rec.get("durationMs"), (int, float)):
                            durations.append(float(rec["durationMs"]))
                    except ValueError:
                        continue
        except OSError:
            pass
    p95_ms = None
    if durations:
        durations.sort()
        idx = max(0, math.ceil(0.95 * len(durations)) - 1)
        p95_ms = round(durations[idx], 2)

    # Pending sessions count
    pending_count = 0
    sess_dir = os.path.join(state_dir, "sessions")
    cursors = ds.get("cursors") or {}
    if os.path.isdir(sess_dir):
        for entry in os.scandir(sess_dir):
            if entry.is_file() and entry.name.endswith(".json"):
                sd = load_json_dict(entry.path)
                if not sd:
                    continue
                txp = str(sd.get("transcriptPath") or "")
                cid = str(sd.get("conversationId") or "")
                off = int((cursors.get(cid) or {}).get("byteOffset") or 0)
                if txp and os.path.isfile(txp):
                    try:
                        if os.path.getsize(txp) > off:
                            pending_count += 1
                    except OSError:
                        pass

    remote_name = str(cfg.get("remoteName") or "origin")
    _, unpushed_shas, _ = git_ops.list_unpushed_range(mem_dir, remote_name, "main")
    unpushed_hits = git_ops.scan_commit_shas(mem_dir, unpushed_shas, blocklist)

    if cfg.get("storageMode") == "local":
        priv_status = "not-applicable"
        priv_ok = True
        priv_err = None
    else:
        priv_ok, priv_status, priv_err = git_ops.verify_push_urls_private(
            mem_dir,
            remote_name,
            allow_non_github=bool(cfg.get("allowNonGithubRemote", False)),
            offline=args.offline,
        )

    dead_letter = ds.get("deadLetter") or {}
    unknown_types = health.get("unknownTranscriptTypes") or {}
    zero_rec = bool(health.get("zeroRecognizedOnNonEmpty"))
    unhealthy = (
        health.get("lastStatus") == "error"
        or bool(dead_letter)
        or bool(unknown_types)
        or zero_rec
        or bool(unpushed_hits)
        or (not args.offline and not priv_ok)
    )
    payload: dict[str, Any] = {
        "status": "UNHEALTHY" if unhealthy else "OK",
        "health": health,
        "sessionStartP95Ms": p95_ms,
        "pendingSessions": pending_count,
        "deadLetterCount": len(dead_letter),
        "unknownTranscriptTypes": unknown_types,
        "zeroRecognizedOnNonEmpty": zero_rec,
        "unpushedCommits": len(unpushed_shas),
        "unpushedFindings": len(unpushed_hits),
        "remotePrivacy": priv_status,
    }
    if priv_err and not args.offline:
        payload["remotePrivacyError"] = priv_err
    _emit(payload, args.format)
    return 1 if unhealthy else 0


def _build_parser() -> argparse.ArgumentParser:
    fmt = argparse.ArgumentParser(add_help=False)
    fmt.add_argument("--format", choices=["text", "json"], default="text")

    parser = argparse.ArgumentParser(prog="pm_cli.py", description="Portable Markdown Memory CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    # setup
    p_setup = sub.add_parser("setup", parents=[fmt])
    p_setup.add_argument("--memory-dir", default=None)
    p_setup.add_argument("--mode", choices=["local", "private-git"], default="local")
    p_setup.add_argument("--remote", default=None)
    p_setup.add_argument("--allow-non-github-remote", action="store_true")
    p_setup.add_argument("--force", action="store_true")

    # dream
    p_dream = sub.add_parser("dream")
    d_sub = p_dream.add_subparsers(dest="dream_cmd", required=True)

    p_dp = d_sub.add_parser("prepare", parents=[fmt])
    p_dp.add_argument("--tier", choices=["all", "synced", "local-only"], default="all")
    p_dp.add_argument("--include-active", action="store_true")

    p_da = d_sub.add_parser("apply", parents=[fmt])
    p_da.add_argument("--run", required=True)
    p_da.add_argument("--candidates", action="append", default=None)
    p_da.add_argument("--force-compact", action="store_true")
    p_da.add_argument("--dry-run", action="store_true")

    p_dab = d_sub.add_parser("abort", parents=[fmt])
    p_dab.add_argument("--run", default=None)
    p_dab.add_argument("--force", action="store_true")

    p_dl = d_sub.add_parser("retry-dead-letter", parents=[fmt])
    p_dl.add_argument("conversation_id", nargs="?", default=None)
    p_dl.add_argument("--all", action="store_true")

    # review
    p_rev = sub.add_parser("review", parents=[fmt])
    p_rev.add_argument("--squash", action="store_true")
    p_rev.add_argument("--remote", default=None)
    p_rev.add_argument("--branch", default="main")

    # push
    p_push = sub.add_parser("push", parents=[fmt])
    p_push.add_argument("--remote", default=None)
    p_push.add_argument("--branch", default="main")
    p_push.add_argument("--dry-run", action="store_true")

    # status
    p_st = sub.add_parser("status", parents=[fmt])
    p_st.add_argument("--offline", action="store_true")

    # project
    p_proj = sub.add_parser("project")
    pr_sub = p_proj.add_subparsers(dest="project_cmd", required=True)

    pr_sub.add_parser("list", parents=[fmt])
    p_pb = pr_sub.add_parser("bind", parents=[fmt])
    p_pb.add_argument("id")
    p_pb.add_argument("path", nargs="?", default=None)

    p_pp = pr_sub.add_parser("promote", parents=[fmt])
    p_pp.add_argument("id")

    p_pm = pr_sub.add_parser("migrate", parents=[fmt])
    p_pm.add_argument("old_id")
    p_pm.add_argument("new_id")
    p_pm.add_argument("--remote-key", default=None)

    p_pe = pr_sub.add_parser("exclude", parents=[fmt])
    p_pe.add_argument("id")
    p_pe.add_argument("--undo", action="store_true")

    # cursor
    p_cur = sub.add_parser("cursor")
    c_sub = p_cur.add_subparsers(dest="cursor_cmd", required=True)
    p_cr = c_sub.add_parser("reset", parents=[fmt])
    p_cr.add_argument("--since", required=True)

    # scan
    p_sc = sub.add_parser("scan", parents=[fmt])
    p_sc.add_argument("path")

    # export
    p_exp = sub.add_parser("export", parents=[fmt])
    p_exp.add_argument("--target", choices=["codex"], required=True)
    p_exp.add_argument("--dry-run", action="store_true")
    p_exp.add_argument("--output", default=None)

    # proposals
    p_props = sub.add_parser("proposals")
    prp_sub = p_props.add_subparsers(dest="proposals_cmd", required=True)
    p_pl = prp_sub.add_parser("list", parents=[fmt])
    p_pl.add_argument("--status", choices=["open", "accepted", "dismissed"], default=None)
    p_pa = prp_sub.add_parser("accept", parents=[fmt])
    p_pa.add_argument("id")
    p_pd = prp_sub.add_parser("dismiss", parents=[fmt])
    p_pd.add_argument("id")

    return parser


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdio_utf8()
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    cmd = args.command
    if cmd == "setup":
        return _cmd_setup(args)
    if cmd == "dream":
        _, cfg_dir = resolve_config_path()
        if args.dream_cmd == "prepare":
            res = dream.prepare(cfg_dir, tier=args.tier, include_active=args.include_active)
            _emit(res, args.format)
            return int(res.get("exitCode", 0))
        if args.dream_cmd == "apply":
            rc, res = dream.apply(
                cfg_dir,
                run_id=args.run,
                candidates_paths=args.candidates,
                force_compact=args.force_compact,
                dry_run=args.dry_run,
            )
            _emit(res, args.format)
            return rc
        if args.dream_cmd == "abort":
            rc, res = dream.abort_run(cfg_dir, run_id=args.run, force=args.force)
            _emit(res, args.format)
            return rc
        if args.dream_cmd == "retry-dead-letter":
            rc, res = dream.retry_dead_letter(cfg_dir, conv_id=args.conversation_id, clear_all=args.all)
            _emit(res, args.format)
            return rc
    if cmd == "review":
        return _cmd_review(args)
    if cmd == "push":
        return _cmd_push(args)
    if cmd == "status":
        return _cmd_status(args)
    if cmd == "project":
        cfg_path, cfg_dir = resolve_config_path()
        if args.project_cmd == "list":
            cfg, _, _, mem_dir = _load_mem_ctx(args)
            if cfg is None:
                return 2
            items = store.list_project_inventory(mem_dir, cfg_dir)
            _emit({"status": "OK", "projects": items}, args.format)
            return 0
        if args.project_cmd == "bind":
            rc, res = dream.project_bind(cfg_dir, args.id, args.path or os.getcwd())
            _emit(res, args.format)
            return rc
        if args.project_cmd == "promote":
            rc, res = dream.project_promote(cfg_dir, args.id)
            _emit(res, args.format)
            return rc
        if args.project_cmd == "migrate":
            rc, res = dream.project_migrate(cfg_dir, args.old_id, args.new_id, remote_key=args.remote_key)
            _emit(res, args.format)
            return rc
        if args.project_cmd == "exclude":
            rc, res = dream.project_exclude(cfg_dir, args.id, undo=args.undo)
            _emit(res, args.format)
            return rc
    if cmd == "cursor" and args.cursor_cmd == "reset":
        _, cfg_dir = resolve_config_path()
        rc, res = dream.cursor_reset(cfg_dir, since=args.since)
        _emit(res, args.format)
        return rc
    if cmd == "scan":
        _, cfg_dir = resolve_config_path()
        blocklist = sanitizer.load_blocklist(os.path.join(cfg_dir, "pii_blocklist.txt"))
        hits = [h.to_dict() for h in sanitizer.scan_path(args.path, blocklist=blocklist)]
        _emit({"status": "FINDINGS" if hits else "CLEAN", "findings": hits}, args.format)
        return 1 if hits else 0
    if cmd == "export":
        _, cfg_dir = resolve_config_path()
        if args.target == "codex":
            rc, res = exporters.export_codex(cfg_dir, dry_run=args.dry_run, output_path=args.output)
            _emit(res, args.format)
            return rc
        return 2
    if cmd == "proposals":
        _, cfg_dir = resolve_config_path()
        if args.proposals_cmd == "list":
            rc, res = governance.list_proposals(cfg_dir, status=args.status)
            _emit(res, args.format)
            return rc
        if args.proposals_cmd == "accept":
            rc, res = governance.set_proposal_status(cfg_dir, args.id, new_status="accepted")
            _emit(res, args.format)
            return rc
        if args.proposals_cmd == "dismiss":
            rc, res = governance.set_proposal_status(cfg_dir, args.id, new_status="dismissed")
            _emit(res, args.format)
            return rc

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
