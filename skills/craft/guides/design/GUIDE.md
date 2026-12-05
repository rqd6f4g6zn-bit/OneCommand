---
name: design
description: How to reach a design a customer would show to their boss — derive every choice from the business, commit to one opinion, and check the result against the brief. One generic and one specific design brief, side by side.
---

# Craft guide — designing the interface

`oc-frontend-design` defines the brief's fields and the measured rules. This guide is about the
thinking that fills them.

## Derive, do not decorate

Every choice answers "why this, for this business?" Start from three facts in the spec: who looks at the
screen, in which situation (counter with a queue behind them, sofa in the evening, desk for eight hours),
and what the business wants them to feel. A choice you cannot trace to one of the three is decoration —
replace it.

## Generic and specific, side by side

Generic — true for any product, so it distinguishes none:

> Personality: modern, clean, professional. Typefaces: Inter. Palette: blue primary, slate neutrals.
> Signature: subtle gradients. References: Linear, Stripe.

Specific — a notary's office in Regensburg (clients are nervous, documents are final):

> **Personality:** calm, exact, established — a client signing a house purchase must feel nothing here is improvised.
> **Typefaces:** Source Serif 4 for headings (the tone of a deed), IBM Plex Sans for forms and tables
> (clear numerals for amounts and file numbers). Both self-hosted.
> **Palette:** ink blue `#1f2a44` primary; sealing-wax red `#9b2c2c` only for the one legally binding action
> per page; warm paper neutrals tinted towards the blue. Dark mode: the blue turns to `#aab6d6` on `#12151c`.
> **Shape:** 4 px radius, hairline borders, no shadows — paper, not plastic. Comfortable density: clients read slowly.
> **Signature:** the file number set in small caps with a hairline rule beneath, like a deed's head — on the
> case header, the document list and the PDF. Nowhere else.
> **References:** the calm of gov.uk forms, the table quality of Stripe Dashboard.
> **Not here:** gradients, illustrations of people, playful empty states, more than one red element per page.

The second brief makes decisions the first avoids: what is forbidden, where the one accent is allowed,
why the typeface fits. Write "Not here" for every brief — a design is defined by what it refuses.

## While building

- Design the most important screen completely before the second one exists. Its header, table, form
  and empty state become the components every other page reuses.
- Use real content from the demo seed, at its worst length. A layout that only works with
  "Lorem ipsum" and three rows is not finished.
- Hierarchy before colour: with the page in greyscale, the most important thing must still be the
  first thing seen. If it is not, fix size, weight and spacing — not the palette.

## Before you return

Open your own screenshots, desktop and phone, and compare them with the brief line by line. Every line
of the brief must be visible in the picture; anything in the picture that is not in the brief gets
removed or added to the brief with its reason. Then answer the identity check in `oc-frontend-design`.
"Looks fine" is not an answer; name what you changed after looking.
