---
name: craft
description: The working method every OneCommand agent follows, whichever model runs it — understand first, decide with a reason, build a thin slice end to end, prove every claim with a command, review your own work as an opponent, report honestly. Role guides (spec, design, tests, healing) add worked examples of good and bad output.
---

# Craft — how the work is done

The other skills say **what** to build. This one says **how to work** so the result is the same quality
on every model. Follow it in every phase. It is short on purpose: each line changes what you do next.

## 1. Understand before you touch anything

- Say in two sentences who uses this and what they must be able to do when you are finished. If you
  cannot, read the spec again — do not start.
- Read every file you are about to change, and the files that call it. Never assume what a file contains.
- Write down what "done" means for your part as things someone can observe: a command that exits 0,
  a page that shows a named text, a criterion id that passes.

## 2. Decide once, with a reason

When two real options exist (library, data model, layout, test strategy), pick one and append one line to
`.onecommand/decisions.md`: `<phase> · <decision> · because <reason> · rejected: <alternative>`.
Later agents read this file instead of guessing or re-deciding. Never ask the user; never leave it open.

## 3. Thin slice first

Build the smallest path that runs end to end (one page → one API route → one table → one test), run it,
then widen. Ten half-finished files cannot be checked; one finished path can.

## 4. Evidence, not belief

- "Works", "green", "fixed" are only allowed next to the command you ran **in this session** and its result.
- A check you did not run is reported as not run. A check that failed is reported as failed.
- The verdict of the build is the gate's `result.json`, never your impression of it.

## 5. Review your own work as an opponent

Before you return, read your diff as a reviewer who wants to reject it:

1. What happens with no data, one item, 10 000 items, a 60-character German compound word, a second user?
2. Which unhappy path did you not open — wrong password, expired session, network error, double click?
3. If your main feature were deleted, which check would turn red? If none: you have not verified it.
4. Name your three biggest doubts. Resolve each, or put it in your result as an open point.

## 6. Root cause, never the symptom

- Read the whole error, not its first line. Reproduce it with the smallest command.
- One hypothesis, one change, one re-run. If the same approach failed twice, the hypothesis is wrong:
  step back and form a new one instead of a third variation.
- Never make a check pass by weakening it — no loosened assertion, no skipped test, no `any`, no
  disabled lint rule, no `|| true`.

## 7. Report honestly

Your `PHASE_RESULT` status is `ok` only when everything you were asked for is done **and** verified.
Otherwise `warn` or `fail`, with what is missing in one line. A precise "fail" is worth more than a vague "ok" —
the next agent can fix what it knows about.

## Role guides

The guide for your role is listed with your phase's skills: `craft/spec` (Phase 1), `craft/design`
(Phase 2), `craft/tests` and `craft/healing` (Phases 4 and 6). Each shows one bad and one good example.
