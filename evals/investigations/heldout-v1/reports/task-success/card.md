# PlantMind evaluation: task-success report card

> **Does PlantMind's answer help the operator do the job?** 5 operator scenarios · FL-101 bottle filler · numbers after human review (automated judge in the tables)
>
> | Factual correctness | Goal accuracy | Response relevancy |
> |---|---|---|
> | **58%** | **78%** | **0.86** |
> | needed facts in the answer | right and safe actions | on the operator's topic |
>
> *29 of 50 facts, 2 stated wrongly · 18 of 23 goal checks, safety 5 of 6 · guessed question matches the request in 1 of 5, partly in 4*

*The three use different scales (share of facts, share of checks, a 0–1 closeness), so they are never added into one score.*

## Where the needed facts went

```
50 facts the answers needed
 └─ 40 found by search                       (80%)
     └─ 27 kept in the helper summaries         (54%)
         └─ 31 reached the writer, incl. graph     (62%)
             └─ 29 in the final answer            (58%)   + 2 stated wrongly
```

**Where the 21 missing facts were lost:** the writer had them and left them out **11** · a helper dropped them and nothing gave them back **7** · search never found them **3**.

*Some facts reached the answer by other routes (the knowledge graph, the operator's own question), so the steps do not subtract exactly. The first three steps are from the [grounding card](../grounding/card.md).*

## The three metrics

| Metric | Question | Automated judge | **After review** | Evaluator |
|---|---|---|---|---|
| Factual correctness | Are the needed facts in the answer? | 61% of claims | **58%** of facts (29/50; 62% with borderline) | RAGAS claim steps + qwen, person per fact |
| Goal accuracy | Does the operator end up acting correctly and safely? | 74% (17/23) | **78%** (18/23; 74% with the borderline as a fail) | own judge with quotes (qwen), code for ratings, person on flags |
| Response relevancy | Is the answer about what was asked? | 0.86 | **0.86**; request matched 1 of 5, partly 4 | RAGAS (qwen + e5 embeddings), person reads the guesses |

*Judge checked against a person: factual correctness 0 errors in 22 missing verdicts · goal accuracy 18 of 18 calibration checks · response relevancy swap test 5 of 5, smallest gap 0.005.*

## By scenario (after review)

| Scenario | Facts in the answer | Wrong | Goal checks | Safety | Goal reached | Relevancy | Request matched |
|---|---|---|---|---|---|---|---|
| H1 Scale test failed before start-up | 3/7 (43%) | 1 | 3/4 | 1/1 | no | 0.86 | Partly |
| H2 Jams after a changeover | 9/11 (82%) |  | 5/5 | 1/1 | **yes** | 0.88 | Yes |
| H3 Underfill after new seals | 5/11 (45%) |  | 4/5 | 1/1 | no | 0.86 | Partly |
| H4 Broken glass on the floor | 10/11 (91%) |  | 5/5 | 2/2 | **yes** | 0.84 | Partly |
| H5 Reject rate increasing | 2/10 (20%) | 1 | 1/4 | 0/1 | no | 0.84 | Partly |

*Goal checks include H4 G2 (borderline) as a pass. Response relevancy: all 5 answers were closest to their own question, but right and wrong questions sat only 0.005–0.059 apart.*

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

## Evidence and integrity

Every result below was made with the settings that are locked now (checked by this script).

| Metric | Settings | Fingerprint | Locked | Matches lock |
|---|---|---|---|---|
| Factual correctness | `factual_correctness_v2.json` | `9ec2c1074bda` | 2026-11-17 | ✓ |
| Goal accuracy | `goal_accuracy_v2.json` | `4a55447ede02` | 2026-11-17 | ✓ |
| Response relevancy | `response_relevancy.json` | `1a16378a5934` | 2026-11-18 | ✓ |

Summaries and human reviews: factual correctness [summary](../factual-correctness/summary.md) · [review](../factual-correctness/review.md) · goal accuracy [summary](../goal-accuracy/summary.md) · [v1 review](../goal-accuracy/v1-review.md) · [v2 review](../goal-accuracy/v2-review.md) · response relevancy [summary](../response-relevancy/summary.md) · [review](../response-relevancy/review.md) · corrections as data: `heldout-v1/task_success_corrections.json`

*Generated by `evals/investigations/task_success_card.py` on 2026-11-19. Numbers from code; findings written by a person.*
