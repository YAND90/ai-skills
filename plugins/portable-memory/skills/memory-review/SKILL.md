---
name: memory-review
description: >-
  Audit unpushed memory commits for secrets/PII, triage quarantine or dead-letter
  sessions, optionally squash commits, and fail-closed push to private remotes.
---

# Portable Memory Weekly Review (`/memory-review`)

Audit local memory history and push verified `synced` commits using [pm_cli.py](../../scripts/pm_cli.py).

> **Path Note**: Resolve `../../scripts/pm_cli.py` relative to this `SKILL.md` file's directory (`<plugin_dir>/skills/memory-review/`). Invoke via `python -B <path-to-pm_cli.py> ...`.

## Workflow

1. **Audit Unpushed History & Health**:
   ```powershell
   python -B <pm_cli> review --format json
   python -B <pm_cli> status --format json
   python -B <pm_cli> proposals list --status open --format text
   ```
   Report any scanner findings (commit SHA + file + `ruleId`), `quarantineEntries`, `openProposals`, `deadLetter` sessions (recoverable via `dream retry-dead-letter`), and `remotePrivacy`.
2. **Resolve Scanner Hits & Triage Proposals**:
   - If `review` exits `1`, inspect the flagged commits/files inside `<memoryDir>`, scrub accidental secrets/PII, or rewind via `git revert` / `cursor reset --since <run-id>`, then re-run `review` until clean (`exit 0`).
   - Present open entries from `<memoryDir>/governance/PROPOSALS.md`. Only after explicit user decision, mark items via `python -B <pm_cli> proposals accept <id>` or `proposals dismiss <id>` (and run the approved `/learn ...` update separately if desired).
3. **Optional Non-Interactive Squash (With User Confirmation)**:
   ```powershell
   python -B <pm_cli> review --squash --format json
   ```
   Collapses unpushed consolidation commits into one commit (aggregating `Memory-*` trailers) after re-scanning staged blobs.
4. **Fail-Closed Push (Private Remote Only)**:
   After explicit user confirmation when remote storage is enabled:
   ```powershell
   python -B <pm_cli> push --format json
   ```
