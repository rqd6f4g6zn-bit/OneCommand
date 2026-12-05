---
name: healing
description: How to repair a failing gate like a senior engineer — classify the failure, reproduce it small, test one hypothesis at a time, fix the cause in the right layer, and stop varying an approach that failed twice. One symptom fix and one cause fix for the same error.
---

# Craft guide — healing a failed gate

`self-healer` lists fixes per error category. This guide is the method that picks the right one.

## 1. Classify before you fix

Read `errors.txt` from its first "What happened" block, then the full log of the first failed step.
Decide which of four it is — the fix lives in a different place for each:

| Kind | Sign | Fix where |
|---|---|---|
| Environment | tool or browser missing, port in use, no network, database not reachable | the environment — never the app code |
| App defect | the app does something other than the criterion says | the app |
| Test defect | the app is right; locator, timing or test data is wrong | the test, logged in `test-changes.md` |
| Spec defect | two criteria contradict, or a criterion names a text the contract forbids | the spec, then regenerate |

Later failures are often consequences of the first. Fix the first failed step, re-run, read again.

## 2. Reproduce small

Run only what failed: `npx tsc --noEmit`, `npx playwright test -g "AC-014"`, one `curl`. A full gate run
per attempt wastes minutes and hides the signal.

## 3. One hypothesis, one change

Write the hypothesis in one sentence before you edit ("the list is rendered before the fetch resolves,
so the row is missing on first paint"). Change only what the hypothesis names. Re-run the small command.
Wrong? Revert the change before you try the next — stacked guesses create new errors.

Twice wrong with the same idea means the model in your head is wrong: read the code path from the
user's click to the database again, or print the actual value, before a third attempt.

## Symptom and cause, same error

`AC-009` fails: expected row "Leg Day" after save, list is empty.

Symptom fix — makes the test green and leaves the defect:

```ts
await page.waitForTimeout(3000);          // or: await page.reload() before the assertion
```

Cause fix — the save handler navigated before the request finished, and the list was cached:

```ts
const res = await createWorkout(data);    // await the write
if (!res.ok) return setError(res.message);
router.refresh();                         // invalidate the cached list
router.push('/workouts');
```

The first hides a bug every real user would hit. Ask of every fix: *would a user on a slow connection
still see the problem?*

## 4. Close the loop

- Re-run the failed step, then the stage. A fix is done when the gate says so.
- Search for the same mistake elsewhere (`grep` the pattern) — a cause usually has siblings.
- Record cause and fix with `hooks/learnings.py record`, written so that the build agents avoid it next time.
- After the last round, still red: report exactly which step and criterion fail and what you ruled out.
  Do not weaken the check to end the round.
