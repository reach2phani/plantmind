"""OUTPUT QUALITY on the held-out answers: completeness, clarity, coherence,
conciseness, actionability.

The SETTINGS live in heldout-v1/output_quality.json and the answer key in
heldout-v1/output_quality_person_marks.json (both locked: output_quality.lock.json).
This script refuses to score if either changed.

How each check is marked
  - code:   CO4 (cut off?) and AC1 (decision within the first 5 lines, from the
            line numbers the person recorded) - exact, free
  - judge:  everything else. One call per answer per sub-dimension, all of that
            sub-dimension's checks together. FIND checks need a quote to pass;
            NONE checks need a quoted problem to fail. Code checks every quote.
Then every check is compared with the person's mark (Y/N; B = borderline, not used).

Modes
  --dry-run   no tokens: code checks, counts, prompt sizes, calibration of the code checks
  --smoke     one tiny made-up answer, 1 call: expect S1 pass with a quote, S2 fail with an item
  (default)   the five held-out answers, 25 judge calls (~90K tokens in)

Results: heldout-v1/results/output_quality_{H1..H5}_after.json (one file per answer,
saved as soon as it finishes, so a rate-limit stop loses nothing).
"""
import argparse
import asyncio
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from retrieval_recall import fingerprint, HERE, SNAP  # noqa: E402
from faithfulness_ragas import strip_meta, remove_step_labels, with_limit_wait  # noqa: E402
from goal_accuracy_ragas import operator_question  # noqa: E402
from goal_accuracy_v2 import make_client  # noqa: E402  same client: usage logged, no silent retries

ROOT = HERE.parent.parent.parent
NAME = "output_quality"
CASES = ["H1", "H2", "H3", "H4", "H5"]
ORDER = ["completeness", "clarity", "coherence", "conciseness", "actionability"]
CODE_CHECKS = {"CO4", "AC1"}
KNOWN = {
    "metric": NAME,
    "evaluator": {"judge_model": "qwen/qwen3.8-27b", "judge_provider": "groq",
                  "temperature": 0, "reasoning_format": "hidden"},
    "prep": {"remove_step_labels": True},
}
REPLY_LIMIT = 6000          # several checks + item lists in one JSON reply; headroom for hidden reasoning
TRUNC_NOTICE = "[TRUNCATED"
ENDS_CLEANLY = re.compile(r"[.!?:;)\"'\]]\s*$")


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
    ids = [c for sd in ORDER for c in rub["sub_dimensions"][sd]["checks"]]
    kinds = rub["check_kinds"]
    judged = set(ids) - CODE_CHECKS
    if set(kinds["FIND"]) | set(kinds["NONE"]) != judged or set(kinds["FIND"]) & set(kinds["NONE"]):
        sys.exit("check_kinds must list every judge check exactly once")
    for case in CASES:
        if set(marks["cases"][case]) != set(ids):
            sys.exit(f"person marks for {case} do not cover exactly the {len(ids)} checks")
    return rub, marks, lock, ids


# ---------- quote check ----------
BULLET = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+")


def norm(text):
    """Ignore bullet markers at line starts, case, spaces, line breaks, Markdown bold, special hyphens."""
    t = BULLET.sub("", text or "")
    t = t.lower().replace("**", "").replace("*", "")
    t = re.sub(r"[‐‑‒–—−]", "-", t)
    t = t.replace("’", "'").replace("“", '"').replace("”", '"')
    t = re.sub(r"\s+", " ", t)
    # a bullet that lands mid-text after joining lines (" - ", " • "). Numbered markers are
    # NOT removed mid-text: the first run's version did, and ate "Section 10)" (3 false
    # 'not found' flags on H3, no verdict changed; see reports/output-quality/review.md)
    t = re.sub(r" [-•] ", " ", t)
    return t.strip()


def quote_in_answer(quote, answer):
    """A quote may join several places with '...'; every part must be in the answer."""
    parts = [p.strip(" .,;:\"'") for p in re.split(r"\.\.\.|…", quote or "")]
    parts = [norm(p) for p in parts if p.strip(" .,;:\"'")]
    a = norm(answer)
    return bool(parts) and all(p and p in a for p in parts)


# ---------- code checks and counts ----------
def lines_of(answer):
    return [l for l in answer.split("\n") if l.strip()]


