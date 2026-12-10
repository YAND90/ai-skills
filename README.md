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
*This will auto-generate `.cursorrules`, `.clauderules`, or `.agents/rules/AGENTS.md` pre-loaded with the Principal Engineer charter and Goldfish & Elephant review loops. When global Antigravity plugins are already configured on the machine, Antigravity workspace rule generation is automatically skipped to avoid duplicate rule injection (`DUP-001`); pass `-ForceAgyFallback` (PowerShell) or `--force-agy-fallback` (Bash) to emit standalone workspace fallback rules.*

---

## 🌍 Universal Prompts (For Cursor, Claude Code, Custom GPTs)
If you prefer manual setup for tools like **Cursor**, **Claude Code**, or **Custom GPTs**, you can drop these universal markdown files directly into your system prompt configurations:

* [**Universal Principal Engineer Charter**](./universal/principal-engineer.md): Evidence-first Principal/Staff Engineer + Architect + EM mindset, anti-hallucination protocol, Karpathy's 4 guidelines, and the Iron Law of Verification.
* [**Universal Pre-Coding Preparation**](./universal/pre-coding-prep.md): The 4-step workflow to evaluate tech, check environments, and scaffold `design.md`/`implementation.md` before writing code.
* [**Universal Code Review (Goldfish & Elephant)**](./universal/code-review.md): The rigorous dual-pass self-review protocol that the LLM must execute before finalizing any code.

---

## 🛠️ Antigravity Plugins
If you are using **Google Antigravity**, these plugins are pre-packaged with `plugin.json` manifests, `SKILL.md` frontmatter, and `invoke_subagent` auto-trigger loops for seamless integration.

### 1. [Pre-Coding Preparation (`plugins/pre-coding-prep`)](./plugins/pre-coding-prep/)
A mandatory workflow to execute *before* writing any code. It prevents AI agents from jumping straight into implementation without proper design.
* **`rules/AGENTS.md`**: Enforces a strict 5-step preparation gate.
* **`SKILL.md`**: The execution protocol for scaffolding docs and triggering a sub-agent review.
* **`references/templates.md`**: Standardized templates for technical design and execution plans.

### 2. [Code Review Protocol (`plugins/code-review-protocol`)](./plugins/code-review-protocol/)
A rigorous, dual-pass code review protocol to evaluate completed implementation tasks.
* **`rules/AGENTS.md`**: Triggers a sub-agent review automatically once tests pass.
* **`SKILL.md`**: Invokes the "Goldfish & Elephant" code review sub-agent.

### 3. [Antigravity Environment Doctor (`plugins/antigravity-env-doctor`)](./plugins/antigravity-env-doctor/)
A zero-dependency, read-only Python 3.12+ CLI and Antigravity skill for auditing global (`~/.gemini/config/`) and workspace (`.agents/`) Antigravity environments.
* **`SKILL.md`**: On-demand diagnostic runbook (no always-on rules overhead).
* **`scripts/agy_doctor.py`**: Standalone CLI supporting `audit`, `inventory`, `budget`, and `validate` (`text`, `json`, `markdown` outputs).
* **Optional CLI install**: Run `pip install -e .` from the repo root to expose `agy-env-doctor` globally.

### 4. [Principal Engineer Operating Charter (`plugins/principal-engineer`)](./plugins/principal-engineer/)
An evidence-first Principal/Staff Engineer, System Architect, and Engineering Manager operating role combining Karpathy's 4 coding guidelines, anti-hallucination rigor, constructive technical pushback, and the Iron Law of Verification.
* **`rules/AGENTS.md`**: Always-on operating charter (`<= 3,500` bytes) with self-contained Iron Law + 5-step verification gate.
* **`skills/verification-before-completion/SKILL.md`**: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
* **`agents/principal-architect.md`**: Read-only specialist subagent (`mainAgent: false`, `subagent: true`) for independent architecture and RFC critiques.

### Installation (Antigravity)
You can load these globally by adding this repository's `plugins/` subdirectory (e.g., `<path-to-repo>/plugins`) to your `~/.gemini/config/plugins.json` configuration.

### Attributions & Licenses
Third-party MIT attributions for `plugins/principal-engineer` and `universal/principal-engineer.md` are recorded in [THIRD_PARTY_NOTICES.md](./plugins/principal-engineer/THIRD_PARTY_NOTICES.md).
