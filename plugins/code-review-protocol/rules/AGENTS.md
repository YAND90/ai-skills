# Mandatory Code Review Protocol

Before declaring any code, script, or behavioral configuration change complete, execute a read-only **Goldfish & Elephant** review.

## 1. Scope, Cadence & Read-Only Separation
* **Skip Scope**: Pure documentation, typo, or comment-only edits with no code, script, or behavioral config changes do not require a code review.
* **Small / Medium Changes**: Run one final dual-pass review after implementation is complete and automated tests pass.
* **Large Multi-Milestone Changes / Refactors**: Run lightweight **per-milestone** spec-compliance and review checkpoints during execution so drift is caught early, followed by a final sign-off review.
* **Read-Only Discipline**: Reviewers report findings only and must not edit files; the main agent applies fixes. For high-risk architecture, security, or cross-module changes, prefer the strictly read-only `principal-architect` subagent (when available) for the 🐘 Elephant pass, and use `TypeName: "self"` (instructed read-only, default `Workspace: "inherit"`) for combined dual-pass review or fallback.

## 2. Review Pass Requirements
* **🐘 The Elephant Pass (Macro / Spec & Architecture)**:
  * **Spec Compliance & Architectural Drift**: Does the code match the approved EGM spec / `design.md`, brownfield delta spec, and explicit user intent with no silent drift or unrequested scope?
  * **System Boundaries**: Are abstractions clean and dependencies properly isolated?
  * **Scalability & State**: Are there race conditions, unbounded allocations, or N+1 query patterns?
  * **Security**: Are there injection paths, missing auth/permission checks, SSRF/path traversal risks, or exposed secrets?
* **🐟 The Goldfish Pass (Micro / Details & Tests)**:
  * **Edge Cases**: Check null-safety, off-by-one bounds, error handling, and platform/encoding quirks.
  * **Hygiene**: Verify clear naming, formatting, absence of dead code, and no unexplained magic numbers.
  * **Test Rigor**: Verify tests assert real behavior and that bugfix/feature regression tests genuinely fail without the fix (aligned with `test-driven-development`).

## 3. Resolution & Fresh Re-Verification
* Address all critical 🐘 Elephant and 🐟 Goldfish findings cleanly in the main agent, then re-run full verification commands **fresh** (per the Iron Law) before claiming completion.
