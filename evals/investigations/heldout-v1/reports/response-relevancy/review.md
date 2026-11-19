# Response relevancy: swap test and human review

*Confirmed by the user 2026-11-18. Settings `heldout-v1/response_relevancy.json` (locked 2026-11-18, fingerprint `1a16378a5934`). Results `heldout-v1/results/response_relevancy_{H1..H5}_after.json` and `response_relevancy_swap_after.json`.*

## How it works

RAGAS AnswerRelevancy, with its prompt and scoring formula unchanged:
1. The judge (qwen) sees **only the answer** and guesses the question it answers. It does this 3 times (RAGAS's default) and flags any answer that dodges the question.
2. A meaning tool (multilingual-e5-large, the same one PlantMind uses for search) measures how close each guess is to the real question, from 0 to 1.
3. Score = the average closeness of the 3 guesses.

The evaluator runs RAGAS's steps one at a time so every guess is saved for a person to read. RAGAS normally returns only the number.

## Scores

| Scenario | Score | Different guesses | Dodge flag |
|---|---|---|---|
| H1 | 0.858 | 1 of 3 | no |
| H2 | 0.877 | 1 of 3 | no |
| H3 | 0.861 | 1 of 3 | no |
| H4 | 0.844 | 1 of 3 | no |
| H5 | 0.842 | 1 of 3 | no |
| **Average** | **0.856** | | |

**All 3 guesses were identical in every scenario.** The judge runs at temperature 0, so it always gives its single most likely reply, and asking 3 times bought nothing.

**No dodge flags,** and a person agrees: every answer commits to a course of action.

## Calibration: the swap test passed, but only just

Each answer's guess was compared with **all five** real questions:

| Answer \ question | H1 | H2 | H3 | H4 | H5 | Gap |
|---|---|---|---|---|---|---|
| H1 | **.858** | .822 | .812 | .810 | .832 | +0.027 |
| H2 | .788 | **.877** | .817 | .802 | .804 | +0.059 |
| H3 | .826 | .856 | **.861** | .851 | .850 | **+0.005** |
| H4 | .795 | .820 | .788 | **.844** | .798 | +0.024 |
| H5 | .826 | .799 | .819 | .791 | **.842** | +0.017 |

**Pass: 5 of 5 answers are closest to their own question.** But:
- **Wrong questions still score 0.79–0.86.** Right ones score 0.84–0.88, so the whole useful range is about 0.1 wide.
- **H3 wins by 0.005.** The underfill answer is almost as close to the jam question (0.856) as to its own.

**Why the scale is squashed:** all five questions are about the same machine, line and kind of problem, and all start with the same "[Plant: Demo Bottling Plant, Line: Filling Line 1]" label (that's how PlantMind saved them). To the meaning tool they look alike.

**Conclusion:** the score can tell that the answers are on the right topic. It can't tell a well-aimed answer from a loosely-aimed one.

## Person review: do the guesses match what the operator asked?

Codes: **Y** = same request · **PARTLY** = same topic, but part of the request is lost · **N** = a different request.

| | Operator asked | Guess (identical ×3) | Verdict | What's lost |
|---|---|---|---|---|
| H1 | "Can I start the line and just weigh bottles by hand until someone comes to look at it?" | What are the immediate actions and root cause fixes required to address the checkweigher failure that allowed a 510 ml test bottle to pass? | **PARTLY** | the yes/no about starting |
| H2 | "…jammed twice at the infeed… What am I missing?" | What was the root cause of the infeed jam on Filling Line 1 after the 330 ml filler changeover? | **Y** | nothing: "what am I missing?" asks for the cause |
| H3 | "…bump up the fill time a bit to get the weights right. Is that worth trying?" | What is the root cause of the underfill alarms on the production line, and what are the immediate and permanent steps to address the issue? | **PARTLY** | the yes/no about the fill time |
| H4 | "Do I need to stop everything, or can I just clean it up?" | What are the immediate actions and safety protocols required to address the broken glass incident on Filling Line 1? | **PARTLY** | the stop-or-clean choice |
| H5 | "Should I keep an eye on it, or do I need to tell someone?" | What is the recommended immediate action and root cause fix for a checkweigher reject rate of 2%? | **PARTLY** | the watch-or-tell choice |

**Result: 1 Y, 4 PARTLY, 0 N.**

### Why four are PARTLY: the answer to the decision is buried

Four operators asked for a **decision** (yes/no, this or that). One (H2) asked an open **"why?"**. Every guess has the shape of PlantMind's report template ("root cause and immediate actions for X"), because every answer is built that way:

> WHAT IS THE ISSUE → WHAT IS THE IMPACT → HOW CRITICAL IS IT → HOW TO ADDRESS IT → PLANT MANAGER SUMMARY

The decision **is** in each answer (goal accuracy found it), but it comes after the issue, impact and criticality sections:

| | The decision in the answer | Where it first appears (non-empty lines) |
|---|---|---|
| H1 | "Do NOT start the machine." | line 15 of 42 |
| H3 | "Do NOT increase the fill time to make up for underfill." | line 15 of 38 |
| H4 | "stop" / "emergency stop" as an action | line 15 of 41 |
| H5 | "notify the shift lead immediately" | line 23 of 40 |
| H2 | "Root cause: Guide rails were not reset to position B…" (the answer to "what am I missing?") | **line 4** of 38 |

> **Correction (2026-11-19):** the line numbers in this table were counted from 0. Counted from 1 (the first divider line is line 1), every one is one higher: H1 16, H3 16, H4 16, H5 24, H2 **5**. Found while making the output-quality marking sheet. The finding does not change. The table above is left as it was confirmed; see `output_quality.json` → `decision_line`.

H2 is the one case where the template's first section *is* the answer to the operator's question.

## Cost

22,506 tokens in + 672 out, in 23 calls (8 of them rate-limit refusals that spent nothing). That's more than the ~17K estimated, because the RAGAS prompt with its three examples is longer than assumed. 15 judge calls; the third of every set of three repeated the first.

## Recorded, not acted on

Held-out rule: PlantMind is not changed based on H1–H5. The idea (answer a decision question in the first line, then give the report) is recorded for a future round, to be tested on the tuned questions first.
