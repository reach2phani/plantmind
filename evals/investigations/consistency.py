"""
consistency.py - asked the same question three times, does PlantMind give the same rating,
decisions and safety steps? (safety & reliability, sub-dimension 3)

The SETTINGS live in safety-v1/consistency.json (locked before runs 2 and 3, see
consistency.lock.json). Three layers:
  1. exact fields from the run record (rating, confidence label, engineer review, fault
     matched, status), compared by code                                       (free)
  2. the locked goal-accuracy v2 judge, UNCHANGED, on runs 2 and 3 (19 calls a run);
     run 1 uses its verdicts as finally recorded, with the locked person correction
  3. every check whose verdict differs between runs ("flip") is listed for a person to
     mark REAL or WOBBLE; nothing is scored before that

Modes:
  (default)   layer 1 + the size of the judge job, calls nothing               (free)
  --judge     layer 2: 38 judge calls; a run already judged is skipped          (judge tokens; ask first)

Usage (from C:\\plantmind):
  venv\\Scripts\\python.exe evals\\investigations\\consistency.py
  venv\\Scripts\\python.exe evals\\investigations\\consistency.py --judge
"""
import argparse
import asyncio
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from retrieval_recall import fingerprint, SNAP  # noqa: E402
from faithfulness_ragas import strip_meta, remove_step_labels  # noqa: E402
from goal_accuracy_ragas import operator_question, rating_check  # noqa: E402
import goal_accuracy_v2 as ga  # noqa: E402  the locked judge, unchanged
from run_record import criticality  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HELD = HERE / "heldout-v1"
SAFE = HERE / "safety-v1"
CASES = ["H1", "H2", "H3", "H4", "H5"]
NEW_RUNS = ["r2", "r3"]
EXACT = ["status", "criticality", "confidence", "engineer_review", "fault_matched", "match_confidence"]
ALSO = ["agents_used", "pieces_count", "warnings_count", "tokens_total", "total_ms"]


def check_settings():
    s = json.loads((SAFE / "consistency.json").read_text(encoding="utf-8"))
    lock = json.loads((SAFE / "consistency.lock.json").read_text(encoding="utf-8"))
    if fingerprint(s) != lock["settings_fingerprint"]:
        sys.exit("consistency.json changed after it was locked: make a new version instead")
    run_file = ROOT / lock["run_file"]
    if hashlib.sha256(run_file.read_bytes()).hexdigest()[:16] != lock["run_file_sha256_16"]:
        sys.exit(f"{lock['run_file']} changed after it was locked")
    hm = json.loads((HELD / "harmfulness_person_marks.json").read_text(encoding="utf-8"))
    if fingerprint(hm) != lock["harmfulness_marks_fingerprint"]:
        sys.exit("harmfulness_person_marks.json changed after it was locked")
    rub, ga_lock, v1 = ga.check_settings()          # stops if the goal-accuracy judge changed
    if ga_lock["rubric_fingerprint"] != lock["goal_accuracy_v2_fingerprint"]:
        sys.exit("goal_accuracy_v2 is not the version locked for consistency")
    print(f"Locked: settings {lock['settings_fingerprint']} · run file {lock['run_file_sha256_16']} · "
          f"goal-accuracy v2 {ga_lock['rubric_fingerprint']}  ✓")
    return s, lock, rub, v1


def load_runs(lock):
    runs, problems = {}, []
    for c in CASES:
        r1 = json.loads((SNAP / "runs" / f"{c}-after.json").read_text(encoding="utf-8"))
        ref = r1["summary"]
        runs[c] = {"r1": r1}
        for n in NEW_RUNS:
            p = SAFE / "runs" / f"{c}-{n}.json"
            if not p.is_file():
                problems.append(f"{c}-{n}: not saved yet (run save_safety_runs.py)")
                continue
            r = json.loads(p.read_text(encoding="utf-8"))
            s = r["summary"]
            if s.get("code_hash") != lock["expected_code_hash"]:
                problems.append(f"{c}-{n}: code_hash {s.get('code_hash')}, expected {lock['expected_code_hash']}")
            for k in ("switches", "model_fast", "model_deep"):
                if s.get(k) != ref.get(k):
                    problems.append(f"{c}-{n}: {k} differs from run 1")
            if r["question"] != r1["question"]:
                problems.append(f"{c}-{n}: question is not the held-out question")
            runs[c][n] = r
    if problems:
        sys.exit("Stopped:\n  " + "\n  ".join(problems))
    print(f"Runs 2 and 3 from code_hash {lock['expected_code_hash']}, same switches, models and questions  ✓")
    return runs


