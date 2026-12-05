---
name: tests
description: How to write acceptance tests that prove the criterion — a test must turn red when the feature is removed. One hollow and one real test for the same criterion, plus the removal check the gate applies.
---

# Craft guide — tests that prove something

A test has one job: **turn red when the behaviour is gone.** A test that stays green on a broken app is
worse than no test — it reports "verified" for something nobody checked. The gate rejects such tests
(`hooks/acceptance-report.py lint`) before it believes their result.

## Hollow and real, same criterion

Criterion: *Empty title shows "Title is required"* — steps: click "Add note"; expected: alert "Title is required".

Hollow — green even when validation is deleted:

```ts
test('AC-002: Empty title shows "Title is required"', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Add note' })).toBeVisible();
});
```

Real — performs the steps, asserts the expected text, and checks nothing was saved:

```ts
test('AC-002: Empty title shows "Title is required"', async ({ page }) => {
  await page.goto('/');
  const before = await page.getByRole('listitem').count();
  await page.getByRole('button', { name: 'Add note' }).click();
  await expect(page.getByRole('alert')).toHaveText('Title is required');
  await expect(page.getByRole('listitem')).toHaveCount(before);
});
```

## Writing each test

1. **Every step is an action in the test** (click, fill, request). A test that only navigates has not
   done what the criterion describes.
2. **Every `expected` line is an assertion on its quoted text, URL, status or count** — the exact string
   from the spec, not a looser one. `toBeVisible()` on the page body, `toBeTruthy()` on `res.ok()` and
   "the heading exists" prove nothing about the criterion.
3. **Assert the effect, not only the message.** After "saved": the row is in the list and still there
   after `page.reload()`. After "rejected": nothing was written. For an API: the status **and** the body.
4. **Prove the boundary with a second actor.** "Only the owner sees it" needs a second user who does not.

## The removal check — do it for every test

Ask: *which line of the app would I delete to break this criterion — and does my test then fail?* For the
core criteria do it for real: break the line, run the one test (`npx playwright test -g "AC-002"`), see it
fail, restore the line. A test you have never seen red has not been tested.

## When a test fails

The criterion is the contract. If the app does not do what it says, fix the app. Change a test only when
the test itself is wrong (bad locator, race), and write the reason in `.onecommand/gate/test-changes.md`.
Never loosen an assertion to get green.
