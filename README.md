# AI Skills & Workflows

A curated collection of agentic skills, rules, and workflows designed to enforce high-quality software engineering practices when working with LLMs and AI coding assistants. 

---

## 🚀 The Workspace Bootstrapper (Repo Helper)
Instantly inject senior-level engineering discipline into any new project. The included bootstrapper scripts will initialize Git and automatically configure your directory with the correct rules for your chosen AI tool (Cursor, Claude, or Antigravity).

**Usage:**
Open your terminal in your new, empty project directory and run the bootstrapper pointing to this repository:

**Windows (PowerShell):**
```powershell
/path/to/ai-skills/init-workspace.ps1 -Tool cursor  # Options: cursor, claude, agy, all
```

**Mac / Linux (Bash):**
```bash
/path/to/ai-skills/init-workspace.sh claude       # Options: cursor, claude, agy, all
```
*This will auto-generate `.cursorrules`, `.clauderules`, or `.agents/rules/AGENTS.md` pre-loaded with the Principal Engineer charter, scale-adaptive pre-coding prep, and Goldfish & Elephant review loops. When global Antigravity plugins are already configured on the machine, Antigravity workspace rule generation is automatically skipped to avoid duplicate rule injection (`DUP-001`); pass `-ForceAgyFallback` (PowerShell) or `--force-agy-fallback` (Bash) to emit standalone workspace fallback rules.*

---

## 🌍 Universal Prompts (For Cursor, Claude Code, Custom GPTs)
If you prefer manual setup for tools like **Cursor**, **Claude Code**, or **Custom GPTs**, you can drop these universal markdown files directly into your system prompt configurations:

* [**Universal Principal Engineer Charter**](./universal/principal-engineer.md): Evidence-first Principal/Staff Engineer + Architect + EM mindset, anti-hallucination protocol, Red-Green-Refactor TDD, root-cause debugging, Karpathy's 4 guidelines, and the Iron Law of Verification.
* [**Universal Pre-Coding Preparation**](./universal/pre-coding-prep.md): Scale-adaptive workflow (`Tier 1/2/3`) with brownfield delta specs, greenfield `design.md`/`implementation.md` scaffolding, and scoped spec review before writing code.
* [**Universal Code Review (Goldfish & Elephant)**](./universal/code-review.md): Dual-pass code review protocol covering spec compliance, architectural boundaries, regression test rigor, per-milestone checkpoints, and fresh re-verification.

---

## 🛠️ Antigravity Plugins
If you are using **Google Antigravity**, these plugins are pre-packaged with `plugin.json` manifests, `SKILL.md` frontmatter, and flat `invoke_subagent` loops for seamless integration.

### 1. [Pre-Coding Preparation (`plugins/pre-coding-prep`)](./plugins/pre-coding-prep/)
A scale-adaptive pre-implementation workflow matching ceremony to task scope so routine edits stay fast while risky changes remain disciplined.
* **`rules/AGENTS.md`**: Enforces a Tier 1 (Trivial) / Tier 2 (Brownfield Delta Spec) / Tier 3 (Greenfield) gate, conditional discovery, and architectural-doc review scoping.
* **`skills/pre-coding-discovery-and-scaffolding/SKILL.md`**: Execution workflow for delta specs + archive lifecycle, full `design.md`/`implementation.md` scaffolding, and read-only sub-agent doc review.
* **`skills/pre-coding-discovery-and-scaffolding/references/templates.md`**: Standardized templates for `design.md`, `implementation.md`, and brownfield delta specs (`change.md`).

### 2. [Code Review Protocol (`plugins/code-review-protocol`)](./plugins/code-review-protocol/)
A read-only, dual-pass code review protocol with per-milestone cadence for large tasks and `principal-architect` escalation.
* **`rules/AGENTS.md`**: Governs skip scope, milestone checkpoints, read-only review separation, approved EGM spec / `design.md` compliance, test rigor, and fresh post-fix verification.
* **`skills/code-review-protocol/SKILL.md`**: Invokes `Goldfish & Elephant Code Reviewer` (or `principal-architect`) using Antigravity's flat `invoke_subagent` schema, with optional `/egm:egm-drift-report` follow-up.

### 3. [Antigravity Environment Doctor (`plugins/antigravity-env-doctor`)](./plugins/antigravity-env-doctor/)
A zero-dependency, read-only Python 3.12+ CLI and Antigravity skill for auditing global (`~/.gemini/config/`) and workspace (`.agents/`) Antigravity environments.
* **`skills/antigravity-env-doctor/SKILL.md`**: On-demand diagnostic runbook (no always-on rules overhead).
* **`skills/antigravity-env-doctor/scripts/agy_doctor.py`**: Standalone CLI supporting `audit`, `inventory`, `budget`, and `validate` (`text`, `json`, `markdown` outputs).
* **Optional CLI install**: Run `pip install -e .` from the repo root to expose `agy-env-doctor` globally.

### 4. [Principal Engineer Operating Charter (`plugins/principal-engineer`)](./plugins/principal-engineer/)
An evidence-first Principal/Staff Engineer, System Architect, and Engineering Manager operating role combining Karpathy's 4 coding guidelines, anti-hallucination rigor, the Tier 1/2/3 + EGM workflow router, Red-Green TDD, root-cause debugging, and the Iron Law of Verification.
* **`rules/AGENTS.md`**: Always-on operating charter (`<= 3,500` bytes) with the Primary-Coding-Agent Tier 1/2/3 + EGM workflow router and self-contained Iron Law + 5-step verification gate.
* **`skills/verification-before-completion/SKILL.md`**: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
* **`skills/test-driven-development/SKILL.md`**: Strict Red-Green-Refactor test-first discipline adapted from MIT-licensed `obra/superpowers`.
* **`skills/systematic-debugging/SKILL.md`**: Structured 4-phase root-cause debugging workflow + 3-fix circuit breaker adapted from MIT-licensed `obra/superpowers`.
* **`agents/principal-architect.md`**: Read-only specialist subagent (`mainAgent: false`, `subagent: true`) for independent architecture and RFC critiques.

### Installation (Antigravity)
You can load these globally by adding this repository's `plugins/` subdirectory (e.g., `<path-to-repo>/plugins`) to your `~/.gemini/config/plugins.json` configuration.

### Recommended Antigravity Stack with Official Google EGM
If you install Google's official **Elephant-Goldfish Model (`egm`)** (`https://github.com/google/elephant-goldfish-model`) for Tier-3 specs:
* **Disable `pre-coding-prep`** in Antigravity Customizations (`customization://pre-coding-prep`) so `egm` owns heavy specs without rule overlap (`plugins/pre-coding-prep` stays in this repo as a fallback for non-EGM / `universal/` setups).
* **Keep `principal-engineer`, `code-review-protocol`, and `antigravity-env-doctor` enabled**: `principal-engineer/rules/AGENTS.md` routes Tier 1 (trivial), Tier 2 (`/plan` / brownfield), and Tier 3 (prompts the user to invoke `/egm:egm-brainstorm` → `/egm:egm-draft` → `/egm:egm-review` → `/egm:egm-resolve`, because EGM skills set `disable-model-invocation: true`), while `principal-engineer` + `code-review-protocol` handle TDD, root-cause debugging, post-code review, and Iron-Law verification.

### Attributions & Licenses
Third-party MIT attributions for `plugins/principal-engineer` and `universal/principal-engineer.md` are recorded in [THIRD_PARTY_NOTICES.md](./plugins/principal-engineer/THIRD_PARTY_NOTICES.md).
