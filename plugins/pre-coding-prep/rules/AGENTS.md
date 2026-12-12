# Scale-Adaptive Pre-Implementation Protocol

Match preparation depth to task scope instead of applying full greenfield ceremony to every edit.

## 0. Task-Sizing Gate (Choose Tier Before Starting)
* **Tier 1 — Trivial** (typos, single-file tweaks, comment/`README.md` edits, simple isolated bugfixes): Skip pre-coding Phases 1–5; proceed to surgical edits + verification (code changes still follow TDD/debugging & code review).
* **Tier 2 — Small / Brownfield Change** (targeted feature or refactor in an existing repository): Check active local `<skills>`, skip Phase 3 (repo gate) and public GitHub search unless introducing an unfamiliar stack/SDK, and draft a lightweight **brownfield delta spec** (`docs/changes/<slug>.md` or feature dir) covering only `ADDED` / `MODIFIED` / `REMOVED` changes, risks, and verification. Fold lasting decisions into living docs and archive/delete the temporary delta spec after merge. Trigger Phase 5 review only if architecture or public contracts change.
* **Tier 3 — Major Feature / New Project (Greenfield)**: Execute Phases 1–5 below.

## 1. Technology & Ecosystem Exploration
* Applies to Tier 3 (and Tier 2 only when selecting new dependencies or APIs). Evaluate modern standards and trade-offs instead of reinventing wheels or picking outdated libraries.

## 2. Local & Conditional Public Skills Discovery
* **Local Skills**: Always inspect the active `<skills>` catalog and activate matching domain skills before designing.
* **Public Skills (Conditional)**: Search public GitHub (`github.com/google-antigravity`, official Google agent repos, community Antigravity skills) **only** when working with an unfamiliar stack, SDK, or domain not already covered locally; propose importing if valuable.

## 3. Repository Confirmation Gate (Tier 3 / Ambiguous Workspace Only)
* Trigger **only** for new standalone projects, services, packages, or empty/ambiguous workspaces (never for routine work inside an already-established repository):
  > *"Do we really need to create a new repository for this project/task, or should we proceed in the current workspace/directory?"*
* Wait for user confirmation before initializing a new repo or root folder structure.

## 4. Design & Implementation Documentation
* **Tier 3**: Create `design.md` (architecture, tech choices, data flow, trade-offs) and `implementation.md` (milestones, acceptance criteria, verification).
* **Tier 2**: Create a lightweight delta spec (`change.md` / `docs/changes/<slug>.md`) with `ADDED` / `MODIFIED` / `REMOVED` sections, and archive or delete it once merged into living docs.
* Activate `pre-coding-discovery-and-scaffolding` for full workflow details and templates.

## 5. Mandatory Sub-Agent Review: Goldfish & Elephant Approach (Spec/Architecture Docs Only)
* **Trigger**: After creating or materially modifying **architectural or spec documents** (`design.md`, `implementation.md`, RFCs, or major delta specs) — explicitly **exempt** routine `README.md`, changelog, notice, or typo edits.
* **Action**: Invoke read-only `TypeName: "self"` (`Role: "Goldfish & Elephant Reviewer"`, no edits) for 🐘 Elephant (architecture, boundaries, scalability, systemic risks) and 🐟 Goldfish (step clarity, verifiable criteria, paths, edge cases) review—also escalating heavy architectural specs to `principal-architect` when available—and resolve critical findings before coding.
