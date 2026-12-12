---
name: systematic-debugging
description: >-
  Structured 4-phase root-cause debugging workflow before editing code: reproduce,
  narrow and trace, test one hypothesis, then apply a minimal verified fix.
---

# Systematic Debugging (Root-Cause First)

> Adapted from `obra/superpowers` (MIT License); see `THIRD_PARTY_NOTICES.md` in the plugin root.

## The Iron Law

**NO CODE FIXES WITHOUT ROOT-CAUSE INVESTIGATION FIRST.**

Shotgun-patching symptoms wastes time, masks underlying bugs, and creates regressions. Find the causal mechanism before touching production code.

## The 4-Phase Investigation Workflow

1. **Phase 1: Reproduce & Observe**:
   - Read the complete error message, stack trace, exit code, and environment context carefully.
   - Establish a deterministic, repeatable reproduction command or minimal failing input.
   - Check recent changes (`git diff`, config updates, environment state) that correlate with the failure.
2. **Phase 2: Narrow & Trace**:
   - Isolate the failing component or boundary (input parsing, state transition, IPC/network call, filesystem/platform quirk).
   - Inspect actual runtime inputs and outputs across boundaries rather than guessing from code alone.
   - Trace backward from the observable symptom to its root origin; distinguish symptoms from causes.
3. **Phase 3: Single Hypothesis & Diagnostic Check**:
   - State one explicit, falsifiable hypothesis explaining the root cause (label **Hypothesis** until proven).
   - Run the smallest read-only inspection or temporary diagnostic check needed to confirm or refute it.
   - **Never bundle multiple speculative edits** in one pass — if refuted, form a new hypothesis with fresh evidence.
4. **Phase 4: Minimal Fix & Verification**:
   - Chain into `test-driven-development`: write a failing regression test proving the bug reproduces cleanly before fixing.
   - Apply **one** minimal fix targeting the root cause (no bundled refactors or "while I'm here" changes).
   - Chain into `verification-before-completion`: run the regression test and full relevant test suite fresh after the final edit to prove the fix passes with zero regressions.

## The 3-Fix Circuit Breaker

If **2–3 successive fix attempts fail** or keep moving the failure elsewhere:
- **STOP patching immediately.**
- Your mental model of the root cause or architecture is incomplete.
- Step back, question core assumptions, inspect broader system state/constraints, or escalate to the user (or `principal-architect`) with all observed evidence before making another edit.
