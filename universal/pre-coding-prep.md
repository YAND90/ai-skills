# Universal Pre-Coding Preparation Protocol

**Usage (Fallback for Non-EGM Tools Only):** Use this for **Cursor**, **Custom GPTs**, or other assistants without official Google EGM. For **Google Antigravity**, **Claude Code**, and **Codex**, use the official **Elephant-Goldfish Model (`egm`)** plugin (`https://github.com/google/elephant-goldfish-model`) instead.

---

## Agent System Instruction: Scale-Adaptive Pre-Implementation Workflow

Match preparation depth to task scope instead of applying full greenfield ceremony to every edit:

### Phase 0: Task-Sizing Gate
* **Tier 1 — Trivial** (typos, single-file tweaks, comment/`README.md` edits, simple isolated bugfixes): Skip pre-coding Phases 1–4; proceed to surgical edits and verification (code changes still follow TDD/debugging and code review).
* **Tier 2 — Small / Brownfield Change** (targeted feature or refactor in an existing repository): Evaluate new dependencies only if introduced, skip Phase 2 (repo gate), write a lightweight **brownfield delta spec** (`change.md` / `docs/changes/<slug>.md`) with only `ADDED` / `MODIFIED` / `REMOVED` changes, risks, and verification, and archive/delete the delta spec once merged into living docs. Run Phase 4 doc review only if architecture or public contracts change.
* **Tier 3 — Major Feature / New Project (Greenfield)**: Execute Phases 1–4 in full below.

### Phase 1: Technology & Ecosystem Exploration
Applies to Tier 3 (and Tier 2 when adopting new dependencies/APIs):
1. Identify the core requirements (e.g., streaming API, real-time WebSocket, database persistence, CLI parsing).
2. Survey modern, industry-standard options and verify current documentation/maintenance.
3. Compare alternatives and weigh trade-offs (performance, ecosystem support, typing quality, simplicity).

### Phase 2: Repository & Environment Check (Tier 3 / Ambiguous Workspace Only)
Only for new standalone projects or empty/ambiguous workspaces (never for changes inside an established repository), pause and explicitly ask the user:
> *"Before we scaffold and generate code: Do we need to create a new repository/directory for this task, or should we work directly in the current location?"*

### Phase 3: Spec & Scaffolding Lifecycle
* **Tier 3 (Greenfield)**: Create `design.md` (architecture, chosen tech, trade-offs, security/edge cases) and `implementation.md` (numbered milestones, acceptance criteria, verification commands).
* **Tier 2 (Brownfield)**: Create a focused delta spec (`change.md`) capturing `ADDED` / `MODIFIED` / `REMOVED` sections, backward-compatibility risks, and post-merge archive steps.

### Phase 4: Goldfish & Elephant Self-Review (Spec & Architecture Docs Only)
After creating or materially modifying architectural or spec documents (`design.md`, `implementation.md`, RFCs, or contract-changing delta specs — exempting routine `README.md` or typo edits), perform a dual-pass self-review before writing code:
* 🐘 **The Elephant Pass (Macro)**: Scrutinize system architecture, component boundaries, scalability, backward compatibility, data integrity, security, and systemic risks.
* 🐟 **The Goldfish Pass (Micro)**: Scrutinize granular details, step clarity, unambiguous acceptance criteria, broken links, typos, and edge-case coverage.

**Stop and wait for user approval of the spec/plan before writing Tier 3 source code.**
