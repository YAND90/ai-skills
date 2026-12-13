"""Git & GitHub CLI wrappers with strict UTF-8, trailer aggregation, and fail-closed safety."""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Callable

from portable_memory import sanitizer
from portable_memory._hotpath import SCANNER_VERSION, atomic_write_text, format_utc_iso

_ZERO_OID = "0" * 40


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("LC_ALL", "C")
    return env


def run_git(
    repo_dir: str,
    args: list[str],
    *,
    input_text: str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Run git in repo_dir with core.quotePath=false and UTF-8 text I/O."""
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=repo_dir,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        timeout=timeout,
        check=False,
    )


def run_git_bytes(
    repo_dir: str,
    args: list[str],
    *,
    timeout: int = 30,
) -> subprocess.CompletedProcess[bytes]:
    """Run git returning raw binary stdout (used for -z path output and cat-file blob)."""
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=repo_dir,
        capture_output=True,
        env=_git_env(),
        timeout=timeout,
        check=False,
    )


def get_head_sha(repo_dir: str) -> str | None:
    p = run_git(repo_dir, ["rev-parse", "--verify", "HEAD"])
    if p.returncode != 0:
        return None
    sha = p.stdout.strip()
    return sha or None


def get_current_branch(repo_dir: str) -> str | None:
    p = run_git(repo_dir, ["symbolic-ref", "--short", "-q", "HEAD"])
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def is_clean_tree(repo_dir: str) -> tuple[bool, str]:
    p = run_git(repo_dir, ["status", "--porcelain"])
    if p.returncode != 0:
        return False, p.stderr.strip() or "git status failed"
    out = p.stdout.strip()
    return (out == ""), out


def is_merge_or_rebase_in_progress(repo_dir: str) -> bool:
    p = run_git(repo_dir, ["rev-parse", "--git-dir"])
    if p.returncode != 0:
        return False
    gdir = p.stdout.strip()
    if not os.path.isabs(gdir):
        gdir = os.path.join(repo_dir, gdir)
    return os.path.exists(os.path.join(gdir, "MERGE_HEAD")) or os.path.exists(os.path.join(gdir, "REBASE_HEAD"))


def _ensure_git_identity(repo_dir: str) -> None:
    for key, fallback in (("user.name", "Portable Memory"), ("user.email", "portable-memory@localhost")):
        p = run_git(repo_dir, ["config", "--get", key])
        if p.returncode != 0 or not p.stdout.strip():
            run_git(repo_dir, ["config", "--local", key, fallback])


def init_memory_repo(
    repo_dir: str,
    *,
    remote_url: str | None = None,
    remote_name: str = "origin",
    branch: str = "main",
) -> tuple[bool, str | None]:
    """Initialize <memoryDir> on main with scaffold files and initial commit if empty."""
    os.makedirs(repo_dir, exist_ok=True)
    if not os.path.exists(os.path.join(repo_dir, ".git")):
        p = run_git(repo_dir, ["init", "-b", branch])
        if p.returncode != 0:
            p2 = run_git(repo_dir, ["init"])
            if p2.returncode != 0:
                return False, p2.stderr.strip() or p.stderr.strip()
            run_git(repo_dir, ["checkout", "-B", branch])

    _ensure_git_identity(repo_dir)
    if remote_url:
        existing = run_git(repo_dir, ["remote", "get-url", remote_name])
        if existing.returncode == 0:
            run_git(repo_dir, ["remote", "set-url", remote_name, remote_url])
        else:
            run_git(repo_dir, ["remote", "add", remote_name, remote_url])

    ga = os.path.join(repo_dir, ".gitattributes")
    if not os.path.exists(ga):
        atomic_write_text(ga, "* text=auto eol=lf\n")
    gi = os.path.join(repo_dir, ".gitignore")
    if not os.path.exists(gi):
        atomic_write_text(gi, "local-projects/\n")
    reg = os.path.join(repo_dir, ".portable-memory.json")
    if not os.path.exists(reg):
        atomic_write_text(reg, json.dumps({"schemaVersion": 1, "projects": {}}, indent=2) + "\n")

    if get_head_sha(repo_dir) is None:
        from portable_memory import store

        g_mem = os.path.join(repo_dir, "MEMORY.md")
        g_arch = os.path.join(repo_dir, "topics", "index-archive.md")
        if not os.path.exists(g_mem) or not os.path.exists(g_arch):
            idx_md, arch_md = store.render_global_indexes(topics={}, projects={})
            if not os.path.exists(g_mem):
                atomic_write_text(g_mem, idx_md)
            if not os.path.exists(g_arch):
                atomic_write_text(g_arch, arch_md)
        sha, err = stage_and_commit_paths(
            repo_dir,
            [".gitattributes", ".gitignore", ".portable-memory.json", "MEMORY.md", "topics/index-archive.md"],
            "memory: initialize portable-memory",
        )
        if sha is None:
            return False, err
    return True, None


def format_dream_commit_message(
    *,
    run_id: str,
    sessions_processed: int,
    topics_updated: list[str],
    scanner_version: str = SCANNER_VERSION,
) -> str:
    """Format canonical dream apply commit message with Section A.10 trailers."""
    topics_str = ", ".join(sorted(set(topics_updated))) if topics_updated else "none"
    return (
        f"memory: dream {run_id}\n\n"
        f"Memory-Run-Id: {run_id}\n"
        f"Sessions-Processed: {sessions_processed}\n"
        f"Topics-Updated: {topics_str}\n"
        f"Scanner-Version: {scanner_version}\n"
    )


def format_squash_commit_message(
    *,
    date_str: str,
    commit_count: int,
    run_ids: list[str],
    sessions_processed: int,
    topics_updated: list[str],
    scanner_version: str = SCANNER_VERSION,
) -> str:
    """Format squashed commit message aggregating trailers cleanly."""
    run_str = ", ".join(run_ids) if run_ids else "none"
    topics_str = ", ".join(sorted(set(topics_updated))) if topics_updated else "none"
    return (
        f"memory: dream squash {date_str} ({commit_count} commits)\n\n"
        f"Memory-Run-Id: {run_str}\n"
        f"Sessions-Processed: {sessions_processed}\n"
        f"Topics-Updated: {topics_str}\n"
        f"Scanner-Version: {scanner_version}\n"
    )


def parse_commit_trailers(commit_msg: str) -> dict[str, str]:
    """Parse git trailer Key: Value pairs from the trailing paragraph of a commit message."""
    normalized = commit_msg.replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = [b for b in normalized.split("\n\n") if b.strip()]
    if len(blocks) < 2:
        return {}
    out: dict[str, str] = {}
    for line in blocks[-1].splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip()
    return out


def check_head_for_run_trailer(
    repo_dir: str,
    run_id: str,
    base_head_sha: str | None,
) -> str | None:
    """Adopt HEAD SHA if HEAD already committed this runId atop base_head_sha (crash window)."""
    head_sha = get_head_sha(repo_dir)
    if not head_sha or head_sha == base_head_sha:
        return None
    p_parents = run_git(repo_dir, ["rev-list", "--parents", "-n", "1", "HEAD"])
    if p_parents.returncode != 0:
        return None
    tokens = p_parents.stdout.strip().split()
    parents = tokens[1:] if len(tokens) > 1 else []
    if base_head_sha is None:
        if parents:
            return None
    elif parents != [base_head_sha]:
        return None
    p_msg = run_git(repo_dir, ["log", "-n", "1", "--format=%B", "HEAD"])
    if p_msg.returncode != 0:
        return None
    trailers = parse_commit_trailers(p_msg.stdout)
    raw_runs = [x.strip() for x in trailers.get("Memory-Run-Id", "").split(",") if x.strip()]
    if run_id in raw_runs:
        return head_sha
    return None


def stage_and_commit_paths(
    repo_dir: str,
    rel_paths: list[str],
    commit_msg: str,
) -> tuple[str | None, str | None]:
    """Stage allowlisted rel_paths cleanly and commit once; returns (sha | 'NO_GIT_DIFF', err)."""
    clean_paths = sorted(
        {
            p.replace("\\", "/").lstrip("/")
            for p in rel_paths
            if p and not p.replace("\\", "/").lstrip("/").startswith("local-projects/")
        }
    )
    if not clean_paths:
        return "NO_GIT_DIFF", None

    # Track pre-existing status so partial failures roll back safely without touching unrelated files.
    head_exists = get_head_sha(repo_dir) is not None
    tracked_existing: set[str] = set()
    if head_exists:
        p_ls = run_git(repo_dir, ["ls-files", "--", *clean_paths])
        if p_ls.returncode == 0:
            tracked_existing = {ln.strip() for ln in p_ls.stdout.splitlines() if ln.strip()}

    def _rollback() -> None:
        if head_exists:
            run_git(repo_dir, ["reset", "HEAD", "--", *clean_paths])
            if tracked_existing:
                run_git(repo_dir, ["checkout", "--", *sorted(tracked_existing)])
        else:
            run_git(repo_dir, ["rm", "--cached", "-f", "-r", "--ignore-unmatch", "--", *clean_paths])
        for rp in clean_paths:
            if rp not in tracked_existing:
                abs_p = os.path.join(repo_dir, rp)
                if os.path.isfile(abs_p):
                    try:
                        os.unlink(abs_p)
                    except OSError:
                        pass

    try:
        p_add = run_git(repo_dir, ["add", "-A", "--", *clean_paths])
        if p_add.returncode != 0:
            _rollback()
            return None, p_add.stderr.strip() or "git add failed"
        p_diff = run_git(repo_dir, ["diff", "--cached", "--quiet"])
        if p_diff.returncode == 0:
            return "NO_GIT_DIFF", None
        _ensure_git_identity(repo_dir)
        p_commit = run_git(repo_dir, ["commit", "-F", "-"], input_text=commit_msg)
        if p_commit.returncode != 0:
            _rollback()
            return None, p_commit.stderr.strip() or p_commit.stdout.strip() or "git commit failed"
        sha = get_head_sha(repo_dir)
        return sha or "NO_GIT_DIFF", None
    except Exception as exc:
        _rollback()
        return None, str(exc)


def list_unpushed_range(
    repo_dir: str,
    remote_name: str,
    branch: str = "main",
) -> tuple[str | None, list[str], str]:
    """Return (base_sha_or_None, chronological_commit_shas, mode_label)."""
    head = get_head_sha(repo_dir)
    if not head:
        return None, [], "empty"

    for ref, mode in ((f"{remote_name}/{branch}", "remote_branch"), ("@{u}", "upstream")):
        p_base = run_git(repo_dir, ["rev-parse", "--verify", ref])
        if p_base.returncode == 0:
            base_sha = p_base.stdout.strip()
            p_rev = run_git(repo_dir, ["rev-list", "--reverse", f"{base_sha}..HEAD"])
            shas = [ln.strip() for ln in p_rev.stdout.splitlines() if ln.strip()]
            p_anc = run_git(repo_dir, ["merge-base", "--is-ancestor", base_sha, "HEAD"])
            if p_anc.returncode != 0:
                return base_sha, shas, f"{mode}_diverged"
            return base_sha, shas, mode

    p_all = run_git(repo_dir, ["rev-list", "--reverse", "HEAD"])
    shas = [ln.strip() for ln in p_all.stdout.splitlines() if ln.strip()]
    return None, shas, "unpushed_all"


def collect_commit_changed_blobs(repo_dir: str, commit_shas: list[str]) -> list[tuple[str, str, bytes]]:
    """Inspect changed non-deleted blobs across commit_shas using diff-tree -r --root -m + cat-file blob."""
    out: list[tuple[str, str, bytes]] = []
    seen_oid_path: set[tuple[str, str]] = set()
    for sha in commit_shas:
        p_dt = run_git_bytes(repo_dir, ["diff-tree", "--no-commit-id", "-r", "--root", "-m", "-z", sha])
        if p_dt.returncode != 0:
            continue
        raw = p_dt.stdout
        tokens = raw.split(b"\x00")
        i = 0
        while i < len(tokens):
            meta_tok = tokens[i]
            if not meta_tok:
                i += 1
                continue
            meta_str = meta_tok.decode("utf-8", errors="replace")
            if not meta_str.startswith(":"):
                i += 1
                continue
            parts = meta_str[1:].split()
            if len(parts) < 5 or i + 1 >= len(tokens):
                i += 1
                continue
            new_oid = parts[3]
            status = parts[4]
            if status.startswith(("R", "C")):
                if i + 2 >= len(tokens):
                    break
                path_str = tokens[i + 2].decode("utf-8", errors="replace")
                i += 3
            else:
                path_str = tokens[i + 1].decode("utf-8", errors="replace")
                i += 2
            if status.startswith("D") or new_oid == _ZERO_OID:
                continue
            if (new_oid, path_str) in seen_oid_path:
                continue
            seen_oid_path.add((new_oid, path_str))
            p_blob = run_git_bytes(repo_dir, ["cat-file", "blob", new_oid])
            if p_blob.returncode == 0:
                out.append((sha, path_str, p_blob.stdout))
    return out


def scan_commit_shas(
    repo_dir: str,
    commit_shas: list[str],
    blocklist: list[str],
) -> list[dict[str, Any]]:
    """Scan changed blobs in commit_shas returning sanitized finding dicts."""
    hits: list[dict[str, Any]] = []
    for sha, rel_path, blob in collect_commit_changed_blobs(repo_dir, commit_shas):
        for f in sanitizer.scan_bytes(blob, blocklist=blocklist, file_label=rel_path):
            d = f.to_dict()
            d["commitSha"] = sha[:12]
            hits.append(d)
    return hits


def scan_staged_blobs(repo_dir: str, blocklist: list[str]) -> list[dict[str, Any]]:
    """Scan staged blobs currently in git index (for --squash fail-closed verification)."""
    p_ls = run_git_bytes(repo_dir, ["ls-files", "-s", "-z"])
    if p_ls.returncode != 0:
        return []
    p_diff = run_git_bytes(repo_dir, ["diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z"])
    if p_diff.returncode != 0:
        return []
    staged_paths = {t.decode("utf-8", errors="replace") for t in p_diff.stdout.split(b"\x00") if t}
    if not staged_paths:
        return []
    hits: list[dict[str, Any]] = []
    for rec in p_ls.stdout.split(b"\x00"):
        if not rec:
            continue
        txt = rec.decode("utf-8", errors="replace")
        if "\t" not in txt:
            continue
        header, path_str = txt.split("\t", 1)
        if path_str not in staged_paths:
            continue
        fields = header.split()
        if len(fields) < 2:
            continue
        oid = fields[1]
        p_blob = run_git_bytes(repo_dir, ["cat-file", "blob", oid])
        if p_blob.returncode == 0:
            for f in sanitizer.scan_bytes(p_blob.stdout, blocklist=blocklist, file_label=path_str):
                hits.append(f.to_dict())
    return hits


def squash_unpushed_commits(
    repo_dir: str,
    *,
    remote_name: str,
    branch: str,
    blocklist: list[str],
) -> tuple[int, dict[str, Any]]:
    """Non-interactive review --squash implementing Finding #8 and Section B contracts."""
    cur_branch = get_current_branch(repo_dir)
    if cur_branch != branch:
        return 2, {"status": "ERROR", "error": f"Current branch {cur_branch!r} != {branch!r}; detached HEAD or wrong branch refused."}
    clean, dirty_detail = is_clean_tree(repo_dir)
    if not clean:
        return 2, {"status": "ERROR", "error": f"Working tree is dirty: {dirty_detail}"}
    if is_merge_or_rebase_in_progress(repo_dir):
        return 2, {"status": "ERROR", "error": "Merge or rebase in progress."}

    orig_head = get_head_sha(repo_dir)
    if not orig_head:
        return 2, {"status": "ERROR", "error": "Empty repository has no commits to squash."}

    base_sha, unpushed_shas, mode = list_unpushed_range(repo_dir, remote_name, branch)
    if mode.endswith("_diverged"):
        return 2, {"status": "ERROR", "error": f"Upstream base {base_sha} is not an ancestor of HEAD."}

    if base_sha is None:
        # Pre-push fallback: preserve root commit as base!
        root_sha = unpushed_shas[0] if unpushed_shas else orig_head
        base_sha = root_sha

    p_anc = run_git(repo_dir, ["merge-base", "--is-ancestor", base_sha, "HEAD"])
    if p_anc.returncode != 0:
        return 2, {"status": "ERROR", "error": f"Base commit {base_sha} is not an ancestor of HEAD."}

    if orig_head == base_sha:
        return 0, {"status": "UP_TO_DATE", "squashedCommits": 0, "newHeadSha": orig_head}

    p_range = run_git(repo_dir, ["rev-list", "--reverse", f"{base_sha}..HEAD"])
    range_shas = [ln.strip() for ln in p_range.stdout.splitlines() if ln.strip()]
    if not range_shas:
        return 0, {"status": "UP_TO_DATE", "squashedCommits": 0, "newHeadSha": orig_head}

    # Reject merge commits in squash range
    for sha in range_shas:
        p_par = run_git(repo_dir, ["rev-list", "--parents", "-n", "1", sha])
        if p_par.returncode != 0 or len(p_par.stdout.strip().split()) > 2:
            return 2, {"status": "ERROR", "error": f"Merge commit {sha[:12]} encountered in squash range; aborting."}

    # Pre-scan base..HEAD blobs before touching HEAD
    pre_hits = scan_commit_shas(repo_dir, range_shas, blocklist)
    if pre_hits:
        return 1, {"status": "FINDINGS", "findings": pre_hits}

    # Aggregate trailers cleanly (manual commits without Memory-* trailers contribute nothing)
    agg_runs: list[str] = []
    agg_runs_seen: set[str] = set()
    agg_sessions = 0
    agg_topics: set[str] = set()
    for sha in range_shas:
        p_msg = run_git(repo_dir, ["log", "-n", "1", "--format=%B", sha])
        if p_msg.returncode != 0:
            continue
        trailers = parse_commit_trailers(p_msg.stdout)
        if not any(k.startswith("Memory-") or k in ("Sessions-Processed", "Topics-Updated") for k in trailers):
            continue
        for rid in (x.strip() for x in trailers.get("Memory-Run-Id", "").split(",") if x.strip() and x.strip() != "none"):
            if rid not in agg_runs_seen:
                agg_runs_seen.add(rid)
                agg_runs.append(rid)
        try:
            agg_sessions += int(trailers.get("Sessions-Processed", "0"))
        except ValueError:
            pass
        for tp in (x.strip() for x in trailers.get("Topics-Updated", "").split(",") if x.strip() and x.strip() != "none"):
            agg_topics.add(tp)

    # Soft-reset to base, re-scan staged blobs, and commit once (never --amend)
    p_rst = run_git(repo_dir, ["reset", "--soft", base_sha])
    if p_rst.returncode != 0:
        return 2, {"status": "ERROR", "error": p_rst.stderr.strip() or "git reset --soft failed"}

    def _restore() -> None:
        run_git(repo_dir, ["reset", "--soft", orig_head])

    try:
        p_diff = run_git(repo_dir, ["diff", "--cached", "--quiet"])
        if p_diff.returncode == 0:
            return 0, {"status": "EMPTY_SQUASH_RESET", "squashedCommits": len(range_shas), "newHeadSha": base_sha}
        staged_hits = scan_staged_blobs(repo_dir, blocklist)
        if staged_hits:
            _restore()
            return 1, {"status": "FINDINGS", "findings": staged_hits}
        msg = format_squash_commit_message(
            date_str=format_utc_iso()[:10],
            commit_count=len(range_shas),
            run_ids=agg_runs,
            sessions_processed=agg_sessions,
            topics_updated=sorted(agg_topics),
        )
        _ensure_git_identity(repo_dir)
        p_commit = run_git(repo_dir, ["commit", "-F", "-"], input_text=msg)
        if p_commit.returncode != 0:
            _restore()
            return 2, {"status": "ERROR", "error": p_commit.stderr.strip() or "squashed commit failed"}
        new_head = get_head_sha(repo_dir) or base_sha
        return 0, {
            "status": "SQUASHED",
            "squashedCommits": len(range_shas),
            "newHeadSha": new_head,
            "runIds": agg_runs,
            "sessionsProcessed": agg_sessions,
        }
    except Exception as exc:
        _restore()
        return 2, {"status": "ERROR", "error": str(exc)}


def _parse_network_host_and_path(url: str) -> tuple[str | None, str | None]:
    raw = url.strip()
    if not raw:
        return None, None
    authority = ""
    path_part = ""
    if "://" in raw:
        scheme, rest = raw.split("://", 1)
        if scheme.lower() == "file" or "/" not in rest:
            return None, None
        authority, path_part = rest.split("/", 1)
    elif ":" in raw:
        left, right = raw.split(":", 1)
        if not left or "/" in left or (len(left) == 1 and left.isalpha()):
            return None, None
        authority, path_part = left, right
    else:
        return None, None

    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    if authority.startswith("[") and "]" in authority:
        authority = authority[: authority.index("]") + 1]
    elif ":" in authority:
        authority = authority.split(":", 1)[0]
    host = authority.strip().lower()
    clean_path = path_part.strip("/")
    if clean_path.lower().endswith(".git"):
        clean_path = clean_path[:-4].strip("/")
    return (host or None), (clean_path or None)


def _is_local_bare_url(url: str, *, repo_dir: str | None = None) -> bool:
    s = url.strip()
    if s.lower().startswith("file://"):
        return True
    if os.path.isdir(s):
        return True
    if repo_dir and not os.path.isabs(s) and os.path.isdir(os.path.join(repo_dir, s)):
        return True
    return False


def check_remote_privacy_url(
    url: str,
    *,
    allow_non_github: bool,
    offline: bool = False,
    repo_dir: str | None = None,
    gh_runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> tuple[bool, str, str | None]:
    """Validate remote URL privacy state. Returns (ok, status_label, error_or_None)."""
    if _is_local_bare_url(url, repo_dir=repo_dir):
        return True, "not-applicable", None
    host, clean_path = _parse_network_host_and_path(url)
    is_github = bool(host and (host == "github.com" or host.endswith(".github.com")))
    if not is_github:
        if host is None:
            return False, "invalid-remote", f"Remote {url!r} is neither a local bare repo nor a valid network Git URL."
        if allow_non_github:
            return True, "unverified-non-github", None
        return False, "rejected-non-github", f"Remote {url!r} is not on github.com and allowNonGithubRemote is false."

    segs = [seg for seg in (clean_path or "").split("/") if seg]
    if len(segs) != 2:
        return False, "invalid-github-remote", f"Malformed GitHub repository URL: {url!r}"
    nwo = f"{segs[0]}/{segs[1]}"
    if offline:
        return True, "offline-skipped", None
    runner = gh_runner or (
        lambda cmd: subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
            timeout=10,
            check=False,
        )
    )
    try:
        p = runner(["gh", "repo", "view", nwo, "--json", "isPrivate"])
    except (OSError, subprocess.SubprocessError) as exc:
        return False, "gh-error", f"Failed to execute gh CLI for {nwo}: {exc}"
    if p.returncode != 0:
        return False, "gh-error", f"gh repo view {nwo} failed ({p.returncode}): {p.stderr.strip()}"
    try:
        payload = json.loads(p.stdout)
    except ValueError:
        return False, "gh-error", f"Invalid JSON from gh repo view {nwo}"
    if payload.get("isPrivate") is not True:
        return False, "public-or-unknown", f"GitHub repository {nwo} is not private (isPrivate={payload.get('isPrivate')!r})."
    return True, "private", None


def get_push_urls(repo_dir: str, remote_name: str) -> list[str]:
    p = run_git(repo_dir, ["remote", "get-url", "--push", "--all", remote_name])
    if p.returncode != 0:
        return []
    return [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]


def verify_push_urls_private(
    repo_dir: str,
    remote_name: str,
    *,
    allow_non_github: bool,
    offline: bool = False,
    gh_runner: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> tuple[bool, str, str | None]:
    """Verify all push URLs configured on remote_name."""
    urls = get_push_urls(repo_dir, remote_name)
    if not urls:
        return False, "missing-remote", f"Git remote {remote_name!r} has no push URLs configured."
    statuses: list[str] = []
    for url in urls:
        ok, st, err = check_remote_privacy_url(
            url, allow_non_github=allow_non_github, offline=offline, repo_dir=repo_dir, gh_runner=gh_runner
        )
        if not ok:
            return False, st, err
        statuses.append(st)
    if all(s == "not-applicable" for s in statuses):
        return True, "not-applicable", None
    if any(s == "unverified-non-github" for s in statuses):
        return True, "unverified-non-github", None
    return True, statuses[-1], None
