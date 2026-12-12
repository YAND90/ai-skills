# Principal Engineer Operating Charter (`principal-engineer`)

An evidence-first Antigravity plugin establishing a **Principal / Staff Software Engineer + System Architect + Engineering Manager** operating role with strict anti-hallucination rigor and Iron-Law verification.

## Components

- **`rules/AGENTS.md`** *(always-on, <= 3,500 bytes)*: Concise operating charter covering epistemic rigor (`Verified` / `Hypothesis` / `Unknown`), Karpathy's 4 coding guidelines, constructive technical pushback, trade-off analysis, the **Primary-Coding-Agent Tier 1/2/3 + EGM workflow router**, and the self-contained Iron Law + 5-step verification gate.
- **`skills/verification-before-completion/SKILL.md`** *(on-demand)*: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
- **`skills/test-driven-development/SKILL.md`** *(on-demand)*: Strict Red-Green-Refactor test-first discipline with explicit practical exceptions, adapted from MIT-licensed `obra/superpowers`.
- **`skills/systematic-debugging/SKILL.md`** *(on-demand)*: Structured 4-phase root-cause debugging playbook + 3-fix circuit breaker, adapted from MIT-licensed `obra/superpowers`.
- **`agents/principal-architect.md`** *(read-only specialist subagent)*: Independent, skeptical Principal Architect reviewer (`mainAgent: false`, `subagent: true`) for RFC critiques, failure-mode analysis, and build-vs-buy trade-offs.
- **`THIRD_PARTY_NOTICES.md`**: Full MIT license and attribution notices for all upstream open-source inspirations (never injected into agent context).

## Lifecycle Fit with Official EGM & Other `ai-skills` Plugins

1. **`principal-engineer/rules/AGENTS.md`** governs mindset, epistemic rigor, verification, and objective **Tier 1 / Tier 2 / Tier 3** routing (primary coding agent only).
2. **Tier 3 Specs via Official Google `egm`** (`customization://egm`): If `egm-*` subagents are absent on Tier 3 (e.g., on a fresh machine), the agent surfaces the 1-click Marketplace `<plugin-card>` (`antigravity-plugins-official/plugin/egm`) rather than installing silently, backed by `HYG-004` detection in `antigravity-env-doctor`. Once installed, because EGM skills set `disable-model-invocation: true`, the agent pauses and asks the user to run `/egm:egm-brainstorm` → `/egm:egm-draft` → `/egm:egm-review` → `/egm:egm-resolve`.
3. **`principal-architect`** *(optional subagent)* provides deep, read-only architectural critiques.
4. **`test-driven-development` / `systematic-debugging`** *(on-demand skills)* enforce Red-Green-Refactor implementation and root-cause bug investigation.
5. **`code-review-protocol`** governs post-code Goldfish & Elephant review against the approved EGM spec / plan (`principal-architect` + read-only `self`).
6. **Iron-Law Verification** (`verification-before-completion`) requires fresh command/test verification *after* post-review fixes before any completion claim.

## Management

Manage this plugin in Antigravity Customizations via `customization://principal-engineer`.
