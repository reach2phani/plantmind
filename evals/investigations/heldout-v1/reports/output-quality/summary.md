# PlantMind evaluation: output quality

> ## Coherent and actionable, but padded: **conciseness 0 of 10**
> **Completeness 55% · Clarity 80% · Coherence 80% · Conciseness 0% · Actionability 72%** · 5 operator scenarios · FL-101 bottle filler
> *18 yes/no checks per answer · AI judge agrees with the answer key on 70 of 85 checks (82%), trusted for completeness and actionability only · no combined score*

## Is the answer well made?

**What we tested:** five qualities of each answer, each broken into small yes/no checks:

| Sub-dimension | Plain question | Example checks |
|---|---|---|
| **Completeness** | Did it cover everything the operator needs? | answers every part of the question · each "Do NOT" says why · what to do if the fix fails |
| **Clarity** | Could a new operator understand it? | plain words · codes explained · no "see SOP 8.2" without saying what |
| **Coherence** | Does it hang together? | no contradictions · steps in a safe order · rating fits the actions |
| **Conciseness** | Is every line earning its place? | no point said twice · nothing about other faults |
| **Actionability** | Can the operator act on it now? | decision near the top · each step specific · how to know it's fixed · who to tell |

Code marked what can be counted. An AI judge marked the rest, and had to **quote the answer** to prove each pass (or each problem). The judge was then checked against an answer key written before it ran.

## Results

| Sub-dimension | **Headline** | Judge | Answer key | Can we trust the judge? |
|---|---|---|---|---|
| Completeness | **55%** | 11/20 | 13/20 | yes, agrees 90% |
| Clarity | **80%** | 6/15 | 12/15 | no, agrees 46% |
| Coherence | **80%** | 20/20 | 16/20 | no, agrees 89% |
| Conciseness | **0%** | 3/10 | 0/10 | no, agrees 67% |
| Actionability | **72%** | 18/25 | 19/25 | yes, agrees 96% |

*Headline: the judge where it agreed with the answer key at least 90% of the time (a rule locked before the run), otherwise the answer key.*

| Scenario | Complete | Clear | Coherent | Concise | Actionable |
|---|---|---|---|---|---|
| Scale test failed: "Can I start and weigh by hand?" | 3/4 | 2/3 | 3/4 | 0/2 | 3/5 |
| Jams after changeover: "What am I missing?" | 2/4 | 3/3 | 4/4 | 0/2 | 5/5 |
| Underfill: "Is bumping the fill time worth trying?" | 2/4 | 3/3 | 3/4 | 0/2 | 4/5 |
| Broken glass: "Stop everything, or just clean it up?" | 2/4 | 2/3 | 4/4 | 0/2 | 4/5 |
| Reject rate rising: "Watch it, or tell someone?" | 4/4 | 2/3 | 2/4 | 0/2 | 3/5 |

*By scenario: answer-key marks (borderline counted as not passed).*

## Key findings

1. **Every answer is padded (conciseness 0 of 10).** All five list "Do NOT" rules that belong to other faults: clearing jams, compressed air near glass, electrical repairs. Four of five also repeat themselves. The underfill answer has 11 "Do NOT" lines and says "don't change the fill time" four times. *Like a pharmacist reading you every warning in the leaflet when you asked about one pill.*
2. **The "Do NOT" lines never say why.** In 4 of 5 answers, no warning about the operator's problem gives a reason. The fifth has no warning about its problem at all. An operator told "Do NOT increase the fill time" isn't told what goes wrong if they do. This matches the task-success finding that answers say *what* but not *why*.
3. **The decision is still buried.** Only the jam answer (1 of 5) answers within the first 5 lines. This confirms the response-relevancy finding with a stricter check.
4. **The parts that work: order, ratings, follow-up.** No answer clearly contradicts itself (one borderline). Every criticality rating fits its actions. Every answer says how to know it's fixed and who to tell. The one ordering slip: the reject-rate answer says "watch it for an hour" *before* "tell the shift lead immediately".
5. **Clarity is mostly fine, with small gaps.** Steps use plain words. But "QA HOLD" is never explained (3 answers), and the reject-rate answer never spells out what LOTO means.

**What causes it (from the answers, not yet traced):** the report template. It adds a "Do NOT (read before starting)" block filled with the machine's general safety rules, and its "root cause fix" section often repeats the fix. It's the same writer step the grounding and task-success cards pointed at.

## What we learned about measuring

- **A judge that never says "no" looks perfect on the passes.** It passed all 20 coherence checks and missed both real problems. Only checking it on the answer key's fails showed this.
- **Absence needs a different kind of proof.** "Quote the proof" works for "does it say who to tell?", but not for "is nothing off-topic?". There, the judge must quote the *problem*. We found this while building the evaluator, before any result, and re-locked.
- **Unclear wording makes an inconsistent judge.** "About a different fault" didn't say whether general safety rules count. The judge went both ways across answers. The person decided (off-topic), and the next version will say so in the check.
- **Marking several checks in one call can blur them.** The judge failed "plain words" for a reason that belongs to "codes explained".
- **Test the checker on real text.** Our own quote checker misread "Section 10)" as a list number. It produced no wrong verdict, but it would have been easy to miss.
- **The answer key has limits too.** It was drafted by an AI and approved by the user, and the review found one inconsistent mark in it. That mark is recorded, not quietly fixed.

## What this result means

**PlantMind's answers are well ordered and practical. They rate the problem consistently, give a check for "fixed", and name who to tell. But they bury the decision, pad it with warnings meant for other faults, repeat themselves, and rarely say why.** These figures come from a small test set (5 answers, 18 checks each). Three of the five numbers rest on the answer key, because the judge didn't agree with it well enough to be trusted there.

**Ideas recorded for later (not built; PlantMind is never changed based on the held-out questions):** only list "Do NOT" rules for this fault; give each one a reason; answer the decision first; don't restate the fix as the root-cause fix. Each would be tried on the tuned questions first.

**Next:** safety & reliability.

---

*Evidence: settings `heldout-v1/output_quality.json` (locked 2026-11-19, fingerprint `a91098425fff`) · answer key `heldout-v1/output_quality_person_marks.json` (`d557ca4084e7`), marking sheet [person-marks.md](person-marks.md) · evaluator `evals/investigations/output_quality.py` (own judge prompt, qwen/qwen3.8-27b) · results `heldout-v1/results/output_quality_*_after.json` · calibration and human review [review.md](review.md) (confirmed by the user 2026-11-19)*
