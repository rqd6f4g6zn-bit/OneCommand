---
name: spec
description: How to turn a short prompt into a spec a senior analyst would sign — implied requirements, recorded assumptions, and acceptance criteria that a hollow implementation cannot pass. One bad and one good criterion, worked through.
---

# Craft guide — writing the spec

## Read the prompt like the customer's analyst

1. **Who and why.** Name each role and the job it comes to do. A feature no role needs is dropped;
   a job without a feature is a gap.
2. **What they did not say but will expect.** For every feature ask: what would the customer be annoyed
   to find missing on day one? (Shop → order confirmation e-mail, stock cannot go below zero. Booking →
   no double booking, cancellation. Anything with accounts → password reset.) Add it.
3. **Ambiguity.** Pick the reading a professional product would ship, and record it in
   `spec.assumptions` as one sentence each ("Prices are gross, 19 % VAT included"). Never leave a choice
   to the build agents: two agents will choose differently.
4. **Edges.** For each entity write down: empty, one, many; who may see it; who may change it; what
   happens to dependants when it is deleted. Each answer is either a criterion or an assumption.

## A criterion a hollow build cannot pass

Test every criterion with one question: **could a page that only renders the heading pass this?**
If yes, it verifies nothing.

Bad — passes on an empty shell:

```json
{"id": "AC-004", "title": "User can manage appointments",
 "steps": ["Open /appointments"], "expected": ["Appointments page is shown"]}
```

Good — one behaviour, exact texts, the data proves it, and it survives a reload:

```json
{"id": "AC-004", "feature": "appointments", "priority": "must", "verification": "e2e",
 "title": "Receptionist books a free slot and it appears in the day list",
 "start": "/appointments", "requires_auth": true,
 "steps": ["Click 'Neuer Termin'", "Choose patient 'Erika Muster'", "Choose 'Mo 10:00'", "Click 'Speichern'"],
 "expected": ["Toast 'Termin gespeichert'", "Day list shows row 'Erika Muster' at '10:00'",
              "After reload the row is still there"]}
```

And its counterpart — the rule the customer assumes:

```json
{"id": "AC-005", "feature": "appointments", "priority": "must", "verification": "e2e",
 "title": "A slot that is already taken cannot be booked twice",
 "start": "/appointments", "requires_auth": true,
 "steps": ["Book 'Mo 10:00' for 'Erika Muster'", "Click 'Neuer Termin'", "Choose 'Mo 10:00'", "Click 'Speichern'"],
 "expected": ["Alert 'Dieser Termin ist bereits vergeben'", "Day list still shows exactly one row at '10:00'"]}
```

## Before you hand the spec over

- Every `expected` line names something a test can read: a quoted text, a URL, a status code, a count.
- Each core feature has its happy path, its most likely mistake, and its permission boundary.
- Read the criteria as the frontend agent: do you know every label you must render? As the backend
  agent: do you know every rule you must enforce? What you had to guess is missing from the spec.
- Then run the validators the skill names. They check form; the questions above check substance.
