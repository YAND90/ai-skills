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
bash /path/to/ai-skills/init-workspace.sh claude       # Options: cursor, claude, codex, agy, all
```
| Target | Generated file | Workflow |
| --- | --- | --- |
| `codex` | `AGENTS.md` | Principal Engineer with Google EGM |
| `claude` | `CLAUDE.md` | Principal Engineer with Google EGM |
| `agy` | `.agents/rules/AGENTS.md` when a local charter is needed | Principal Engineer with Google EGM |
| `cursor` | `.cursorrules` | Principal Engineer with local preparation and review fallbacks |

`all` runs the Claude, Antigravity and Cursor targets. Use `codex` explicitly for root `AGENTS.md`. This prevents Antigravity from loading two copies of the charter. The scripts skip workspace Antigravity rules when the repository plugin directory is registered or a global Principal Engineer manifest is present. Use `-ForceAgyFallback` or `--force-agy-fallback` to force local rules. This flag still expects Google EGM.

## Migrating existing workspaces

The Antigravity bootstrap checks for the Lite file and reports `unverified` even on a complete installation. It applies simple `include_only` and `exclude` filters to plugin directory names. For inherited manifests or complex patterns, it reports `unverified` and leaves discovery to Environment Doctor. The doctor checks skill metadata. Only a live diff review confirms that the host can run the reviewer.

**Keep your current reviewer until both checks below pass.** Stage this release in a separate checkout if Antigravity loads your live `plugins/` directory. Back up local rules and plugin overrides first.

1. **Check the reviewer.** Enable Google EGM and confirm that `egm-lite` appears in the active host. An older installation may support design review only. Try a standalone [EGM Lite](https://github.com/google/elephant-goldfish-model/blob/main/skills/egm-lite/SKILL.md) review on a small diff or PR. If the skill or fresh reviewers are unavailable, stop here and repair or upgrade EGM.
2. **Upgrade the complete charter.** For workspace rules, run the matching bootstrap target in an empty folder. Replace the entire old generated bundle with the fresh charter, merging project-specific instructions separately. Deleting only the appended review section leaves an old charter without the new policy. For global Antigravity installs, upgrade Principal Engineer to **1.2.0 or later**. A skipped workspace file does not confirm the global version. Use the force flag only in the staging folder if you need a comparison copy.
3. **Verify the result.** In a fresh session, check that the active charter's `### Review policy` matches the [current charter](./universal/principal-engineer.md), including `egm-lite`, per-milestone checks and final sign-off. Confirm only one charter is active. In Antigravity, also run Environment Doctor. `HYG-004` checks the local skill inventory, while the trial review verifies runtime support.
4. **Retire the old reviewer.** Disable remaining `code-review-protocol` installs, loose skills and rules. The [compatibility manifest](./plugins/code-review-protocol/) is disabled and ships no review workflow. Replace old plugin folders cleanly to avoid leftover rules. If the new setup fails, restore the backup. Keep the fallback prompts in non-EGM workspaces.

Both scripts stop before writing when a selected EGM rule file differs from the current charter. This protects customized instructions even without a legacy heading. The Cursor target can overwrite .cursorrules. Bootstrap scripts do not install plugins or perform a live review.

## Universal prompts

On EGM hosts use [the charter](./universal/principal-engineer.md) alone. For Cursor or Custom GPTs without EGM, concatenate the following three files in order.

* [**Universal Principal Engineer Charter**](./universal/principal-engineer.md): Evidence-first Principal/Staff Engineer + Architect + EM mindset, anti-hallucination protocol, Tier 1/2/3 + EGM routing, Red-Green-Refactor TDD, root-cause debugging, Karpathy's 4 guidelines, and the Iron Law of Verification.
* [**Universal Pre-Coding Preparation (Fallback for Non-EGM Tools)**](./universal/pre-coding-prep.md): Scale-adaptive workflow (`Tier 1/2/3`) with brownfield delta specs and greenfield scaffolding for tools without official Google EGM (such as Cursor and Custom GPTs).
* [**Universal Code Review (Goldfish & Elephant)**](./universal/code-review.md): Dual-pass code review protocol covering EGM spec compliance, architectural boundaries, regression test rigor, per-milestone checkpoints, and fresh re-verification.

---

## 🛠️ Antigravity Plugins
Use Principal Engineer for engineering policy, Environment Doctor for diagnostics and optionally Portable Memory for cross-session context.

