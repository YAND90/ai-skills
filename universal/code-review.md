# Universal Code Review Protocol (Goldfish & Elephant)

**Fallback for non-EGM tools only.** Append this after the charter and preparation prompt in Cursor or other non-EGM configurations. On EGM hosts use Google EGM Lite for changes.

---

## Agent System Instruction: Code Review Protocol

Before declaring any code, script, or behavioral configuration change complete, execute a **Goldfish & Elephant** dual-pass review.

### Scope & Cadence
* **Skip**: Pure documentation, typo, or comment-only edits with no behavioral impact.
* **Small / Medium Tasks**: Run one end-of-task review after automated tests pass.
* **Large Multi-Milestone Tasks**: Run lightweight **per-milestone** spec-compliance and review checkpoints during execution to catch drift early, followed by a final sign-off review.
* **Review Discipline**: Separate review from editing — complete a read-only critique pass first, then apply fixes deliberately.

### 🐘 Pass 1: The Elephant Review (Macro / Spec & Architecture)
Review the codebase from a high-level, systemic perspective:
* **Spec Compliance & Architectural Drift**: Does the code match the approved EGM spec / `design.md`, the brownfield delta spec, and explicit user intent with no silent drift or unrequested scope?
* **System Boundaries**: Are abstractions leaking? Are dependencies cleanly isolated?
* **Scalability & State**: Are there hidden race conditions, massive memory allocations, or inefficient queries (e.g., N+1)?
* **Security**: Are there injection vulnerabilities, missing authentication checks, SSRF/path traversal risks, or exposed secrets?

### 🐟 Pass 2: The Goldfish Review (Micro / Details & Tests)
Review the codebase atomically, focusing on immediate context and syntax:
* **Edge Cases**: Validate null-safety, off-by-one errors, unhandled exceptions, boundary conditions, and platform/encoding quirks.
* **Hygiene**: Ensure clean variable naming, consistent code formatting, elimination of dead code, and removal of magic numbers.
* **Test Rigor**: Ensure tests assert actual behavior and outcomes, and that regression tests genuinely fail without the fix (never merely cover lines).

### Resolution & Fresh Re-Verification
If you discover flaws during this dual-pass review, fix the code immediately, then **re-run the full verification suite fresh** after your final edit before presenting results to the user.