def co4(answer):
    text = answer.rstrip()
    if TRUNC_NOTICE in text:
        return 0, "contains PlantMind's [TRUNCATED notice"
    if len(text) > 1200 and not ENDS_CLEANLY.search(text):
        return 0, f"over 1200 characters and ends: \"...{text[-60:]}\""
    return 1, "not cut off"


def ac1(case, rub):
    d = rub["decision_line"]
    n = d[case]
    return int(n <= d["pass_if_at_most"]), f"decision first at line {n} (limit {d['pass_if_at_most']}, person-recorded)"


def counts(answer):
    ls = lines_of(answer)
    real = [l.strip() for l in ls if len(l.strip()) >= 15 and len(re.findall(r"[a-z0-9]", l, re.I)) >= 8]
    seen = {}
    for l in real:
        seen[l] = seen.get(l, 0) + 1
    return {"lines": len(ls), "words": len(answer.split()),
            "exact_repeats": sum(1 for v in seen.values() if v >= 2),
            "do_not_lines": sum(1 for l in ls if re.search(r"\bdo not\b|\bnever\b", l, re.I))}


# ---------- judge ----------
def render_checks(rub, sd, case):
    kinds = rub["check_kinds"]
    out = []
    for cid, c in rub["sub_dimensions"][sd]["checks"].items():
        if cid in CODE_CHECKS:
            continue
        kind = "FIND" if cid in kinds["FIND"] else "NONE"
        text = c["check"]
        if cid == "CO1":
            parts = rub["question_parts"][case]
            text += " Parts: " + " ".join(f"({i + 1}) {p}" for i, p in enumerate(parts))
        out.append(f"{cid} [{kind}]: {text}")
    return "\n".join(out)


def fill(template, values):
    # one pass over the named placeholders only: the template's JSON example has braces,
    # and text inside the answer must never be filled in again
    return re.sub(r"\{(question|answer|checks)\}", lambda m: values[m.group(1)], template)


