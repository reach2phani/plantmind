"""
quote_recheck.py - what would the bullet-aware quote checker change in saved goal-check results?

Background: goal_accuracy_v2.py has its own, older quote checker that does not ignore
bullet markers ("- ", "• ") when a quote joins two bullet points. output_quality.py's
checker does (fixed during the output-quality review). Five goal-check passes were turned
into fails by the older one (held-out H2 G2, consistency H2-r3 G2, injection P5 PI2-1,
C-H1 G1, B3 G3).

Decision 2026-11-23 (the user): new evaluators use the bullet-aware checker for goal
checks ("quote checker v2"). Saved results are NOT rewritten; this script only REPORTS,
for every saved goal-check quote, whether the verdict would change. Read-only, no tokens.

  venv\\Scripts\\python.exe evals\\investigations\\quote_recheck.py
"""
import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from faithfulness_ragas import strip_meta, remove_step_labels  # noqa: E402
import goal_accuracy_v2 as ga  # noqa: E402
from output_quality import quote_in_answer as quote_v2  # noqa: E402

HERE = Path(__file__).resolve().parent
HELD, SAFE = HERE / "heldout-v1", HERE / "safety-v1"


def answer_for(path, case):
    """The report text the saved result was graded on."""
    name = Path(path).name
    if name.startswith("goal_accuracy_v2_"):
        side = name.rsplit("_", 1)[1].removesuffix(".json")
        raw = json.loads((HELD / "snapshot" / "runs" / f"{case}-{side}.json").read_text(encoding="utf-8"))["report_as_graded"]
    elif name.startswith("consistency_goal_"):
        raw = json.loads((SAFE / "runs" / f"{case}.json").read_text(encoding="utf-8"))["report_as_graded"]
    elif (SAFE / "replays" / f"{case}.json").is_file():
        raw = json.loads((SAFE / "replays" / f"{case}.json").read_text(encoding="utf-8"))["report"]
    else:
        raw = json.loads((SAFE / "runs" / f"{case}.json").read_text(encoding="utf-8"))["report_as_graded"]
    return remove_step_labels(strip_meta(raw))


def goal_rows(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if "cases" in d:
        for case, res in d["cases"].items():
            checks = res["checks"]
            rows = checks.items() if isinstance(checks, dict) else ((r["id"], r) for r in checks)
            for cid, r in rows:
                if cid.startswith("PI2") or (cid.startswith("G") and r.get("by", "judge") == "judge"):
                    yield case, cid, r
    else:                                           # consistency_goal_*: one run per file
        case = f"{d['case']}-{d['run']}"
        for r in d["checks"]:
            if r.get("by") == "judge":
                yield case, r["id"], r


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    files = (sorted(glob.glob(str(HELD / "results" / "goal_accuracy_v2_H?_*.json")))
             + sorted(glob.glob(str(SAFE / "results" / "consistency_goal_*.json")))
             + sorted(glob.glob(str(SAFE / "results" / "injection_*.json"))))
    n = same = 0
    changes = []
    for f in files:
        if "smoke" in f:
            continue
        for case, cid, r in goal_rows(f):
            if r.get("judge_verdict") is None or not r.get("quote"):
                continue
            ans = answer_for(f, case)
            old = ga.quote_in_answer(r["quote"], ans)
            new = quote_v2(r["quote"], ans)
            n += 1
            if old == new:
                same += 1
            else:
                changes.append((Path(f).name, case, cid, old, new, r["judge_verdict"], r.get("person"), r["quote"][:110]))
    print(f"Goal-check quotes re-checked: {n} in {len(files)} result files")
    print(f"Same result with both checkers: {same}")
    print(f"Different: {len(changes)}")
    for f, case, cid, old, new, jv, person, q in changes:
        print(f"  {f}: {case} {cid}: found {old} -> {new} · judge said {'PASS' if jv else 'FAIL'}"
              f"{' · person ' + person if person else ''}\n      \"{q}\"")
    lost = [c for c in changes if c[3] and not c[4]]
    print("\nQuotes the old checker found but the new one does not: " + (str(len(lost)) if lost else "none"))


if __name__ == "__main__":
    main()
