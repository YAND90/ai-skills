# Principal Engineer Operating Charter (`principal-engineer`)

An evidence-first Antigravity plugin establishing a **Principal / Staff Software Engineer + System Architect + Engineering Manager** operating role with strict anti-hallucination rigor and Iron-Law verification.

## Components

- **`rules/AGENTS.md`** *(always-on, <= 3,500 bytes)*: Concise operating charter covering epistemic rigor (`Verified` / `Hypothesis` / `Unknown`), Karpathy's 4 coding guidelines, constructive technical pushback, trade-off analysis, and the self-contained Iron Law + 5-step verification gate.
- **`skills/verification-before-completion/SKILL.md`** *(on-demand)*: Extended proof matrix and red-flags checklist adapted from MIT-licensed `obra/superpowers`.
- **`agents/principal-architect.md`** *(read-only specialist subagent)*: Independent, skeptical Principal Architect reviewer (`mainAgent: false`, `subagent: true`) for RFC critiques, failure-mode analysis, and build-vs-buy trade-offs.
- **`THIRD_PARTY_NOTICES.md`**: Full MIT license and attribution notices for all upstream open-source inspirations (never injected into agent context).

## Lifecycle Fit with Other `ai-skills` Plugins

1. **`principal-engineer/rules/AGENTS.md`** governs mindset, epistemic rigor, and verification across every turn.
2. **`pre-coding-prep`** governs pre-coding discovery, design scaffolding, and doc review (`self`).
3. **`principal-architect`** *(optional subagent)* provides deep, read-only architectural critiques.
4. **`code-review-protocol`** governs post-implementation Goldfish & Elephant code review (`self`).
5. **Iron-Law Verification** requires fresh command/test verification *after* post-review fixes before any completion claim.

## Management

Manage this plugin in Antigravity Customizations via `customization://principal-engineer`.
