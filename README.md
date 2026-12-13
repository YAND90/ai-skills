# AI Skills & Workflows

A curated collection of agentic skills, rules, and workflows designed to enforce high-quality software engineering practices when working with LLMs and AI coding assistants. 

---

## 🚀 The Workspace Bootstrapper (Repo Helper)
Instantly inject senior-level engineering discipline into any new project. The included bootstrapper scripts initialize Git and configure your directory with the right rules for **Cursor**, **Claude Code**, **Codex**, or **Google Antigravity**.

**Usage:**
Open your terminal in your project directory and run the bootstrapper pointing to this repository:

**Windows (PowerShell):**
```powershell
/path/to/ai-skills/init-workspace.ps1 -Tool cursor  # Options: cursor, claude, codex, agy, all
```

**Mac / Linux (Bash):**
```bash
/path/to/ai-skills/init-workspace.sh claude       # Options: cursor, claude, codex, agy, all
```
* **EGM-capable tools (`claude`, `codex`, `agy`)**: Generates `CLAUDE.md`, `AGENTS.md` (only on explicit `codex` so `all` never triggers `DUP-001` in Antigravity alongside `.agents/rules/AGENTS.md`), or `.agents/rules/AGENTS.md` containing the **Principal Engineer Charter** + **Goldfish & Elephant Code Review Protocol** (omitting `pre-coding-prep` because specs belong to official Google **EGM**).
* **Fallback tools (`cursor`)**: Generates `.cursorrules` containing the full 3-part bundle (**Principal Engineer Charter** + **Universal Pre-Coding Prep** + **Code Review Protocol**).
* **Antigravity duplicate guard**: When global Antigravity plugins are already configured on the machine, Antigravity workspace rule generation is automatically skipped to avoid duplicate rule injection (`DUP-001`); pass `-ForceAgyFallback` (PowerShell) or `--force-agy-fallback` (Bash) to emit standalone workspace fallback rules.

---

## 🌍 Universal Prompts (For Cursor, Claude Code, Codex, Custom GPTs)
For **Claude Code** and **Codex**, pair [principal-engineer.md](./universal/principal-engineer.md) + [code-review.md](./universal/code-review.md) with official Google **EGM**. For **Cursor** or **Custom GPTs** without EGM, include [pre-coding-prep.md](./universal/pre-coding-prep.md) as the spec fallback:

* [**Universal Principal Engineer Charter**](./universal/principal-engineer.md): Evidence-first Principal/Staff Engineer + Architect + EM mindset, anti-hallucination protocol, Tier 1/2/3 + EGM routing, Red-Green-Refactor TDD, root-cause debugging, Karpathy's 4 guidelines, and the Iron Law of Verification.
* [**Universal Pre-Coding Preparation (Fallback for Non-EGM Tools)**](./universal/pre-coding-prep.md): Scale-adaptive workflow (`Tier 1/2/3`) with brownfield delta specs and greenfield scaffolding for tools without official Google EGM (such as Cursor and Custom GPTs).
* [**Universal Code Review (Goldfish & Elephant)**](./universal/code-review.md): Dual-pass code review protocol covering EGM spec compliance, architectural boundaries, regression test rigor, per-milestone checkpoints, and fresh re-verification.

---

## 🛠️ Antigravity Plugins
If you are using **Google Antigravity**, these 4 companion plugins are pre-packaged with `plugin.json` manifests, `SKILL.md` frontmatter, and flat `invoke_subagent` loops (with zero pre-coding overlap with official Google **EGM**):

### 1. [Principal Engineer Operating Charter (`plugins/principal-engineer`)](./plugins/principal-engineer/)
An evidence-first Principal/Staff Engineer, System Architect, and Engineering Manager operating role combining Karpathy's 4 coding guidelines, anti-hallucination rigor, the Tier 1/2/3 + EGM workflow router (with missing-EGM `<plugin-card>` detection), Red-Green TDD, root-cause debugging, and the Iron Law of Verification.
* **`rules/AGENTS.md`**: Always-on operating charter (`<= 3,500` bytes) with the Primary-Coding-Agent Tier 1/2/3 + EGM workflow router and self-contained Iron Law + 5-step verification gate.
* **`skills/verification-before-completion/SKILL.md`**: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
* **`skills/test-driven-development/SKILL.md`**: Strict Red-Green-Refactor test-first discipline adapted from MIT-licensed `obra/superpowers`.
* **`skills/systematic-debugging/SKILL.md`**: Structured 4-phase root-cause debugging workflow + 3-fix circuit breaker adapted from MIT-licensed `obra/superpowers`.
* **`agents/principal-architect.md`**: Read-only specialist subagent (`mainAgent: false`, `subagent: true`) for independent architecture and RFC critiques.

