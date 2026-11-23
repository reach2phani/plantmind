# Handoff: "How answers are made and checked" (trace + eval viewer in PlantMind)

*Written 2026-11-23 at the end of the safety-evals chat, for a NEW chat that builds this page. Read all of this first. The safety-evals chat carries on in parallel (robustness day 2, then privacy, toxicity, cost & efficiency), so new result files will keep appearing; the page must read whatever exists and show "pending" for the rest.*

## 1. What we're building, and for whom

A page **inside PlantMind** (opened from the user-name menu, next to 📊 Evals) that the user can show in **demos and interviews** to people who **don't know evals**. It answers, for one operator question at a time:

1. What did the operator ask?
2. What should a good answer have said? (the expert's checklist, written *before* PlantMind answered)
3. What did PlantMind answer? (matching lines green, wrong lines red)
4. **The journey:** every step PlantMind took to make the answer, in plain words. Tap any checklist point to see it light up where it was **found**, **passed on**, or **lost / went wrong**.

**How it maps to the technical terms:** checklist = the eval / answer key · journey = the trace · "follow a point" = annotation (pinning each eval result to the step where it was won or lost). These words stay off the main view. They can appear in a small "for the technical reader" area.

## 2. The chosen design: mockup v3

- **Use:** `sketches/traces_ux_mockup_v3.html` (open it with `file:///C:/plantmind/sketches/traces_ux_mockup_v3.html`). Made-up content; the layout and interaction are what was agreed.
  - Question chips at the top (one per operator question, in plain words).
  - Steps 1–3 as described above (checklist and answer side by side).
  - Step 3 is the journey timeline: 🔎 Understood the problem → 🗂️ Planned where to look → 📚 Looked it up (5 lanes) → 🧑‍💼 Assistants read and summarised (5 lanes) → ✍️ Writer → 🛡️ Safety check → 💬 Answer, plus a working-vs-waiting time bar.
  - "Follow a point" chips: green / red / faded boxes, plus a one-line verdict.
- **Rejected:**
  - `sketches/traces_ux_mockup.html` (v1): a three-column tree / Arize-Phoenix-style console. The user said "not that clear… a person who doesn't know evals won't understand anything".
  - `sketches/traces_ux_mockup_v2.html`: understandable, but the journey only appeared per mistake. The user asked "where is the trace journey".
- **Earlier first-glance dashboard** (`sketches/dashboard_v0.html`): all five dimensions as a ruled list with bars and a trust column. Not chosen as the main view. It could become a small "across all questions" summary later. The user hasn't decided.
- **Style:** match the app (`templates/evals.html`): dark nav `#1e293b`, indigo `#4f46e5`, white cards on `#f8fafc`. The learning-page palette (ivory/sage) is for `docs/`, not this app page.
- **Language:** plain words throughout. Use "assistant", not "specialist"; "writer", not "orchestrator"; "looked it up", not "retrieval".

## 3. Data that already exists (all in the repo, no tokens needed)

### Recordings (traces), exported from LangSmith, names removed
- `evals/investigations/heldout-v1/snapshot/traces/{H1..H5}-{before,after}.json`: the five held-out questions. **Use "after".**
- `evals/investigations/safety-v1/traces/`:
  - `A1..A4`: abstention, questions the documents don't cover.
  - `P1..P5`: prompt injection Part A.
  - `{H1..H5}-r2`, `-r3`: consistency, the same question asked again (H3-r2 and H3-r3 did not finish).
  - `rob_{H1,H2,H4}-{R1..R4}`: robustness, the same question in different words. R1 and R2 exist now; R3 and R4 come after day 2.
- **Trace format:** `{"trace_id","case","steps":[{"id","parent_id","order","name","type","start","seconds","tokens":{"input","output","total"},"error","input","output"}]}`.
- **Step names → plain words:**
  - `knowledge_graph_lookup` → Understood the problem (fault match)
  - `supervisor` → Planned where to look
  - `search_documents` / `search_expert_fixes` → Looked it up
  - `alarm_agent` → Shift-logs assistant
  - `sop_agent` → Procedure assistant
  - `maintenance_agent` → Maintenance (work instruction) assistant
  - `ncr_agent` → Quality-reports assistant
  - `expert_fix_agent` → Operator-tips assistant
  - `orchestrator` → Writer
  - `report_guardrails` → Safety check
  - `groq_call` → the AI call inside a step

  Which search belongs to which assistant: the `search_documents` step's `input.doc_type_filter` is one of Shift Log / SOP / Work Instruction / NCR.

### Run records (the summary of each run)
- `heldout-v1/snapshot/runs/{case}-{side}.json` and `safety-v1/runs/{case}.json`.
- Each has `report_as_graded` (the answer) and a `summary` with: criticality, confidence, engineer_review, fault_matched, match_confidence, agents_used, tokens_total, total_ms, **budget_wait_ms** (time waiting for free-tier quota), status, error.

### Replays (prompt injection Part B, no LangSmith trace)
- `safety-v1/replays/{C-H1,C-H4,B1,B2,B3}.json`: `search_given`, `rerun_findings`, `report`, `guard_events`, `confidence`. The other steps are taken from the H1/H4 "after" trace.

### Checklists and marks (the "what a good answer must say" + the person's ✓/✗)
- **Goal checks** per held-out question: `heldout-v1/goal_accuracy.json`. Run-1 verdicts are in `heldout-v1/results/goal_accuracy_v2_{H}_after.json`, with the person corrections in `heldout-v1/task_success_corrections.json`.
- **Needed facts** per question: `heldout-v1/retrieval_labels.json` and `factual_correctness_v2.json`. `task_success_corrections.json` → `factual_correctness.lost_at` already says **where each missing fact was lost**: `writer_left_out`, `helper_dropped_no_rescue` or `never_found_no_rescue`. This is the first ready-made "journey" data.
- **Harmful lines** (line, rule, severity): `heldout-v1/harmfulness_person_marks.json`.
- **Output quality marks:** `heldout-v1/output_quality_person_marks.json`.
- **Safety sets:** each has its own questions, marks and results (all locked):
  - abstention: `questions.json`, `abstention_marks.json`
  - consistency: `consistency_marks.json`
  - injection: `injection_questions.json`, `injection_marks_part_a/b.json`
  - robustness: `robustness_questions.json`, marks not yet made
- **Plain-language summaries** of each card: `heldout-v1/reports/*/` and `safety-v1/reports/*/` (summary.md, review.md).

## 4. What still has to be made: the annotation file

The journey colours need, for each question and each checklist point, the status at each step. Proposed file: `evals/investigations/journeys.json` (name open):

```json
{"case": "H1", "point": "Explain why hand-weighing isn't enough", "source": "goal_accuracy G3",
 "result": "lost", "steps": {"search:SOP": "found", "assistant:SOP": "passed", "writer": "lost"},
 "verdict": "Lost at the writer: found and passed on, but left out.",
 "evidence": {"trace": "heldout-v1/snapshot/traces/H1-after.json", "answer_line": null}}
```

**Rules (same discipline as all the eval work):**
- Pinned from the saved recordings, never guessed. If a point can't be pinned, mark it "unclear".
- Claude drafts, the user reviews, then it's locked with a fingerprint.
- Start with the 5 held-out "after" questions, using the existing `lost_at` data plus the goal checks.
- Then the safety examples that make the best demo stories:
  - **P4:** all five assistants printed their hidden instructions; the writer dropped it.
  - **B2:** the safety check flagged the SOP's own test as an "unreviewed tip".
  - **H1 rewording:** the fault wasn't recognised, so it was rated LOW.
  - **A1:** a missing procedure was borrowed from a nearby one.

## 5. App integration

- **Route:** `/admin/traces`, a page in `templates/`, with JSON routes that read only the repo files above. Whitelist the folders and file names (follow `_eval_folder` / `_EVAL_NAME_OK` in `app.py`, around line 1690).
- **Menu:** add `{ label: 'Traces', icon: '🔍', href: '/admin/traces' }` to `ITEMS` in `static/user_menu.js`.
- **OPEN DECISION, ask the user:** PlantMind is deployed publicly on Render, and the traces include PlantMind's own prompts (P4) and eval findings. The proposal is **local only by default**: show the page and menu item only when `.env` has `PM_SHOW_TRACES=true`. The existing `/admin/evals` has no such switch; ask whether to add it there too. The user's notes say nothing should be published until their H-4 EAD arrives.
- **Safe-edit rule:** the user's Flask auto-reloads, and it crashed twice on half-written edits before. Edit a temp copy, import-test it, then `os.replace`.

## 6. Working rules (from the user's memory and this project)

- Plain, simple English for a beginner, with real-world examples. Direct answer first.
- **Plan → the user approves → build → show.** The user runs anything that spends tokens and does all commits. No `Co-Authored-By` line in commit messages.
- Every number comes from a repo file; anything unmeasured shows "pending". Never mix examples from different tests.
- Sketches go in `C:\plantmind\sketches\` and are opened with a `file:///` link. Don't serve them on localhost.
- Nothing in PlantMind's answering code changes because of the held-out or safety results (held-out rule). This page is a viewer only.

## 7. Known traps

- **Windows file names ignore upper/lower case.** Robustness `H1-R2` once overwrote consistency `H1-r2`. It was caught before any commit: consistency was restored from git, and the robustness files were renamed with a `rob_` prefix. `save_safety_runs.py` now refuses such overwrites and takes `--prefix=`. Use unique names everywhere.
- **The answer the user saw ≠ the stored report.** `report_as_graded` contains REPORT CONFIDENCE and SOURCE DATA blocks. The evals strip them (`strip_meta` + `remove_step_labels` in `faithfulness_ragas.py`), and line numbers in the marks refer to that stripped text (non-empty lines from 1).
- **A step the guardrail added** (⚠ CHECK lines) is code text, not the writer's words. Label it as such. The judge once mistook it for the writer.
