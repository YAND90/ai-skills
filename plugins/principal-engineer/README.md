# Principal Engineer Operating Charter (`principal-engineer`)

An evidence-first Antigravity plugin establishing a **Principal / Staff Software Engineer + System Architect + Engineering Manager** operating role with strict anti-hallucination rigor and Iron-Law verification.

## Components

- **`rules/AGENTS.md`** *(always-on, <= 3,500 bytes)*: Concise operating charter covering epistemic rigor (`Verified` / `Hypothesis` / `Unknown`), Karpathy's 4 coding guidelines, constructive technical pushback, trade-off analysis, the **Primary-Coding-Agent Tier 1/2/3 + EGM workflow router**, and the self-contained Iron Law + 5-step verification gate.
- **`skills/verification-before-completion/SKILL.md`** *(on-demand)*: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
- **`skills/test-driven-development/SKILL.md`** *(on-demand)*: Strict Red-Green-Refactor test-first discipline with explicit practical exceptions, adapted from MIT-licensed `obra/superpowers`.
- **`skills/systematic-debugging/SKILL.md`** *(on-demand)*: Structured 4-phase root-cause debugging playbook + 3-fix circuit breaker, adapted from MIT-licensed `obra/superpowers`.
- **`agents/principal-architect.md`** *(read-only specialist subagent)*: Independent, skeptical Principal Architect reviewer (`mainAgent: false`, `subagent: true`) for RFC critiques, failure-mode analysis, and build-vs-buy trade-offs.
- **`THIRD_PARTY_NOTICES.md`**: Full MIT license and attribution notices for all upstream open-source inspirations (never injected into agent context).

## Review workflow

1. Classify the change and preserve the current Google EGM phase. For major work, use EGM to develop and review the design before implementation.
2. Use test-driven development and systematic debugging. Request separate architecture advice from `principal-architect` when needed.
3. After tests pass, request a read-only Google EGM Lite review for each significant milestone and the final diff. Use `/egm:egm-lite` for a standalone diff or PR. In active Lite work, use `review` at the post-implementation stage.
4. Check spec compliance, security, scalability and regression coverage. The author addresses findings and reruns verification after changes. Honor EGM's approval and reviewer isolation requirements. Report incomplete reviews.

The old `code-review-protocol` plugin is deprecated. See the [migration instructions](../../README.md#migrating-existing-workspaces). The [universal charter](../../universal/principal-engineer.md) shares the same review policy as the Antigravity rules. Tests enforce parity.

## Management

Manage this plugin in Antigravity Customizations via `customization://principal-engineer`.
