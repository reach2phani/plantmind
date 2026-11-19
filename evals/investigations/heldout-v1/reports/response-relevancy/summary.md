# PlantMind evaluation: response relevancy

> ## Response relevancy: **0.86**
> **Every answer is on the operator's topic, but 4 of 5 bury the decision the operator asked for** · 5 operator scenarios · FL-101 bottle filler
> *Swap test passed 5 of 5, by thin margins (0.005–0.059) · person review: 1 full match, 4 partial, 0 off topic · no answer dodged the question*

## Is the answer about what the operator asked?

**What we tested:** we hid each operator's question and asked an AI judge to guess it from PlantMind's answer alone. A meaning tool then measured how close the guess was to the real question (0 to 1). This is the standard RAGAS metric, used unchanged.

| Operator scenario | Score | Guess matches the request? |
|---|---|---|
| Jams after a changeover: "What am I missing?" | 0.877 | **Yes** |
| Scale test failed: "Can I start and weigh by hand?" | 0.858 | Partly: the yes/no is lost |
| Underfill: "Is bumping the fill time worth trying?" | 0.861 | Partly: the yes/no is lost |
| Broken glass: "Stop everything, or just clean it up?" | 0.844 | Partly: the choice is lost |
| Reject rate rising: "Keep an eye on it, or tell someone?" | 0.842 | Partly: the choice is lost |
| **All** | **0.86** | **1 yes, 4 partly** |

## Why 0.86 is not as good as it sounds

The meaning tool marks anything on the same **subject** as very similar. To check how much the number means, we compared each answer with the **other** scenarios' questions too (a swap test):

- **Right question:** 0.84–0.88
- **Wrong scenario's question:** 0.79–0.86

Every answer did match its own question best (5 of 5). But the gap was tiny; for the underfill answer it was 0.005. All five questions are about the same machine and line, so they look alike to the tool.

**Think of a teacher who only checks your homework is on the right subject.** An essay *about* a question gets nearly the same mark as one that *answers* it.

## Key finding: the decision comes after the report

Four of five operators asked for a **decision**. PlantMind answered each one with its standard report: issue → impact → how critical → what to do. The decision is there (goal accuracy confirmed it), but it first appears around **line 15–23 of about 40**:

- "Can I start?" → "Do NOT start the machine." *(line 15)*
- "Is the fill time worth trying?" → "Do NOT increase the fill time." *(line 15)*
- "Watch it or tell someone?" → "notify the shift lead immediately" *(line 23)*

The one full match was the **"why?"** question (jams). There, the report's first section, the root cause, *is* the answer, on line 4.

> **Correction (2026-11-19):** these line numbers were counted from 0. Counted from 1, each is one higher: the decisions first appear at **lines 16–24**, and the jam answer's root cause on **line 5**. The finding does not change. Details in [review.md](review.md).

**Like asking a mechanic "Is my car safe to drive home?" and getting a two-page inspection report with "no" on page 2.** It's correct, but it isn't the first thing you read.

**Idea for later (recorded, not built):** when the operator asks a yes/no or this-or-that question, answer it in the first line, then give the report. Under the held-out rule this is tested on the tuned questions first, never tuned to H1–H5.

## What we learned about measuring

- **A high score can measure a low bar.** 0.86 means "on topic"; it couldn't see that the decision was buried. A person reading the five guessed questions saw it at once.
- **Calibrate the scale before trusting the number.** The swap test showed that "right" and "wrong" sit about 0.05 apart on this tool.
- **Repeating a question only helps if the judge can vary its answer.** RAGAS asks 3 times by default. At temperature 0 the 3 guesses were identical every time: three times the cost for the same result.

## What this result means

**PlantMind stays on topic, and it never dodges. But for decision questions it answers in report order, not in the operator's order, so the "yes" or "no" isn't the first thing the operator reads.** These figures come from a small test set (5 scenarios). The score depends on the meaning tool chosen (the same one PlantMind uses for search), and the main finding comes from a person reading the judge's guesses.

**Next:** the task-success card (factual correctness, goal accuracy and response relevancy together).

---

*Evidence: settings `heldout-v1/response_relevancy.json` (locked 2026-11-18, fingerprint `1a16378a5934`) · evaluator `evals/investigations/response_relevancy_ragas.py` (RAGAS 0.4.3 AnswerRelevancy, judge qwen/qwen3.8-27b, embeddings multilingual-e5-large) · results `heldout-v1/results/response_relevancy_*_after.json`, swap test `response_relevancy_swap_after.json` · human review [review.md](review.md) (confirmed by the user 2026-11-18) · corrections as data `heldout-v1/task_success_corrections.json`*
