---
name: pre-coding-discovery-and-scaffolding
description: >-
  Scale-adaptive pre-implementation workflow: Tier 1/2/3 task sizing, conditional
  ecosystem & skills discovery, brownfield delta specs with archive lifecycle,
  greenfield scaffolding, and read-only sub-agent review.
---

# Pre-Coding Discovery and Scaffolding Skill

This skill defines the scale-adaptive pre-implementation procedure for coding tasks, matching process weight to actual task risk and scope.

## The Scale-Adaptive Workflow

```text
[0. Task-Sizing Gate: Tier 1 (Trivial) | Tier 2 (Brownfield) | Tier 3 (Greenfield)]
      ├─ Tier 1 ──► [Direct Surgical Implementation + Verification]
      ├─ Tier 2 ──► [Local Skills + Conditional Eval] ──► [Delta Spec (change.md)] ──► (If contract/arch changes) [Read-Only Doc Review] ──► [Code & Archive]
      └─ Tier 3 ──► [1. Tech Eval] ──► [2. Skills Discovery] ──► [3. Repo Gate] ──► [4. design.md & implementation.md] ──► [5. Read-Only Doc Review]
```

---

## Phase 0: Task-Sizing Gate

Classify the request before doing any ceremony:
1. **Tier 1 — Trivial**: Typos, single-file tweaks, comment/`README.md` updates, or simple isolated bugfixes. Skip pre-coding Phases 1–5 and proceed to surgical edits + verification (code changes still follow TDD/root-cause debugging and post-edit code review).
2. **Tier 2 — Small / Brownfield Change**: Targeted feature, endpoint, CLI option, or localized refactor inside an existing repository.
   - Inspect active `<skills>`.
   - Skip Phase 3 (repo confirmation gate) and skip public GitHub skills search unless introducing an unfamiliar stack or SDK.
   - Use a lightweight **brownfield delta spec** (`docs/changes/<slug>.md` or feature `change.md`) instead of full greenfield docs.
   - Run Phase 5 sub-agent review **only** if system architecture, persistence schemas, security boundaries, or public contracts change.
3. **Tier 3 — Major Feature / New Project (Greenfield)**: New project/package, empty/ambiguous workspace, or multi-component system overhaul. Execute Phases 1–5 in full.

---

## Phase 1: Technology & Ecosystem Exploration

Applies to **Tier 3**, and to **Tier 2** only when introducing a new library, framework, or API:
1. **Identify Required Capabilities**: List core requirements (streaming API, WebSocket, persistence, CLI parsing, auth, etc.).
2. **Survey Modern Options**: Verify maintained libraries and current community standards; avoid deprecated dependencies.
3. **Compare Alternatives**: Weigh performance, ecosystem support, typing, operational complexity, and simplicity; record key choices in `design.md` (Tier 3) or `change.md` (Tier 2).

---

## Phase 2: Skills Discovery (Local & Conditional Public GitHub)

### 1. Inspect Local Active Skills (Tier 2 & Tier 3)
Review the `<skills>` catalog in your prompt and activate relevant domain or process skills early (e.g., `modern-web-guidance`, `gemini-api-dev`, `test-driven-development`, `systematic-debugging`).

### 2. Conditional Public Skills Search on GitHub
Run public GitHub discovery **only** when entering an unfamiliar stack, SDK, or domain not already covered by active local skills:
* **Primary Targets**: `github.com/google-antigravity/*`, official Google agent repos, or GitHub searches such as `site:github.com "antigravity" "SKILL.md"` and `topic:antigravity-skill`.
* **Import Protocol**: If a reusable public skill fits, propose importing or referencing it to the user before proceeding.

---

## Phase 3: Repository Confirmation Gate (Tier 3 / Ambiguous Workspace Only)

Trigger **only** for new standalone projects, microservices, packages, or empty/ambiguous workspaces (never for changes inside an already-established project repo):
> *"Before we begin scaffold and code generation: Do we really need to create a new repository for this task, or should we work directly in the current workspace directory?"*

Wait for user confirmation before running `git init` or scaffolding top-level repo directories.

---

## Phase 4: Spec & Scaffolding Lifecycle

### Tier 3 (Greenfield): Full `design.md` & `implementation.md`
Use Templates 1 & 2 in [references/templates.md](references/templates.md):
1. **`design.md`**: Architecture overview, technology choices, trade-offs, security, failure modes, and edge cases.
2. **`implementation.md`**: Numbered milestones, concrete tasks, acceptance criteria, and verification commands.

### Tier 2 (Brownfield): Delta-Spec & Archive Lifecycle
Keep existing repos free of stale per-task spec sprawl:
1. **Create Delta Spec**: Use Template 3 in [references/templates.md](references/templates.md) (`docs/changes/<slug>.md` or feature `change.md`) capturing only **`ADDED`**, **`MODIFIED`**, and **`REMOVED`** behaviors, backward-compatibility risks, and verification steps.
2. **Implement & Verify**: Keep implementation aligned with the delta spec.
3. **Post-Merge Archive / Cleanup**: Once merged (or verified and complete on direct-commit branches), fold any lasting architectural/API decisions into living repo docs (`README.md`, `docs/architecture.md`, ADRs) and move the temporary delta spec to `docs/changes/archive/<slug>.md` (or delete it cleanly).

---

## Phase 5: Read-Only Sub-Agent Review (Architectural & Spec Docs Only)

### Trigger Scope
Run Phase 5 **only** after creating or materially updating architectural or specification documents (`design.md`, `implementation.md`, RFCs, or architecture/contract-changing delta specs).
**Exempt**: Routine edits to `README.md`, `THIRD_PARTY_NOTICES.md`, changelogs, typos, or code comments.

### Antigravity Invocation Pattern (Flat Schema)
Always use read-only inspection (`Workspace: "inherit"`) so the reviewer reports findings without editing files directly:

```json
invoke_subagent({
  "TypeName": "self",
  "Role": "Goldfish & Elephant Reviewer",
  "Prompt": "Perform a strictly read-only (do not edit files) dual-perspective review of [list spec/architecture files]:\n\n1. 🐘 Elephant Review (Macro/Architecture): Scrutinize system architecture, component boundaries, scalability, backward compatibility, data integrity, security, and unaddressed systemic risks.\n2. 🐟 Goldfish Review (Micro/Precision & Detail): Scrutinize step clarity, unambiguous acceptance criteria, command/path validity, broken links, typos, and edge-case coverage.\n\nReport all findings and actionable corrections."
})
```

For heavy architectural specs (`design.md` / RFCs) when `principal-architect` is available, escalate the macro architecture check to the dedicated read-only specialist:

```json
invoke_subagent({
  "TypeName": "principal-architect",
  "Role": "Principal Architect Spec Reviewer",
  "Prompt": "Critique [spec/design files] for failure modes, system boundaries, backward compatibility, security risks, and simpler alternatives."
})
```

### Review Processing
1. Wait for the sub-agent review to finish.
2. Address critical 🐘 Elephant and 🐟 Goldfish findings in the spec documents.
3. Proceed to user sign-off / implementation once clean.
