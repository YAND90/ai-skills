# Implementation & Execution Plan: Principal Engineer Operating Charter (`principal-engineer`)

> Historical record. The custom review plugin and pre-coding design described here are superseded on EGM hosts. See the [current review workflow](../../plugins/principal-engineer/README.md#review-workflow) and [migration instructions](../../README.md#migrating-existing-workspaces).

## 1. Prerequisites & Environment Setup
- [x] Verified zero namespace collisions via live `GetAllPlugins` for plugin `principal-engineer`, skill `verification-before-completion`, and agent `principal-architect`.
- [x] Verified SHA-256 identity of all duplicate files slated for cleanup (`~/.gemini/config/GEMINI.md`, loose `~/.gemini/config/skills/{code-review-protocol,pre-coding-discovery-and-scaffolding}`, and `plugins/pre-coding-prep/rules/GEMINI.md`).
- [x] Verified Antigravity `agents/*.md` compiled format via live `GetAllPlugins` (`flutter/agents/a11y_agent.md`, `firebase/agents/firestore-rules-author.md`) and `migrate-agent-settings/SKILL.md`.

---

## 2. Step-by-Step Milestones

### Milestone 1: Author `plugins/principal-engineer/` Bundle
- [x] Task 1.1: Create `plugins/principal-engineer/plugin.json` using strictly official Antigravity manifest fields (`name`, `displayName`, `version`, `description`, `author: {"name": "YAND90", "url": "https://github.com/YAND90/ai-skills"}`, `repository: {"type": "git", "url": "https://github.com/YAND90/ai-skills"}`, and **exactly 3** non-empty `suggestedPrompts`; no unsupported `"license"` field).
- [x] Task 1.2: Create `plugins/principal-engineer/rules/AGENTS.md` (plain Markdown, no frontmatter, **<= 3,500 UTF-8 bytes**): concise Principal/Staff Engineer + Architect + EM charter containing Karpathy's 4 guidelines, epistemic/anti-hallucination protocol (`Verified` / `Hypothesis` / `Unknown`), constructive technical pushback, and the **complete self-contained Iron Law + 5-step Gate Function** (never duplicating `pre-coding-prep` or `code-review-protocol` text).
- [x] Task 1.3: Create `plugins/principal-engineer/skills/verification-before-completion/SKILL.md` (adapted from MIT-licensed `obra/superpowers`, concise frontmatter `description` **<= 220 UTF-8 bytes**, extended Common Failures & Red Flags tables, one-line attribution pointing to `THIRD_PARTY_NOTICES.md`).
- [x] Task 1.4: Create `plugins/principal-engineer/agents/principal-architect.md` as a read-only specialist subagent (`name: principal-architect`, `mainAgent: false`, `subagent: true`, `tools: [read_file, run_command, search_web, send_message]`, explicit read-only & no-subagent contract) for deep architecture/RFC critique and trade-off audits.
- [x] Task 1.5: Create `plugins/principal-engineer/README.md` and `plugins/principal-engineer/THIRD_PARTY_NOTICES.md` (preserving full MIT copyright & permission notices for all four upstream open-source repos at zero agent token cost).
- [x] Checkpoint: Validate `plugins/principal-engineer` with `& "$env:USERPROFILE\.gemini\bin\agy.exe" plugin validate plugins\principal-engineer` (`✔ skills : 1 processed`, `✔ agents : 1 processed`) and `python plugins\antigravity-env-doctor\skills\antigravity-env-doctor\scripts\agy_doctor.py validate plugins\principal-engineer --fail-on warning --format json` (`totalFindings == 0`).

### Milestone 2: Universal Prompt, Hardened Bootstrapper, Repo Docs & Regression Tests
- [x] Task 2.1: Create `universal/principal-engineer.md` for Cursor, Claude Code, and standalone tool usage.
- [x] Task 2.2: Harden and update `init-workspace.ps1` and `init-workspace.sh`:
  - Merge order: `universal/principal-engineer.md` → `pre-coding-prep.md` → `code-review.md` separated by `\n\n---\n\n`.
  - Write BOM-less UTF-8 in `init-workspace.ps1`; add `set -euo pipefail`, portable `cd`/`pwd`, `$TOOL` validation, and `printf` in `init-workspace.sh`.
  - When `Tool` is `agy` or `all`: detect whether global Antigravity plugins are already active (`~/.gemini/config/plugins.json` referencing this repo's `plugins` dir or `~/.gemini/config/plugins/{principal-engineer,pre-coding-prep,code-review-protocol}`); if detected, skip `.agents/rules/AGENTS.md` with a clear notice unless `-ForceAgyFallback` / `--force-agy-fallback` is explicitly passed.
- [x] Task 2.3: Update repository root `README.md` with `plugins/principal-engineer`, `universal/principal-engineer.md`, and the updated `init-workspace` behavior.
- [x] Task 2.4: Add `tests/test_principal_engineer.py` testing:
  - `agy_doctor.py validate plugins/principal-engineer` returns `0` findings (`errors == 0, warnings == 0, infos == 0`).
  - `plugins/principal-engineer/rules/AGENTS.md` is `<= 3,500` UTF-8 bytes and `verification-before-completion/SKILL.md` description is `<= 220` UTF-8 bytes.
  - Running `DUP-001` / `DUP-002` across `pre-coding-prep` + `code-review-protocol` + `principal-engineer` produces `0` duplicate findings.
  - Smoke-testing `init-workspace.ps1` in an isolated temp directory (verifying merge order, BOM-less UTF-8, and `-ForceAgyFallback` vs global-plugin skip behavior).
- [x] Checkpoint: Verify PowerShell AST parse of `init-workspace.ps1`, Bash syntax check via `& "C:\Program Files\Git\bin\bash.exe" -n init-workspace.sh`, and full `unittest` suite passing (`0` failures).

### Milestone 3: Verified Duplicate Cleanup (With Pre-Delete Guard)
- [x] Task 3.0 (Pre-Delete Guard): Confirm `~/.gemini/config/plugins.json` exists and live `GetAllPlugins` reports `disabled=False` for both `pre-coding-prep` and `code-review-protocol` before deleting any file under `~/.gemini/config/`.
- [x] Task 3.1: Remove redundant `c:\YAND\dev\ai\gemini\skills\plugins\pre-coding-prep\rules\GEMINI.md` (verified SHA-256 identical to `AGENTS.md`).
- [x] Task 3.2: Remove duplicate `C:\Users\yanda\.gemini\config\GEMINI.md` and ONLY the two byte-identical loose skill subdirectories (`C:\Users\yanda\.gemini\config\skills\code-review-protocol` and `C:\Users\yanda\.gemini\config\skills\pre-coding-discovery-and-scaffolding`), leaving `C:\Users\yanda\.gemini\config\skills\` root directory and `C:\Users\yanda\.gemini\config\config.json` strictly untouched.
- [x] Checkpoint: Re-run `agy_doctor.py audit --workspace c:\YAND\dev\ai\gemini\skills --only duplicates` and verify `0` errors, `0 DUP-001`, `0 DUP-002`, and `0` user/loose `DUP-003` findings (only Marketplace science/Flutter/DAK plugin notices remain).

### Milestone 4: Live Discovery, Mandatory Review & Iron-Law Re-Verification
- [x] Task 4.1: Query live `GetAllPlugins` (loopback, proxy-bypass, metadata-only projection) to confirm `principal-engineer` loads with `disabled=False`, `skills: ["verification-before-completion"]`, `.rules | length == 1`, and compiled `.agents[].agent.name == "principal-architect"` with verified `.agents[].agent.config.agentConfig.mixinConfig.tools` (`read_file`, `run_command`, `search_web`, `send_message`); confirm `agy_doctor.py budget` shows the net always-on rules reduction (`12,619 B -> 8,177 B`) and skill count (`169 -> 168`).
- [x] Task 4.2: Run full test suite (`python -B -m unittest discover -s tests -v` and `-t .`) and confirm `0` failures (`44/44 OK`).
- [x] Task 4.3: Invoke mandatory **`Goldfish & Elephant Code Reviewer`** subagent across all created/modified markdown files, scripts, and tests, and resolve all critical/actionable findings.
- [x] Task 4.4 (Final Iron-Law Re-Verification): After any Task 4.3 fixes, re-run **fresh** verification commands (`agy.exe plugin validate`, `agy_doctor.py validate --fail-on warning --format json`, `agy_doctor.py audit --only duplicates`, `unittest`, PowerShell/Bash checks, and `GetAllPlugins`) before presenting the final hand-back with clickable `[principal-engineer](customization://principal-engineer)` link.

---

## 3. Verification & Acceptance Criteria

* **Automated Commands** (run from `c:\YAND\dev\ai\gemini\skills`):
  * `& "$env:USERPROFILE\.gemini\bin\agy.exe" plugin validate plugins\principal-engineer` -> exit `0` (`✔ skills : 1 processed`, `✔ agents : 1 processed`)
  * `python plugins\antigravity-env-doctor\skills\antigravity-env-doctor\scripts\agy_doctor.py validate plugins\principal-engineer --fail-on warning --format json` -> exit `0`, `summary.totalFindings == 0`
  * `python plugins\antigravity-env-doctor\skills\antigravity-env-doctor\scripts\agy_doctor.py audit --workspace c:\YAND\dev\ai\gemini\skills --only duplicates` -> `0` errors, `0 DUP-001`, `0 DUP-002`, `0` loose/user `DUP-003` (warnings drop `11 -> 5`, leaving only Marketplace science plugins)
  * `python plugins\antigravity-env-doctor\skills\antigravity-env-doctor\scripts\agy_doctor.py budget --workspace c:\YAND\dev\ai\gemini\skills` -> always-on non-builtin rules `<= 8,724` bytes (down from `12,619` bytes), `168` non-builtin skills
  * `python -B -m unittest discover -s tests -v` and `python -B -m unittest discover -s tests -t . -v` -> all existing + new tests pass (`0` failures)
  * PowerShell AST check on `init-workspace.ps1` + `& "C:\Program Files\Git\bin\bash.exe" -n init-workspace.sh` -> exit `0`
* **Manual / Live Verification**:
  1. Live `GetAllPlugins` RPC (proxy-bypassed, metadata-only) confirms `principal-engineer` has `disabled=False`, `skills=verification-before-completion`, `.rules` length `1`, and compiled `principal-architect` agent tools.
  2. `C:\Users\yanda\.gemini\config\config.json` remains unmodified and `C:\Users\yanda\.gemini\config\skills\` root remains intact.
  3. `git status` in `c:\YAND\dev\ai\gemini\skills` shows no unintended scratch/cache artifacts (`__pycache__/`, `*.pyc`, or stray `.agents/` / `.cursorrules` / `.clauderules` in repo root).
