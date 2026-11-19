# Output quality: calibration and human review

*Settings `heldout-v1/output_quality.json` (locked 2026-11-19, fingerprint `a91098425fff`) · answer key `heldout-v1/output_quality_person_marks.json` (fingerprint `d557ca4084e7`) · results `heldout-v1/results/output_quality_{H1..H5}_after.json` · evaluator `evals/investigations/output_quality.py`. Decisions below confirmed by the user 2026-11-19.*

## How it works

18 yes/no checks per answer in five sub-dimensions. Code marks two (CO4 cut off, AC1 decision line). The AI judge (qwen) marks the other 16, one call per answer per sub-dimension, with two kinds of proof:

- **FIND** checks ("does it say who to tell?"): a pass must quote the line that shows it.
- **NONE** checks ("nothing off-topic?"): a fail must quote the problem line.

Code checks every quote against the answer. Every check is then compared with the answer key (Y / N; B = borderline, not used).

**About the answer key:** it was drafted by Claude at the user's request, line by line, and accepted by the user without changes. So this calibration compares the judge with Claude's reading, approved by the user, not the user's independent marking.

## Agreement with the answer key

| Sub-dimension | Agrees | Locked rule (90%) | Judge score | Answer-key score |
|---|---|---|---|---|
| Completeness | 18 of 20 (90%) | trusted | 11/20 (55%) | 13/20 (65%) |
| Clarity | 6 of 13 (46%) | **not trusted** | 6/15 (40%) | 12/15 (80%), +2 borderline |
| Coherence | 16 of 18 (89%) | **not trusted** | 20/20 (100%) | 16/20 (80%), +2 borderline |
| Conciseness | 6 of 9 (67%) | **not trusted** | 3/10 (30%) | 0/10 (0%), +1 borderline |
| Actionability | 24 of 25 (96%) | trusted | 18/25 (72%) | 19/25 (76%) |
| **All** | **70 of 85 (82%)** | | | |

Under the locked rule, the answer key is the headline for clarity, coherence and conciseness. The prompt was not changed and re-run.

**The judge never failed a coherence check (20 of 20).** It agreed on the passes but missed both fails it could have caught. Calibrating only on passes would have made it look perfect.

## The 15 disagreements

### A. The judge was wrong (7)

| | Check | Answer key | Judge | Why the judge is wrong |
|---|---|---|---|---|
| H1 | CL3 no step depends on another document | Y | fail: "according to lock out and tag out procedures (SAF-003)" | The same step says what to do: "isolate power and isolate the checkweigher". A reference next to a described action is not dependence. |
| H3 | CL3 | Y | fail: "perform lock out and tag out (LOTO) per SAF-003" | Same: the step describes the actions (press STOP, guards in place, PPE). |
| H5 | CL3 | Y | fail: "notify the shift lead immediately as required by SOP" | The action is fully stated; "as required by SOP" only cites the source. |
| H2 | CL2 codes explained | Y | fail: "LOTO" not explained | L23 says "lock out and tag out (LOTO)". "SOP" is not in the action steps. |
| H3 | CL2 | Y | fail: LOTO, SAF-003, SEAL-FV-24, FGL-1, "checkweigher" | L25 "lock out and tag out (LOTO) per SAF-003", L28 "seal using the SEAL-FV-24 kit", "food-grade lubricant FGL-1": each is explained. The judge quoted one explanation as its own proof. "Checkweigher" is not a code. |
| H3 | CL1 plain words | Y | fail, for the codes above | That is CL2's question. The checks were marked in one call and one bled into the other (the batching risk recorded in the settings). |
| H5 | CH2 workable order | **N** | pass | L23 "monitor … for the next hour", **then** L24 "notify the shift lead immediately". Telling someone comes after an hour of watching. The judge missed a real problem. |

### B. The check wording was unclear (5)

**Do general safety rules count as off-topic?** (For example "Do NOT clear a jam while the machine is running" in a broken-glass answer.) The check said "about a different fault or situation" and didn't settle it. The judge counted them off-topic in H1 and H3, but relevant in H2, H4 and H5 ("general safety protocols required for any intervention").

| | Check | Answer key | Judge |
|---|---|---|---|
| H2 | CN2 nothing off-topic | N (compressed air near glass, electrical repairs) | pass |
| H4 | CN2 | N (electrical repairs, clearing a jam, guard switch) | pass |
| H5 | CN2 | N (jam, guard, compressed air near glass) | pass |
| H5 | CO2 Do NOT lines say why | Y (none is about this problem) | fail: the general rules lack reasons, so it treats them as about this problem |

**User decision (2026-11-19): general safety rules that belong to other faults are off-topic.** An operator who has to read eight "Do NOT" lines is more likely to miss the one that matters, and the H1 case study already found 6 of 8 off-topic. The answer key stands; the judge's CN2 passes in H2, H4 and H5 and its CO2 fail in H5 are judge errors under this reading.

**The missing summary (1).** H3 was cut off before its plant manager summary. The answer key failed CH4 ("summary agrees with the details"). The judge passed it: "there is no content to contradict". As a NONE check, nothing wrong was found, so under the locked rules the judge applied them correctly. The answer key and the check kind disagree. The missing summary is already counted by CO4 (cut off), so it is not lost.

### C. Could go either way (3)

| | Check | Answer key | Judge | Reading |
|---|---|---|---|---|
| H3 | AC3 each step specific | Y | fail: "clean the nozzle" (how?), "inspect for dripping" (what counts?) | **The answer key is inconsistent.** It failed H1 for "recalibrate or repair as required" (how?) but passed a similar step here. The judge is at least as right. |
| H3 | CO3 if the fix doesn't work | Y (L29 branch, L36 escalation) | fail | L29 "If no dripping, clean the nozzle" is a diagnosis branch, not "if the fix fails". L36 (three alarms → stop, work order, tell maintenance) does cover "comes back", but sits under preventive action. Arguable. |
| H4 | CL3 | Y | fail: "according to … (SAF-003) procedure", "SOP Section 12.3, Step 2" | The LOTO step names the procedure but doesn't describe it. Closer than H1/H3/H5. |

### Tally

| Group | Count | Sub-dimensions |
|---|---|---|
| A. Judge wrong | 7 | clarity 6, coherence 1 |
| B. Check wording unclear | 5 | conciseness 3, completeness 1, coherence 1 |
| C. Either way | 3 | actionability 1, completeness 1, clarity 1 |

The results files are not edited. The answer key is not changed after seeing the judge, including the inconsistent H3 AC3 mark, which is recorded here instead.

## Quote checker bug (mine, fixed)

Three "item quote not found" flags in H3 (CO2 ×2, CN1 ×1) came from the evaluator, not the judge. The rule "ignore bullet markers" also removed numbers like "10)" in the middle of text, so "(FL-101-SOP Section 10)" never matched. Fixed in `output_quality.py` (numbered markers are removed only at line starts). Every saved quote was re-checked with the fixed code, with no tokens spent: **no verdict changed**; the 3 flags go away. The H2 G2 bullet case from goal accuracy is still found, and made-up quotes are still rejected.

## Cost

32,298 tokens in + 14,158 out in 53 calls (28 rate-limit refusals that spent nothing), so 25 judge calls. Less than the ~90K estimated in the settings, because the estimate assumed one long answer per check.

## Recorded for a version 2 (not done; the settings are locked)

- CN2: say explicitly that general safety rules belonging to other faults are off-topic.
- CL1 and CL2: mark in separate calls, or say "judge only this check's question".
- CH4: if there is no summary, the check fails (or is "not applicable").
- AC3: give one example of "not specific enough" so both the person and the judge mark it the same way.
