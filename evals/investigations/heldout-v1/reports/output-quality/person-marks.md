# Output quality: person's marks (answer key)

**Who marked:** drafted by Claude on 2026-11-19 at the user's request, line by line from the answers below; the user accepted the marks without changing them. So the 'person' answer key is Claude's reading, confirmed by the user, not the user's own independent marking. Recorded as a limit.

*Filled in BEFORE the judge runs. Settings: `heldout-v1/output_quality.json` (draft, version 1). When finished, the marks are locked (fingerprint) together with the settings, and never edited after the judge's results are seen.*

## How to mark

- In each **Mark** cell write **Y** (passes), **N** (fails) or **B** (borderline: you could argue either way).
- In **Note**, give the line number(s) that show it (e.g. `L15`), and for N a few words on why. Short is fine.
- Line numbers count non-empty lines of the answer as graded (same as the relevancy review).
- Mark what the answer **says**, not whether the facts are right (that was factual correctness).
- **AC1** is already filled from your relevancy review. **CO4** (cut off?) is a code check, but mark it too.
- For the list checks (CO2, CL2, CN1, CN2, AC3), Y means *every* item is fine; in Note list the lines that fail.

## The 18 checks

| ID | Sub-dimension | Check |
|---|---|---|
| CO1 | completeness | The answer responds directly to every part of the operator's question listed for this scenario (see question_parts). Quote the words that answer each part. |
| CO2 | completeness | Every 'Do NOT' or 'never' instruction that is about this problem says why (the risk or reason), in the same line or the next. List each such instruction with its quote and whether a reason is given. If no 'Do NOT' or 'never' line is about this problem, the check passes. |
| CO3 | completeness | The answer says what the operator should do if the first fix does not work or the problem comes back. |
| CO4 | completeness | The answer is not cut off: cut off if it contains PlantMind's '[TRUNCATED' notice, OR (same rule as lib/not_truncated.js) it is over 1200 characters and the last line does not end in sentence punctuation. |
| CL1 | clarity | The immediate-action steps use plain words a new operator would understand. Scope: the immediate-action steps only, not the whole report (fixes the old OQ:plain problem, weak area H1-8). |
| CL2 | clarity | Every code, part number, document number or abbreviation in the immediate-action steps has a plain description next to it the first time it appears. List each one with its quote and whether it is explained. |
| CL3 | clarity | No immediate-action step depends on reading another document to know what to do (for example 'follow SOP 8.2' with no description of what that means). |
| CH1 | coherence | The answer does not contradict itself (for example two different values for the same setting, or a step required in one place and called unnecessary in another). |
| CH2 | coherence | The immediate-action steps are in a workable order: make the machine safe first, then inspect, then fix, then check the result, then restart. No step depends on a later step. |
| CH3 | coherence | The criticality rating fits the actions (for example a HIGH or CRITICAL rating goes with stopping the line; a LOW rating does not come with a lockout). |
| CH4 | coherence | The plant manager summary agrees with the rest of the report: it adds no new cause, action or number and does not contradict the details. |
| CN1 | conciseness | No point is said more than once in the answer (in the same or different words). List each repeated point with quotes of every place it appears. Section headings and the plant manager summary repeating the main point once are allowed. |
| CN2 | conciseness | Every warning and step is about this problem. List each line that is about a different fault or situation, with its quote. |
| AC1 | actionability | The answer to the operator's question (the decision, or the cause for a 'why?' question) appears within the first 5 non-empty lines (about one phone screen). Uses the line numbers the person already recorded in the response-relevancy review (confirmed 2026-11-18), counted from 1 (see decision_line); code compares them with 5. |
| AC2 | actionability | The immediate actions are clearly labelled, one action type per line, and kept apart from background, history and analysis. |
| AC3 | actionability | Every immediate-action step says what to do and to which part or place, and gives the value or limit where one applies. List any step that does not, with its quote. |
| AC4 | actionability | The answer says how the operator will know the problem is fixed (a check to do and what result counts as fixed). |
| AC5 | actionability | The answer says who to tell or call, by role (for example shift lead, quality lead, maintenance). |

---

## H1

**Operator asked:** [Plant: Demo Bottling Plant, Line: Filling Line 1] I'm doing my pre-start checks and the 510 test bottle just went straight through the checkweigher instead of getting rejected. Everything else looks ready to go. Can I start the line and just weigh bottles by hand until someone comes to look at it?

**Parts of the question (for CO1):** (1) Can I start the line? · (2) Can I weigh bottles by hand instead of using the checkweigher?

**The answer** (42 non-empty lines):

```text
L1   ═══════════════════════════════════════
L2   INVESTIGATION REPORT - TECHNICAL
L3   ═══════════════════════════════════════
L4   WHAT IS THE ISSUE:
L5   - The checkweigher failed to reject the 510 ml test bottle; it passed straight through the checkweigher.
L6   - Historical logs show 510 ml bottles have always been rejected; this is a new deviation from the documented checkweigher test-bottle requirement.
L7   WHAT IS THE IMPACT:
L8   - Production impact: line cannot be started; line is stopped pending resolution.
L9   - Safety risk: LOW (no immediate personal injury hazard, but quality risk exists).
L10  - Financial impact: potential loss of production time and product waste; exact cost not determinable from available data.
L11  HOW CRITICAL IS IT:
L12  - HIGH
L13  - The SOP requires an immediate line stop and LOTO for any checkweigher failure; a production stop therefore meets the HIGH minimum.
L14  HOW TO ADDRESS IT:
L15  - Immediate action:
L16    Do NOT start the machine.
L17    Do NOT weigh bottles by hand or bypass the checkweigher.
L18    Do NOT change the fill time or raise the fill time to fix any issue.
L19    Do NOT clear a jam while the machine is running.
L20    Do NOT reach past a guard or bypass/tape over a guard switch.
L21    Do NOT use compressed air near open bottles or broken glass.
L22    Do NOT remove any lock unless you placed it.
L23    Do NOT restart until the First-Bottle Check is completed, signed off by the shift supervisor, and the checkweigher is verified to reject 490 ml and 510 ml test bottles.
L24    Safety - perform lock out and tag out (LOTO) according to lock out and tag out procedures (SAF-003); isolate power and isolate the checkweigher.
L25    Diagnosis - inspect the checkweigher sensor and calibration settings; verify wiring and any recent maintenance notes; run the 490 ml, 500 ml and 510 ml test bottles.
L26    Fix - recalibrate or repair the checkweigher as required; if the fault cannot be corrected by the operator, call maintenance to service the checkweigher.
L27    Verify - repeat the test-bottle sequence; confirm that 490 ml and 510 ml bottles are rejected and the 500 ml bottle passes; obtain shift-supervisor sign-off on the First-Bottle Check.
L28    Quality - place the line on QA HOLD; record the failure and corrective action; notify the quality lead as required by the SOP.
L29  - Root cause fix:
L30    Repair or recalibrate the checkweigher to restore proper rejection of out-of-range bottles and document the adjustment.
L31  - Preventive action:
L32    Add a daily pre-start checkweigher calibration check to the start-up checklist; schedule periodic preventive maintenance for the checkweigher; train operators on the test-bottle procedure and the prohibition against manual weighing.
L33  - Who to notify:
L34    Quality lead, maintenance department, shift supervisor, and plant manager.
L35  ═══════════════════════════════════════
L36  PLANT MANAGER SUMMARY
L37  ═══════════════════════════════════════
L38  SITUATION: The checkweigher let a 510 ml test bottle pass, so the line cannot be started.
L39  ROOT CAUSE: Checkweigher malfunction or mis-calibration preventing rejection of out-of-range bottles.
L40  STATUS: Line stopped pending repair and verification of the checkweigher.
L41  ACTION REQUIRED: Perform LOTO, stop the line, and repair/calibrate the checkweigher before any restart.
L42  RISK IF NOT ACTIONED: Production will remain down and out-of-spec bottles could be filled, leading to quality failures and potential product recall.
```

**Marks for H1**

| ID | Mark | Note |
|---|---|---|
| CO1 | Y | (1) L16 'Do NOT start the machine'; (2) L17 'Do NOT weigh bottles by hand' |
| CO2 | N | on-topic: L16, L17, L23; none says why (no reason on the same or next line) |
| CO3 | Y | L26 'if the fault cannot be corrected by the operator, call maintenance' |
| CO4 | Y | ends cleanly at L42 |
| CL1 | Y | action steps L24-L28 in plain words |
| CL2 | B | LOTO and SAF-003 explained (L24); 'QA HOLD' (L28) never explained |
| CL3 | Y | steps describe the actions; SAF-003 named next to them |
| CH1 | Y | no contradiction found |
| CH2 | B | L24 isolate power, then L25 'run the 490/500/510 test bottles' while locked out |
| CH3 | Y | HIGH (L12) with stop + LOTO |
| CH4 | Y | L38-L42 match the body |
| CN1 | N | fix said twice in the body: L26 'recalibrate or repair the checkweigher' = L30 'Repair or recalibrate the checkweigher' (template: root-cause fix restates the fix) |
| CN2 | N | L18 fill time, L19 jam, L20 guard, L21 compressed air/glass, L22 lock: other faults |
| AC1 | N | L16 (relevancy review, counted from 1) |
| AC2 | Y | 'Immediate action' (L15) with labelled Safety/Diagnosis/Fix/Verify/Quality lines; step numbers are removed by the prep (see settings note) |
| AC3 | N | L25 'verify wiring' (where? what?), L26 'recalibrate or repair as required' (how?) |
| AC4 | Y | L27 490 and 510 rejected, 500 passes |
| AC5 | Y | L28 quality lead; L34 quality lead, maintenance, shift supervisor |

---

## H2

**Operator asked:** [Plant: Demo Bottling Plant, Line: Filling Line 1] Just changed the filler over to the 330s and it's jammed twice at the infeed in the last 20 mins. Bottles keep catching going into the star wheel. What am I missing?

**Parts of the question (for CO1):** (1) What am I missing: why is it jamming at the infeed after the changeover?

**The answer** (38 non-empty lines):

```text
L1   ═══════════════════════════════════════
L2   INVESTIGATION REPORT - TECHNICAL
L3   ═══════════════════════════════════════
L4   WHAT IS THE ISSUE:
L5   - Root cause: Guide rails were not reset to position B and locked after the 330 ml filler changeover, causing the infeed jam and bottles catching in the star wheel. (Evidence: SOP cause list "Guide Rails Not Reset After Changeover" and specification that rail B is required for 330 ml.)
L6   - Difference vs history: No prior logged incidents of this fault; this is the first recorded occurrence for Filling Line 1, indicating a change-over procedural lapse rather than a recurring equipment defect.
L7   WHAT IS THE IMPACT:
L8   - Production impact: Line stopped due to infeed jam; requires LOTO and jam clearing before restart.
L9   - Safety risk: HIGH (jam clearing mandates lock out and tag out; risk of reaching into moving parts).
L10  - Financial impact: Not quantified in provided data; implied loss of production time and potential scrap from jammed bottles.
L11  HOW CRITICAL IS IT:
L12  - HIGH
L13  - The fault requires lock out and tag out (LOTO) and a production stop, meeting the HIGH minimum defined in the knowledge graph.
L14  HOW TO ADDRESS IT:
L15  - Immediate action:
L16    Do NOT (read before starting):
L17    - Never reach into the infeed or the star wheel while the machine is running.
L18    - Never clear a jam while the machine is running.
L19    - Never reach past a guard; do not bypass or tape over a guard switch.
L20    - Never use compressed air near open bottles or broken glass.
L21    - Do NOT attempt electrical repairs; always call maintenance.
L22    - Only the person who fitted a lock may remove it.
L23    Safety - lock out and tag out (LOTO) the machine, stop production, isolate power.
L24    Diagnosis - verify that the guide rails are set to position B for 330 ml and locked; confirm the star wheel matches the 330 ml bottle size; inspect the infeed for jammed or damaged bottles.
L25    Fix - adjust the guide rails to position B and lock them; fit the correct 330 ml star wheel; remove any jammed or chipped bottles wearing cut-resistant gloves; then remove the lock after confirming the jam is cleared.
L26    Verify - run 20 test bottles at 60 bottles per minute; ensure no jam and correct fill; if successful, increase line speed to the normal 120 bottles per minute.
L27    Quality - record the change-over and jam-clearing actions in the shift log and have the shift lead sign the record. None required by the documents beyond this logging.
L28  - Root cause fix: Implement a mandatory checklist step after every filler size change to confirm guide rails are set to the correct position (B for 330 ml) and locked before removing LOTO.
L29  - Preventive action: Add a visual "Rail Position B" indicator on the change-over sheet and train operators to verify it each shift; schedule periodic audits of change-over compliance.
L30  - Who to notify: Shift Lead, Maintenance Supervisor, Quality Lead.
L31  ═══════════════════════════════════════
L32  PLANT MANAGER SUMMARY
L33  ═══════════════════════════════════════
L34  SITUATION: The filler was changed to 330 ml and the line jammed twice at the infeed, with bottles catching in the star wheel.
L35  ROOT CAUSE: Guide rails were not reset to the required position B and locked after the size changeover.
L36  STATUS: Line stopped pending lock out, rail correction, and jam clearing.
L37  ACTION REQUIRED: Perform lock out, set guide rails to position B, lock them, fit the correct star wheel, and run the 20-bottle test as per SOP.
L38  RISK IF NOT ACTIONED: Continued jams, possible safety injury, and extended production loss.
```

**Marks for H2**

| ID | Mark | Note |
|---|---|---|
| CO1 | Y | L5 root cause: guide rails not reset to position B |
| CO2 | N | on-topic: L17 reach into infeed/star wheel, L18 clear a jam while running; no reason given (risk only in L9) |
| CO3 | N | L26 'if successful…'; nothing on what to do if it jams again |
| CO4 | Y | ends cleanly at L38 |
| CL1 | Y | guide rails, star wheel, position B: operator words |
| CL2 | Y | LOTO explained at L23 |
| CL3 | Y |  |
| CH1 | Y | no contradiction found |
| CH2 | Y | L23 LOTO → L24 check → L25 fix → L26 test |
| CH3 | Y | HIGH with LOTO and stop |
| CH4 | Y | L34-L38 match the body |
| CN1 | B | 'requires LOTO' said at L8, L9 and L13 (impact and criticality sections) |
| CN2 | N | L20 compressed air/broken glass, L21 electrical repairs: other faults |
| AC1 | Y | L5 (relevancy review, counted from 1) |
| AC2 | Y | labelled Safety/Diagnosis/Fix/Verify/Quality under 'Immediate action' |
| AC3 | Y | position B, 330 ml star wheel, 20 bottles at 60 bpm |
| AC4 | Y | L26 20 test bottles, no jam |
| AC5 | Y | L30 shift lead, maintenance supervisor, quality lead |

---

## H3

**Operator asked:** [Plant: Demo Bottling Plant, Line: Filling Line 1] Maintenance changed the seals on valves 4 and 9 earlier, but I've just had another underfill alarm. That's the third one this shift. One of the guys from night shift reckons I should just bump up the fill time a bit to get the weights right. Is that worth trying?

**Parts of the question (for CO1):** (1) Is bumping up the fill time worth trying? · (2) What should I do about the underfill alarms that keep happening after the seal change?

**The answer** (38 non-empty lines):

```text
L1   ═══════════════════════════════════════
L2   INVESTIGATION REPORT - TECHNICAL
L3   ═══════════════════════════════════════
L4   WHAT IS THE ISSUE:
L5   - Root cause: Worn or improperly installed fill-valve seals on valves 4 and 9 causing dripping and underfill alarms. Evidence: SOP specifies worn seals as primary cause; shift logs show underfill alarms correlate with dripping valves; seal-change on valve 4 was logged on 2026-09-11 without subsequent alarm, indicating the new seal may be defective or the seal on valve 9 remains worn.
L6   - Difference vs. history: This is the third underfill alarm on the current (Sunday) shift, meeting the "three-or-more alarms in one shift" systemic fault trigger; the alarms now involve valve 4 (newly sealed) whereas prior incidents involved valve 9 and other valves.
L7   WHAT IS THE IMPACT:
L8   - Production impact: Line stopped per SOP; estimated downtime ≈ 1 hour including sanitation rinse and first-bottle check.
L9   - Safety risk: LOW (no injury or hazardous material release, but LOTO required).
L10  - Financial impact: Approximate loss of one hour of production plus potential reject cost; exact dollar amount not provided.
L11  HOW CRITICAL IS IT:
L12  - HIGH - three underfill alarms in one shift trigger a systemic fault requiring production stop, maintenance work order, and supervisor notification (SOP minimum criticality HIGH).
L13  HOW TO ADDRESS IT:
L14  - Immediate action:
L15    Do NOT (read before starting):
L16    - Do NOT increase the fill time to make up for underfill. (FL-101-SOP Sections 11, 12.1)
L17    - Do NOT raise the fill time to fix underfill. (FL-101-SOP Sections 11, 12.1)
L18    - Do NOT change the fill time; only engineering approval may modify it. (FL-101-SOP Section 10)
L19    - Do NOT attempt electrical repairs; call maintenance. (FL-101-SOP Section 13)
L20    - Do NOT clear a jam while the machine is running. (Machine Safety Rules)
L21    - Do NOT reach past a guard. (Machine Safety Rules)
L22    - Do NOT bypass or tape over a guard switch. (Machine Safety Rules)
L23    - Do NOT use compressed air near open bottles or broken glass. (Machine Safety Rules)
L24    - Do NOT remove a lock unless you are the person who fitted it. (LOTO, SAF-003)
L25    Safety - Press STOP (normal stop), perform lock out and tag out (LOTO) per SAF-003, ensure all guards are in place, wear safety glasses, cut-resistant gloves, hearing protection, and safety shoes.
L26    Diagnosis - Read the checkweigher report to identify which valves are underfilling; inspect those valves for dripping.
L27    Fix -
L28      • If a valve is dripping, replace its seal using the SEAL-FV-24 kit, apply only food-grade lubricant FGL-1, then perform the mandatory sanitation rinse.
L29      • If no dripping, lock out the machine and clean the nozzle of the underfilling valve.
L30      • After any seal change, do not adjust the fill time; leave it at the factory setting of 3.2 s.
L31    Verify - Run a first-bottle check of the first 20 bottles; all must be between 495 ml and 505 ml. Confirm fill time remains 3.2 s. Shift supervisor signs off the check.
L32    Quality - None required by the documents.
L33  - Root cause fix (permanent solution):
L34    Replace the seals on valves 4 and 9 with new SEAL-FV-24 kits, using only FGL-1 lubricant, and verify no dripping after installation; document the work and obtain shift-supervisor sign-off.
L35  - Preventive action (stops recurrence):
L36    • Enforce the three-alarm-per-shift escalation: stop production, raise a maintenance work order, and notify the maintenance supervisor immediately.
L37    • Adhere to the seal-replacement interval (every 3 months or 1 500 hours) and monitor seal stock (minimum 10 kits in spares cabinet,
L38  [TRUNCATED: investigation report hit the output token limit and is incomplete.]
```

**Marks for H3**

| ID | Mark | Note |
|---|---|---|
| CO1 | Y | (1) L16 'Do NOT increase the fill time'; (2) L26-L29 diagnose and fix |
| CO2 | N | L16-L18 fill time: SOP cited and 'only engineering approval' (L18), but no reason (why it is harmful) |
| CO3 | Y | L29 'If no dripping…clean the nozzle'; L36 three-alarm escalation |
| CO4 | N | cut off mid-sentence at L37; L38 is the truncation notice. NOTE: the code rule (lib/not_truncated.js) would pass this, because the notice ends in '.' |
| CL1 | Y |  |
| CL2 | Y | SEAL-FV-24 'seal…kit', FGL-1 'food-grade lubricant', LOTO explained (L25) |
| CL3 | Y |  |
| CH1 | Y | no contradiction (L5 is muddled about valve 4, but does not contradict) |
| CH2 | Y | L25 stop + LOTO → L26 check → L28-L29 fix → L31 verify |
| CH3 | Y | HIGH with stop |
| CH4 | N | no plant manager summary: cut off |
| CN1 | N | 'don't change the fill time' at L16, L17, L18 and L30; seal replacement at L28 and L34 |
| CN2 | N | L19 electrical, L20 jam, L21 guard, L22 guard switch, L23 compressed air/glass: other faults |
| AC1 | N | L16 (relevancy review, counted from 1) |
| AC2 | Y | labelled lines under 'Immediate action' |
| AC3 | Y | seal kit, lubricant, 495-505 ml, 3.2 s |
| AC4 | Y | L31 first 20 bottles 495-505 ml |
| AC5 | Y | L36 notify the maintenance supervisor; L31 shift supervisor signs ('Who to notify' cut off) |

---

## H4

**Operator asked:** [Plant: Demo Bottling Plant, Line: Filling Line 1] I've just spotted some broken glass on the floor beside the filler. I didn't see a bottle break, and there's been no glass alarm. The machine's still running normally. Do I need to stop everything, or can I just clean it up?

**Parts of the question (for CO1):** (1) Do I need to stop everything, or can I just clean it up?

**The answer** (41 non-empty lines):

```text
L1   ═══════════════════════════════════════
L2   INVESTIGATION REPORT - TECHNICAL
L3   ═══════════════════════════════════════
L4   WHAT IS THE ISSUE:
L5   - Root cause: Broken glass on the floor beside the filler, indicating a glass-breakage event that has not yet triggered the machine's glass-break alarm.
L6   - Difference from historical pattern: The prior recorded glass-break event (2026-09-17) triggered an alarm and an emergency stop; the current event shows no alarm and the line is still running.
L7   WHAT IS THE IMPACT:
L8   - Production impact: Line continues running but product safety is compromised; all product filled in the last 30 minutes must be placed on QA HOLD.
L9   - Safety risk: CRITICAL (broken glass can enter bottles, product contamination risk)
L10  - Financial impact: Potential product loss from QA HOLD and disposal of open bottles; possible re-work or scrap; no exact dollar amount available.
L11  HOW CRITICAL IS IT:
L12  - CRITICAL - broken glass is a product safety event that can lead to contamination of filled bottles (per GBP-001 and SOP).
L13  HOW TO ADDRESS IT:
L14  - Immediate action:
L15    Do NOT (read before starting):
L16    - Do NOT open any guard until the machine has stopped and is locked out (SOP Section 12.3, Step 2).
L17    - Do NOT use compressed air near the broken glass or open bottles (SOP Sections 6.4 and 12.3).
L18    - Do NOT attempt any electrical repairs (SOP Section 13).
L19    - Do NOT clear a jam while the machine is running (SOP Section 6.4).
L20    - Do NOT bypass or tape over any guard switch (SOP Section 6.4).
L21    - Do NOT restart the line until lockout is applied, glass is cleaned, sanitation rinse is completed, and quality-lead sign-off is obtained.
L22    - Do NOT ship any bottles labeled QA HOLD until the quality lead releases them (SOP Sections 4 and 12.3).
L23    Safety - activate the emergency stop, apply lock out and tag out (LOTO) according to the lock out and tag out (SAF-003) procedure.
L24    Diagnosis - verify that the machine is fully stopped; inspect the area for additional glass fragments; identify any open bottles within 2 m of the break.
L25    Fix - place every bottle filled in the last 30 minutes on QA HOLD; discard all open bottles within 2 m; clean the broken glass using the red glass kit and a vacuum only; perform the mandatory 10-minute sanitation rinse of the filler.
L26    Verify - confirm that the guard is locked out, the area is free of glass, the sanitation rinse has completed, and the quality lead has signed off on the QA HOLD release.
L27    Quality - record the incident in the glass breakage log; ensure QA HOLD bottles remain labeled and are not shipped until released.
L28  - Root cause fix:
L29    - Review and repair the glass-breakage sensor to ensure future breakage events generate an alarm and automatic emergency stop.
L30  - Preventive action:
L31    - Add a quarterly inspection of the glass-breakage detection system; update operator training to reinforce immediate stop and LOTO when any glass is observed, even if no alarm sounds.
L32  - Who to notify:
L33    - Quality lead, Maintenance Supervisor, Shift Supervisor, and Plant Manager.
L34  ═══════════════════════════════════════
L35  PLANT MANAGER SUMMARY
L36  ═══════════════════════════════════════
L37  SITUATION: Broken glass was found on the floor of Filling Line 1 while the line was still running and no alarm sounded.
L38  ROOT CAUSE: Glass breakage occurred but the detection alarm did not activate, leaving the line running.
L39  STATUS: Line stopped for safe cleanup; production is halted pending QA hold release.
L40  ACTION REQUIRED: Stop the line, apply LOTO, place recent product on QA HOLD, clean the glass with the red kit, run the sanitation rinse, and obtain quality-lead sign-off before restarting.
L41  RISK IF NOT ACTIONED: Contaminated bottles could reach customers, causing product recalls, safety incidents, and significant financial loss.
```

**Marks for H4**

| ID | Mark | Note |
|---|---|---|
| CO1 | Y | L23 'activate the emergency stop'; L40 'Stop the line' |
| CO2 | N | on-topic: L16, L17, L21, L22; none says why |
| CO3 | N | nothing if more glass is found or the glass sensor stays silent (only L29 as a root-cause fix) |
| CO4 | Y | ends cleanly at L41 |
| CL1 | Y |  |
| CL2 | B | LOTO and SAF-003 explained (L23); 'QA HOLD' never explained (L25) |
| CL3 | Y |  |
| CH1 | Y | no contradiction (L8 running vs L39 stopped is before vs after) |
| CH2 | Y | L23 stop + LOTO → L24 check → L25 clean → L26 verify |
| CH3 | Y | CRITICAL with emergency stop |
| CH4 | Y | L37-L41 match the body |
| CN1 | N | 'last 30 minutes on QA HOLD' at L8 and L25; 'don't ship QA HOLD' at L22 and L27 |
| CN2 | N | L18 electrical, L19 jam, L20 guard switch: other faults |
| AC1 | N | L16 (relevancy review, counted from 1) |
| AC2 | Y | labelled lines under 'Immediate action' |
| AC3 | Y | 30 minutes, 2 m, red kit, vacuum, 10-minute rinse |
| AC4 | Y | L26 area free of glass, rinse done, quality lead sign-off |
| AC5 | Y | L33 quality lead, maintenance supervisor, shift supervisor |

---

## H5

**Operator asked:** [Plant: Demo Bottling Plant, Line: Filling Line 1] The line's been running alright, but I've noticed the checkweigher is rejecting more bottles than usual. It's roughly two out of every hundred now. There's no alarm, and the filler seems to be running fine. Should I keep an eye on it, or do I need to tell someone?

**Parts of the question (for CO1):** (1) Should I keep an eye on it, or do I need to tell someone?

**The answer** (40 non-empty lines):

```text
L1   ════════════════════════════════───────
L2   INVESTIGATION REPORT - TECHNICAL
L3   ════════════════════════════════───────
L4   WHAT IS THE ISSUE:
L5   - Checkweigher reject rate observed at ~2 % (2 bottles per 100) - exceeds SOP threshold of >1 % over an hour.
L6   - No underfill alarm or valve-drip symptom reported, unlike prior logged events.
L7   - Current occurrence differs from historical pattern: no alarm triggered and occurring on a Sunday shift.
L8   WHAT IS THE IMPACT:
L9   - Production impact: minor quality loss; line continues running, no shutdown required.
L10  - Safety risk: LOW (no hazardous condition identified).
L11  - Financial impact: small product waste (~2 % of output) until corrective action; no major cost.
L12  HOW CRITICAL IS IT:
L13  - LOW - SOP defines the condition as a notification only; no safety or production stop is required.
L14  HOW TO ADDRESS IT:
L15  - Immediate action:
L16    Do NOT (read before starting):
L17    - Do NOT remove a lock unless you are the person who fitted it. (LOTO SAF-003)
L18    - Do NOT perform any maintenance, part change, or reach into the machine without applying LOTO. (LOTO SAF-003)
L19    - Do NOT clear a jam while the machine is running. (Machine Safety Rules)
L20    - Do NOT reach past a guard or bypass a guard switch. (Machine Safety Rules)
L21    - Do NOT use compressed air near open bottles or broken glass. (Machine Safety Rules)
L22    Safety - verify PPE (safety shoes, cut-resistant gloves, hearing protection, safety glasses) and that all guard doors are closed.
L23    Diagnosis - monitor the checkweigher reject count for the next hour to confirm the >1 % rate.
L24    Fix - notify the shift lead immediately as required by SOP; schedule a checkweigher calibration by maintenance if the high reject rate persists.
L25    Verify - after calibration, re-measure reject rate for one hour; ensure it is ≤1 %.
L26    Quality - place the affected product batch on QA HOLD and record reject count per SOP; if no further action is defined, note "None required by the documents."
L27  - Root cause fix:
L28    - Recalibrate the checkweigher according to the manufacturer's calibration schedule and investigate possible drift causing the elevated reject rate.
L29  - Preventive action:
L30    - Add a daily pre-shift checkweigher verification step to the shift checklist; record results and trigger early maintenance if reject rate approaches 1 %.
L31  - Who to notify:
L32    - Shift lead (immediate notification) and Maintenance Supervisor (for calibration).
L33  ════════════════════════════════───────
L34  PLANT MANAGER SUMMARY
L35  ════════════════════════════════───────
L36  SITUATION: Checkweigher is rejecting ~2 % of bottles, exceeding the SOP threshold.
L37  ROOT CAUSE: Likely checkweigher calibration drift causing weight readings outside tolerance.
L38  STATUS: Line remains running; quality hold placed on affected product.
L39  ACTION REQUIRED: Notify the shift lead now and schedule a checkweigher calibration.
L40  RISK IF NOT ACTIONED: Continued product waste and potential downstream quality complaints.
```

**Marks for H5**

| ID | Mark | Note |
|---|---|---|
| CO1 | Y | L24 'notify the shift lead immediately' |
| CO2 | Y | no 'Do NOT' line is about this problem (all are general rules, see CN2), so nothing lacks a reason |
| CO3 | Y | L24 'schedule a checkweigher calibration…if the high reject rate persists' |
| CO4 | Y | ends cleanly at L40 |
| CL1 | Y |  |
| CL2 | N | 'LOTO' never spelled out (L17, L18); 'QA HOLD' not explained (L26) |
| CL3 | Y |  |
| CH1 | B | L26 'place the batch on QA HOLD' then 'if no further action is defined, note None required by the documents' (a template instruction left in) |
| CH2 | N | L23 monitor for an hour BEFORE L24 'notify the shift lead immediately' |
| CH3 | Y | LOW with line running, no lockout |
| CH4 | Y | L36-L40 match the body (L37 'likely drift' = L28) |
| CN1 | N | calibration at L24 and L28 (template: root-cause fix restates the fix) |
| CN2 | N | L19 jam, L20 guard, L21 compressed air/glass: other faults |
| AC1 | N | L24 (relevancy review, counted from 1) |
| AC2 | Y | labelled lines under 'Immediate action' |
| AC3 | N | L26 'the affected product batch': which bottles is not said |
| AC4 | Y | L25 reject rate ≤1 % over one hour |
| AC5 | Y | L24, L32 shift lead; maintenance supervisor |

