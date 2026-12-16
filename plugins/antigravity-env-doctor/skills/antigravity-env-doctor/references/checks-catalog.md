# Antigravity Environment Doctor — Checks Catalog

## Exit Codes

| Exit Code | Meaning |
| :--- | :--- |
| `0` | Completed cleanly with no findings at or above `--fail-on` (or `--fail-on none`). |
| `1` | Completed with one or more findings at or above `--fail-on` (evaluated before `--min-severity` display filtering). |
| `2` | CLI usage error (invalid flags/categories, missing target path) or invocation error. |

## Check Reference

### Duplicates (`duplicates`)
- **`DUP-001` (`WARNING`)**: Duplicate active rule content — detects exact normalized-body matches, embedded/subset rule containment (`>= 150` chars, e.g., consolidated `~/.gemini/config/GEMINI.md` containing plugin rules), and duplicated substantial H1/H2 sections.
- **`DUP-002` (`WARNING`)**: Both `AGENTS.md` and `GEMINI.md` co-located in the same directory or plugin `rules/` folder.
- **`DUP-003` (`WARNING`)**: Duplicate active skill `name` across sources (distinguishes cross-tier precedence vs same-tier co-equal collisions).
- **`DUP-004` (`ERROR`)**: Global plugin `name` collision — second discovered plugin is silently dropped by Antigravity.
- **`DUP-005` (`ERROR` / `INFO`)**: Duplicate active raw MCP server name (`ERROR`), plus per-plugin `INFO` for unprefixed plugin MCP server keys.

### Context Budget (`budget`)
- **`BUD-001` (`ERROR`)**: Single active rule exceeds Antigravity's `24,000` UTF-8 byte per-file truncation cap (after local `@[label](path)` expansion).
- **`BUD-002` (`WARNING`)**: Single active rule exceeds `80%` (`19,200` UTF-8 bytes) of the per-file cap.
- **`BUD-003` (`WARNING` / `ERROR`)**: Aggregate non-builtin **always-on** (`trigger: always_on`) rules approach (`>75%`) or exceed (`>100%`) Antigravity's `20,000`-token `defaultRulesBudget` (`~ceil(bytes/4)` estimate).
- **`BUD-004` (`WARNING`)**: Enabled non-builtin skill count (`>60` default) or combined skill metadata footprint (`>32,000` UTF-8 bytes default) risks context-budget exclusion; ranks top plugins with `customization://<dir>` links.
- **`BUD-005` (`WARNING`)**: Active MCP server count exceeds threshold (`>10` default).

### Manifests & Schemas (`manifests`)
- **`MAN-001` (`ERROR`)**: Invalid JSON / JSONC syntax in Antigravity config files (`plugin.json`, `plugins.json`, `skills.json`, `hooks.json`, `mcp_config.json`, `rules.json`, `settings.json`, `config.json`). Empty 0-byte global `mcp_config.json` is cleanly treated as empty.
- **`MAN-002` (`ERROR` / `WARNING` / `INFO`)**: `plugin.json` validation against official manifest fields (types, `https://` URLs, local relative `logo` asset & extension, `suggestedPrompts` cap of 3, unsupported keys reported once per plugin as `INFO`).
- **`MAN-003` (`ERROR` / `WARNING`)**: `SKILL.md` frontmatter validation (missing/broken YAML frontmatter or missing `name`/`description` = `ERROR`; non-kebab-case `name` = `WARNING` for custom local/workspace skills, skipped for built-in and Marketplace skills).
- **`MAN-004` (`ERROR` / `WARNING`)**: `plugins.json` / `skills.json` schema errors (missing `path`, non-existent target, invalid regex, `inherits` cycle = `ERROR`) and broken local `@[label](path)` rule includes (`WARNING`).
- **`MAN-005` (`WARNING` / `INFO`)**: Hardcoded OS-specific absolute paths in `plugins.json` / `skills.json` (`WARNING` in workspace configs or global configs under `$HOME`; `INFO` in global configs outside `$HOME`).
- **`MAN-006` (`ERROR` / `WARNING`)**: Native plugin `hooks/hooks.json` without root `hooks.json` (`ERROR`) or redundant alongside root `hooks.json` (`WARNING`); unknown hook events, wrong flat vs grouped (`matcher`+`hooks`) structure, invalid regex matcher (`"*"` and `""` explicitly valid), unsupported handler `type`, or non-positive `timeout`.
- **`MAN-007` (`ERROR` / `WARNING`)**: `mcp_config.json` missing `mcpServers`, missing/ambiguous transport (`command` vs `url`/`serverUrl`), invalid URL scheme, unsupported legacy `/sse` endpoint (`WARNING`), or calibrated hardcoded-secret heuristic in `env` values (`WARNING`, never echoing values).

### Runtime & CLI (`runtime`)
- **`RUN-001` (`WARNING` / `INFO`)**: `agy` CLI installed at `~/.gemini/bin/` but missing from `PATH` (`WARNING`, recommends `agy install`), or absent altogether (`INFO`).
- **`RUN-002` (`WARNING` / `INFO`)**: Hook and MCP executable/script reachability (`agy-node` recognized as built-in OK; missing shell `node` is `WARNING` for shell-executed `hooks.json` vs `INFO` for Language-Server-managed `mcp_config.json`; other missing binaries like `dart` are `WARNING`).
- **`RUN-003` (`ERROR` / `WARNING` / `INFO`)**: Calibrated `agy plugin validate` integration (structural errors = `ERROR`, missing non-node MCP binary = `WARNING`, missing shell `node` for MCP = `INFO`).
- **`RUN-004` (`INFO`)**: Runtime tools inventory, `~/.gemini/antigravity-cli/settings.json` status, and Language Server parity connection status.
- **`RUN-005` (`WARNING`)**: Live Language Server parity mismatch (`GetAllPlugins` vs filesystem discovery; only runs over verified loopback with proxy bypass when `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are set and `--offline` is not passed).

### Hygiene (`hygiene`)
- **`HYG-001` (`WARNING` / `INFO`)**: Read-only `config.json` orphan check (`WARNING` when missing plugin had global/Marketplace provenance; `INFO` otherwise).
- **`HYG-002` (`WARNING`)**: Strictly Antigravity-scoped legacy paths (`global_workflows`, `workflows`, `workflows.json`, `antigravity/global_skills`, `antigravity/skills`, `<dotdir>/workflows`; never `.github/workflows/`).
- **`HYG-003` (`INFO`)**: Mixed workspace dot-dir aliases (`.agents/`, `.agent/`, `_agents/`, `_agent/`) in the same directory.
- **`HYG-004` (warning)** checks active `/egm:egm-*` routes. Missing EGM reports the Marketplace ID `antigravity-plugins-official/plugin/egm`. Disabled EGM reports a `customization://<dir>` link. For `/egm:egm-lite` routes, `missing-lite` means the first discovered EGM plugin (see DUP-004) lacks a readable skill named `egm-lite` with a description and valid frontmatter. This is a static check. Confirm reviewer availability with a real diff before migration.
