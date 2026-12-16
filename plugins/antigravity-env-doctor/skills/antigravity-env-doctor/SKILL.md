---
name: antigravity-env-doctor
description: >-
  Audit and diagnose Google Antigravity global (~/.gemini/config) and workspace (.agents/)
  environments for duplicate rules and skills, context budget pressure, broken manifests
  (plugin.json, SKILL.md, hooks.json, mcp_config.json, plugins.json), PATH/agy issues,
  and config hygiene. Use when the user asks to check, audit, troubleshoot, optimize, or
  validate their Antigravity configuration, plugins, rules, skills, or context budget.
---

# Antigravity Environment Doctor

Use this skill to run a read-only diagnostic audit of the user's Google Antigravity environment using the bundled zero-dependency Python 3.12+ script [agy_doctor.py](./scripts/agy_doctor.py).

## Guardrails

- **Read-only by design**: Never hand-edit `~/.gemini/config/config.json` and never run restricted Language Server state-mutation RPCs (`JetboxWriteState`, `DeletePlugin`, `InstallCustomization`).
- **Surface-aware plugin toggles**: When recommending disabling or toggling a plugin, always give the user a clickable `[<name>](customization://<dir>)` link keyed on the install directory name `<dir>` (never `plugin.json`'s `name` and never `plugin://`).
- **Never expose secrets**: Do not print `ANTIGRAVITY_CSRF_TOKEN`, `userSettings` credentials, or `mcp_config.json` `env` values.

## Workflow

### 1. Run the appropriate doctor command

Always invoke the bundled script directly with `python` so it works without requiring `pip install`:

- **Full environment audit (global + current workspace)**:
  ```powershell
  python ./scripts/agy_doctor.py audit --workspace "<workspace_path>" --format markdown
  ```
- **Context budget & top skill-heavy plugins breakdown**:
  ```powershell
  python ./scripts/agy_doctor.py budget --workspace "<workspace_path>" --format markdown
  ```
- **Compact inventory (plugins, loose skills, rules, runtimes)**:
  ```powershell
  python ./scripts/agy_doctor.py inventory --workspace "<workspace_path>" --format markdown
  ```
- **Validate a single plugin, skill, rule, `.agents/` dir, or config JSON file**:
  ```powershell
  python ./scripts/agy_doctor.py validate "<target_path>" --format markdown
  ```

> **Path Note**: Resolve `./scripts/agy_doctor.py` relative to this `SKILL.md` file's directory (e.g., `<plugin_dir>/skills/antigravity-env-doctor/scripts/agy_doctor.py`). Add `--global-only` to skip workspace walk-up, `--offline` to skip live Language Server RPC parity, or `--format json` when programmatic parsing is needed.

### 2. Interpret findings & prioritize remediation

Consult [references/checks-catalog.md](./references/checks-catalog.md) for check IDs (`DUP-*`, `BUD-*`, `MAN-*`, `RUN-*`, `HYG-*`) and exit codes (`0` = clean, `1` = findings met `--fail-on`, `2` = CLI/invocation error).

Present findings grouped cleanly by severity:
1. **Errors** (silent plugin drops `DUP-004`, MCP name collisions `DUP-005`, rule truncation/over-budget `BUD-001`/`BUD-003`, invalid manifests `MAN-001`–`MAN-007`, structural `RUN-003` errors).
2. **Warnings** (duplicate/embedded rules `DUP-001`/`DUP-002`, skill collisions `DUP-003`, skill/MCP budget pressure `BUD-004`/`BUD-005`, `agy` missing from `PATH` `RUN-001`, unreachable hook/MCP binaries `RUN-002`, legacy paths `HYG-002`, missing or disabled EGM or unavailable `egm-lite` metadata `HYG-004`).
3. **Actionable links**: For plugin-level actions, surface `[<name>](customization://<dir>)` links directly from the doctor output so the user can toggle plugins in one click.

### 3. Verify after fixes

After the user applies cleanup or toggles plugins, re-run `audit` (or `validate <target_path>`) to confirm the findings are cleared.
