---
name: test-driven-development
description: >-
  Enforce Red-Green-Refactor test-driven development for new behavior and bugfixes:
  write a failing test first, watch it fail, then write minimal code to pass.
---

# Test-Driven Development (Red-Green-Refactor)

> Adapted from `obra/superpowers` (MIT License); see `THIRD_PARTY_NOTICES.md` in the plugin root.

## The Iron Law

**NO PRODUCTION CODE FOR NEW BEHAVIOR OR BUGFIXES WITHOUT A FAILING TEST FIRST.**

If you did not watch the test fail before writing implementation or fix code, you do not know whether the test actually detects the missing behavior or bug.

## The Red-Green-Refactor Cycle

1. **RED — Write One Minimal Failing Test**:
   - Cover a single behavior, contract, or bug reproduction cleanly with clear assertions.
   - Do not bundle speculative test scaffolding or unrelated assertions.
2. **VERIFY RED — Run and Confirm Expected Failure**:
   - Run the test command fresh and read the output.
   - Confirm the test **fails because the behavior is missing or broken** — not because of syntax errors, missing imports, or broken fixtures.
   - If the test unexpectedly passes immediately, stop: either the behavior already exists or your test is testing the wrong thing.
3. **GREEN — Write Minimal Code to Pass**:
   - Implement the simplest, cleanest code required to satisfy the failing test.
   - Avoid premature abstractions or unrelated drive-by refactors while making tests pass.
4. **VERIFY GREEN — Run Fresh Verification**:
   - Re-run the targeted test and the relevant suite; confirm exit `0` and `0` failures with no skipped or weakened assertions.
5. **REFACTOR — Clean Up While Green**:
   - Remove duplication, tighten naming, and simplify helpers only after tests are green, then re-run tests to prove behavior stays intact.

## Explicit Practical Exceptions

TDD may be skipped **only** when explicitly stated in your reasoning/summary for:
- Pure documentation or Markdown changes (`*.md`, comments, README updates).
- Static configuration or metadata manifests (`plugin.json`, `.gitignore`) covered by schema/linter validators rather than behavioral unit tests (note: validation scripts/plugins themselves must still have tests).
- Exploratory throwaway spikes to answer a design question (must be **discarded or rewritten test-first** before committing production code).
- Non-testable visual/copy tweaks where no test harness applies (verify visually or via linter/build instead).

Never silently skip TDD out of convenience.

## Red Flags — STOP and Reset

| Rationalization / Symptom | Why It Fails | Correct Action |
| :--- | :--- | :--- |
| "I'll write the tests after the code works" | Tests written post-hoc confirm what code does, not what it should do | Write the failing test first and run it |
| "Test passed on the first run before editing prod code" | Tautological assertion or wrong target | Rewrite the test so it fails without the change |
| "Too simple to need a test first" | Simple edge cases break just as often | A minimal unit test takes seconds; write it first |
| "Editing test + prod code blindly until green" | Hides regressions and weakens assertions | Isolate one failing behavior at a time; chain into `systematic-debugging` if stuck |
