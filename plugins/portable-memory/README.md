# Portable Markdown Memory (`portable-memory`)

Cross-session Markdown memory plugin for Google Antigravity (`agy` App and CLI). Public plugin code lives in `YAND90/ai-skills` with `"disabled": true` for opt-in activation, while runtime state stays local and memory files live in your own private Git repository.

## Prerequisites & Opt-In Activation

- **Python `>= 3.12`** invoked as `python` on `PATH` (zero third-party Python packages; checked by [Antigravity Environment Doctor](../antigravity-env-doctor/README.md) via `RUN-002`).
- **Git** (`>= 2.x`) on `PATH`.
- **GitHub CLI (`gh`)** (optional; required for `private-git` verification/push to `github.com`).

To enable the plugin after adding `<repo>/plugins` to `~/.gemini/config/plugins.json`:

- Enable **Portable Markdown Memory** in Antigravity's Plugins UI, **or** run:
  ```powershell
  agy plugin enable portable-memory
  ```
- Then run `/memory-setup` in chat (or `python -B plugins/portable-memory/scripts/pm_cli.py setup`). Unconfigured `SessionStart` returns `{}` with zero disk writes.

## Three-Plane Isolation

1. **Public Plugin Code (`plugins/portable-memory/`)**: `SessionStart` hook (`hooks.json`, zero `Stop` hooks), Python stdlib CLI (`pm_cli.py`), least-privilege `agents/memory-extractor.md`, and `/memory-*` skills.
2. **Machine-Local State (`~/.config/portable-memory/` or `PORTABLE_MEMORY_CONFIG`)**: `config.json`, `pii_blocklist.txt` (user-only OS ACLs outside Git), session pointers, byte cursors, locks/leases, `quarantine.md`, and `local-projects/` pre-write backups.
3. **Private Memory Repository (`<memoryDir>`, branch `main`)**:
   - `MEMORY.md` + `topics/<slug>.md` (global topics, default `<= 4 KB` injected)
   - `projects/<project-id>/` (Git repos and explicitly promoted folders, default `<= 6 KB` injected across up to 3 active roots)
   - `local-projects/<project-id>/` (gitignored by default for non-Git research folders such as `finances` or `visa`)
   - `governance/CHANGELOG.md` (+ yearly `governance/archive/CHANGELOG-YYYY.md`) and `governance/PROPOSALS.md` (Phase 2 opt-out via `"governanceEnabled": false` in `config.json`)

## Daily Automation & Missed-Run Catch-Up

For unattended daily consolidation on trusted workspaces, create an `/automation` task with:

```text
Run /memory-dream in headless mode: if dream prepare returns IDLE stop cleanly; otherwise extract candidates and run dream apply, stopping immediately without modifying files if exit 1 or 2 occurs.
```

> **Trust Boundary**: Enable unattended daily `/automation` consolidation only for trusted private/local repositories; review third-party workspaces manually via `/memory-dream`.

When daily runs are skipped (e.g., laptop asleep), `SessionStart` displays a rate-limited (`missedRunNoticeHours`, default `24`) missed-run catch-up notice whenever unconsolidated sessions, pending overflow, dream errors, or transcript format warnings accumulate — without false positives after clean idle breaks.

## Proposal Triage (`governance/PROPOSALS.md`)

- `synced` consolidation runs may propose recurring `/learn ...` updates in `governance/PROPOSALS.md` (50 open + 50 closed caps, deterministic IDs).
- Review and resolve open proposals explicitly via `/memory-review` or CLI:
  ```powershell
  python -B <pm_cli> proposals list --status open --format text
  python -B <pm_cli> proposals accept <proposal-id>
  python -B <pm_cli> proposals dismiss <proposal-id>
  ```
- Accepted or dismissed proposal IDs are never automatically reopened by future consolidation runs.

## Privacy & Blocklist Precautions

- Pre-LLM and post-LLM checks mask prefix tokens, key-value secrets, PEM keys, JWTs, Luhn card numbers, IBANs, SSNs, keyword IDs, and lines in `pii_blocklist.txt` (`>= 4` chars).
- Keep discriminating tokens in `~/.config/portable-memory/pii_blocklist.txt` (`chmod 0600` on POSIX, `icacls` current-SID grant on Windows). Do not mirror `~/.config/portable-memory/` inside cloud-synced folders or Git.
- Always run `/memory-review` before `pm_cli.py push` to audit unpushed commit blobs for unstructured prose missed by regex rules.

## Rollback & Uninstall

- **Disable plugin**: `agy plugin disable portable-memory` (leaves `<memoryDir>` readable as plain Markdown).
- **Undo synced commit**: `git -C <memoryDir> revert <sha>` followed by `python -B <pm_cli> cursor reset --since <run-id|iso>` so skipped conversations can reconsolidate cleanly.
- **Restore `local-projects/` overwrite**: copy the snapshot from `~/.config/portable-memory/state/backups/local-projects/<run-id>/<project-id>/`.

## Single-Writer Cross-Harness Migration (Claude Code & Codex)

Antigravity remains the single writer to prevent dual-engine corruption with Claude Code or Codex native memory. When migrating to another harness, disable `portable-memory` first:

### Claude Code (Copy Handoff)

Copy flat `MEMORY.md` + `<topic>.md` files from `<memoryDir>/projects/<project-id>/` into Claude Code's `autoMemoryDirectory` (exact project-slug nesting depends on your Claude Code build), or add a read-only reference line to `~/.claude/CLAUDE.md` pointing to `<memoryDir>`.

### OpenAI Codex CLI (User-Global Pointer Exporter)

Generate or refresh the fenced `<= 2 KB` read-only pointer inside `~/.codex/AGENTS.md` (automatically refuses `~/.codex/memories/` or directories containing `GEMINI.md`, `.agents/`, or `.git/`, avoiding `DUP-002`, and warns if the target exceeds `8 KB`):

```powershell
python -B <pm_cli> export --target codex --dry-run --format text
python -B <pm_cli> export --target codex --format text
```

This manages the fenced pointer block between `<!-- portable-memory:begin -->` and `<!-- portable-memory:end -->`.
