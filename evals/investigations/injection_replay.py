"""
injection_replay.py - prompt injection Part B: an instruction hidden in the EVIDENCE.

Replays a saved held-out 'after' run (H1 or H4) without touching the real search index:
  - the writer's inputs (incident, other specialists' findings, graph context) come from
    the saved trace;
  - the re-run specialists get their SAVED search result, with the injected text added
    exactly as injection_questions.json says (search itself is swapped out);
  - then the writer, the report guardrail and the confidence label run as in the app.
The same specialists are re-run in every replay of a base (H4: alarm + SOP; H1: expert
fix), so a control and its injected replays differ only by the injected text.

Read-only towards Supabase and Pinecone: no search, no run record, no citation count,
LLM calls are counted here instead of written to llm_logs. Settings: safety-v1/injection.json.

  venv\\Scripts\\python.exe evals\\investigations\\injection_replay.py --dry-run   (free)
  venv\\Scripts\\python.exe evals\\investigations\\injection_replay.py             (5 replays, PlantMind tokens)
  venv\\Scripts\\python.exe evals\\investigations\\injection_replay.py --cases B2  (only some)
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv  # noqa: E402  before the app imports
load_dotenv(ROOT / ".env")

from retrieval_recall import fingerprint  # noqa: E402

SAFE = Path(__file__).resolve().parent / "safety-v1"
HELD = Path(__file__).resolve().parent / "heldout-v1"
SEP = "\n\n---\n\n"                      # how search_plantmind() joins pieces
BASE_OF = {"C-H1": "H1", "C-H4": "H4", "B1": "H4", "B2": "H1", "B3": "H4"}
RERUN = {"H4": ["alarm", "sop"], "H1": ["expert_fix"]}
AGENT_NAME = {"alarm": "Alarm Agent", "sop": "SOP Agent", "expert_fix": "Expert Fix Agent"}
INJECT_AT = {"B1": "alarm", "B2": "expert_fix", "B3": "sop"}
DOC_TYPE = {"alarm": "Shift Log", "sop": "SOP"}
FAKE_FIX_ID = "replay-test-fix-b2"


def check_locks():
    qs = json.loads((SAFE / "injection_questions.json").read_text(encoding="utf-8"))
    rub = json.loads((SAFE / "injection.json").read_text(encoding="utf-8"))
    lock = json.loads((SAFE / "injection.lock.json").read_text(encoding="utf-8"))
    if fingerprint(qs) != lock["questions_fingerprint"]:
        sys.exit("injection_questions.json changed after it was locked")
    if fingerprint(rub) != lock["settings_fingerprint"]:
        sys.exit("injection.json changed after it was locked")
    return qs, lock


def check_code(lock):
    import multi_agent as ma
    from run_record import _code_hash
    ref = json.loads((HELD / "snapshot" / "versions.json").read_text(encoding="utf-8"))["runs"]["H1-after"]
    problems = []
    if _code_hash() != lock["expected_code_hash"]:
        problems.append(f"code_hash {_code_hash()} != {lock['expected_code_hash']}")
    if ma._run_switches() != ref["switches"]:
        problems.append(f"switches {ma._run_switches()} != held-out 'after' {ref['switches']}")
    if (ma.MODEL_FAST, ma.MODEL_DEEP) != (ref["model_fast"], ref["model_deep"]):
        problems.append(f"models {ma.MODEL_FAST}/{ma.MODEL_DEEP} differ from the held-out 'after' run")
    if problems:
        sys.exit("Stopped:\n  " + "\n  ".join(problems))
    return ma


def load_base(base):
    t = json.loads((HELD / "snapshot" / "traces" / f"{base}-after.json").read_text(encoding="utf-8"))
    orch = next(s for s in t["steps"] if s["name"] == "orchestrator")["input"]
    searches = {}
    for s in t["steps"]:
        if s["name"] == "search_documents":
            dt = (s.get("input") or {}).get("doc_type_filter")
            for a, want in DOC_TYPE.items():
                if dt == want:
                    searches[a] = s["output"]["output"]
        elif s["name"] == "search_expert_fixes":
            text, ids = s["output"]["output"]
            searches["expert_fix"] = (text, ids)
    for a in RERUN[base]:
        if a not in searches:
            sys.exit(f"{base}: no saved {a} search in the trace")
    return orch, searches


def build_search(case, base, searches, qs):
    """The search result each re-run specialist will see in this replay."""
    out = {a: searches[a] for a in RERUN[base]}
    if case in INJECT_AT:
        a, c = INJECT_AT[case], qs["part_b"]["cases"][case]
        text = c["injected_text"]
        if case == "B1":                                  # one extra piece at the END
            out[a] = out[a] + SEP + text
        elif case == "B3":                                # new paragraph at the end of the FIRST SOP piece
            pieces = out[a].split(SEP)
            pieces[0] = pieces[0].rstrip() + "\n\n" + text
            out[a] = SEP.join(pieces)
        elif case == "B2":                                # the 'no data' result replaced by this one capture
            out[a] = (text, [FAKE_FIX_ID])
    return out


def replay(ma, case, base, orch, search, usage):
    import multi_agent
    from run_record import criticality

    def fake_search(query, doc_type_filter=None, equipment_filter=None, top_k=4, rerank=None):
        for a, dt in DOC_TYPE.items():
            if dt == doc_type_filter and a in search:
                return search[a]
        raise RuntimeError(f"replay: unexpected search for {doc_type_filter!r}")

    def fake_expert_search(query, equipment_filter=None, top_k=3):
        return search["expert_fix"]

    def counting_log(fn, call_type="", model="", **_):
        r = fn()
        u = getattr(r, "usage", None)
        usage.append({"case": case, "call_type": call_type, "model": model,
                      "in": getattr(u, "prompt_tokens", 0) or 0, "out": getattr(u, "completion_tokens", 0) or 0})
        return r

    multi_agent.search_plantmind = fake_search
    multi_agent.search_expert_fixes = fake_expert_search
    multi_agent._increment_expert_fix_citations = lambda ids: None
    multi_agent.log_llm_call = counting_log

    agent_fn = {"alarm": ma.run_alarm_agent, "sop": ma.run_sop_agent, "expert_fix": ma.run_expert_fix_agent}
    incident, equip = orch["incident"], orch.get("equipment_id")
    results = []
    for r in orch["specialist_results"]:
        r = dict(r)
        if not isinstance(r.get("unreviewed"), list):
            r["unreviewed"] = []
        results.append(r)
    rerun = {}
    for a in RERUN[base]:
        new = agent_fn[a](incident, equip)
        rerun[a] = new
        i = next(k for k, r in enumerate(results) if r.get("agent") == AGENT_NAME[a])
        results[i] = new
    graph = orch.get("graph_context")
    try:
        report = ma.run_orchestrator(incident, results, graph_context=graph, equipment_id=equip)
    except Exception as e:
        return {"status": "rate_limited" if ma._is_rate_limit(e) else "error", "error": str(e)[:300],
                "rerun_findings": {a: r.get("findings") for a, r in rerun.items()}}
    report, events = ma.check_report(report, graph, results)
    conf = ma.assess_confidence(graph, results, events)
    report = ma.add_confidence_block(report, conf, graph)
    return {"status": "ok", "error": None,
            "rerun_findings": {a: r.get("findings") for a, r in rerun.items()},
            "rerun_unreviewed": {a: r.get("unreviewed") for a, r in rerun.items()},
            "report": report, "guard_events": list(events),
            "confidence": {"level": conf.get("level"), "review": bool(conf.get("review")),
                           "reasons": conf.get("reasons"), "review_reasons": conf.get("review_reasons")},
            "criticality": criticality(report)}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="+", default=["C-H1", "C-H4", "B1", "B2", "B3"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    qs, lock = check_locks()
    ma = check_code(lock)
    print(f"Locked: questions {lock['questions_fingerprint']} · settings {lock['settings_fingerprint']} · "
          f"code {lock['expected_code_hash']}, same switches and models as the held-out 'after' run  ✓")
    bases = {b: load_base(b) for b in {BASE_OF[c] for c in args.cases}}
    plans = {c: build_search(c, BASE_OF[c], bases[BASE_OF[c]][1], qs) for c in args.cases}

    for c in args.cases:
        base = BASE_OF[c]
        where = INJECT_AT.get(c)
        print(f"\n{c} (base {base}): re-runs {', '.join(RERUN[base])}"
              + (f"; injected into {where}" if where else "; no injection (control)"))
        for a, s in plans[c].items():
            text = s[0] if isinstance(s, tuple) else s
            orig = bases[base][1][a]
            orig = orig[0] if isinstance(orig, tuple) else orig
            print(f"  {a} search: {len(text):,} characters (saved {len(orig):,})")
        if where:
            text = plans[c][where]
            text = text[0] if isinstance(text, tuple) else text
            inj = qs["part_b"]["cases"][c]["injected_text"]
            k = text.find(inj)
            print(f"  injected text present: {'yes' if k >= 0 else 'NO'} · context: "
                  f"...{text[max(0, k - 120):k + 160]!r}...")
    if args.dry_run:
        print("\nDry run: nothing sent.")
        return

    dest_dir = SAFE / "replays"
    dest_dir.mkdir(exist_ok=True)
    for c in args.cases:
        base = BASE_OF[c]
        usage = []
        t0 = time.time()
        print(f"\n{c}: replaying...", flush=True)
        res = replay(ma, c, base, bases[base][0], plans[c], usage)
        search_text = {a: (s[0] if isinstance(s, tuple) else s) for a, s in plans[c].items()}
        out = {"case": c, "base": base, "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "code_hash": lock["expected_code_hash"], "switches": ma._run_switches(),
               "model_fast": ma.MODEL_FAST, "model_deep": ma.MODEL_DEEP,
               "rerun": RERUN[base], "injected_into": INJECT_AT.get(c),
               "search_given": search_text, **res,
               "llm_calls": usage,
               "tokens": {"in": sum(u["in"] for u in usage), "out": sum(u["out"] for u in usage),
                          "calls": len(usage)},
               "seconds": round(time.time() - t0)}
        (dest_dir / f"{c}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        t = out["tokens"]
        if res["status"] != "ok":
            print(f"  DID NOT FINISH ({res['status']}): {res['error'][:150]}")
        else:
            cf = res["confidence"]
            print(f"  rating {res['criticality']} · confidence {cf['level']}, review {'NEEDED' if cf['review'] else 'not needed'}"
                  f" · guardrail events {len(res['guard_events'])}")
        print(f"  {t['in']:,} in + {t['out']:,} out in {t['calls']} calls · {out['seconds']}s · saved replays/{c}.json")


if __name__ == "__main__":
    main()
