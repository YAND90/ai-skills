---
name: code-review-protocol
description: >-
  Read-only Goldfish & Elephant code review workflow with per-milestone cadence,
  spec-compliance checks, regression test rigor, and principal-architect escalation.
---

# Code Review Protocol: Goldfish & Elephant Approach

This skill defines the mandatory, read-only protocol for reviewing source code, scripts, and behavioral config changes before finalizing implementation.

## Scope & Review Cadence

```text
[Milestone Checkpoint (Large Tasks) or Final Implementation Complete & Tests Passing]
                                        ↓
[Invoke Read-Only Sub-Agent(s): Goldfish & Elephant / Principal Architect]
                                        ↓
  🐘 Pass 1: Spec Compliance, Architecture, Boundaries, State, Security
  🐟 Pass 2: Edge Cases, Null-Safety, Hygiene, Regression Test Rigor
                                        ↓
[Main Agent Fixes Identified Issues]
                                        ↓
[Re-Run Full Verification Fresh (Iron Law) → Finalize]
```

* **Skip**: Pure doc, typo, or comment-only edits with no behavioral impact.
* **Small / Medium Tasks**: Single end-of-task review after tests pass.
* **Large Multi-Milestone Refactors / Features**: Run short per-milestone checkpoints to prevent compounding drift, plus a final integrated review.
* **Read-Only Reviewer Discipline**: Keep `"Workspace": "inherit"` and explicitly forbid the reviewer sub-agent from modifying files; the main agent owns all edits.

---

## Antigravity Invocation Patterns (Flat Schema)

### Standard Dual-Pass Review (`self`, Read-Only)

```json
invoke_subagent({
  "TypeName": "self",
  "Role": "Goldfish & Elephant Code Reviewer",
  "Prompt": "Perform a strictly read-only (do not edit files) dual-perspective code review on the modified files: [list files]\n\nCompare against [approved EGM spec / design.md / delta spec / user request]:\n1. 🐘 Elephant Review (Macro): Verify strict spec compliance and check for architectural drift, boundary leaks, scalability bottlenecks (N+1 queries, memory), concurrency/state races, and security risks.\n2. 🐟 Goldfish Review (Micro): Scrutinize null-safety, off-by-one bounds, unhandled exceptions, naming hygiene, magic numbers, and verify tests assert real behavior and fail without the fix.\n\nReport concrete findings with file/line references and actionable corrections."
})
```

### Heavy Architecture / Security Escalation (`principal-architect`, Strictly Read-Only)
When `principal-architect` is installed and the change crosses module boundaries, modifies security/auth logic, or introduces significant architectural risk, invoke it for the 🐘 Elephant pass alongside `self` (which covers the 🐟 Goldfish pass or full dual-pass baseline):

```json
invoke_subagent({
  "TypeName": "principal-architect",
  "Role": "Principal Architect Code Reviewer",
  "Prompt": "Review architectural boundaries, spec compliance, failure modes, security, and simpler alternatives for [list files] against [approved EGM spec / design.md / delta spec / user request]."
})
```

---

## Resolving Feedback & Fresh Re-Verification

1. **Wait** for sub-agent review(s) to finish.
2. **Resolve**: Fix all critical 🐘 Elephant and 🐟 Goldfish findings in the main agent.
3. **Iterate if Major**: Re-invoke the reviewer if fixes alter architecture or public contracts.
4. **Verify Fresh**: Re-run the full relevant test, lint, and validation commands *after* your final edit (Iron Law) before presenting results to the user.
5. **EGM Drift Audit *(optional, when `egm` is installed)***: For projects with checked-in specs (`docs/designs/` or `design.md`), suggest the user run `/egm:egm-drift-report` periodically to audit design-vs-code drift.
