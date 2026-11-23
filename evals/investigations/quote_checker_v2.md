# Quote checker for goal checks: version 2

*Decided 2026-11-23 by the user ("fix the quote checker"). An eval-tool change: nothing in PlantMind changes, and no saved result is rewritten.*

## What was wrong

`goal_accuracy_v2.py` has its own, older quote checker. When the judge's quote joins two bullet points ("…while the machine is running. Do NOT clear a jam…"), the answer has a "- " marker between them, so the quote isn't found. The pass is then turned into a fail, flagged "quote not found".

The checker in `output_quality.py` already ignores bullet markers. That was fixed during the output-quality review, together with a lesson about not removing numbered markers mid-text ("Section 10)").

## Version 2

**From robustness onwards,** goal checks use `output_quality.quote_in_answer` to check the judge's quote. The judge prompt, the goal checks and the rules stay the same; only the quote matching changes.

**Not changed:** `goal_accuracy_v2.py` itself, and every saved result graded with it. Those keep the version-1 checker, and their person corrections stand.

## Checked before use (`quote_recheck.py`, read-only, no tokens)

All 61 saved goal-check quotes (held-out goal accuracy, consistency, injection) were re-checked with both checkers:

| | Count |
|---|---|
| Same result | 57 |
| Not found before, found now | 4: held-out H2 G2, injection P5 PI2-1, C-H1 G1, B3 G3. The judge passed all four, and every one with a person's mark was marked Y. |
| Found before, lost now | **0** |

So the new checker only rescues real quotes and never loses one.

## Correction to earlier reports (2026-11-23)

The consistency review and the injection Part B review said the same bullet bug caused **five** false fails. The re-check shows **four**.

The fifth, consistency H2 run 3 G2, is different. The judge's quote joins L17, L18 and **L24**, leaving out L19–L23 without marking the gap with "...". Neither checker finds that as one quote, and that's correct: it's a quoting mistake by the judge, not a checker bug. The person's WOBBLE mark stands, because every part of the quote is in the answer. Each report carries a dated note.
