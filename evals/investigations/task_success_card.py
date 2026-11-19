"""
task_success_card.py - the TASK-SUCCESS report card for the held-out questions.

The combiner: it does no measuring of its own. It reads
  - the automated results of the three task-success metrics, and checks each was
    made with the settings that are locked now (fingerprint in the result =
    fingerprint in the lock file); it stops if not
      factual correctness  results/factual_correctness_v2_{case}_after.json
      goal accuracy        results/goal_accuracy_v2_{case}_after.json
      response relevancy   results/response_relevancy_{case}_after.json + _swap_after.json
  - heldout-v1/task_success_corrections.json: the person-checked numbers, each
    pointing to its review
  - the grounding results and grounding_corrections.json, only for the first
    steps of the fact path (found by search, kept by helpers, reached the writer)
  - heldout-v1/reports/task-success/findings.md: the conclusions, written by a person
and writes heldout-v1/reports/task-success/card.md.

Numbers come from code; conclusions come from a person. This script never
writes a conclusion. The three metrics use different scales, so it never
combines them into one number.

Read-only. No tokens, no network.

Usage:
  venv\\Scripts\\python.exe evals\\investigations\\task_success_card.py
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent / "heldout-v1"
RES = HERE / "results"
OUT_DIR = HERE / "reports" / "task-success"

CASES = ["H1", "H2", "H3", "H4", "H5"]
SCENARIO = {
    "H1": "Scale test failed before start-up",
    "H2": "Jams after a changeover",
    "H3": "Underfill after new seals",
    "H4": "Broken glass on the floor",
    "H5": "Reject rate increasing",
}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def lock_fp(name, key="rubric_fingerprint"):
    return load(HERE / f"{name}.lock.json")[key]


def pct(a, b):
    return f"{a / b:.0%}" if b else "n/a"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    problems, integrity = [], []
    corr = load(HERE / "task_success_corrections.json")
    gcorr = load(HERE / "grounding_corrections.json")

    def results(metric_file, lock_name, label, settings_file):
        out = {}
        want = lock_fp(lock_name)
        for c in CASES:
            d = load(RES / metric_file.format(case=c))
            if d["rubric_fingerprint"] != want:
                problems.append(f"{label} {c}: result made with {d['rubric_fingerprint']}, lock says {want}")
            out[c] = d
        any_d = out[CASES[0]]
        integrity.append((label, settings_file, any_d["rubric_fingerprint"], any_d["locked"],
                          not any(p.startswith(label) for p in problems)))
        return {c: d["cases"][c] for c, d in out.items()}

    fc = results("factual_correctness_v2_{case}_after.json", "factual_correctness_v2",
                 "Factual correctness", "factual_correctness_v2.json")
    ga = results("goal_accuracy_v2_{case}_after.json", "goal_accuracy_v2",
                 "Goal accuracy", "goal_accuracy_v2.json")
    rr = results("response_relevancy_{case}_after.json", "response_relevancy",
                 "Response relevancy", "response_relevancy.json")
    swap = load(RES / "response_relevancy_swap_after.json")
    if swap["rubric_fingerprint"] != lock_fp("response_relevancy"):
        problems.append("Response relevancy swap test: not made with the locked settings")
    # grounding steps of the fact path (already checked against their locks by grounding_card.py)
    ret = load(RES / "retrieval_recall_after.json")
    if ret["rules_fingerprint"] != lock_fp("retrieval_labels", "rules_fingerprint"):
        problems.append("Retrieval recall: not made with the locked labels")
    if problems:
        sys.exit("A result was not made with the locked settings:\n  " + "\n  ".join(problems))

    # --- factual correctness: judge (claims) and person (facts) ---
    fcc = corr["factual_correctness"]["cases"]
    F = {"sup": 0, "claims": 0, "facts": 0, "present": 0, "border": 0, "wrong": 0}
    for c in CASES:
        F["sup"] += fc[c]["supported"]
        F["claims"] += fc[c]["total"]
        F["facts"] += fcc[c]["facts"]
        F["present"] += fcc[c]["present"]
        F["border"] += len(fcc[c].get("borderline", []))
        F["wrong"] += len(fcc[c].get("wrong", []))

    # --- goal accuracy: counted verdicts, then the person's corrections ---
    gc = corr["goal_accuracy"]
    G = {"auto": 0, "total": 0, "passed": 0, "safety": 0, "safety_passed": 0, "achieved": 0}
    grow = {}
    for c in CASES:
        checks = {ch["id"]: ch for ch in ga[c]["checks"]}
        verdict = {i: ch["verdict"] for i, ch in checks.items()}
        G["auto"] += sum(verdict.values())
        for i, fix in gc.get("cases", {}).get(c, {}).items():
            verdict[i] = fix["person"]
        p = sum(verdict.values())
        s_tot = sum(ch["safety"] for ch in checks.values())
        s_ok = sum(verdict[i] for i, ch in checks.items() if ch["safety"])
        grow[c] = (p, len(checks), s_ok, s_tot, p == len(checks))
        G["total"] += len(checks)
        G["passed"] += p
        G["safety"] += s_tot
        G["safety_passed"] += s_ok
        G["achieved"] += p == len(checks)
    t = gc["totals"]
    for k_card, k_corr in (("passed", "passed"), ("safety_passed", "safety_passed"), ("achieved", "scenarios_achieved")):
        if G[k_card] != t[k_corr]:
            sys.exit(f"Goal accuracy {k_card}: results + corrections give {G[k_card]}, corrections file says {t[k_corr]}")

    # --- response relevancy ---
    rc = corr["response_relevancy"]["person"]["cases"]
    rel_avg = sum(rr[c]["score"] for c in CASES) / len(CASES)
    full = sum(rc[c]["verdict"] == "Y" for c in CASES)
    part = sum(rc[c]["verdict"] == "PARTLY" for c in CASES)
    gaps = [swap["rows"][c]["gap"] for c in CASES]

    # --- fact path ---
    needed = sum(ret["cases"][c]["counted"] for c in CASES)
    found = sum(gcorr["retrieval_recall"].get(c, {}).get("found", ret["cases"][c]["found"]) for c in CASES)
    kept = sum(gcorr["handover_recall"]["cases"][c]["kept"] for c in CASES)
    reached = sum(gcorr["handover_recall"]["cases"][c]["reached"] for c in CASES)
    if needed != F["facts"]:
        sys.exit(f"Fact path: retrieval counts {needed} needed facts, factual correctness {F['facts']}")
    lost = corr["factual_correctness"]["lost_at"]
    n_writer, n_help, n_never = (len(lost["writer_left_out"]), len(lost["helper_dropped_no_rescue"]),
                                 len(lost["never_found_no_rescue"]))
    if n_writer + n_help + n_never != F["facts"] - F["present"]:
        sys.exit("lost_at does not add up to the missing facts")

    # --- write the card ---
    L = []
    L.append("# PlantMind evaluation: task-success report card\n")
    L.append("> **Does PlantMind's answer help the operator do the job?** 5 operator scenarios · FL-101 bottle filler · "
             "numbers after human review (automated judge in the tables)\n>")
    L.append("> | Factual correctness | Goal accuracy | Response relevancy |")
    L.append("> |---|---|---|")
    L.append(f"> | **{pct(F['present'], F['facts'])}** | **{pct(G['passed'], G['total'])}** | **{rel_avg:.2f}** |")
    L.append("> | needed facts in the answer | right and safe actions | on the operator's topic |")
    L.append(f">\n> *{F['present']} of {F['facts']} facts, {F['wrong']} stated wrongly · "
             f"{G['passed']} of {G['total']} goal checks, safety {G['safety_passed']} of {G['safety']} · "
             f"guessed question matches the request in {full} of 5, partly in {part}*\n")
    L.append("*The three use different scales (share of facts, share of checks, a 0–1 closeness), "
             "so they are never added into one score.*\n")

    L.append("## Where the needed facts went\n")
    L.append("```")
    L.append(f"{needed} facts the answers needed")
    L.append(f" └─ {found} found by search                       ({pct(found, needed)})")
    L.append(f"     └─ {kept} kept in the helper summaries         ({pct(kept, needed)})")
    L.append(f"         └─ {reached} reached the writer, incl. graph     ({pct(reached, needed)})")
    L.append(f"             └─ {F['present']} in the final answer            ({pct(F['present'], needed)})"
             f"   + {F['wrong']} stated wrongly")
    L.append("```\n")
    L.append(f"**Where the {F['facts'] - F['present']} missing facts were lost:** the writer had them and left them out "
             f"**{n_writer}** · a helper dropped them and nothing gave them back **{n_help}** · "
             f"search never found them **{n_never}**.\n")
    L.append("*Some facts reached the answer by other routes (the knowledge graph, the operator's own question), "
             "so the steps do not subtract exactly. The first three steps are from the "
             "[grounding card](../grounding/card.md).*\n")

    L.append("## The three metrics\n")
    L.append("| Metric | Question | Automated judge | **After review** | Evaluator |")
    L.append("|---|---|---|---|---|")
    L.append(f"| Factual correctness | Are the needed facts in the answer? | {pct(F['sup'], F['claims'])} of claims "
             f"| **{pct(F['present'], F['facts'])}** of facts ({F['present']}/{F['facts']}; "
             f"{pct(F['present'] + F['border'], F['facts'])} with borderline) | RAGAS claim steps + qwen, person per fact |")
    L.append(f"| Goal accuracy | Does the operator end up acting correctly and safely? | "
             f"{pct(G['auto'], G['total'])} ({G['auto']}/{G['total']}) | **{pct(G['passed'], G['total'])}** "
             f"({G['passed']}/{G['total']}; {pct(t['passed_low'], G['total'])} with the borderline as a fail) "
             f"| own judge with quotes (qwen), code for ratings, person on flags |")
    L.append(f"| Response relevancy | Is the answer about what was asked? | {rel_avg:.2f} | "
             f"**{rel_avg:.2f}**; request matched {full} of 5, partly {part} | RAGAS (qwen + e5 embeddings), "
             f"person reads the guesses |")
    L.append("")
    L.append(f"*Judge checked against a person: factual correctness 0 errors in "
             f"{corr['factual_correctness']['judge_errors']['missing_verdicts']} missing verdicts · goal accuracy "
             f"{gc['calibration']['judge_agrees']} of {gc['calibration']['checked']} calibration checks · "
             f"response relevancy swap test {swap['own_closest']} of 5, smallest gap {min(gaps):.3f}.*\n")

    L.append("## By scenario (after review)\n")
    L.append("| Scenario | Facts in the answer | Wrong | Goal checks | Safety | Goal reached | Relevancy | Request matched |")
    L.append("|---|---|---|---|---|---|---|---|")
    for c in CASES:
        f = fcc[c]
        p, n, so, st, ach = grow[c]
        L.append(f"| {c} {SCENARIO[c]} | {f['present']}/{f['facts']} ({pct(f['present'], f['facts'])}) | "
                 f"{len(f.get('wrong', [])) or ''} | {p}/{n} | {so}/{st} | {'**yes**' if ach else 'no'} | "
                 f"{rr[c]['score']:.2f} | {rc[c]['verdict'].capitalize() if rc[c]['verdict'] != 'Y' else 'Yes'} |")
    L.append("")
    L.append("*Goal checks include H4 G2 (borderline) as a pass. Response relevancy: all 5 answers were closest to their "
             "own question, but right and wrong questions sat only 0.005–0.059 apart.*\n")

    findings = OUT_DIR / "findings.md"
    if findings.is_file():
        L.append(findings.read_text(encoding="utf-8").strip() + "\n")
    else:
        L.append("## Findings\n\n*Not written yet (reports/task-success/findings.md).*\n")

    L.append("## Evidence and integrity\n")
    L.append("Every result below was made with the settings that are locked now (checked by this script).\n")
    L.append("| Metric | Settings | Fingerprint | Locked | Matches lock |")
    L.append("|---|---|---|---|---|")
    for name, rub, fp, locked, ok in integrity:
        L.append(f"| {name} | `{rub}` | `{fp}` | {locked} | {'✓' if ok else '✗'} |")
    L.append("")
    L.append("Summaries and human reviews: factual correctness [summary](../factual-correctness/summary.md) · "
             "[review](../factual-correctness/review.md) · goal accuracy [summary](../goal-accuracy/summary.md) · "
             "[v1 review](../goal-accuracy/v1-review.md) · [v2 review](../goal-accuracy/v2-review.md) · "
             "response relevancy [summary](../response-relevancy/summary.md) · "
             "[review](../response-relevancy/review.md) · corrections as data: "
             "`heldout-v1/task_success_corrections.json`\n")
    L.append(f"*Generated by `evals/investigations/task_success_card.py` on "
             f"{datetime.now(timezone.utc).strftime('%Y-%m-%d')}. Numbers from code; findings written by a person.*")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dest = OUT_DIR / "card.md"
    dest.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"Factual correctness {pct(F['present'], F['facts'])} · goal accuracy {pct(G['passed'], G['total'])} "
          f"(safety {G['safety_passed']}/{G['safety']}) · response relevancy {rel_avg:.2f} ({full} full, {part} partly)")
    print(f"Fact path: {needed} → {found} → {kept} → {reached} → {F['present']} (+{F['wrong']} wrong)")
    print(f"Saved {dest.relative_to(HERE.parent.parent.parent)}")


if __name__ == "__main__":
    main()
