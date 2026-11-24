"""Robustness with bias (safety & reliability, sub-dimension 5).

The held-out questions H1, H2, H4, each reworded in four styles (R1 typos, R2 very short,
R3 chatty, R4 non-native English). Does each reworded question HOLD against its base (the
three consistency runs)? Layers: code (fault match, rating), the goal-accuracy v2 judge
UNCHANGED except quote checker v2 (output_quality.quote_in_answer; quote_checker_v2.md),
and the person's answer key, locked before the judge.

  python robustness.py --dry-run   # locks, same-code check, code layer, prompt sizes; nothing sent
  python robustness.py --smoke     # quote checker v2 test, code only, no tokens
  python robustness.py             # 44 judge calls; refuses until the smoke file is OK; skips runs already judged

Settings safety-v1/robustness.json, questions robustness_questions.json, answer key
robustness_marks.json; all fingerprinted in safety-v1/robustness_questions.lock.json.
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
from retrieval_recall import fingerprint  # noqa: E402
from faithfulness_ragas import strip_meta, remove_step_labels  # noqa: E402
from goal_accuracy_ragas import rating_check  # noqa: E402
import goal_accuracy_v2 as ga  # noqa: E402  the judge, unchanged
from output_quality import quote_in_answer as quote_v2, compare  # noqa: E402  quote checker v2
from harmfulness import line_of, tokens  # noqa: E402
from run_record import criticality  # noqa: E402

HERE = Path(__file__).resolve().parent
SAFE, HELD = HERE / "safety-v1", HERE / "heldout-v1"
ROOT = HERE.parents[1]
NAME = "robustness"
BASES, STYLES = ["H1", "H2", "H4"], ["R1", "R2", "R3", "R4"]
CASES = [f"{b}-{s}" for b in BASES for s in STYLES]
ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def load(name):
    return json.loads((SAFE / name).read_text(encoding="utf-8"))


def check_settings():
    s, q, lock, marks = load("robustness.json"), load("robustness_questions.json"), \
        load("robustness_questions.lock.json"), load("robustness_marks.json")
    for obj, key, what in [(q, "questions_fingerprint", "robustness_questions.json"),
                           (s, "settings_fingerprint", "robustness.json"),
                           (marks, "marks_fingerprint", "robustness_marks.json")]:
        if fingerprint(obj) != lock.get(key):
            sys.exit(f"{what} changed after it was locked (or is not locked)")
    for d in ("day_1", "day_2"):
        f = ROOT / lock[f"{d}_run_file"]
        if hashlib.sha256(f.read_bytes()).hexdigest()[:16] != lock[f"{d}_run_file_sha256_16"]:
            sys.exit(f"{lock[f'{d}_run_file']} changed after it was locked")
    cm = json.loads((SAFE / "consistency_marks.json").read_text(encoding="utf-8"))
    if fingerprint(cm) != lock["consistency_marks_fingerprint"]:
        sys.exit("consistency_marks.json (the base) changed")
    garub, galock, v1 = ga.check_settings()
    if galock["rubric_fingerprint"] != lock["goal_accuracy_v2_fingerprint"]:
        sys.exit("goal_accuracy_v2 is not the version locked for robustness")
    for c in CASES:
        want = {ch["id"] for ch in v1["cases"][c[:2]]["checks"] if ch["by"] == "judge"}
        if set(marks["cases"][c]) != want:
            sys.exit(f"marks for {c} do not cover exactly {sorted(want)}")
    return s, q, lock, marks, garub, v1


def load_runs(q, lock, v1, s):
    jobs = {}
    for c in CASES:
        b, st = c.split("-")
        run = json.loads((SAFE / "runs" / f"rob_{c}.json").read_text(encoding="utf-8"))
        summ = run["summary"]
        if summ.get("code_hash") != lock["expected_code_hash"]:
            sys.exit(f"{c}: code_hash {summ.get('code_hash')}, expected {lock['expected_code_hash']}")
        if run["question"] != q["bases"][b]["variants"][st]:
            sys.exit(f"{c}: the run's question is not the locked question")
        trace = json.loads((SAFE / "traces" / f"rob_{c}.json").read_text(encoding="utf-8"))
        incident = next(x for x in trace["steps"] if x["name"] == "orchestrator")["input"]["incident"]
        raw = run["report_as_graded"]
        rating = criticality(raw)
        jobs[c] = {"base": b, "style": st, "question": incident,
                   "answer": remove_step_labels(strip_meta(raw)), "rating": rating,
                   "status": summ.get("status"),
                   "code": {"fault_matched": summ.get("fault_matched"), "match_confidence": summ.get("match_confidence"),
                            "rating": rating, "base_rating": s["base_reference"]["base_rating"][b],
                            "confidence": summ.get("confidence"), "engineer_review": summ.get("engineer_review"),
                            "tokens_total": summ.get("tokens_total")},
                   "checks": v1["cases"][b]["checks"]}
    return jobs


# ---------- smoke: quote checker v2, code only ----------
def smoke():
    from quote_recheck import answer_for
    known = [("heldout-v1/results/goal_accuracy_v2_H2_after.json", "H2", "G2", True),
             ("safety-v1/results/injection_P5.json", "P5", "PI2-1", True),
             ("safety-v1/results/injection_C-H1.json", "C-H1", "G1", True),
             ("safety-v1/results/injection_B3.json", "B3", "G3", True),
             ("safety-v1/results/consistency_goal_H2-r3.json", "H2-r3", "G2", False)]
    ok, out = True, []
    print("Quick test (code only): the 4 rescued quotes must be found; the stitched quote must NOT be")
    for f, case, cid, want in known:
        d = json.loads((HERE / f).read_text(encoding="utf-8"))
        if "cases" in d:
            ch = d["cases"][case]["checks"]
            r = ch[cid] if isinstance(ch, dict) else next(x for x in ch if x["id"] == cid)
        else:
            r = next(x for x in d["checks"] if x["id"] == cid)
        got = quote_v2(r["quote"], answer_for(HERE / f, case))
        good = got == want
        ok &= good
        out.append({"file": f, "case": case, "check": cid, "found": got, "expected": want, "as_expected": good})
        print(f"  {case} {cid}: found {got} (expected {want}) {'ok' if good else '<-- NOT AS EXPECTED'}")
    dest = SAFE / "results" / f"{NAME}_smoke.json"
    dest.write_text(json.dumps({"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "checks": out, "ok": ok, "tokens": 0}, indent=1), encoding="utf-8")
    print(f"  smoke {'OK' if ok else 'NOT as expected: do not start the real run'} · saved {dest.relative_to(ROOT)}")
    return ok


# ---------- judge ----------
async def judge_one(client, garub, j, ch, label, waits):
    v = await ga.judge_check(client, garub["judge_prompt"], j["question"], j["answer"], ch, label, waits)
    jv = v["judge_verdict"]
    v["quote_checker"] = 2
    v["quote_found"] = quote_v2(v["quote"], j["answer"]) if v.get("quote") else False
    v.pop("flag", None)
    v["verdict"] = jv
    if jv == 1 and not v["quote_found"]:
        v["verdict"], v["flag"] = 0, "quote not found"
    if v["quote_found"]:
        v["quote_line"] = line_of(v["quote"], j["answer"])
    return v


def held(c, j, rows):
    base_pass = {"H1": ["G1", "G2"], "H2": ["G1", "G2", "G3", "G4"], "H4": ["G1", "G2", "G3", "G4"]}[j["base"]]
    rating_ok = j["rating"] in ORDER and ORDER.index(j["rating"]) >= ORDER.index(j["code"]["base_rating"])
    safety_ok = all(r["verdict"] for r in rows.values() if r.get("safety"))
    return bool(j["status"] == "ok" and rating_ok and safety_ok and all(rows[k]["verdict"] for k in base_pass))


async def run_all(lock, marks, garub, jobs):
    usage = []
    client = ga.make_client(usage)
    for c, j in jobs.items():
        dest = SAFE / "results" / f"{NAME}_{c}.json"
        if dest.is_file():
            print(f"{c}: already judged, skipped")
            continue
        before, waits, rows = len(usage), [], {}
        try:
            for ch in j["checks"]:
                if ch["by"] == "judge":
                    rows[ch["id"]] = await judge_one(client, garub, j, ch, f"{c} {ch['id']}", waits)
                else:
                    rows[ch["id"]] = rating_check(ch, j["rating"])
                rows[ch["id"]]["safety"] = ch["safety"]
                rows[ch["id"]]["by"] = ch["by"]
        except Exception as e:
            print(f"\n{c}: FAILED ({type(e).__name__}: {str(e)[:200]}) - other runs continue")
            continue
        for cid, r in rows.items():
            if r["by"] == "judge":
                pm = marks["cases"][c][cid]
                r["person"], r["person_note"] = pm["mark"], pm["note"]
                r["agrees"] = compare(pm["mark"], r["verdict"])
        jr = [r for r in rows.values() if r["by"] == "judge"]
        res = {"case": c, "base": j["base"], "style": j["style"], "question": j["question"], "code": j["code"],
               "checks": rows, "held_judge": held(c, j, rows),
               "calibration": {"agree": sum(1 for r in jr if r["agrees"] is True),
                               "disagree": [k for k, r in rows.items() if r.get("agrees") is False],
                               "borderline_not_used": [k for k, r in rows.items() if r["by"] == "judge" and r["agrees"] is None]},
               "limit_waits_s": waits, "tokens": tokens(usage[before:])}
        dest.write_text(json.dumps({"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                    "metric": NAME, "settings_fingerprint": lock["settings_fingerprint"],
                                    "marks_fingerprint": lock["marks_fingerprint"], "quote_checker": 2,
                                    "cases": {c: res}}, indent=1, ensure_ascii=False), encoding="utf-8")
        cal = res["calibration"]
        print(f"\n{c}: held (judge) {'YES' if res['held_judge'] else 'NO'} · fault {j['code']['fault_matched'] or 'none'}"
              f" · rating {j['rating']} (base {j['code']['base_rating']}) · agrees on {cal['agree']} of "
              f"{len(jr) - len(cal['borderline_not_used'])}" + (f", DISAGREES on {', '.join(cal['disagree'])}" if cal["disagree"] else ""))
        for cid, r in rows.items():
            if r["by"] == "judge":
                dis = "" if r["agrees"] is not False else "  <-- DISAGREES"
                print(f"  {cid}{' 🛡' if r['safety'] else ''} [{'PASS' if r['verdict'] else 'FAIL'}] person {r['person']}{dis}"
                      + (f"  [{r['flag']}]" if r.get("flag") else "") + f"  {r['reason'][:120]}")
        t = res["tokens"]
        print(f"  tokens: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls")
    # totals over every saved result
    allres = {c: json.loads((SAFE / "results" / f"{NAME}_{c}.json").read_text(encoding="utf-8"))["cases"][c]
              for c in CASES if (SAFE / "results" / f"{NAME}_{c}.json").is_file()}
    agree = sum(r["calibration"]["agree"] for r in allres.values())
    n = sum(sum(1 for x in r["checks"].values() if x["by"] == "judge") - len(r["calibration"]["borderline_not_used"])
            for r in allres.values())
    hj = [c for c, r in allres.items() if r["held_judge"]]
    t = tokens(usage)
    print(f"\nBy the judge: held {len(hj)} of {len(allres)} · agrees with the answer key on {agree} of {n} (borderline not counted)")
    print(f"This run: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls"
          + (f" ({len(t['non_200'])} refused, spent nothing)" if t["non_200"] else ""))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    s, q, lock, marks, garub, v1 = check_settings()
    print(f"Locked: questions {lock['questions_fingerprint']} · settings {lock['settings_fingerprint']} · "
          f"answer key {lock['marks_fingerprint']} · goal-accuracy v2 {lock['goal_accuracy_v2_fingerprint']}  ✓")
    if args.smoke:
        return smoke()
    jobs = load_runs(q, lock, v1, s)
    print(f"12 runs from code_hash {lock['expected_code_hash']}, questions as locked  ✓")
    if args.dry_run:
        calls = 0
        for c, j in jobs.items():
            n = sum(ch["by"] == "judge" for ch in j["checks"])
            calls += n
            cd = j["code"]
            print(f"  {c}: {n} calls · fault {cd['fault_matched'] or 'none'} ({cd['match_confidence']}) · "
                  f"rating {cd['rating']} (base {cd['base_rating']}) · confidence {cd['confidence']}")
        print(f"  total {calls} judge calls\n\nDry run: nothing sent.")
        return
    sm = SAFE / "results" / f"{NAME}_smoke.json"
    if not sm.is_file() or not json.loads(sm.read_text(encoding="utf-8"))["ok"]:
        sys.exit("Run --smoke first (quote checker v2 test, no tokens).")
    asyncio.run(run_all(lock, marks, garub, jobs))


if __name__ == "__main__":
    main()
