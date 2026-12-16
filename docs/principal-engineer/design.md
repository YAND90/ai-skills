# Technical Design Document: Principal Engineer Operating Charter (`principal-engineer`)

> Historical record. The custom review plugin and pre-coding design described here are superseded on EGM hosts. See the [current review workflow](../../plugins/principal-engineer/README.md#review-workflow) and [migration instructions](../../README.md#migrating-existing-workspaces).

## 1. Executive Summary

`principal-engineer` is a new Antigravity plugin in [c:/YAND/dev/ai/gemini/skills](file:///c:/YAND/dev/ai/gemini/skills) (`plugins/principal-engineer/`) paired with a portable universal prompt (`universal/principal-engineer.md`), hardened workspace bootstrapper scripts (`init-workspace.ps1` / `init-workspace.sh`), and a verified deduplication cleanup of `~/.gemini/config/`.

Its purpose is to establish a rigorous, evidence-first **Principal / Staff Software Engineer + System Architect + Engineering Manager** operating role across every Antigravity session without context bloat or hype fluff:
- **Zero unverified assumptions / anti-hallucination**: Every file path, symbol, API, library version, and runtime claim must be verified against primary sources or tool output before proposing or asserting it.
- **Critical architectural judgment**: Constructively challenge flawed premises, surface hidden trade-offs (latency, failure modes, security, maintainability, blast radius), and prefer minimal, battle-tested solutions over speculative abstractions.
- **Self-contained Iron-Law verification**: The complete Iron Law + 5-step Gate Function lives directly inside the always-on `rules/AGENTS.md` (so it never fails even if skills are evicted by context budget), backed by an extended `verification-before-completion` skill playbook.
- **Clean deduplication**: Removes verified byte-identical duplicate rules and loose skills from `~/.gemini/config/` and `plugins/pre-coding-prep/rules/GEMINI.md`, reducing total always-on non-builtin rules from `12,619 B (~3,156 tok)` to `<= 8,724 B (~2,181 tok)` (~31% net reduction).

---

## 2. Technology & Ecosystem Evaluation

### Evaluated Open-Source Sources (All MIT-Licensed)
* **`obra/superpowers` (Jesse Vincent, MIT)**:
  * *Evaluated*: `skills/verification-before-completion/SKILL.md` ("The Iron Law: NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE", 5-step Gate Function, Common Failures & Red Flags tables) and `skills/receiving-code-review/SKILL.md` (technical pushback over performative agreement).
  * *Decision*: **Adopted & adapted** into `rules/AGENTS.md` (self-contained Iron Law + 5-step gate) and `skills/verification-before-completion/SKILL.md` (extended verification playbook).
* **`multica-ai/andrej-karpathy-skills` (formerly `forrestchang/andrej-karpathy-skills`, MIT)**:
  * *Evaluated*: Four core behavioral rules (`Think Before Coding`, `Simplicity First`, `Surgical Changes`, `Goal-Driven Execution`).
  * *Decision*: **Distilled** into the core engineering discipline section of `rules/AGENTS.md` and `universal/principal-engineer.md`.
* **`VoltAgent/awesome-claude-code-subagents` (MIT) & `wshobson/agents` (MIT)**:
  * *Evaluated*: `architect-reviewer.md` subagent structure (system boundaries, trade-off analysis, failure modes, non-functional requirements).
  * *Decision*: **Adapted** into a native Antigravity read-only specialist subagent (`agents/principal-architect.md`).

### Selected Antigravity Architecture
* **Plugin Location**: `plugins/principal-engineer/` inside `c:/YAND/dev/ai/gemini/skills` (already registered in `~/.gemini/config/plugins.json`, so Antigravity discovers it automatically without editing `config.json`).
* **Token & Context Budget Discipline**:
  * Always-on `rules/AGENTS.md` is capped at **<= 3,500 UTF-8 bytes (~875 tokens)** — safely within Antigravity's `24,000`-byte per-file cap and `20,000`-token `defaultRulesBudget`.
  * Because this host currently has `169` enabled non-builtin skills (`70,840` metadata bytes prior to cleanup, with `46` skills already evicted past context budget limits) and `plugins.json` loads at Priority Rank 5, the always-on `rules/AGENTS.md` carries the **complete, self-contained Iron Law + 5-step Gate Function**. The companion `verification-before-completion/SKILL.md` keeps its frontmatter `description` concise (`<= 220` UTF-8 bytes) and adds extended failure/red-flag checklists on demand.
* **Namespace Verification (Checked via Live `GetAllPlugins`)**:
  * Plugin name `principal-engineer`: **no collision**.
  * Skill name `verification-before-completion`: **no collision**.
  * Agent name `principal-architect`: **no collision** (existing plugin agents: `firestore-rules-author`, `flutter_a11y_agent`).

---

## 3. System Architecture & High-Level Design

### Directory Layout
```text
c:/YAND/dev/ai/gemini/skills/
├── README.md                                        # Updated with principal-engineer plugin, universal prompt, & safe init-workspace note
├── init-workspace.ps1                               # Updated: prepends principal-engineer.md, BOM-less UTF-8, skips .agents/rules when global plugins active
├── init-workspace.sh                                # Updated: strict mode, portable path resolution, prepends principal-engineer.md, skips .agents/rules when global plugins active
├── docs/
│   └── principal-engineer/
│       ├── design.md                                # This document
│       └── implementation.md                        # Execution plan
├── universal/
│   ├── principal-engineer.md                        # NEW portable persona & anti-hallucination prompt
│   ├── pre-coding-prep.md                           # Existing
│   └── code-review.md                               # Existing
├── tests/
│   └── test_principal_engineer.py                   # NEW regression tests (plugin validation, <=3500B cap, 0 DUP-001, init-workspace dry run)
└── plugins/
    ├── pre-coding-prep/
    │   └── rules/
    │       ├── AGENTS.md                            # Retained (authoritative)
    │       └── (GEMINI.md REMOVED - verified SHA-256 identical to AGENTS.md)
    └── principal-engineer/                          # NEW Antigravity plugin
        ├── plugin.json                              # Official manifest fields only, 3 suggestedPrompts
        ├── README.md                                # User-facing documentation
        ├── THIRD_PARTY_NOTICES.md                   # Full MIT copyright & permission notices (zero agent token cost)
        ├── rules/
        │   └── AGENTS.md                            # Always-on Principal Engineer charter (plain Markdown, no frontmatter, <= 3,500 B)
        ├── skills/
        │   └── verification-before-completion/
        │       └── SKILL.md                         # On-demand extended Iron-Law verification playbook (description <= 220 B)
        └── agents/
            └── principal-architect.md               # Read-only specialist subagent (`mainAgent: false`, `subagent: true`)
```

### End-to-End Lifecycle & Subagent Delegation Boundaries

```mermaid
flowchart LR
    PE["principal-engineer/rules/AGENTS.md\n(Always-On Charter & Iron Law)"] -.->|"governs all turns"| Loop["Main Agent"]
    Loop -->|"1. before new code"| PCP["pre-coding-prep\n(design.md + Goldfish/Elephant via `self`)"]
    Loop -->|"optional deep RFC/architecture critique"| PA["principal-architect\n(read-only specialist subagent)"]
    PCP -->|"2. implement & test"| Impl["Code + Fresh Test Run"]
    Impl -->|"3. post-code audit"| CRP["code-review-protocol\n(Goldfish/Elephant via `self`)"]
    CRP -->|"4. apply fixes"| Fix["Resolve Findings"]
    Fix -->|"5. Iron-Law re-verification"| Ver["Fresh Command/Test Verification\n(+ optional verification-before-completion skill)"]
    Ver -->|"6. report with evidence"| Done["Final Response"]
```

* **Lifecycle ordering**:
  1. `pre-coding-prep` governs **pre-coding discovery & design** (invokes `self` for `Goldfish & Elephant Reviewer`).
  2. `principal-engineer` governs **mindset, epistemic rigor, critical pushback, simplicity, and Iron-Law verification across every turn**.
  3. `code-review-protocol` governs **post-implementation review** (invokes `self` for `Goldfish & Elephant Code Reviewer`).
  4. **Post-review Iron-Law gate**: After applying code-review fixes, fresh verification commands **must** re-run before claiming completion (never citing pre-fix test runs).
* **Subagent boundary (`self` vs `principal-architect`)**:
  * Invoke `self` (`Goldfish & Elephant Reviewer` / `Goldfish & Elephant Code Reviewer`) for the mandatory doc/code review gates defined in `pre-coding-prep` and `code-review-protocol`.
  * Invoke `principal-architect` when you want an isolated, paranoid, **read-only** Principal Architect critique of system architecture, RFCs, scalability/failure modes, security boundaries, or build-vs-buy trade-offs.

### Verified Local Deduplication Plan (`~/.gemini/config/`)
Empirically verified via SHA-256 hashing and full file inspection prior to cleanup (guarded by a pre-delete check confirming `plugins.json` and `disabled=False` for `pre-coding-prep` and `code-review-protocol` in live `GetAllPlugins`):
1. `C:\Users\yanda\.gemini\config\GEMINI.md` (4,408 bytes): Verified to contain **only** the exact text of `plugins/pre-coding-prep/rules/AGENTS.md` + `plugins/code-review-protocol/rules/AGENTS.md` with zero unique lines -> **remove**.
2. `C:\Users\yanda\.gemini\config\skills\code-review-protocol\`: Verified `SKILL.md` SHA-256 identical to plugin copy (no extra files) -> **remove** duplicate subdirectory.
3. `C:\Users\yanda\.gemini\config\skills\pre-coding-discovery-and-scaffolding\`: Verified `SKILL.md` and `references/templates.md` both SHA-256 identical to plugin copies (no extra files) -> **remove** duplicate subdirectory (leaving `C:\Users\yanda\.gemini\config\skills\` root directory intact).
4. `c:\YAND\dev\ai\gemini\skills\plugins\pre-coding-prep\rules\GEMINI.md`: Verified SHA-256 identical to `AGENTS.md` -> **remove**.
5. `C:\Users\yanda\.gemini\config\config.json`: **Strictly untouched**.

> **Priority-shift note**: Removing the loose `~/.gemini/config/` duplicates moves rule/skill loading for `pre-coding-prep` and `code-review-protocol` from Priority Rank 3 (`~/.gemini/config/`) solely to Priority Rank 5 (`~/.gemini/config/plugins.json`). The pre-delete guard verifies both plugins are active in `GetAllPlugins` before deleting.

---

## 4. Key Design Decisions & Trade-offs

* **Decision 1 — Least-Privilege Read-Only `principal-architect` Subagent (`mainAgent: false`, `subagent: true`)**:
  * *Rationale*: Live `GetAllPlugins` inspection revealed that Antigravity injects `user_rules` into every custom agent, while `subagents` tools are only injected when `invoke_subagent` is explicitly granted. Setting `mainAgent: true` without `invoke_subagent` would deadlock against `pre-coding-prep`/`code-review-protocol`, whereas giving a review subagent write tools + `invoke_subagent` risks unwanted edits or review recursion. Because always-on `rules/AGENTS.md` **already** gives the default main agent the full Principal Engineer + Architect + EM charter, scoping `principal-architect.md` as a **read-only specialist subagent** (`mainAgent: false`, `subagent: true`, `tools: [read_file, run_command, search_web, send_message]`, omitting `commandExecutionPolicy: auto`) eliminates write-tool and recursion blast radius; `run_command` read-only discipline and untrusted-data boundaries are enforced via prompt policy and normal command permission checks.
* **Decision 2 — Self-Contained Iron Law in `rules/AGENTS.md` + Lightweight `SKILL.md`**:
  * *Rationale*: Guards against skill-budget eviction on skill-heavy hosts (`169` active skills) while keeping always-on rules compact (`<= 3,500` bytes).
* **Decision 3 — Safe `init-workspace.ps1` / `init-workspace.sh` Global-Plugin Guard**:
  * *Rationale*: Antigravity deduplicates rules strictly by resolved file path, not content. Running `init-workspace -Tool agy` (or default `all`) on a machine that already loads this repo via `~/.gemini/config/plugins.json` would re-introduce `DUP-001` duplication and inject simplified self-review prompts that contradict the full plugins. Both scripts will:
    1. Merge universal prompts in logical order (`principal-engineer.md` → `pre-coding-prep.md` → `code-review.md`) separated by `\n\n---\n\n`, using BOM-less UTF-8 in PowerShell and `set -euo pipefail` + portable `cd`/`pwd` + `printf` in Bash.
    2. For `-Tool agy` / `all`: detect whether `~/.gemini/config/plugins.json` already registers this repo's `plugins` dir (or `~/.gemini/config/plugins/{principal-engineer,pre-coding-prep,code-review-protocol}` exist). If so, **skip writing `.agents/rules/AGENTS.md` by default**, explain why, and require explicit `-ForceAgyFallback` / `--force-agy-fallback` to emit the standalone fallback.
    3. Keep `.clauderules` for backward compatibility with existing script users (noting `CLAUDE.md` as an optional future enhancement).
* **Decision 4 — Behavioral Invariants Over Hype Titles**:
  * *Rationale*: Concrete epistemic rules (`Verified` vs `Hypothesis` vs `Unknown`, cite paths/output, constructive technical pushback, 5-step verification gate) materially reduce hallucination and sycophancy without wasting tokens.

---

## 5. Security, Reliability & Edge Cases

* **No `config.json` Edits**: All plugin registration works through existing `~/.gemini/config/plugins.json`.
* **Least-Privilege Subagent**: `principal-architect.md` omits `edit_file`, `write_file`, `invoke_subagent`, `ask_question`, and `commandExecutionPolicy: auto`, and enforces a read-only + untrusted-data boundary over `run_command` and `search_web` via explicit policy rules.
* **Reversibility**: Every removed duplicate in `~/.gemini/config/` has a verified byte-identical copy version-controlled under `c:/YAND/dev/ai/gemini/skills/plugins/`.
* **MIT License Compliance**: `plugins/principal-engineer/THIRD_PARTY_NOTICES.md` preserves full MIT copyright and permission notices for `obra/superpowers`, `forrestchang/andrej-karpathy-skills` (`multica-ai/andrej-karpathy-skills`), `VoltAgent/awesome-claude-code-subagents`, and `wshobson/agents`, with zero agent prompt token cost.