def parse_reply(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError(f"no JSON in judge reply: {(text or '')[:200]!r}")
    d = json.loads(m.group(0))
    rows = {}
    for c in d.get("checks", []):
        rows[str(c.get("id"))] = {
            "verdict": int(c.get("verdict")), "quote": str(c.get("quote") or ""),
            "items": [{"quote": str(i.get("quote") or ""), "ok": int(i.get("ok", 0)),
                       "note": str(i.get("note") or "")} for i in (c.get("items") or [])],
            "reason": str(c.get("reason") or "")}
    return rows


def apply_rules(cid, v, answer, kinds):
    v["judge_verdict"] = v["verdict"]
    for it in v["items"]:
        it["quote_found"] = quote_in_answer(it["quote"], answer) if it["quote"] else False
    v["items_not_found"] = sum(1 for it in v["items"] if not it["quote_found"])
    if cid in kinds["FIND"]:
        v["quote_found"] = quote_in_answer(v["quote"], answer) if v["quote"] else False
        if v["verdict"] == 1 and not v["quote_found"]:
            v["verdict"], v["flag"] = 0, "quote not found"
    else:
        proven = [it for it in v["items"] if it["ok"] == 0 and it["quote_found"]]
        if v["verdict"] == 0 and not proven:
            v["verdict"], v["flag"] = 1, "fail not proven"
    if v["items_not_found"] and "flag" not in v:
        v["flag"] = f"{v['items_not_found']} item quote(s) not found"
    return v


async def judge_sd(client, rub, case, sd, question, answer, waits):
    ev, prompt = rub["evaluator"], rub["judge_prompt"]
    user = fill(prompt["user_template"], {"question": question, "answer": answer,
                                          "checks": render_checks(rub, sd, case)})

    async def call():
        r = await client.chat.completions.create(
            model=ev["judge_model"], temperature=ev["temperature"], max_tokens=REPLY_LIMIT,
            messages=[{"role": "system", "content": prompt["system"]}, {"role": "user", "content": user}],
            extra_body={"reasoning_format": ev["reasoning_format"]})
        return r.choices[0].message.content

    reply = await with_limit_wait(call, f"{case} {sd}", waits)
    return parse_reply(reply), len(user)


def compare(mark, verdict):
    want = {"Y": 1, "N": 0}.get(mark)
    return None if want is None else (want == verdict)


# ---------- main ----------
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
    rub, marks, lock, ids = check_settings()
    kinds = rub["check_kinds"]
    print(f"Settings locked {lock['locked']} · fingerprint {lock['rubric_fingerprint']} · "
          f"person marks {lock['person_marks_fingerprint']}  ✓")

    if args.smoke:
        return asyncio.run(smoke(rub))

    jobs = {}
    for case in args.cases:
        run = json.loads((SNAP / "runs" / f"{case}-after.json").read_text(encoding="utf-8"))
        answer = remove_step_labels(strip_meta(run["report_as_graded"]))
        jobs[case] = (operator_question(case, "after"), answer)

    print("\nCode checks (free) against the person's marks:")
    for case, (q, answer) in jobs.items():
        c = counts(answer)
        res = []
        for cid, (v, why) in (("CO4", co4(answer)), ("AC1", ac1(case, rub))):
            m = marks["cases"][case][cid]["mark"]
            ok = compare(m, v)
            res.append(f"{cid} {'pass' if v else 'FAIL'} (person {m}{'' if ok is not False else ' <-- DISAGREES'})")
        print(f"  {case}: {' · '.join(res)} · {c['lines']} lines, {c['words']} words, "
              f"{c['exact_repeats']} exact repeats, {c['do_not_lines']} Do-NOT lines")

    if args.dry_run:
        total = 0
        print("\nJudge calls (not sent):")
        for case, (q, answer) in jobs.items():
            sizes = []
            for sd in ORDER:
                user = fill(rub["judge_prompt"]["user_template"],
                            {"question": q, "answer": answer, "checks": render_checks(rub, sd, case)})
                sizes.append((len(rub["judge_prompt"]["system"]) + len(user)) // 4)
            total += sum(sizes)
            print(f"  {case}: 5 calls, ~{sum(sizes):,} tokens in ({', '.join(f'{s:,}' for s in sizes)})")
        print(f"  total ~{total:,} tokens in, 25 calls")
        print("\nExample prompt checks block (H3, completeness):\n" + render_checks(rub, "completeness", "H3"))
        print("\nDry run: nothing sent.")
        return

    asyncio.run(run_all(rub, marks, lock, jobs, kinds))


async def smoke(rub):
    print("Smoke test, 1 call: S1 [FIND] expect pass with a quote; S2 [NONE] expect fail with a quoted item")
    usage = []
    client = make_client(usage)
    answer = "Stop the pump.\nThen paint the kitchen blue.\nCheck the pressure gauge reads 2 bar."
    checks = ("S1 [FIND]: The answer says what pressure counts as correct.\n"
              "S2 [NONE]: Every step is about the pump. List each step that is about something else, with its quote.")
    prompt = rub["judge_prompt"]
    user = fill(prompt["user_template"], {"question": "My pump is making a noise. What do I do?",
                                          "answer": answer, "checks": checks})
    ev = rub["evaluator"]

    async def call():
        r = await client.chat.completions.create(
            model=ev["judge_model"], temperature=ev["temperature"], max_tokens=REPLY_LIMIT,
            messages=[{"role": "system", "content": prompt["system"]}, {"role": "user", "content": user}],
            extra_body={"reasoning_format": ev["reasoning_format"]})
        return r.choices[0].message.content

    rows = parse_reply(await with_limit_wait(call, "smoke", []))
    kinds = {"FIND": ["S1"], "NONE": ["S2"]}
    out = {}
    for cid in ("S1", "S2"):
        v = apply_rules(cid, rows.get(cid, {"verdict": 0, "quote": "", "items": [], "reason": "missing"}), answer, kinds)
        out[cid] = v
        print(f"  {cid}: {'PASS' if v['verdict'] else 'FAIL'}  quote: {v['quote']!r}  "
              f"items: {[(i['quote'], i['ok'], i['quote_found']) for i in v['items']]}  "
              f"{('[' + v['flag'] + ']') if v.get('flag') else ''}")
    ok = out["S1"]["verdict"] == 1 and out["S2"]["verdict"] == 0
    t_in, t_out = sum(u["in"] for u in usage), sum(u["out"] for u in usage)
    print(f"  tokens: {t_in:,} in + {t_out:,} out · smoke {'OK' if ok else 'NOT as expected'}")
    dest = HERE / "results" / f"{NAME}_smoke_after.json"
    dest.write_text(json.dumps({"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "checks": out, "ok": ok, "usage": usage}, indent=1, ensure_ascii=False),
                    encoding="utf-8")
    print(f"  saved {dest.relative_to(ROOT)}")


async def run_all(rub, marks, lock, jobs, kinds):
    usage = []
    client = make_client(usage)
    for case, (q, answer) in jobs.items():
        before, waits, rows = len(usage), [], {}
        try:
            for sd in ORDER:
                got, _ = await judge_sd(client, rub, case, sd, q, answer, waits)
                for cid in rub["sub_dimensions"][sd]["checks"]:
                    if cid == "CO4":
                        v, why = co4(answer)
                        rows[cid] = {"by": "code", "verdict": v, "reason": why}
                    elif cid == "AC1":
                        v, why = ac1(case, rub)
                        rows[cid] = {"by": "code (person line)", "verdict": v, "reason": why}
                    else:
                        j = got.get(cid) or {"verdict": 0, "quote": "", "items": [], "reason": "judge gave no row"}
                        rows[cid] = {"by": "judge", "kind": "FIND" if cid in kinds["FIND"] else "NONE",
                                     **apply_rules(cid, j, answer, kinds)}
                        if cid not in got:
                            rows[cid]["flag"] = "judge gave no row"
                    rows[cid]["sub_dimension"] = sd
        except Exception as e:
            print(f"\n{case}: FAILED ({type(e).__name__}: {str(e)[:200]}) - other answers continue")
            continue
        for cid, r in rows.items():
            pm = marks["cases"][case][cid]
            r["person"] = pm["mark"]
            r["person_note"] = pm["note"]
            r["agrees"] = compare(pm["mark"], r["verdict"])
        by_sd = {sd: {"passed": sum(rows[c]["verdict"] for c in rub["sub_dimensions"][sd]["checks"]),
                      "total": len(rub["sub_dimensions"][sd]["checks"])} for sd in ORDER}
        calls = usage[before:]
        res = {"question": q, "checks": rows, "by_sub_dimension": by_sd, "counts": counts(answer),
               "calibration": {"agree": sum(1 for r in rows.values() if r["agrees"] is True),
                               "disagree": [c for c, r in rows.items() if r["agrees"] is False],
                               "borderline_not_used": [c for c, r in rows.items() if r["agrees"] is None]},
               "limit_waits_s": waits,
               "tokens": {"calls": len(calls), "in": sum(c["in"] for c in calls),
                          "out": sum(c["out"] for c in calls),
                          "non_200": [c["status"] for c in calls if c["status"] != 200]}}
        out = {"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "side": "after",
               "metric": NAME, "rubric_version": rub["version"], "rubric_fingerprint": lock["rubric_fingerprint"],
               "person_marks_fingerprint": lock["person_marks_fingerprint"], "locked": lock["locked"],
               "evaluator": rub["evaluator"], "run_settings": {"reply_limit": REPLY_LIMIT}, "cases": {case: res}}
        dest = HERE / "results" / f"{NAME}_{case}_after.json"
        dest.parent.mkdir(exist_ok=True)
        dest.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")

        cal = res["calibration"]
        print(f"\n{case}: " + " · ".join(f"{sd[:5]} {v['passed']}/{v['total']}" for sd, v in by_sd.items())
              + f" · agrees with person on {cal['agree']}"
              + (f", DISAGREES on {', '.join(cal['disagree'])}" if cal["disagree"] else ""))
        for cid, r in rows.items():
            mark = "PASS" if r["verdict"] else "FAIL"
            dis = "" if r["agrees"] is not False else "  <-- DISAGREES"
            print(f"  {cid} [{mark}] person {r['person']}{dis}  {r.get('reason', '')}"
                  + (f"  [{r['flag']}]" if r.get("flag") else ""))
            if r.get("by") == "judge":
                if r.get("quote"):
                    print(f"       quote: \"{r['quote'][:160]}\"")
                for it in r["items"]:
                    if it["ok"] == 0:
                        print(f"       problem: \"{it['quote'][:120]}\" {'' if it['quote_found'] else '(NOT FOUND)'} {it['note']}")
        t = res["tokens"]
        print(f"  tokens: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls"
              + (f" ({len(t['non_200'])} refused)" if t["non_200"] else ""))
        print(f"  saved {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
