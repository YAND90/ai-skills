# Implementation & Execution Plan: Antigravity Environment Doctor (`agy-env-doctor`)

## 1. Prerequisites & Environment Setup
- [x] Verify Python 3.12+ (`Python 3.12.10` verified) and Git (`git` verified) on `PATH`.
- [x] Verify existing repository state at [c:/YAND/dev/ai/gemini/skills](file:///c:/YAND/dev/ai/gemini/skills) (`master`, clean working tree).
- [x] Verify `~/.gemini/config/plugins.json` points to `c:/YAND/dev/ai/gemini/skills/plugins` and check live `GetAllPlugins` inventory for name collisions (`antigravity-env-doctor` is unique).
- [x] Add `.gitignore` and `pyproject.toml` at the repository root without modifying existing plugins (`pre-coding-prep`, `code-review-protocol`).

---

## 2. Step-by-Step Milestones

### Milestone 1: Scaffolding & Core Foundations
- [x] Task 1.1: Create repository-level `.gitignore` (ignoring `__pycache__/`, `*.pyc`, `*.egg-info/`, `.pytest_cache/`, `build/`, `dist/`, `.venv/`) and `pyproject.toml` with explicit `[build-system]` (`setuptools>=61.0`), `[tool.setuptools.packages.find]` (`where = ["plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts"]`, `include = ["agy_env_doctor*"]`), and `[project.scripts]` (`agy-env-doctor = "agy_env_doctor.cli:main"`). Create `tests/__init__.py` adding the scripts directory to `sys.path`.
- [x] Task 1.2: Create plugin directory skeleton under `plugins/antigravity-env-doctor/` (`plugin.json` using strictly official fields only, `README.md`, `skills/antigravity-env-doctor/SKILL.md`, `references/checks-catalog.md`, `scripts/agy_doctor.py` with `sys.dont_write_bytecode = True`, and `scripts/agy_env_doctor/` package).
- [x] Task 1.3: Implement `models.py` (`Severity`, `Finding`, `RuleRecord` including `trigger`, `normalized_body`, `section_hashes`, `broken_includes`; `SkillRecord` including `metadata_bytes`, `ancestor_depth`, `is_builtin`; `PluginRecord` including `is_marketplace`, `agents`, `sidecars`; `McpServerRecord`, `HookRecord`, `EnvironmentSnapshot`, `AuditReport` with JSON serialization).
- [x] Task 1.4: Implement `jsonc.py` and `frontmatter.py`:
  - `jsonc.py`: state-machine JSONC parser supporting `//` line comments (including at EOF without newline), non-nested `/* ... */` block comments (erroring cleanly on unterminated `/*`), trailing commas before `}`/`]` separated by comments/whitespace, UTF-8 BOM, escaped quotes/backslashes inside strings (`"C:\\dir\\"`), `//` and `/*` inside strings (`"https://..."`, `"**/lib/**/*.dart"`), and **preserving newlines** when stripping comments so `JSONDecodeError` line numbers stay exact.
  - `frontmatter.py`: stdlib YAML frontmatter parser handling UTF-8 BOM, `\r\n` line endings, closing `---`/`...` only at column 0, quoted strings containing `:`, block scalars (`>`, `>-`, `>+`, `|`, `|-`, `|+`) with indentation tracking (ignoring `- SQL:` or colons inside scalar bodies), and safely parsing/skipping nested mappings (e.g., `metadata:`) and sequences without allowing indented child keys to overwrite top-level fields.
- [x] Checkpoint: Run `test_jsonc.py` and `test_frontmatter.py`, verifying all edge cases above plus a smoke pass against real installed `SKILL.md` files (148+ files with `metadata:` blocks).

### Milestone 2: Discovery Engine & Official `agy` Integration
- [x] Task 2.1: Implement `discovery.py`:
  - Resolve global `~/.gemini/config/` (`GEMINI.md`, `AGENTS.md`, `rules/*.md`, `rules.json`, `skills/`, `plugins/`, `plugins.json`, `skills.json`, `hooks.json`, `mcp_config.json`, `config.json`), `~/.gemini/antigravity/builtin/` (`plugins/`, `skills/`, `contrib/skills/`), and `~/.gemini/antigravity-cli/settings.json` (gracefully noting "not configured" when absent).
  - Parse `plugins.json` and `skills.json` (`entries`, `inherits`, `include_only`, `exclude`, cycle detection, Windows drive/UNC + POSIX + `~/` + dot-dir-first-then-repo-root relative path resolution).
  - Support native plugin markers (`plugin.json`, `.antigravity-plugin/plugin.json`, `.gemini-plugin/plugin.json`), both `skills/SKILL.md` and `skills/<subdir>/SKILL.md`, `rules/*.md` (ignoring `.mdc`), `agents/*.md`, `sidecars/*`, `hooks.json`, `hooks/hooks.json`, and `mcp_config.json` (treating 0-byte/whitespace-only global `mcp_config.json` as an empty map).
  - Read `~/.gemini/config/config.json` **read-only**, overriding plugin `enabled` **only** when `isinstance(entry.get("enabled"), bool)` and recording `is_marketplace` provenance without reading/exposing `userSettings` or secrets.
  - Walk workspace upward stopping at `(ancestor / ".git").exists()` (supporting Git worktrees/submodules), tracking `ancestor_depth` and deduplicating canonical paths (`os.path.normcase(os.path.realpath(p))`).
  - Parse rule `trigger` frontmatter (`always_on` default vs `glob`/`model_decision`/`manual`), compute UTF-8 raw & `@[label](path)` expanded byte sizes (cycle-safe, max depth 8, tracking `broken_includes`), estimated tokens (`ceil(bytes/4)`), normalized body, content hash, and H1/H2 section hashes.
  - Implement optional read-only Language Server RPC client (`GetAllPlugins`) with **strict loopback host validation** (`localhost`, `127.0.0.1`, `::1`), **no-proxy opener** (`ProxyHandler({})`), `{}` body for `--global-only` else `workspaceUris`, 3s timeout, 32 MB cap, metadata-only projection (extracting `.agents[].agent.name`), and graceful `INFO` fallback if unreachable/403.
- [x] Task 2.2: Implement `agy_cli.py`:
  - Locate `agy` on `PATH` and fallback install paths (`~/.gemini/bin/agy.exe` / `~/.gemini/bin/agy`).
  - Run read-only `agy plugin validate <plugin_dir>` (`subprocess.run`, `shell=False`, 15s timeout) and classify output into structural errors vs MCP `node`/other `PATH` warnings.
  - Probe common runtimes (`python`, `git`, `node`, `npm`, `uv`, `dart`, `agy`) read-only via `shutil.which`.
- [x] Checkpoint: Run `test_discovery.py` covering global + workspace walk-up (including `.git` file worktrees), `plugins.json` inheritance/cycles/relative-path fallback, `config.json` optional `enabled`, built-in skills, direct `skills/SKILL.md`, `rules/*.md` vs `.mdc`, and loopback/no-proxy LS RPC mocking.

### Milestone 3: Audit Check Modules (`DUP`, `BUD`, `MAN`, `RUN`, `HYG`)
- [x] Task 3.1: Implement `checks/duplicates.py` (`DUP-001` through `DUP-005`): exact + embedded/containment (`>= 150` chars) + shared-section rule duplication, co-located `AGENTS.md` + `GEMINI.md`, cross-tier and same-tier skill name collisions, global plugin `name` collisions, and MCP server collisions (with unprefixed `INFO` grouped once per plugin).
- [x] Task 3.2: Implement `checks/budget.py` (`BUD-001` through `BUD-005`): per-file 24,000 UTF-8 byte cap & 80% warning, 20,000-token non-builtin **always-on** rules budget, enabled non-builtin skill count & metadata byte footprint (`32,000` bytes default) with ranked plugin breakdown + `[<name>](customization://<dir>)` links, and active MCP server count.
- [x] Task 3.3: Implement `checks/manifests.py` (`MAN-001` through `MAN-007`): JSON/JSONC syntax (0-byte global `mcp_config.json` allowed), calibrated `plugin.json` schema checks, `SKILL.md` frontmatter checks (skipping kebab-case warnings on built-ins/Marketplace), `plugins.json`/`skills.json` schema + broken rule includes + portability (`MAN-005` workspace vs global `$HOME` vs outside `$HOME`), `hooks.json` structure/placement (explicitly allowing `"matcher": "*"` and `""`), and `mcp_config.json` (`url` OR `serverUrl`, parsed `/sse` path check, calibrated secret heuristic never echoing values), plus `validate_target()` for all supported `validate <target_path>` types.
- [x] Task 3.4: Implement `checks/runtime.py` (`RUN-001` through `RUN-005`): `agy` on `PATH`, `shlex`-based hook/MCP executable reachability (`agy-node` OK, shell `node` `WARNING` for hooks vs `INFO` for MCP), calibrated `agy plugin validate` integration, runtime & CLI `settings.json` summary, and LS RPC parity check.
- [x] Task 3.5: Implement `checks/hygiene.py` (`HYG-001` through `HYG-003`): provenance-aware `config.json` orphan checks, strictly Antigravity-scoped legacy paths (never `.github/workflows/`), and mixed workspace dot-dir aliases.
- [x] Task 3.6: Implement `checks/__init__.py` orchestrator supporting category `--only`/`--skip` validation and severity filtering.
- [x] Checkpoint: All check unit tests pass on synthetic fixtures covering positive detections, negative (clean) cases, official-plugin calibrations, and edge cases.

### Milestone 4: CLI, Reporters, Plugin Authoring & Documentation
- [x] Task 4.1: Implement `reporter.py` with three clean output formats:
  - `text`: concise ASCII-safe terminal report (`[ERR]`, `[WARN]`, `[INFO]`, `[OK]`) grouped by severity/category with summary metrics and actionable remediation steps.
  - `json`: machine-readable deterministic JSON schema (`schemaVersion`, `summary`, `metrics`, `inventory`, `findings`).
  - `markdown`: report with clickable `[<name>](customization://<dir>)` plugin links for Antigravity chat and docs.
- [x] Task 4.2: Implement `cli.py`, `__main__.py`, and standalone `scripts/agy_doctor.py` supporting default `audit`, `inventory`, `budget`, and `validate` subcommands with full shared flag parity, pre-normalized optional `[audit]` subcommand, `--fail-on` evaluated before `--min-severity` display filtering, and aligned exit codes (`0` = clean, `1` = findings met `--fail-on`, `2` = CLI/invocation error).
- [x] Task 4.3: Finalize `plugins/antigravity-env-doctor/plugin.json` (strictly official fields only, zero findings under its own `validate`), `README.md`, `skills/antigravity-env-doctor/SKILL.md` (invoking `scripts/agy_doctor.py` directly via `python` and surfacing `customization://<dir>` links), and `references/checks-catalog.md`; update repository root `README.md`.
- [x] Checkpoint: Run `& "$env:USERPROFILE\.gemini\bin\agy.exe" plugin validate c:\YAND\dev\ai\gemini\skills\plugins\antigravity-env-doctor` and `python plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts/agy_doctor.py validate plugins/antigravity-env-doctor` (from repo root) and verify both pass cleanly with zero findings.

### Milestone 5: Verification, Automated Tests & Live Audit
- [x] Task 5.1: Write full unit and CLI integration test suite under `tests/` (`test_jsonc.py`, `test_frontmatter.py`, `test_discovery.py`, `test_checks_duplicates.py`, `test_checks_budget.py`, `test_checks_manifests.py`, `test_checks_runtime_hygiene.py`, `test_cli_integration.py`).
- [x] Task 5.2: Run `python -m unittest discover -s tests -v` and verify 100% pass rate.
- [x] Task 5.3: Run live audit against the host environment (`audit`, `inventory`, `budget`, `validate`, `--format json`, `--format markdown`) and confirm it accurately detects the known live issues (consolidated global `GEMINI.md` duplicating both plugins + dual `AGENTS.md`/`GEMINI.md`, high active skill count `>160` non-builtin skills, `agy` missing from `PATH`, `plugins.json` hardcoded path, missing `dart` / shell `node` for hooks) with **zero false-positive `ERROR`s** on healthy official Marketplace plugins or 0-byte `mcp_config.json`.
- [x] Task 5.4: Verify live Language Server plugin discovery (`GetAllPlugins`) shows `antigravity-env-doctor` with expected skill count and zero collisions.
- [x] Task 5.5: Execute mandatory **Goldfish & Elephant Code Review** via sub-agent and resolve all critical/actionable findings before finishing.

---

## 3. Verification & Acceptance Criteria

* **Automated Commands** (run with working directory `c:\YAND\dev\ai\gemini\skills`):
  * Full test suite: `python -m unittest discover -s tests -v`
  * Syntax/compile check: `python -m compileall -q plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts tests`
  * Official plugin validator: `& "$env:USERPROFILE\.gemini\bin\agy.exe" plugin validate c:\YAND\dev\ai\gemini\skills\plugins\antigravity-env-doctor`
  * Standalone CLI smoke tests (from `c:\YAND\dev\ai\gemini\skills`):
    * `python plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts/agy_doctor.py audit --workspace c:\YAND\dev\ai\gemini\skills`
    * `python plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts/agy_doctor.py budget --format markdown`
    * `python plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts/agy_doctor.py inventory --format json`
    * `python plugins/antigravity-env-doctor/skills/antigravity-env-doctor/scripts/agy_doctor.py validate plugins/antigravity-env-doctor`
* **Manual Verification Steps**:
  1. Confirm `git status` in `c:\YAND\dev\ai\gemini\skills` shows no untracked `__pycache__` artifacts and no unintended edits to existing plugins (`pre-coding-prep`, `code-review-protocol`).
  2. Confirm `~/.gemini/config/config.json` and all `~/.gemini/config/` files remain completely untouched (read-only guarantee).
  3. Confirm live `GetAllPlugins` RPC detects `antigravity-env-doctor` cleanly with its `antigravity-env-doctor` skill and valid `customization://antigravity-env-doctor` link.