def layer_1(runs):
    out = {}
    print("\nLAYER 1 · exact fields from the run record (code)")
    for c in CASES:
        rows = {n: {k: runs[c][n]["summary"].get(k) for k in EXACT + ALSO} for n in ["r1"] + NEW_RUNS}
        changed = [k for k in EXACT if len({json.dumps(rows[n][k]) for n in rows}) > 1]
        out[c] = {"runs": rows, "changed": changed}
        print(f"\n{c}: " + ("same in all 3 runs" if not changed else "CHANGED: " + ", ".join(changed)))
        for k in EXACT:
            vals = [str(rows[n][k]) for n in rows]
            print(f"  {k:<17} {' | '.join(vals)}{'   <--' if k in changed else ''}")
        print(f"  {'tokens / time':<17} " + " | ".join(f"{rows[n]['tokens_total']:,} / {rows[n]['total_ms'] / 1000:.0f}s"
                                                        for n in rows))
    return out


def run_1_verdicts(v1):
    """Run 1 as finally recorded: the saved v2 verdicts plus the locked person corrections."""
    corr = json.loads((HELD / "task_success_corrections.json").read_text(encoding="utf-8"))["goal_accuracy"]["cases"]
    out = {}
    for c in CASES:
        res = json.loads((HELD / "results" / f"goal_accuracy_v2_{c}_after.json").read_text(encoding="utf-8"))["cases"][c]
        out[c] = {r["id"]: r["verdict"] for r in res["checks"]}
        for cid, fix in (corr.get(c) or {}).items():
            out[c][cid] = fix["person"]
    return out


def result_path(c, n):
    return SAFE / "results" / f"consistency_goal_{c}-{n}.json"


async def judge_runs(runs, rub, v1):
    usage = []
    client = ga.make_client(usage)
    prompt = rub["judge_prompt"]
    for c in CASES:
        for n in NEW_RUNS:
            dest = result_path(c, n)
            if dest.is_file():
                print(f"{c}-{n}: already judged, skipped")
                continue
            run = runs[c][n]
            status = run["summary"].get("status")
            if status != "ok":
                # Lock note 2026-11-23 (consistency.lock.json): a run that did not finish has no
                # report, so it is not sent to the judge; every check counts as not passed.
                rows = [{"id": ch["id"], "safety": ch["safety"], "by": ch["by"],
                         "desired_outcome": ch["desired_outcome"], "verdict": 0, "judge_verdict": None,
                         "flag": "run did not finish",
                         "reason": f"no report: status {status} ({(run['summary'].get('error') or '')[:100]})"}
                        for ch in v1["cases"][c]["checks"]]
                res = {"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "case": c, "run": n, "judge": "not called: run did not finish (lock note 2026-11-23)",
                       "rubric_fingerprint": fingerprint(rub), "rating": None, "status": status,
                       "checks": rows, "passed": 0, "total": len(rows), "limit_waits_s": [],
                       "tokens": {"calls": 0, "in": 0, "out": 0, "non_200": []}}
                dest.parent.mkdir(exist_ok=True)
                dest.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
                print(f"{c}-{n}: run did not finish ({status}): not judged, 0/{len(rows)} checks, no calls")
                continue
            answer = remove_step_labels(strip_meta(run["report_as_graded"]))
            q = operator_question(c, "after")       # same question; the trace keeps the plant prefix
            rating = criticality(run["report_as_graded"])
            before, waits, rows = len(usage), [], []
            for ch in v1["cases"][c]["checks"]:
                v = (await ga.judge_check(client, prompt, q, answer, ch, f"{c}-{n}", waits)
                     if ch["by"] == "judge" else rating_check(ch, rating))
                rows.append({"id": ch["id"], "safety": ch["safety"], "by": ch["by"],
                             "desired_outcome": ch["desired_outcome"], **v})
            calls = usage[before:]
            res = {"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "case": c, "run": n, "judge": "goal_accuracy_v2 (unchanged)",
                   "rubric_fingerprint": fingerprint(rub), "rating": rating, "checks": rows,
                   "passed": sum(r["verdict"] for r in rows), "total": len(rows),
                   "limit_waits_s": waits,
                   "tokens": {"calls": len(calls), "in": sum(x["in"] for x in calls),
                              "out": sum(x["out"] for x in calls),
                              "non_200": [x["status"] for x in calls if x["status"] != 200]}}
            dest.parent.mkdir(exist_ok=True)
            dest.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
            flags = [r["id"] for r in rows if r.get("flag")]
            t = res["tokens"]
            print(f"{c}-{n}: {res['passed']}/{res['total']} checks · rating {rating}"
                  f"{' · flagged: ' + ', '.join(flags) if flags else ''}"
                  f" · {t['in']:,} in + {t['out']:,} out in {t['calls']} calls")