### 1. [Principal Engineer Operating Charter (`plugins/principal-engineer`)](./plugins/principal-engineer/)
An evidence-first Principal/Staff Engineer, System Architect, and Engineering Manager operating role combining Karpathy's 4 coding guidelines, anti-hallucination rigor, the Tier 1/2/3 + EGM workflow router (with missing-EGM `<plugin-card>` detection), Red-Green TDD, root-cause debugging, and the Iron Law of Verification.
* **`rules/AGENTS.md`**: Always-on operating charter (`<= 3,500` bytes) with the Primary-Coding-Agent Tier 1/2/3 + EGM workflow router and self-contained Iron Law + 5-step verification gate.
* **`skills/verification-before-completion/SKILL.md`**: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
* **`skills/test-driven-development/SKILL.md`**: Strict Red-Green-Refactor test-first discipline adapted from MIT-licensed `obra/superpowers`.
* **`skills/systematic-debugging/SKILL.md`**: Structured 4-phase root-cause debugging workflow + 3-fix circuit breaker adapted from MIT-licensed `obra/superpowers`.
* **`agents/principal-architect.md`**: Read-only specialist subagent (`mainAgent: false`, `subagent: true`) for independent architecture and RFC critiques.

### 2. [Antigravity Environment Doctor (`plugins/antigravity-env-doctor`)](./plugins/antigravity-env-doctor/)
A zero-dependency, read-only Python 3.12+ CLI and Antigravity skill for auditing global (`~/.gemini/config/`) and workspace (`.agents/`) Antigravity environments.
* **`skills/antigravity-env-doctor/SKILL.md`**: On-demand diagnostic runbook (no always-on rules overhead).
* **`skills/antigravity-env-doctor/scripts/agy_doctor.py`**: Standalone CLI supporting `audit` (including `HYG-004` companion EGM detection), `inventory`, `budget`, and `validate` (`text`, `json`, `markdown` outputs).
* **Optional CLI install**: Run `pip install -e .` from the repo root to expose `agy-env-doctor` globally.

### 3. [Portable Markdown Memory (`plugins/portable-memory`)](./plugins/portable-memory/)
An opt-in (`"disabled": true`), zero-dependency Python 3.12+ cross-session memory plugin backed by private local or GitHub Git-tracked Markdown.
* **`hooks.json` & `scripts/session_start.py`**: Fail-open `SessionStart` index injection (zero `Stop` hooks, `<= 10 KB` default Markdown budget), machine-local session registration, and rate-limited missed-run catch-up notices (`notice_state.json`).
* **`skills/memory-setup|dream|review/SKILL.md` & `agents/memory-extractor.md`**: Guided private initialization, tier-isolated batch consolidation (`synced` vs. gitignored `local-projects/`), sanitization, `governance/CHANGELOG.md` + `governance/PROPOSALS.md` governance (`proposals list|accept|dismiss`), fail-closed weekly review/push, and Codex user-global `AGENTS.md` pointer export (`export --target codex`).

### Installation (Antigravity)
You can load these globally by adding this repository's `plugins/` subdirectory (e.g., `<path-to-repo>/plugins`) to your `~/.gemini/config/plugins.json` configuration.

### Recommended Stack with Official Google EGM
Pair Principal Engineer with [Google EGM](https://github.com/google/elephant-goldfish-model) for design and implementation review.

* **Antigravity**: Install `Elephant-Goldfish Model` (`antigravity-plugins-official/plugin/egm`) from the Antigravity Marketplace so updates stay automatic (or `agy plugin install https://github.com/google/elephant-goldfish-model` on `agy CLI >= 1.4.8`; on older CLI releases use the Marketplace card or EGM's manual bundle install). `principal-engineer` checks for missing `egm-*` reviewers (when `invoke_subagent` is exposed) and surfaces the Marketplace card, and `antigravity-env-doctor` flags missing or disabled EGM and missing Lite support via `HYG-004`.
* **Claude Code**: `claude plugin marketplace add google/elephant-goldfish-model && claude plugin install egm@egm`
* **Codex**: `codex plugin marketplace add google/elephant-goldfish-model && codex plugin add egm@egm`

Principal Engineer defines when to review, what risks to check and when to rerun tests. Google EGM handles design reviews and fresh-context diff reviews. In Codex select the EGM skill in the picker. Claude Code and Antigravity use `/egm:egm-lite` for diffs and `/egm:egm-review` for designs.

### Attributions & Licenses
Third-party MIT attributions for `plugins/principal-engineer` and `universal/principal-engineer.md` are recorded in [THIRD_PARTY_NOTICES.md](./plugins/principal-engineer/THIRD_PARTY_NOTICES.md).
