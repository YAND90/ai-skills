---
name: verification-before-completion
description: >-
  Enforce fresh command and test evidence before any completion, pass, or fix claim;
  use before final replies, commits, or post-review sign-off.
---

# Verification Before Completion

> Adapted from `obra/superpowers` (MIT License); see `THIRD_PARTY_NOTICES.md` in the plugin root.

## Core Principle

**Evidence before claims, always.** Violating the letter of this gate is violating its spirit.

## The Iron Law

**NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE.**

If you did not run the verification command *after your latest edit* in this session and read its complete output, you cannot claim it passes, works, or is fixed.

## The 5-Step Gate Function

Before stating any status, completion claim, or fix confirmation:

1. **IDENTIFY**: Determine the exact command(s) or inspection that proves every part of the claim.
2. **RUN**: Execute the full command fresh (never reuse stale output from before edits or code-review fixes).
3. **READ**: Read the full stdout/stderr, check the exact exit code, and count passes/failures/warnings.
4. **VERIFY**: Does the observed output strictly confirm the claim?
   - **NO**: Report the exact observed failure with raw evidence.
   - **YES**: State the claim paired with the concrete command and observed result.
5. **ONLY THEN**: Deliver the final response, commit, or sign-off.

## Common Failures & Proof Matrix

| Claim | Required Fresh Evidence | Insufficient (Do Not Accept) |
| :--- | :--- | :--- |
| Tests pass | Full test command run after last edit: exit `0`, `0` failures | Earlier run before a "tiny" edit; `"should pass"` |
| Linter / static check clean | Linter/type-checker output: exit `0`, `0` errors | Partial file check; extrapolation from tests |
| Build / package valid | Build or validator command: exit `0` | Syntax looks fine; linter passed |
| Bug fixed | Repro case / regression test fails before fix and passes after | Code changed; assumed fixed |
| Config / plugin active | Live discovery or validator confirms load & expected fields | File written to disk without checking loader |
| Subagent task completed | Diff/file inspection + fresh verification by parent agent | Trusting subagent's `"done"` summary alone |
| All requirements met | Line-by-line check against user request & acceptance criteria | Unit tests passing alone |

## Red Flags — STOP and Verify

Pause immediately if you catch yourself thinking or writing:
- `"should work"`, `"probably fixed"`, `"seems to"`, `"likely passes"`
- `"Great!"`, `"Perfect!"`, `"Done!"` before running the final command
- `"Just a small tweak after the last test run, no need to re-run"`
- `"The subagent said it passed"` without independently verifying the final state
- Skipping a check because the previous milestone already ran it
