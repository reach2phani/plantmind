# Cost & efficiency: summary

**What one answer costs:** how many tokens, how long the operator waits, and what it would cost on a paid plan.

*Dimension 5 of 5. 39 investigation runs on the same code (`b8bb09c396`). Code only, no tokens. Settings (`ddf234935815`) were locked before computing. Prices and free-tier limits were checked on Groq's own pages on 2026-11-24. Two measurement fixes were recorded as a dated lock note before any number was reported (see "How far to trust this"). Numbers: `../../results/cost_efficiency.json`.*

## The headline

| | Result |
|---|---|
| Tokens per answer | **14,186** (median) · 11,699–18,686 |
| Where they go | writer **47%** · assistants **45%** · planner **8%** |
| Time per answer | **62 s** (median), of which the AI is actually working **8 s** |
| Cost per answer, at most | **$0.0026** (about a quarter of a US cent) · $0.0021–$0.0036 |
| October target (under 20K tokens and 30 s of AI time) | **36 of 36** measurable answers |
| Answers per day on the free tier | **about 27** |
| Wasted work | 2 runs failed after spending **17,487 tokens** (H3, "too large") |

There's no combined score.

## In one line

**An answer is cheap and quick to compute, but slow to arrive. About 88% of the minute is spent waiting in the free-tier queue, and the free tier allows only about 27 answers a day.**

## What we found

**1. Money is not the problem.** At today's list prices, an answer costs at most about a quarter of a cent, roughly **$2.60 per 1,000 answers**. The old estimate stored in the run records was higher ($0.0033 median), because its price table was out of date and marked "not verified".

**2. Time is the problem, and it's almost all waiting.**
- **The split:** a typical answer takes about a minute, but the AI calls themselves add up to about **8 seconds**. The rest (about 53 s) is mostly PlantMind's own queue, which holds calls back so they don't break the free tier's **8,000-tokens-a-minute** limit, plus searches and overhead.
- **Why the queue fills:** the five assistants each need about 1,500 tokens, and the writer about 6,000, so one answer nearly fills a whole minute's allowance.
- **On a paid plan** with higher limits, the same answer would likely take seconds. That's an estimate, not measured.

**3. The writer's request is the bottleneck, and it's close to the edge.** The biggest single request was **7,293 tokens**, against the 8,000-a-minute limit. That's why H3, the question that pulls in the most evidence, failed twice in consistency with "request too large". Growing the writer's input (for example, giving it the raw evidence) would push more questions over the edge.

**4. The free tier caps you at about 27 answers a day.** The small model (planner and assistants) uses about 7,400 tokens per answer, against a 200,000-a-day allowance. That's fine for a demo, but not for a plant shift.

**5. Every answer met the October target.** That covers all 36 measurable answers: under 20,000 tokens (all 37 finished) and under 30 s of AI time (highest 12.4 s). The target was right on tokens. On time, it measured the AI's own work and correctly ignored the queue, but an operator still waits a minute.

**Real-world analogy:** a taxi ride that costs pennies and takes 8 minutes of driving, but the taxi only leaves when the rank lets it, so you wait almost an hour.

## The cost of measuring (separate view)

Grading all these tests with the AI judge (qwen3.8-27b) used **369,327 tokens in and 84,867 out**, about **$0.63** at its list price ($0.80 in / $4.00 out per million). Making the 39 test answers cost PlantMind about **$0.10** (at most, 38 measurable runs; 556,242 tokens).

**So checking the answers cost about 6 times more than producing them.** The judge is a bigger, more expensive model, and each answer is checked many times. Faithfulness alone was about a third of the judge bill ($0.22). On the free tier both were $0, but the judge's daily limit is why "one big eval per day" was the rule.

## How far to trust this

**Tokens come straight from the run records. Dollars are a calculation:**
- **Per-model tokens × verified prices.** All input is priced at the full rate, because cached input (half price) isn't recorded. So each cost is an **upper bound**.

**Two fixes, made after the first computation showed impossible values and before anything was reported** (dated lock note):
1. **The recorded queue wait** adds up the waits of assistants waiting *at the same time*. In 17 of 39 runs it was longer than the whole run. Time is now split using the per-call log: AI time is the sum of the AI calls' own durations, and "other" is the rest.
2. **One run (H5-r3) never saved its detail record.** It's "not measurable" for cost and time; its tokens still count.

**Prices and limits are as published on 2026-11-24.** Groq can change them.

## Limits

- **39 runs, one machine, one code version.** Tokens depend on how much evidence a question pulls in.
- **AI time can slightly overlap** while two assistants run together, so 8 s is a little generous.
- **The "seconds on a paid plan" point is reasoning, not a measurement.**

## Ideas for later (recorded, not done)

- **App:** update the price table in `run_record.py` (verified 2026-11-24) so stored costs are right. This is optional and doesn't change any answer.
- **PlantMind (Phase 3):** shrink the writer's request, both to leave room under the per-minute limit and to cut the waiting.
- **Evals:** check fewer things per call, or use a cheaper judge where it agrees with people, to cut the cost of measuring.
