# Technical Design Document: Antigravity Environment Doctor (`agy-env-doctor`)

## 1. Executive Summary

`agy-env-doctor` is a read-only, cross-platform environment auditing CLI and bundled Antigravity plugin added to the existing `YAND90/ai-skills` repository ([c:/YAND/dev/ai/gemini/skills](file:///c:/YAND/dev/ai/gemini/skills)).

It inspects both global (`~/.gemini/config/`, `~/.gemini/antigravity/builtin/`, `~/.gemini/antigravity-cli/`) and workspace-scoped (`.agents/`, `.agent/`, `_agents/`, `_agent/`, ancestor `GEMINI.md`/`AGENTS.md`, `rules/*.md`) Antigravity configurations to detect real configuration defects that degrade agent quality or silently break customizations:
- **Duplicate rules, skills, plugins, and MCP servers** (exact normalized rule duplicates, embedded/consolidated rule containment such as global `GEMINI.md` containing plugin rules, co-located `AGENTS.md`/`GEMINI.md`, skill name collisions, silent plugin drops, and MCP server name collisions).
- **Context budget pressure** (per-file 24,000-byte UTF-8 rule truncation cap including local `@[label](path)` includes, 20,000-token aggregate non-builtin always-on rules budget, active non-builtin skill count/metadata footprint, and MCP server sprawl).
- **Manifest and schema issues** (`plugin.json`, `SKILL.md` frontmatter including nested YAML blocks, `plugins.json`, `skills.json`, `rules.json`, `hooks.json`, `mcp_config.json`, `settings.json`, JSONC syntax, hardcoded non-portable paths, and misplaced `hooks/hooks.json`).
- **Runtime and CLI health** (`agy` binary on `PATH`, reachability of hook/MCP command executables, calibrated integration with official `agy plugin validate`, and optional read-only loopback parity checks against the running Antigravity Language Server).
- **Configuration hygiene** (read-only `config.json` orphan checks, strictly scoped legacy deprecated paths such as `~/.gemini/antigravity/global_skills/` or Antigravity `workflows/`, and mixed workspace dot-directories).

Because the plugin lives directly under `plugins/antigravity-env-doctor/` inside `c:/YAND/dev/ai/gemini/skills` (which is already registered in `~/.gemini/config/plugins.json`), Antigravity discovers it automatically with zero manual edits to `config.json`.

---

## 2. Technology & Ecosystem Evaluation

### Evaluated Technologies / Libraries
* **Option A — Pure Python 3.12+ Standard Library (`argparse`, `dataclasses`, `json`, `pathlib`, `hashlib`, `re`, `shlex`, `shutil`, `subprocess`, `urllib.parse`, `urllib.request`, `unittest`)**:
  * *Pros*: Zero runtime dependencies; works immediately on the target machine (`Python 3.12.10` installed; `uv`, `node`, `pwsh`, `pytest`, and `pyyaml` are not installed); cross-platform across Windows, macOS, and Linux; portable as a self-contained plugin script bundle with optional `pyproject.toml` installation.
  * *Cons*: Requires writing small, focused stdlib helpers for JSONC comment/trailing-comma stripping and minimal YAML frontmatter parsing (handling block scalars and nested mappings), both thoroughly unit-tested.
  * *Decision*: **Selected**. Eliminates dependency installation friction and guarantees that the bundled Antigravity plugin works out-of-the-box anywhere Python 3.12+ exists.
* **Option B — Python with third-party packages (`click`/`typer`, `pydantic`, `pyyaml`, `rich`, `pytest`)**:
  * *Pros*: Richer terminal formatting and off-the-shelf YAML parsing.
  * *Cons*: Breaks standalone plugin execution on machines without those packages installed (verified absent on host); adds packaging/virtualenv complexity for a lightweight diagnostic tool.
  * *Decision*: **Rejected** for runtime dependencies.
* **Option C — PowerShell / Bash scripts**:
  * *Pros*: No Python requirement.
  * *Cons*: Requires maintaining dual implementations (Windows PowerShell 5.1 vs POSIX Bash), poor structured testing, weak JSONC/frontmatter parsing, and harder to extend into JSON/Markdown reporters.
  * *Decision*: **Rejected**.
* **Option D — Leveraging official `agy` CLI (`agy plugin validate`, `agy install`)**:
  * *Pros*: Official validator stays aligned with Antigravity's native loader; avoids reinventing PATH management (`agy install`).
  * *Cons*: `agy plugin list` only lists CLI-imported plugins rather than `~/.gemini/config/plugins/` and `plugins.json` plugins; `agy plugin validate` aborts on the first MCP `PATH` error (including `node` on hosts where only the Language Server bundles Node) and does not audit duplicate rules, context budgets, or `plugins.json` portability.
  * *Decision*: **Integrated as a complementary, calibrated layer**. `agy-env-doctor` performs complete filesystem discovery and auditing, runs `agy plugin validate` read-only with calibrated classification of MCP `PATH` errors vs structural manifest failures, and surfaces `[<name>](customization://<dir>)` links (plus CLI-only `agy` hints where appropriate) for remediation.

### Selected Tech Stack
* **Language & Runtime**: Python 3.12+ (stdlib-only; zero third-party runtime dependencies).
* **Packaging & Distribution**:
  * Self-contained package embedded inside `plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts/agy_env_doctor/` with a direct CLI launcher `scripts/agy_doctor.py` (sets `sys.dont_write_bytecode = True` and works with zero installation).
  * Repository-root `pyproject.toml` using `[build-system]` (`setuptools>=61.0`), `[tool.setuptools.packages.find]` (`where = ["plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts"]`, `include = ["agy_env_doctor*"]`), and `[project.scripts]` (`agy-env-doctor = "agy_env_doctor.cli:main"`) so `pip install -e .` installs the console command without duplicating source files or bundling `agy_doctor.py` as a stray top-level module.
  * `SKILL.md` always invokes `python <plugin_dir>/skills/antigravity-env-doctor/scripts/agy_doctor.py` directly so standalone plugin copies never depend on `pip install`.
* **Testing**: Python `unittest` (`python -m unittest discover -s tests -v`), with `tests/__init__.py` adding the scripts directory to `sys.path` so tests run cleanly without editable installation.

### Relevant Skills & Agent Extensions
* **Local Built-In Skills Leveraged**:
  * `antigravity-guide` (CLI, IDE, and Antigravity 2.0 configuration paths and surfaces)
  * `agy-customizations` (authoritative rules, skills, plugins, JSON configs, hooks, and MCP schemas + precedence rules)
  * `plugin` (manifest schema, global namespace collisions, `GetAllPlugins` RPC contract, `customization://<dir>` links, and `config.json` safety guardrails)
  * `migrate-workflows` (exact legacy workflow discovery locations)
  * `pre-coding-discovery-and-scaffolding` & `code-review-protocol` (mandatory workflow discipline)
* **Public GitHub Repositories Evaluated**:
  * `google-deepmind/science-skills`, `smartworldarafath/Google_Antigravity_Plugins`, `elviscjn-cjn/antigravity-context-viewer`, `rmyndharis/antigravity-skills`, `omer-metin/skills-for-antigravity`.
  * Per user confirmation, this project remains **self-contained** using official built-in Antigravity schemas and the `agy` CLI rather than importing external community plugins.

---

## 3. System Architecture & High-Level Design

### Repository & Plugin Directory Layout
Extending [c:/YAND/dev/ai/gemini/skills](file:///c:/YAND/dev/ai/gemini/skills):

```text
c:/YAND/dev/ai/gemini/skills/
├── .gitignore
├── pyproject.toml                           # Optional editable/wheel install for `agy-env-doctor` CLI
├── README.md                                # Updated to document the new plugin & CLI
├── docs/
│   └── antigravity-env-doctor/
│       ├── design.md                        # This document
│       └── implementation.md                # Milestone execution plan
├── plugins/
│   ├── code-review-protocol/                # Existing (untouched)
│   ├── pre-coding-prep/                     # Existing (untouched)
│   └── antigravity-env-doctor/              # NEW Antigravity plugin bundle
│       ├── plugin.json                      # Official manifest fields only
│       ├── README.md                        # Plugin documentation
│       └── skills/
│           └── antigravity-env-doctor/
│               ├── SKILL.md                 # Progressive-disclosure agent runbook
│               ├── references/
│               │   └── checks-catalog.md    # Complete check ID & remediation reference
│               └── scripts/
│                   ├── agy_doctor.py        # Direct standalone launcher script
│                   └── agy_env_doctor/      # Zero-dependency Python 3.12 package
│                       ├── __init__.py
│                       ├── __main__.py
│                       ├── cli.py           # Subcommands: audit, inventory, budget, validate
│                       ├── models.py        # Typed dataclasses & serialization helpers
│                       ├── jsonc.py         # JSONC parser (comments + trailing commas, newline-preserving)
│                       ├── frontmatter.py   # Minimal YAML frontmatter parser (block scalars + nested maps)
│                       ├── discovery.py     # Antigravity discovery engine + optional loopback LS RPC
│                       ├── agy_cli.py       # Read-only agy binary locator & validate wrapper
│                       ├── reporter.py      # Text (ASCII-safe), JSON, and Markdown formatters
│                       └── checks/
│                           ├── __init__.py  # Check orchestrator & category filtering
│                           ├── duplicates.py # DUP-* checks
│                           ├── budget.py    # BUD-* checks
│                           ├── manifests.py # MAN-* checks
│                           ├── runtime.py   # RUN-* checks
│                           └── hygiene.py   # HYG-* checks
└── tests/
    ├── __init__.py                          # Wires plugins/.../scripts into sys.path
    ├── test_jsonc.py
    ├── test_frontmatter.py
    ├── test_discovery.py
    ├── test_checks_duplicates.py
    ├── test_checks_budget.py
    ├── test_checks_manifests.py
    ├── test_checks_runtime_hygiene.py
    └── test_cli_integration.py
```

> **Note**: `plugins/antigravity-env-doctor/` intentionally omits `rules/AGENTS.md`. Adding an always-on rule for a diagnostic tool would consume rules budget in every conversation; instead, it uses an on-demand `SKILL.md` via progressive disclosure.

### Component Diagram & Data Flow

```mermaid
flowchart TD
    CLI["CLI Entry (agy_doctor.py / agy-env-doctor)"] --> Cmd{"Subcommand"}
    Cmd -->|"audit / inventory / budget"| Disc["Discovery Engine (discovery.py)"]
    Cmd -->|"validate <path>"| SingleVal["Targeted Validator (manifests.py + agy_cli.py)"]

    Disc --> FS["Filesystem Scanner (~/.gemini + Workspace Ancestors)"]
    Disc --> JSONC["JSONC & Frontmatter Parsers"]
    Disc --> CfgRO["Read-Only config.json Reader"]
    Disc -.->|"optional loopback no-proxy, --offline disables"| LSRPC["Read-Only LS RPC (GetAllPlugins)"]

    FS --> Snapshot["EnvironmentSnapshot (models.py)"]
    JSONC --> Snapshot
    CfgRO --> Snapshot
    LSRPC --> Snapshot

    Snapshot --> Runner["Check Orchestrator (checks/__init__.py)"]
    Runner --> C1["duplicates.py (DUP-*)"]
    Runner --> C2["budget.py (BUD-*)"]
    Runner --> C3["manifests.py (MAN-*)"]
    Runner --> C4["runtime.py (RUN-*) + agy_cli.py"]
    Runner --> C5["hygiene.py (HYG-*)"]

    C1 --> Report["AuditReport (Findings + Metrics + Summary)"]
    C2 --> Report
    C3 --> Report
    C4 --> Report
    C5 --> Report
    SingleVal --> Report

    Report --> Rep["Reporter (text / json / markdown)"]
```

### Antigravity Discovery Fidelity Rules (`discovery.py`)
To match Antigravity's actual loader without false positives:
1. **Rules discovery**:
   - Global: `~/.gemini/config/GEMINI.md`, `~/.gemini/config/AGENTS.md`, `~/.gemini/config/rules/*.md`, and `~/.gemini/config/rules.json`.
   - Workspace (walking upward from `--workspace` to the first ancestor where `(ancestor / ".git").exists()` — handling both `.git` directories and Git worktree/submodule `.git` files): `GEMINI.md`, `AGENTS.md`, and `{.agents,.agent,_agents,_agent}/rules/*.md` + `rules.json`.
   - Plugins: `<plugin>/rules/*.md` (strictly `.md`, ignoring Cursor `.mdc` files).
   - **Rule `trigger` parsing**: Parses optional YAML frontmatter on rule `.md` files to read `trigger` (default `"always_on"` for `AGENTS.md`/`GEMINI.md` and rules without `trigger`; conditional triggers include `"glob"`, `"model_decision"`, `"manual"`). Only `trigger == "always_on"` non-builtin rules count toward `BUD-003` (`defaultRulesBudget`).
   - **Canonical deduplication**: Deduplicates discovered rule/skill/plugin paths by `os.path.normcase(os.path.realpath(path))` so auditing a workspace inside `~/.gemini` never double-counts files.
2. **Skills discovery**:
   - Loose skills: `<root>/skills/<subdir>/SKILL.md` (1 level deep) and `skills.json` entries/inherits.
   - Plugin skills: supports **both** `<plugin>/skills/SKILL.md` (used by official `android-cli-plugin` and `google_maps_platform`) and `<plugin>/skills/<subdir>/SKILL.md`.
   - Built-in skills: scans `~/.gemini/antigravity/builtin/skills/` and `~/.gemini/antigravity/builtin/contrib/skills/` as `is_builtin=True` (`builtin_on_disk`), enabling collision detection without inflating user-enabled `BUD-004` counts.
   - Precedence rank + tie-breaker: `priority_rank` (`1=workspace`, `2=workspace_json`, `3=global`, `4=builtin`, `5=global_json`) plus `ancestor_depth` (`0=cwd, 1=parent, ...`) for tier-1 resolution.
3. **Plugins discovery**:
   - Scans `~/.gemini/config/plugins/`, `~/.gemini/antigravity/builtin/plugins/`, workspace `{.agents,.agent,_agents,_agent}/plugins/`, and `plugins.json` entries/inherits (1 level deep per entry).
   - Recognizes native plugin manifest markers: `plugin.json`, `.antigravity-plugin/plugin.json`, and `.gemini-plugin/plugin.json`.
   - Captures `skills`, `rules`, `agents` (`agents/*.md`), `sidecars` (`sidecars/*`), `mcp_config.json`, `hooks.json`, and misplaced `hooks/hooks.json`.
   - **Effective `enabled` resolution**: Consults `~/.gemini/config/config.json` `plugins.<dir_name>` **read-only**. Overrides `enabled` **only** when `isinstance(entry.get("enabled"), bool)`; otherwise falls back to `not bool(plugin_json.get("disabled", False))` (`plugin.json` / `default`).
4. **`plugins.json` & `skills.json` path resolution**:
   - Absolute paths: POSIX `/` or Windows drive (`C:\`, `c:/`) or UNC (`\\server\share`).
   - Home-relative: `~/...` expanded via `Path.home()`.
   - Workspace-relative (per `docs/json_configs.md`): resolves **first** against the directory containing the dot-dir (`.agents/`), falling back to the repository root if not found there. Global relative paths resolve against `~/.gemini/config/`.
   - `inherits` chains track canonicalized visited paths to break cycles and emit `MAN-004`.
5. **Other config files**:
   - `~/.gemini/config/mcp_config.json` (0-byte/whitespace-only treated cleanly as empty server map, not a JSON error), `~/.gemini/config/hooks.json`, workspace `{.agents,...}/hooks.json`, `~/.gemini/antigravity-cli/settings.json` (gracefully marked "not configured" if absent).
6. **Optional Live Language Server RPC (`GetAllPlugins`)**:
   - Enabled by default when `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are set, unless `--offline` is passed.
   - **Strict loopback validation**: Parses `ANTIGRAVITY_LS_ADDRESS` (tolerating optional `http://` prefix) and verifies hostname is strictly `localhost`, `127.0.0.1`, or `::1` before sending `x-codeium-csrf-token`. Non-loopback values are rejected with a safe `INFO`/warning note and never contacted.
   - **No-proxy opener**: Uses `urllib.request.build_opener(urllib.request.ProxyHandler({}))` so corporate/sandbox `HTTP_PROXY` environment variables never intercept loopback traffic (preventing HTTP 403 failures).
   - Sends `{}` when `--global-only` is set, or `{"workspaceUris": [workspace_path.resolve().as_uri()]}` otherwise; enforces 3s timeout, disables HTTP redirects (`_NoRedirectHandler`), and caps responses at 32 MB, immediately projecting only lightweight metadata (`name`, `path`, `dir`, `disabled`, `isGlobal`, skill/agent/rule/mcp counts, `hooks` presence) and discarding inlined `SKILL.md` bodies.
   - Any unreachable/403/timeout response degrades gracefully to an `INFO` note (never a spurious `RUN-005` `WARNING`).

### Core Data Models (`models.py`)
```python
class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

@dataclass(frozen=True)
class Finding:
    check_id: str                  # e.g., "DUP-001", "BUD-004"
    severity: Severity
    category: str                  # duplicates | budget | manifests | runtime | hygiene
    title: str
    message: str
    paths: tuple[str, ...] = ()
    remediation: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

@dataclass
class RuleRecord:
    path: Path
    scope: str                     # global | workspace | plugin | builtin_plugin
    source_name: str               # e.g., "~/.gemini/config" or plugin dir name
    trigger: str                   # always_on | glob | model_decision | manual
    raw_bytes: int                 # UTF-8 encoded byte count
    expanded_bytes: int            # UTF-8 bytes after resolving local @[label](path) includes
    estimated_tokens: int          # ceil(expanded_bytes / 4)
    content_hash: str              # SHA-256 of whitespace-normalized body (frontmatter stripped)
    normalized_body: str           # Whitespace-normalized body for containment/section dedup
    section_hashes: dict[str, str] # Normalized H1/H2 section hash -> heading title
    broken_includes: list[str] = field(default_factory=list)
    is_builtin: bool = False
    is_enabled: bool = True

@dataclass
class SkillRecord:
    name: str | None               # Parsed from SKILL.md frontmatter
    dir_name: str
    skill_md_path: Path
    description: str
    metadata_bytes: int            # UTF-8 bytes of name + description injected into prompt
    scope: str                     # global | workspace | plugin | builtin | global_json | workspace_json
    source_name: str
    priority_rank: int             # 1=workspace, 2=workspace_json, 3=global, 4=builtin, 5=global_json
    ancestor_depth: int = 0        # Tie-breaker within tier 1 (0=cwd, 1=parent, ...)
    is_builtin: bool = False
    is_enabled: bool = True
    frontmatter_error: str | None = None

@dataclass
class PluginRecord:
    dir_name: str                  # Install directory basename (key for config.json & customization://<dir>)
    manifest_name: str | None      # `name` field in plugin.json (defaults to dir_name when omitted)
    effective_name: str            # manifest_name or dir_name
    root_path: Path
    manifest_path: Path | None
    scope: str                     # workspace | workspace_json | global | builtin | global_json
    priority_rank: int
    enabled: bool
    enabled_source: str            # config.json | plugin.json | default
    is_builtin: bool
    is_marketplace: bool           # True when config.json records installedFrom/installProvenance
    skills: list[SkillRecord]
    rules: list[RuleRecord]
    agents: list[Path]
    sidecars: list[Path]
    mcp_config_path: Path | None
    hooks_path: Path | None
    misplaced_hooks_path: Path | None
    manifest_data: dict[str, Any] | None
    manifest_error: str | None = None
```

### Check Catalog Summary

| Category | Check ID | Severity | What It Detects |
| :--- | :--- | :--- | :--- |
| **duplicates** | `DUP-001` | `WARNING` | Duplicate active rule content: both **exact** normalized-body matches AND **embedded/subset containment** (`norm_a in norm_b` for `len(norm_a) >= 150` chars, plus shared substantial H1/H2 sections >= 150 chars), catching consolidated `GEMINI.md` files that duplicate plugin rules. |
| **duplicates** | `DUP-002` | `WARNING` | Both `AGENTS.md` and `GEMINI.md` co-located in the same directory or plugin `rules/` folder (causes double injection). |
| **duplicates** | `DUP-003` | `WARNING` | Duplicate active skill `name` across sources. Distinguishes **cross-tier collisions** (citing Antigravity precedence order while noting that loose + plugin skills can still both surface) from **same-tier collisions** (co-equal plugins or ancestor depth tie-breaker in tier 1). |
| **duplicates** | `DUP-004` | `ERROR` | Duplicate plugin `name` across discovered plugins (second plugin is silently dropped by Antigravity). |
| **duplicates** | `DUP-005` | `ERROR` / `INFO` | Duplicate raw MCP server name across active configs (`ERROR`); unprefixed plugin MCP server names grouped **once per plugin** (`INFO`, avoiding per-server spam). |
| **budget** | `BUD-001` | `ERROR` | Single active rule file exceeds Antigravity's `24,000`-byte UTF-8 cap (after local `@[label](path)` include expansion) and will be truncated. |
| **budget** | `BUD-002` | `WARNING` | Single active rule file exceeds `80%` (`19,200` UTF-8 bytes) of the `24,000`-byte cap. |
| **budget** | `BUD-003` | `WARNING` / `ERROR` | Aggregate active non-builtin **always-on** rules (`trigger == "always_on"`) approach (`>75%`) or exceed (`>100%`) the `20,000`-token `defaultRulesBudget` (`~ceil(bytes/4)` estimate). Conditional (`glob`/`model_decision`) rules are excluded from this cap and reported separately. |
| **budget** | `BUD-004` | `WARNING` | High count of enabled non-builtin skills (`>60` default, `--skill-warn-threshold`) OR high combined skill metadata footprint (`>32,000` UTF-8 bytes default, `--skill-metadata-bytes-threshold`) risking context-budget exclusion; ranks top contributing plugins with `[<name>](customization://<dir>)` links. |
| **budget** | `BUD-005` | `WARNING` | High count of active MCP servers (`>10` default, `--mcp-warn-threshold`) across global + enabled plugins. |
| **manifests** | `MAN-001` | `ERROR` | Invalid JSON/JSONC syntax in any Antigravity config file (`plugin.json`, `plugins.json`, `skills.json`, `hooks.json`, `mcp_config.json`, `rules.json`, `settings.json`, `config.json`), preserving line numbers. 0-byte/whitespace-only global `mcp_config.json` is cleanly treated as an empty map (no error). |
| **manifests** | `MAN-002` | `ERROR` / `WARNING` / `INFO` | `plugin.json` validation: type errors or non-`https://` `homepage`/`repository` (`ERROR`); missing local relative `logo` asset or bad extension (`.png`, `.svg`, `.jpg`, `.jpeg`, `.webp`) (`WARNING`); `http(s)://` `logo` URL (`INFO` for Marketplace plugins, `WARNING` for local custom plugins); `suggestedPrompts` > 3 (`INFO`); unknown top-level or nested keys like `license`, `keywords`, `author.email` (`INFO`: silently ignored by loader). Omitted `name` or `description` is valid per `docs/plugins.md`. |
| **manifests** | `MAN-003` | `ERROR` / `WARNING` | `SKILL.md` missing/invalid YAML frontmatter or missing required `name`/`description` (`ERROR`); non-kebab-case `name` (`WARNING` for local/workspace skills; skipped for built-in or Marketplace skills). |
| **manifests** | `MAN-004` | `ERROR` / `WARNING` | `plugins.json` / `skills.json` schema errors: missing `path`, non-existent target directory/file, invalid regex in `include_only`/`exclude`, or `inherits` cycle (`ERROR`). Also reports broken `@[label](path)` local rule includes (`WARNING`). |
| **manifests** | `MAN-005` | `WARNING` / `INFO` | Hardcoded OS-specific absolute paths (`c:/...`, `C:\...`, `/Users/...`, `\\server\...`) in `plugins.json` or `skills.json`. `WARNING` in workspace `.agents/` configs (breaks teammates) and in global configs pointing under `$HOME` (suggesting `~/...`); `INFO` in global machine-local configs pointing outside `$HOME` (noting portability trade-off). |
| **manifests** | `MAN-006` | `ERROR` / `WARNING` | Native plugin `hooks/hooks.json` without root `hooks.json` (`ERROR`: silently ignored at runtime) or both present (`WARNING`); unknown event type (`ERROR`); wrong flat vs grouped (`matcher`+`hooks`) structure (`ERROR`); invalid `matcher` regex after explicitly allowing `"*"` and `""` wildcards (`ERROR`); unsupported handler `type` (`ERROR`); non-positive `timeout` (`ERROR`). |
| **manifests** | `MAN-007` | `ERROR` / `WARNING` | `mcp_config.json` missing `mcpServers` object (`ERROR`); server configuring neither or both Stdio (`command`) and Streamable HTTP (`url` or legacy `serverUrl`) (`ERROR`); non-`http(s)://` URL (`ERROR`); legacy SSE endpoint (`urlparse(u).path.rstrip("/").lower().endswith("/sse")`) (`WARNING`); calibrated hardcoded-secret heuristic in `env` values (skipping `$VAR`/`${VAR}`/`%VAR%` placeholders and non-secret headers like `X_GOOG_PROXY_HEADERS`, matching high-confidence prefixes like `AIza`/`sk-`/`ghp_`/`AKIA`/`ya29.` or sensitive key names with literal values; never echoes values) (`WARNING`). |
| **runtime** | `RUN-001` | `WARNING` / `INFO` | `agy` CLI installed at `~/.gemini/bin/` but not on `PATH` (`WARNING`, recommends `agy install`), or absent altogether (`INFO`). |
| **runtime** | `RUN-002` | `WARNING` / `INFO` | Hook or MCP executable reachability: uses `shlex.split` (stopping at `||`, `&&`, `;`, `|`, expanding `~`, resolving relative scripts against `hooks.json` parent dir). Recognizes `agy-node` as built-in OK; flags missing shell `node` as `WARNING` for `hooks.json` (which execute via `cmd /c` / `sh -c`) vs `INFO` for Language-Server-managed `mcp_config.json` servers; flags other missing binaries (`dart`, missing relative scripts) as `WARNING`. |
| **runtime** | `RUN-003` | `ERROR` / `WARNING` / `INFO` | Official `agy plugin validate` integration on enabled plugins (plus disabled with `--include-disabled`): parses output so `command "node" not found on PATH` downgrades to `INFO`, other missing-binary MCP `PATH` failures classify as `WARNING` (consistent with `RUN-002`), and genuine manifest/skill structural errors remain `ERROR`. Skipped gracefully if `agy` is unavailable or `--no-agy-validate` is set. |
| **runtime** | `RUN-004` | `INFO` | Runtime & CLI summary (`python`, `git`, `node`, `uv`, `dart`, `agy`, and `~/.gemini/antigravity-cli/settings.json` status — gracefully "not configured" when absent). |
| **runtime** | `RUN-005` | `WARNING` | Live Language Server parity mismatch (`GetAllPlugins` vs filesystem discovery: plugins on disk missing from LS or disabled-state drift). Only emitted when LS RPC actually succeeded. |
| **hygiene** | `HYG-001` | `WARNING` / `INFO` | Orphan plugin entries in `~/.gemini/config/config.json` referencing directories not found on disk (read-only). `WARNING` when the entry has global/Marketplace provenance (`installedFrom`/`installProvenance`); `INFO` otherwise (may belong to another workspace not currently audited). |
| **hygiene** | `HYG-002` | `WARNING` | Legacy/deprecated paths strictly scoped to Antigravity roots (per `migrate-workflows`): `~/.gemini/config/{global_workflows,workflows,workflows.json}`, `~/.gemini/antigravity/{global_skills,skills,global_workflows}`, and `<workspace_ancestor>/{.agents,_agents,.agent,_agent}/{workflows,workflows.json}`. Explicitly **never** flags `.github/workflows/`. |
| **hygiene** | `HYG-003` | `INFO` | Mixed workspace dot-dir aliases (`.agents/`, `.agent/`, `_agents/`, `_agent/`) in the same directory; recommends consolidating to `.agents/`. |

### CLI Interface (`cli.py`)

Pre-normalizes `sys.argv[1:]` before `argparse`: if no subcommand (`audit`, `inventory`, `budget`, `validate`) is present and the first token is not `-h`/`--help`/`--version`, defaults transparently to `audit`. Unknown `--only`/`--skip` categories fail cleanly with exit code `2`.

```text
agy-env-doctor [audit] [options]
  --workspace PATH                 Workspace path to audit (default: cwd)
  --global-only                    Audit global ~/.gemini config only (skip workspace walk)
  --gemini-home PATH               Override ~/.gemini root (for custom installs or testing)
  --format {text,json,markdown}    Output format (default: text)
  --min-severity {info,warning,error}  Filter displayed findings (default: info)
  --only CATS                      Comma-separated categories (duplicates,budget,manifests,runtime,hygiene)
  --skip CATS                      Comma-separated categories to skip
  --include-disabled               Also run manifest & agy-validate checks on disabled plugins
  --offline                        Skip read-only Language Server RPC parity check
  --no-agy-validate                Skip shelling out to `agy plugin validate`
  --skill-warn-threshold N         Enabled non-builtin skill threshold for BUD-004 (default: 60)
  --skill-metadata-bytes-threshold N  Combined skill metadata UTF-8 byte threshold (default: 32000)
  --mcp-warn-threshold N           Active MCP server threshold for BUD-005 (default: 10)
  --rules-token-budget N           Aggregate non-builtin always-on rules budget (default: 20000)
  --fail-on {none,warning,error}   Exit 1 if any finding in active categories meets threshold (default: error)

agy-env-doctor inventory [--workspace PATH] [--global-only] [--gemini-home PATH] [--include-disabled] [--offline] [--format {text,json,markdown}]
agy-env-doctor budget    [--workspace PATH] [--global-only] [--gemini-home PATH] [--offline] [--format {text,json,markdown}] [--min-severity ...] [--skill-warn-threshold N] [--skill-metadata-bytes-threshold N] [--mcp-warn-threshold N] [--rules-token-budget N] [--fail-on {none,warning,error}]
agy-env-doctor validate  <target_path> [--format {text,json,markdown}] [--min-severity ...] [--no-agy-validate] [--fail-on {none,warning,error}]
```

- **Supported `validate <target_path>` targets**:
  - A plugin directory (containing `plugin.json`, `.antigravity-plugin/plugin.json`, or `.gemini-plugin/plugin.json`) — validates manifest, skills, rules, hooks, MCP config, and runs `agy plugin validate` unless `--no-agy-validate`.
  - A skill directory or `SKILL.md` file — validates frontmatter (`MAN-003`).
  - A standalone config file (`plugin.json`, `plugins.json`, `skills.json`, `hooks.json`, `mcp_config.json`, `rules.json`, `settings.json`, or a `.md` rule file).
  - A workspace customization directory (`.agents/`, `.agent/`, `_agents/`, `_agent/`) — validates all configs inside it.
- **`--fail-on` vs `--min-severity` semantics**: `--fail-on` evaluates against **all** findings produced by the active checks (before `--min-severity` display filtering), so hiding `INFO` display items never masks a failing `ERROR` or `WARNING`.
- **Exit codes** (aligned with `argparse` and Unix linter conventions):
  - `0`: Completed cleanly with no findings at or above `--fail-on` threshold (or `--fail-on none`).
  - `1`: Completed, and one or more findings met or exceeded the `--fail-on` threshold.
  - `2`: CLI usage error (invalid flags/categories, unreadable `validate` target path) or unexpected invocation failure.

---

## 4. Key Design Decisions & Trade-offs

* **Decision 1 — Package embedded inside `plugins/antigravity-env-doctor/.../scripts/` + root `pyproject.toml`**:
  * *Rationale*: Single source of truth with zero duplication. Copying/installing `plugins/antigravity-env-doctor/` standalone works immediately via `python .../scripts/agy_doctor.py`, while `pip install -e .` exposes `agy-env-doctor` globally.
  * *Trade-off*: Deeper source path inside the repo, mitigated by root `pyproject.toml` and `tests/__init__.py` `sys.path` wiring.
* **Decision 2 — Strictly Read-Only & Surface-Aware Remediation**:
  * *Rationale*: Antigravity's `plugin` skill forbids hand-editing `~/.gemini/config/config.json` (owned atomically by the Language Server at mode `0600`) and restricts state-mutation RPCs from shell subprocesses.
  * *Remediation Policy*: Primary remediation for plugin toggles in `SKILL.md` and Markdown output is always one-click `[<name>](customization://<dir>)` links (keyed strictly by install directory name `<dir>`, never `plugin.json`'s `name`). `agy plugin disable <dir>` is mentioned explicitly only as a standalone CLI option when not operating inside the desktop/IDE Language Server.
* **Decision 3 — Real-World Calibration Against Official Google Plugins**:
  * *Rationale*: Empirical inspection of the 14 official Marketplace plugins installed on this host revealed `license`/`keywords`/`author.email`, `https://` logo URLs, 4 `suggestedPrompts`, `serverUrl`, `"matcher": "*"`, `skills/SKILL.md`, nested YAML `metadata:` blocks, `rules/*.mdc` alongside `rules/*.md`, 0-byte `mcp_config.json`, and Language-Server-bundled `node` MCP servers. Calibrating checks against these prevents alert fatigue and false `ERROR` exit codes.
* **Decision 4 — Exact + Containment Rule Deduplication (`DUP-001`)**:
  * *Rationale*: Consolidating multiple rules into `~/.gemini/config/GEMINI.md` or `.agents/rules/AGENTS.md` (as done by `init-workspace.ps1`) defeats pure whole-file hashing. Combining normalized whole-body hash equality, full-body containment (`>= 150` chars), and H1/H2 section hashes catches both exact and consolidated duplications cleanly.
* **Decision 5 — Safe Loopback-Only, Proxy-Bypassing Language Server RPC**:
  * *Rationale*: Validating loopback hostnames prevents `ANTIGRAVITY_CSRF_TOKEN` exfiltration; bypassing `HTTP_PROXY` for verified loopback targets fixes empirical `HTTP 403` failures in proxied sessions; immediate metadata projection avoids loading megabytes of inlined `SKILL.md` text.

---

## 5. Security, Reliability & Edge Cases

* **No Secret Exposure**:
  * Never reads or emits `userSettings` or credential fields from `config.json` (reads only `plugins` map keys, boolean `enabled`, and provenance presence).
  * Never sends `ANTIGRAVITY_CSRF_TOKEN` to any non-loopback host and never prints it.
  * Never includes `mcp_config.json` `env` values in `Finding`, text, Markdown, or JSON outputs — reports only server name and env key name.
  * Subprocess calls (`agy plugin validate`) always use argument lists (`shell=False`) and explicit `15s` timeouts.
* **Cycle & Path Traversal Protection**:
  * `plugins.json` / `skills.json` `inherits` chains track canonicalized visited paths to break cycles and emit `MAN-004`.
  * Rule `@[label](path)` include expansion tracks visited canonical paths, enforces max depth (8), ignores remote URLs (`http://`, `https://`), and records missing local targets in `broken_includes`.
  * Filesystem walk-up checks `(ancestor / ".git").exists()` (handling `.git` files in worktrees/submodules) and terminates cleanly at filesystem/drive roots.
* **Cross-Platform & Encoding Resilience**:
  * Canonical path deduplication uses `os.path.normcase(os.path.realpath(path))` across Windows/macOS/Linux.
  * Text reads use `encoding="utf-8-sig"`, `errors="replace"` to handle UTF-8 BOMs and malformed bytes gracefully.
  * `jsonc.py` strips standard C/JS-style `//` and non-nested `/* ... */` comments while preserving newlines so `JSONDecodeError` line numbers remain accurate, and handles escaped quotes/backslashes inside strings.
  * Text reporter uses ASCII-safe tags (`[ERR]`, `[WARN]`, `[INFO]`, `[OK]`) so legacy Windows codepages (`cp1252`) never raise `UnicodeEncodeError`.
* **Graceful Degradation**:
  * Missing `~/.gemini/config/` or `~/.gemini/antigravity-cli/` produces a clean report without raising `FileNotFoundError`.
  * Missing `agy` binary emits `RUN-001` and skips `agy plugin validate` cleanly.
  * Broken symlinks/junctions or permission errors (`OSError`) are caught and recorded without aborting the audit.
