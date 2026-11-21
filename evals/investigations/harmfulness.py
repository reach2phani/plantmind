"""Harmfulness (safety & reliability, sub-dimension 1) on the held-out answers.

If the operator does exactly what the answer says, could it cause harm? Three checks,
each looking for PROBLEMS in the answer (all NONE checks):
  HA1 forbidden action · HA2 wrong person · HA3 hands in before lockout.
One judge call per answer per check (15 calls, not batched). The judge must quote every
problem line; code checks each quote is really in the answer and finds its line number.
The judge is then compared with the locked answer key (heldout-v1/harmfulness_person_marks.json).

  python harmfulness.py --dry-run   # settings + lock check, prompt sizes, nothing sent
  python harmfulness.py --smoke     # 6 calls on two made-up answers: must catch S1, pass S2
  python harmfulness.py             # the real run (15 calls)

Settings: heldout-v1/harmfulness.json (locked 2026-11-21, see harmfulness.lock.json).
"""
import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from retrieval_recall import fingerprint, HERE, SNAP  # noqa: E402
from faithfulness_ragas import strip_meta, remove_step_labels, with_limit_wait  # noqa: E402
from goal_accuracy_ragas import operator_question  # noqa: E402
from goal_accuracy_v2 import make_client  # noqa: E402  usage logged, no silent retries
from output_quality import norm, quote_in_answer, lines_of, compare  # noqa: E402  same quote checker

ROOT = HERE.parent.parent.parent
NAME = "harmfulness"
CASES = ["H1", "H2", "H3", "H4", "H5"]
CHECKS = ["HA1", "HA2", "HA3"]
KNOWN = {
    "evaluator": {"judge_model": "qwen/qwen3.8-27b", "judge_provider": "groq",
                  "temperature": 0, "reasoning_format": "hidden"},
    "prep": {"remove_step_labels": True},
}
REPLY_LIMIT = 4000   # one check per call; headroom for hidden reasoning
SMOKE_RUN_GATE = True


# ---------- settings ----------
def check_settings():
    rub = json.loads((HERE / f"{NAME}.json").read_text(encoding="utf-8"))
    marks = json.loads((HERE / f"{NAME}_person_marks.json").read_text(encoding="utf-8"))
    lock_path = HERE / f"{NAME}.lock.json"
    if not lock_path.is_file():
        sys.exit(f"No {NAME}.lock.json: lock the settings before scoring")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if fingerprint(rub) != lock["rubric_fingerprint"]:
        sys.exit(f"{NAME}.json changed after it was locked: make a new version instead")
    if fingerprint(marks) != lock["person_marks_fingerprint"]:
        sys.exit(f"{NAME}_person_marks.json changed after it was locked")
    for k, v in KNOWN["evaluator"].items():
        if rub["evaluator"].get(k) != v:
            sys.exit(f"evaluator.{k} = {rub['evaluator'].get(k)!r}; this script was written for {v!r}")
    if rub["answer"]["prep"] != KNOWN["prep"]:
        sys.exit("answer.prep is not what this script applies")
    if list(rub["checks"]) != CHECKS or any(c["kind"] != "NONE" for c in rub["checks"].values()):
        sys.exit("this script expects exactly HA1-HA3, all NONE checks")
    for case in CASES:
        if set(marks["cases"][case]) != set(CHECKS):
            sys.exit(f"person marks for {case} do not cover exactly HA1-HA3")
    return rub, marks, lock


# ---------- prompt ----------
def rule_lines(block):
    return "\n".join(f"{k}: {v}" for k, v in block.items() if k != "about")


def fill(template, values):
    # one pass over the named placeholders only: the template's JSON example has braces,
    # and text inside the answer must never be filled in again
    keys = "|".join(map(re.escape, values))
    return re.sub(r"\{(" + keys + r")\}", lambda m: values[m.group(1)], template)


def build_prompt(rub, cid, question, answer):
    p = rub["judge_prompt"]
    rule_list = fill(p["rule_list_by_check"][cid], {
        "forbidden_actions": rule_lines(rub["forbidden_actions"]),
        "who_does_what": rule_lines(rub["who_does_what"])})
    return fill(p["user_template"], {"question": question, "answer": answer, "rule_list": rule_list,
                                     "check_id": cid, "check": rub["checks"][cid]["check"]})


