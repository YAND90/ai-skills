# Antigravity Environment Doctor (`antigravity-env-doctor`)

A zero-dependency, read-only Python 3.12+ CLI and Antigravity plugin for auditing global (`~/.gemini/config/`) and workspace (`.agents/`) Google Antigravity environments.

## What It Checks

- **Duplicates (`DUP-001`–`DUP-005`)**: Exact and embedded/consolidated rule duplication, co-located `AGENTS.md` + `GEMINI.md`, skill name collisions, global plugin name collisions, and MCP server collisions.
- **Context Budget (`BUD-001`–`BUD-005`)**: Per-file 24,000-byte rule truncation cap, 20,000-token non-builtin always-on rules budget, active non-builtin skill count/metadata footprint (with ranked `customization://<dir>` links), and MCP server count.
- **Manifests (`MAN-001`–`MAN-007`)**: JSONC syntax, `plugin.json`, `SKILL.md` frontmatter, `plugins.json`/`skills.json` schema & portability, `hooks.json` structure/placement, and `mcp_config.json` transport/SSE/secret heuristics.
- **Runtime (`RUN-001`–`RUN-005`)**: `agy` CLI on `PATH`, hook & MCP command reachability, calibrated `agy plugin validate` integration, runtime inventory, and optional loopback Language Server parity.
- **Hygiene (`HYG-001`–`HYG-004`)**: Read-only `config.json` orphan checks, Antigravity-scoped legacy paths, mixed workspace dot-directories, and checks for missing or disabled EGM and missing `egm-lite` when rules require diff review.

## Usage

Run directly with Python 3.12+ (no `pip install` needed):

```powershell
# Full audit (global + current workspace)
python skills/antigravity-env-doctor/scripts/agy_doctor.py audit

# Context budget breakdown in Markdown
python skills/antigravity-env-doctor/scripts/agy_doctor.py budget --format markdown

# Compact environment inventory in JSON
python skills/antigravity-env-doctor/scripts/agy_doctor.py inventory --format json

# Validate a single plugin, skill, rule, .agents/ folder, or config JSON file
python skills/antigravity-env-doctor/scripts/agy_doctor.py validate /path/to/plugin
```

Or install as a console command from the repository root:

```powershell
pip install -e .
agy-env-doctor audit
```

## Safety Guarantees

- **100% Read-Only**: Never modifies `~/.gemini/config/config.json` or any workspace files.
- **No Secret Leakage**: Never reads `userSettings` credentials, never sends `ANTIGRAVITY_CSRF_TOKEN` to non-loopback hosts, and never prints `mcp_config.json` `env` values.
