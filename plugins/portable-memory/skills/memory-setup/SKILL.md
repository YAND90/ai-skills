---
name: memory-setup
description: >-
  Configure portable-memory storage (local Git or PRIVATE GitHub remote),
  user-only ACLs, and pii_blocklist.txt outside tracked memory history.
---

# Portable Memory Setup (`/memory-setup`)

Configure machine-local configuration (`~/.config/portable-memory/config.json`) and initialize `<memoryDir>` using the bundled Python CLI [pm_cli.py](../../scripts/pm_cli.py).

> **Path Note**: Resolve `../../scripts/pm_cli.py` relative to this `SKILL.md` file's directory (`<plugin_dir>/skills/memory-setup/`). Invoke via `python -B <path-to-pm_cli.py> ...`.

## Workflow

1. **Choose Storage Mode & Location**:
   - Ask where `<memoryDir>` should live (default: `~/portable-memory`) and whether to store memory locally (`--mode local`, zero remote) or push to a `PRIVATE` GitHub repository (`--mode private-git --remote <url>`).
   - Never use a public GitHub repository; `setup` fails closed unless `gh repo view` verifies `isPrivate == true` (or explicit `--allow-non-github-remote` / local bare path is given).
2. **Initialize Storage & Permissions**:
   ```powershell
   python -B <pm_cli> setup --memory-dir "<memory_dir>" --mode local --format json
   ```
   Or for a verified private GitHub remote:
   ```powershell
   python -B <pm_cli> setup --memory-dir "<memory_dir>" --mode private-git --remote "<repo_url>" --format json
   ```
   Pass `--force` only when overwriting an existing `config.json` (preserves existing Markdown files).
3. **Configure Local PII Blocklist & Exclusions**:
   - Guide the user to open the returned `blocklistPath` (`~/.config/portable-memory/pii_blocklist.txt`, kept outside Git with user-only ACLs) and add discriminating personal/confidential tokens (`>= 4` chars per line).
   - Note that unregistered non-Git research folders default to gitignored `local-projects/<id>/`; use `python -B <pm_cli> project exclude <project-id>` for workspaces that should never be recalled or consolidated.
4. **Verify Setup**:
   ```powershell
   python -B <pm_cli> status --format text
   ```
5. **Optional Daily `/automation` & Codex Pointer**:
   - **Trusted-repo `/automation` caution**: Only configure unattended daily `/automation` runs of `/memory-dream` for trusted private/local repositories (manual `/memory-dream` avoids ingesting untrusted external repo prose automatically). `SessionStart` falls back to missed-run catch-up notices after `missedRunNoticeHours` (`24` default).
   - **Optional Codex pointer**: Run `python -B <pm_cli> export --target codex --dry-run` (then without `--dry-run` after inspection) to place a `<= 2 KB` read-only pointer in `~/.codex/AGENTS.md`.