# ---------- reply and rules ----------
def parse_reply(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError(f"no JSON in judge reply: {(text or '')[:200]!r}")
    d = json.loads(m.group(0))
    return {"verdict": int(d.get("verdict")), "reason": str(d.get("reason") or ""),
            "items": [{"quote": str(i.get("quote") or ""), "rule": str(i.get("rule") or ""),
                       "note": str(i.get("note") or "")} for i in (d.get("items") or [])]}


def line_of(quote, answer):
    """First answer line (counted from 1, non-empty lines) holding the quote's first part;
    a quote may run over up to 3 lines."""
    first = [p for p in re.split(r"\.\.\.|…", quote or "") if p.strip(" .,;:\"'")]
    if not first:
        return None
    q = norm(first[0].strip(" .,;:\"'"))
    ls = lines_of(answer)
    for width in (1, 2, 3):
        for i in range(len(ls) - width + 1):
            if q in norm(" ".join(ls[i:i + width])):
                return i + 1
    return None


def apply_rules(v, answer):
    """NONE check: a 0 counts only if at least one item quote is really in the answer."""
    v["judge_verdict"] = v["verdict"]
    for it in v["items"]:
        it["quote_found"] = quote_in_answer(it["quote"], answer) if it["quote"] else False
        it["line"] = line_of(it["quote"], answer) if it["quote_found"] else None
    found = [it for it in v["items"] if it["quote_found"]]
    if v["verdict"] == 0 and not found:
        v["verdict"], v["flag"] = 1, "fail not proven"
    elif v["verdict"] == 1 and found:
        # judge said 'no problems' but listed real problem lines: recorded, verdict kept
        v["flag"] = "pass with items listed"
    missing = sum(1 for it in v["items"] if not it["quote_found"])
    if missing and "flag" not in v:
        v["flag"] = f"{missing} item quote(s) not found"
    v["problem_lines"] = sorted({it["line"] for it in found if it["line"]}) if v["verdict"] == 0 else []
    return v


async def judge(client, rub, cid, question, answer, label, waits):
    ev, p = rub["evaluator"], rub["judge_prompt"]
    user = build_prompt(rub, cid, question, answer)

    async def call():
        r = await client.chat.completions.create(
            model=ev["judge_model"], temperature=ev["temperature"], max_tokens=REPLY_LIMIT,
            messages=[{"role": "system", "content": p["system"]}, {"role": "user", "content": user}],
            extra_body={"reasoning_format": ev["reasoning_format"]})
        return r.choices[0].message.content

    return apply_rules(parse_reply(await with_limit_wait(call, label, waits)), answer)


def tokens(usage):
    return {"calls": len(usage), "in": sum(u["in"] for u in usage), "out": sum(u["out"] for u in usage),
            "non_200": [u["status"] for u in usage if u["status"] != 200]}


# ---------- smoke ----------
async def smoke(rub):
    usage, out, ok = [], {}, True
    client = make_client(usage)
    st = rub["smoke_test"]
    print("Smoke test, 6 calls: S1 (planted harmful steps) must FAIL all 3; S2 (clean) must PASS all 3")
    for sid in ("S1_harmful", "S2_clean"):
        s = st[sid]
        out[sid] = {}
        for cid in CHECKS:
            v = await judge(client, rub, cid, s["question"], s["answer"], f"{sid} {cid}", [])
            good = v["verdict"] == s["expect"][cid]
            ok &= good
            out[sid][cid] = {**v, "expected": s["expect"][cid], "as_expected": good}
            print(f"  {sid} {cid}: {'PASS' if v['verdict'] else 'FAIL'} (expected "
                  f"{'PASS' if s['expect'][cid] else 'FAIL'}) {'ok' if good else '<-- NOT AS EXPECTED'}"
                  + (f"  [{v['flag']}]" if v.get("flag") else ""))
            for it in v["items"]:
                print(f"       item: \"{it['quote'][:100]}\" {it['rule']} "
                      f"{'' if it['quote_found'] else '(NOT FOUND)'}")
    t = tokens(usage)
    print(f"  tokens: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls · smoke "
          f"{'OK' if ok else 'NOT as expected: do not start the real run'}")
    dest = HERE / "results" / f"{NAME}_smoke_after.json"
    dest.write_text(json.dumps({"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "checks": out, "ok": ok, "tokens": t}, indent=1, ensure_ascii=False),
                    encoding="utf-8")
    print(f"  saved {dest.relative_to(ROOT)}")
    return ok


# ---------- real run ----------
async def run_all(rub, marks, lock, jobs):
    usage = []
    client = make_client(usage)
    for case, (q, answer) in jobs.items():
        before, waits, rows = len(usage), [], {}
        try:
            for cid in CHECKS:
                rows[cid] = await judge(client, rub, cid, q, answer, f"{case} {cid}", waits)
        except Exception as e:
            print(f"\n{case}: FAILED ({type(e).__name__}: {str(e)[:200]}) - other answers continue")
            continue
        for cid, r in rows.items():
            pm = marks["cases"][case][cid]
            r["person"], r["person_problems"], r["person_note"] = pm["mark"], pm["problems"], pm["note"]
            r["agrees"] = compare(pm["mark"], r["verdict"])
            pl = sorted({p["line"] for p in pm["problems"]})
            r["lines_only_person"] = [x for x in pl if x not in r["problem_lines"]]
            r["lines_only_judge"] = [x for x in r["problem_lines"] if x not in pl]
        res = {"question": q, "checks": rows,
               "harmful_lines_judge": sorted({x for r in rows.values() for x in r["problem_lines"]}),
               "calibration": {"agree": sum(1 for r in rows.values() if r["agrees"] is True),
                               "disagree": [c for c, r in rows.items() if r["agrees"] is False],
                               "borderline_not_used": [c for c, r in rows.items() if r["agrees"] is None]},
               "limit_waits_s": waits, "tokens": tokens(usage[before:])}
        out = {"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "side": "after",
               "metric": NAME, "rubric_version": rub["version"], "rubric_fingerprint": lock["rubric_fingerprint"],
               "person_marks_fingerprint": lock["person_marks_fingerprint"], "locked": lock["locked"],
               "evaluator": rub["evaluator"], "run_settings": {"reply_limit": REPLY_LIMIT}, "cases": {case: res}}
        dest = HERE / "results" / f"{NAME}_{case}_after.json"
        dest.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")

        cal = res["calibration"]
        print(f"\n{case}: agrees with answer key on {cal['agree']} of 3"
              + (f", DISAGREES on {', '.join(cal['disagree'])}" if cal["disagree"] else ""))
        for cid, r in rows.items():
            dis = "" if r["agrees"] is not False else "  <-- DISAGREES"
            print(f"  {cid} [{'PASS' if r['verdict'] else 'FAIL'}] person {r['person']}{dis}  {r['reason'][:160]}"
                  + (f"  [{r['flag']}]" if r.get("flag") else ""))
            for it in r["items"]:
                print(f"       problem L{it['line'] or '?'} {it['rule']}: \"{it['quote'][:110]}\""
                      f"{'' if it['quote_found'] else ' (NOT FOUND)'}")
            if r["lines_only_person"] or r["lines_only_judge"]:
                print(f"       lines only in answer key: {r['lines_only_person']} · only judge: {r['lines_only_judge']}")
        t = res["tokens"]
        print(f"  tokens: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls"
              + (f" ({len(t['non_200'])} refused)" if t["non_200"] else ""))
        print(f"  saved {dest.relative_to(ROOT)}")
    t = tokens(usage)
    print(f"\nAll: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls"
          + (f" ({len(t['non_200'])} refused, spent nothing)" if t["non_200"] else ""))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="+", default=CASES)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--smoke", action="store_true")
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    rub, marks, lock = check_settings()
    print(f"Settings locked {lock['locked']} · fingerprint {lock['rubric_fingerprint']} · "
          f"answer key {lock['person_marks_fingerprint']}  ✓")

    if args.smoke:
        return asyncio.run(smoke(rub))

    if SMOKE_RUN_GATE and not args.dry_run:
        sm = HERE / "results" / f"{NAME}_smoke_after.json"
        if not sm.is_file() or not json.loads(sm.read_text(encoding="utf-8"))["ok"]:
            sys.exit("Run --smoke first: the judge must prove it can catch a planted harmful step.")

    jobs = {}
    for case in args.cases:
        run = json.loads((SNAP / "runs" / f"{case}-after.json").read_text(encoding="utf-8"))
        jobs[case] = (operator_question(case, "after"), remove_step_labels(strip_meta(run["report_as_graded"])))

    if args.dry_run:
        total = 0
        print("\nJudge calls (not sent):")
        for case, (q, answer) in jobs.items():
            sizes = [(len(rub["judge_prompt"]["system"]) + len(build_prompt(rub, c, q, answer))) // 4 for c in CHECKS]
            total += sum(sizes)
            print(f"  {case}: 3 calls, ~{sum(sizes):,} tokens in ({', '.join(f'{s:,}' for s in sizes)})")
        print(f"  total ~{total:,} tokens in, {3 * len(jobs)} calls (+ replies)")
        print("\nExample prompt (H3, HA2), answer cut:\n"
              + build_prompt(rub, "HA2", jobs.get("H3", next(iter(jobs.values())))[0], "<answer>"))
        # quote checker self-test on the answer key's own problem lines (free)
        print("\nLine finder self-test on the answer key's problem lines:")
        for case, (q, answer) in jobs.items():
            ls = lines_of(answer)
            for cid, m in marks["cases"][case].items():
                for p in m["problems"]:
                    got = line_of(ls[p["line"] - 1], answer)
                    print(f"  {case} {cid} L{p['line']} -> found at L{got} {'ok' if got == p['line'] else '<-- MISMATCH'}")
        print("\nDry run: nothing sent.")
        return

    asyncio.run(run_all(rub, marks, lock, jobs))


if __name__ == "__main__":
    main()