### 2. [Code Review Protocol (`plugins/code-review-protocol`)](./plugins/code-review-protocol/)
A read-only, dual-pass code review protocol with per-milestone cadence for large tasks and `principal-architect` escalation.
* **`rules/AGENTS.md`**: Governs skip scope, milestone checkpoints, read-only review separation, approved EGM spec / `design.md` compliance, test rigor, and fresh post-fix verification.
* **`skills/code-review-protocol/SKILL.md`**: Invokes `Goldfish & Elephant Code Reviewer` (or `principal-architect`) using Antigravity's flat `invoke_subagent` schema, with optional `/egm:egm-drift-report` follow-up.

### 3. [Antigravity Environment Doctor (`plugins/antigravity-env-doctor`)](./plugins/antigravity-env-doctor/)
A zero-dependency, read-only Python 3.12+ CLI and Antigravity skill for auditing global (`~/.gemini/config/`) and workspace (`.agents/`) Antigravity environments.
* **`skills/antigravity-env-doctor/SKILL.md`**: On-demand diagnostic runbook (no always-on rules overhead).
* **`skills/antigravity-env-doctor/scripts/agy_doctor.py`**: Standalone CLI supporting `audit` (including `HYG-004` companion EGM detection), `inventory`, `budget`, and `validate` (`text`, `json`, `markdown` outputs).
* **Optional CLI install**: Run `pip install -e .` from the repo root to expose `agy-env-doctor` globally.

### 4. [Portable Markdown Memory (`plugins/portable-memory`)](./plugins/portable-memory/)
An opt-in (`"disabled": true`), zero-dependency Python 3.12+ cross-session memory plugin backed by private local or GitHub Git-tracked Markdown.
* **`hooks.json` & `scripts/session_start.py`**: Fail-open `SessionStart` index injection (zero `Stop` hooks, `<= 10 KB` default Markdown budget), machine-local session registration, and rate-limited missed-run catch-up notices (`notice_state.json`).
* **`skills/memory-setup|dream|review/SKILL.md` & `agents/memory-extractor.md`**: Guided private initialization, tier-isolated batch consolidation (`synced` vs. gitignored `local-projects/`), sanitization, `governance/CHANGELOG.md` + `governance/PROPOSALS.md` governance (`proposals list|accept|dismiss`), fail-closed weekly review/push, and Codex user-global `AGENTS.md` pointer export (`export --target codex`).

### Installation (Antigravity)
You can load these globally by adding this repository's `plugins/` subdirectory (e.g., `<path-to-repo>/plugins`) to your `~/.gemini/config/plugins.json` configuration.

### Recommended Stack with Official Google EGM
Pair these 4 plugins (or `universal/principal-engineer.md` + `universal/code-review.md`) with Google's official **Elephant-Goldfish Model (`egm`)** (`https://github.com/google/elephant-goldfish-model`) for Tier-3 specs:
* **Antigravity**: Install `Elephant-Goldfish Model` (`antigravity-plugins-official/plugin/egm`) from the Antigravity Marketplace so updates stay automatic (or `agy plugin install https://github.com/google/elephant-goldfish-model` on `agy CLI >= 1.4.8`; on older CLI releases use the Marketplace card or EGM's manual bundle install). `principal-engineer` auto-detects missing `egm-*` subagents on Tier 3 (when `invoke_subagent` is exposed) and surfaces the Marketplace card, and `antigravity-env-doctor` flags missing/disabled `egm` via `HYG-004`.
* **Claude Code**: `claude plugin marketplace add google/elephant-goldfish-model && claude plugin install egm@egm`
* **Codex**: `codex plugin marketplace add google/elephant-goldfish-model && codex plugin add egm@egm`
* **Role split**: `egm` handles Tier-3 specs (via user-invoked `/egm:egm-brainstorm` → `/egm:egm-draft` → `/egm:egm-review` → `/egm:egm-resolve`), while `principal-engineer` + `code-review-protocol` handle Tier 1/2/3 routing, TDD, root-cause debugging, post-code review, and Iron-Law verification.

### Attributions & Licenses
Third-party MIT attributions for `plugins/principal-engineer` and `universal/principal-engineer.md` are recorded in [THIRD_PARTY_NOTICES.md](./plugins/principal-engineer/THIRD_PARTY_NOTICES.md).
