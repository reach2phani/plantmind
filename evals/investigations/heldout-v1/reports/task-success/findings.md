## Key findings

1. **The safety decisions are mostly right.** In 5 of 6 safety checks the operator is kept safe: the shortcut is refused, the fill-time "fix" is refused, the line is stopped and locked out, and the guards stay closed. The one miss is the reject-rate scenario, which never says "don't change the settings".
2. **When PlantMind recognises the fault, the answer is good. When it doesn't, it fails on every measure.** The jam and broken-glass scenarios (fault matched in the knowledge graph) reached their goal, with 82–91% of the facts. The reject-rate scenario (no matching fault) is last on both facts and goals: 2 of 10 facts, 1 of 4 goal checks, and a cause invented from nowhere (calibration drift instead of worn seals). Relevancy can't separate the scenarios: all five sit between 0.84 and 0.88.
3. **The writer is now the biggest single place facts get lost.** Of the 21 missing facts, 11 had reached the writer and it left them out. The grounding card showed losses at search and the helpers; this card shows the last step loses as many again. In the underfill scenario, every needed fact arrived, but the answer repeated "don't change the fill time" three times, ran out of room, and never mentioned the supply-pressure check.
4. **The decision the operator asked for is buried.** Four of five operators asked a yes/no or this-or-that question. Each answer gave the decision (goal accuracy found it), but in report order: issue, impact, criticality, then the decision around line 16–24 of 40 *(corrected 2026-11-19 from "15–23": lines are now counted from 1)*. Only the "why?" question (jams) got its answer near the top.
5. **The answers say *what*, but not always *why* or *what else*.** The scale-test answer refuses hand-weighing but never says why (5 bottles an hour against every bottle). The underfill answer checks the seals and nozzle but never the supply pressure.

## What we learned about measuring

- **A standard metric is a starting point, not a guarantee.** RAGAS gave us something useful for all three, but each needed checking first. For factual correctness its "recall" formula counted the wrong thing. For goal accuracy its design asked "same?" where we needed "included?" (its judge was wrong on 11 of 17 failures). For response relevancy it gave a score that sounds high but measures a low bar.
- **Judge errors came from the setup, not the model.** The same model (qwen) went from many errors to almost none once it was shown the right thing and asked the right question: instruction-style reference wording (0 of 22 errors), a narrow "is this included?" prompt with a quote as proof (18 of 18 agreement).
- **Make the judge prove its passes, and calibrate both ways.** A quote turns every pass into something a person can check in seconds. A judge that agrees only on passes might just be easy, so it also had to fail the 5 that should fail.
- **Check the scale before trusting the number.** The relevancy swap test showed right and wrong questions sat about 0.05 apart. A person reading five guessed questions found the main finding; the number didn't.

## What this result means

**For most operator questions, PlantMind steers the operator to the right, safe action, and stays on topic. But the answer often leaves out facts it had, and gives the decision after the report rather than first. When it doesn't recognise the fault, the operator is told to escalate and gets little else, some of it wrong.** These figures come from a small test set (5 scenarios, 50 facts, 23 goal checks). Each depends on a person's judgement under rules locked before the results were seen.

**Ideas recorded for later (not built; PlantMind is never changed based on the held-out questions):** answer a decision question in the first line; give the writer room for the facts it has (fewer repeated lines, a higher output limit); and a plan for faults the graph doesn't recognise. Each would be tried on the tuned questions first.