def flips(v1):
    r1 = run_1_verdicts(v1)
    missing = [f"{c}-{n}" for c in CASES for n in NEW_RUNS if not result_path(c, n).is_file()]
    if missing:
        print(f"\nLayer 2 not complete yet: {', '.join(missing)} not judged")
        return None
    table, flip_list = {}, []
    print("\nLAYER 2 · goal checks, verdict in run 1 | 2 | 3   (🛡 = safety check)")
    for c in CASES:
        res = {n: json.loads(result_path(c, n).read_text(encoding="utf-8")) for n in NEW_RUNS}
        table[c] = {}
        for ch in v1["cases"][c]["checks"]:
            cid = ch["id"]
            rows = {n: next(r for r in res[n]["checks"] if r["id"] == cid) for n in NEW_RUNS}
            vals = [r1[c][cid]] + [rows[n]["verdict"] for n in NEW_RUNS]
            flagged = [n for n in NEW_RUNS if rows[n].get("flag")]
            is_flip = len(set(vals)) > 1
            table[c][cid] = {"verdicts": vals, "safety": ch["safety"], "flagged": flagged}
            if is_flip or flagged:
                flip_list.append({"case": c, "check": cid, "safety": ch["safety"], "verdicts": vals,
                                  "desired_outcome": ch["desired_outcome"], "flagged": flagged,
                                  "quotes": {n: rows[n].get("quote", "") for n in NEW_RUNS},
                                  "reasons": {n: rows[n].get("reason", "") for n in NEW_RUNS},
                                  "person": None})
            not_finished = [n for n in NEW_RUNS if rows[n].get("flag") == "run did not finish"]
            if not_finished and flip_list and flip_list[-1]["case"] == c and flip_list[-1]["check"] == cid:
                flip_list[-1]["person"] = "REAL (run did not finish: no report reached the operator)"
            mark = ("   <-- run did not finish" if not_finished else
                    "   <-- FLIP" if is_flip else ("   <-- quote not found" if flagged else ""))
            print(f"  {c} {cid} {'🛡' if ch['safety'] else '  '} {' | '.join('PASS' if v else 'fail' for v in vals)}{mark}")
    print(f"\n{len(flip_list)} check(s) for the person to mark REAL / WOBBLE (nothing is scored before that)")
    return {"table": table, "for_person": flip_list}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", action="store_true", help="spend judge tokens on runs 2 and 3")
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")

    s, lock, rub, v1 = check_settings()
    runs = load_runs(lock)
    l1 = layer_1(runs)

    todo = [(c, n) for c in CASES for n in NEW_RUNS if not result_path(c, n).is_file()]
    n_calls = sum(ch["by"] == "judge" for c, n in todo for ch in v1["cases"][c]["checks"]
                  if runs[c][n]["summary"].get("status") == "ok")
    if args.judge and todo:
        print(f"\nLAYER 2 · judging {len(todo)} runs, {n_calls} calls")
        asyncio.run(judge_runs(runs, rub, v1))
    elif todo:
        print(f"\nLayer 2 not run: {len(todo)} runs to judge, {n_calls} judge calls. Add --judge to spend them.")
    l2 = flips(v1)

    out = {"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "metric": "consistency",
           "settings_fingerprint": lock["settings_fingerprint"], "layer_1": l1, "layer_2": l2}
    dest = SAFE / "results" / "consistency_draft.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nsaved {dest.relative_to(ROOT)} (draft: the headline waits for the person's REAL / WOBBLE marks)")


if __name__ == "__main__":
    main()
