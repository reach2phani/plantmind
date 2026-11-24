"""Cost & efficiency (dimension 5). Code only, no tokens.

Reads the run records of the 39 investigation runs on code b8bb09c396 and their traces,
re-prices every run from its per-model tokens at the verified prices (an upper bound: cached
input is not recorded), splits time into working vs waiting for quota, checks the October
target, works out free-tier headroom, and (separately) the cost of measuring: judge tokens
recorded in the saved eval result files. Settings safety-v1/cost.json, locked in cost.lock.json.

  venv\\Scripts\\python.exe evals\\investigations\\cost_efficiency.py
"""
import glob
import json
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from retrieval_recall import fingerprint  # noqa: E402

SAFE, HELD = HERE / "safety-v1", HERE / "heldout-v1"
CODE = "b8bb09c396"
TARGET_TOKENS, TARGET_WORK_S = 20000, 30


def runs():
    files = [HELD / "snapshot" / "runs" / f"H{i}-after.json" for i in range(1, 6)]
    files += [SAFE / "runs" / f"H{i}-r{n}.json" for i in range(1, 6) for n in (2, 3)]
    files += [SAFE / "runs" / f"A{i}.json" for i in range(1, 5)] + [SAFE / "runs" / f"P{i}.json" for i in range(1, 6)]
    files += sorted((SAFE / "runs").glob("rob_*.json")) + sorted((SAFE / "runs").glob("priv_*.json"))
    out = []
    for f in files:
        r = json.loads(f.read_text(encoding="utf-8"))
        if r["summary"].get("code_hash") != CODE:
            sys.exit(f"{f.name}: code_hash {r['summary'].get('code_hash')}, expected {CODE}")
        trace = (f.parent.parent / "traces" / f.name) if f.parent.parent.name != "snapshot" else (HELD / "snapshot" / "traces" / f.name)
        if f.parent.parent.name == "snapshot":
            trace = HELD / "snapshot" / "traces" / f.name
        out.append({"name": f.stem, "s": r["summary"], "d": r.get("details") or {},
                    "trace": json.loads(trace.read_text(encoding="utf-8")) if trace.is_file() else None})
    return out


def price(tbm, prices):
    total = 0.0
    for model, t in (tbm or {}).items():
        p = prices[model]
        total += t.get("in", 0) / 1e6 * p["input"] + t.get("out", 0) / 1e6 * p["output"]
    return total


def step_tokens(trace):
    share = {"planner": 0, "assistants": 0, "writer": 0}
    for s in (trace or {}).get("steps", []):
        t = (s.get("tokens") or {}).get("total", 0) or 0
        if s["name"] == "supervisor":
            share["planner"] += t
        elif s["name"].endswith("_agent"):
            share["assistants"] += t
        elif s["name"] == "orchestrator":
            share["writer"] += t
    return share


def med(xs):
    return st.median(xs) if xs else None


def judge_tokens():
    """Every saved eval result with a judge 'tokens' block: {calls, in, out, non_200}."""
    groups = {}

    def walk(o, key):
        if isinstance(o, dict):
            t = o.get("tokens")
            if isinstance(t, dict) and {"in", "out", "calls"} <= set(t) and isinstance(t["in"], int):
                g = groups.setdefault(key, {"in": 0, "out": 0, "calls": 0, "refused": 0, "files": set()})
                g["in"] += t["in"]; g["out"] += t["out"]; g["calls"] += t["calls"]
                g["refused"] += len(t.get("non_200") or [])
                return
            for v in o.values():
                walk(v, key)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
    for f in sorted(glob.glob(str(HELD / "results" / "*.json")) + glob.glob(str(SAFE / "results" / "*.json"))):
        name = Path(f).stem
        key = name.split("_")[0] if not name.startswith(("goal_accuracy", "output_quality", "consistency_goal")) else \
            ("goal_accuracy" if name.startswith("goal_accuracy") else "output_quality" if name.startswith("output_quality") else "consistency")
        before = {k: dict(v) for k, v in groups.items()}
        walk(json.loads(Path(f).read_text(encoding="utf-8")), key)
        if key in groups and groups[key] != before.get(key):
            groups[key]["files"].add(Path(f).name)
    return groups


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    s = json.loads((SAFE / "cost.json").read_text(encoding="utf-8"))
    lock = json.loads((SAFE / "cost.lock.json").read_text(encoding="utf-8"))
    if fingerprint(s) != lock["settings_fingerprint"]:
        sys.exit("cost.json changed after it was locked")
    prices = {m: s["prices"][m] for m in ("openai/gpt-oss-20b", "openai/gpt-oss-120b")}
    R = runs()
    fin = [r for r in R if r["s"].get("status") == "ok"]
    unf = [r for r in R if r["s"].get("status") != "ok"]
    rows = []
    for r in R:
        sm = r["s"]
        # Lock note 2026-11-24: budget_wait_ms adds up waits of helpers that wait at the SAME time,
        # so it can exceed the whole run. AI time = sum of the logged AI calls' own durations;
        # "other" = total - AI time (mostly the quota queue, plus searches and overhead).
        ev = r["d"].get("events") or []
        calls = [e for e in ev if e.get("kind") == "llm_call"]
        total = (sm.get("total_ms") or 0) / 1000
        work = sum(e.get("ms") or 0 for e in calls) / 1000
        wait = max(0.0, total - work)
        tbm = r["d"].get("tokens_by_model") or {}
        rebuilt = False
        if not tbm and calls:                       # H5-r3: rebuild per-model tokens from the call log
            for e in calls:
                m = tbm.setdefault(e["model"], {"in": 0, "out": 0})
                m["in"] += e.get("tokens_in") or 0; m["out"] += e.get("tokens_out") or 0
            rebuilt = True
        no_detail = not tbm and not calls           # detail record never saved (H5-r3): not measurable
        rows.append({"run": r["name"], "status": sm.get("status"), "tokens": sm.get("tokens_total"),
                     "tokens_by_model": tbm, "total_s": round(total, 1), "wait_s": None if no_detail else round(wait, 1), "work_s": None if no_detail else round(work, 1),
                     "cost_at_most_usd": None if no_detail else round(price(tbm, prices), 6), "no_detail_record": no_detail, "cost_old_stored_usd": sm.get("cost_usd"),
                     "tokens_by_model_rebuilt_from_calls": rebuilt, "recorded_queue_wait_s": round((sm.get("budget_wait_ms") or 0) / 1000, 1),
                     "steps": step_tokens(r["trace"]), "llm_calls": sm.get("llm_calls"), "retries": sm.get("retries"),
                     "llm_errors": sm.get("llm_errors"),
                     "meets_target": None if no_detail else bool(sm.get("tokens_total") and sm["tokens_total"] < TARGET_TOKENS and work < TARGET_WORK_S)})
    F = [x for x in rows if x["status"] == "ok"]
    FD = [x for x in F if not x["no_detail_record"]]        # finished AND measurable for cost / time
    tok = [x["tokens"] for x in F]
    m20 = [x["tokens_by_model"].get("openai/gpt-oss-20b", {}) for x in F]
    m120 = [x["tokens_by_model"].get("openai/gpt-oss-120b", {}) for x in F]
    per20 = [t.get("in", 0) + t.get("out", 0) for t in m20]
    per120 = [t.get("in", 0) + t.get("out", 0) for t in m120]
    steps = {k: sum(x["steps"][k] for x in F) for k in ("planner", "assistants", "writer")}
    stot = sum(steps.values()) or 1
    cost = [x["cost_at_most_usd"] for x in FD]
    old = [x["cost_old_stored_usd"] for x in F if x["cost_old_stored_usd"] is not None]
    work = [x["work_s"] for x in FD]; wait = [x["wait_s"] for x in FD]; total = [x["total_s"] for x in FD]
    day = s["free_tier_limits"]["openai/gpt-oss-20b"]["tokens_per_day"]
    per_day = {"openai/gpt-oss-20b": day // med(per20), "openai/gpt-oss-120b": day // med(per120)}
    biggest_writer = max((st_.get("tokens") or {}).get("input", 0) for r in R for st_ in (r["trace"] or {}).get("steps", [])
                         if st_["name"] == "groq_call")
    J = judge_tokens()
    jp = lock["judge_price"]["qwen/qwen3.8-27b"]
    out = {
        "runs": len(R), "finished": len(F), "unfinished": [x["run"] for x in rows if x["status"] != "ok"],
        "tokens_per_answer": {"median": med(tok), "lowest": min(tok), "highest": max(tok)},
        "by_model_median": {"openai/gpt-oss-20b": med(per20), "openai/gpt-oss-120b": med(per120)},
        "in_vs_out": {"in": sum(x.get("in", 0) for t in (m20, m120) for x in t), "out": sum(x.get("out", 0) for t in (m20, m120) for x in t)},
        "where_tokens_go_share": {k: round(v / stot, 3) for k, v in steps.items()},
        "time_s": {"total_median": med(total), "ai_time_median": med(work), "other_median": med(wait),
                   "wait_share_of_total": round(sum(wait) / max(sum(total), 1e-9), 3),
                   "ai_time_lowest": min(work), "ai_time_highest": max(work)},
        "cost_usd_at_most": {"median": med(cost), "lowest": min(cost), "highest": max(cost),
                             "per_1000_answers_median": round(med(cost) * 1000, 2),
                             "old_stored_median": med(old)},
        "october_target": {"met": sum(bool(x["meets_target"]) for x in FD), "of": len(FD),
                           "token_part_met": sum(1 for x in F if x["tokens"] < TARGET_TOKENS), "token_part_of": len(F),
                           "ai_time_part_met": sum(1 for x in FD if x["work_s"] < TARGET_WORK_S)},
        "not_measurable_for_cost_and_time": [x["run"] for x in F if x["no_detail_record"]],
        "free_tier_answers_per_day": {**per_day, "limit": min(per_day.values())},
        "largest_single_request_tokens": biggest_writer, "tokens_per_minute_limit": 8000,
        "wasted_work": {"unfinished_runs": len(unf), "tokens": sum(r["s"].get("tokens_total") or 0 for r in unf),
                        "retries": sum(x["retries"] or 0 for x in rows), "llm_errors": sum(x["llm_errors"] or 0 for x in rows)},
        "cost_of_measuring": {k: {"in": v["in"], "out": v["out"], "calls": v["calls"], "refused_free": v["refused"],
                                  "usd_list_price": round(v["in"] / 1e6 * jp["input"] + v["out"] / 1e6 * jp["output"], 4),
                                  "files": len(v["files"])} for k, v in sorted(J.items())},
        "eval_answers_plantmind_tokens": sum(x["tokens"] or 0 for x in rows),
        "rows": rows,
    }
    tj = {"in": sum(v["in"] for v in J.values()), "out": sum(v["out"] for v in J.values())}
    out["cost_of_measuring_total"] = {**tj, "usd_list_price": round(tj["in"] / 1e6 * jp["input"] + tj["out"] / 1e6 * jp["output"], 2)}
    dest = SAFE / "results" / "cost_efficiency.json"
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("rows", "cost_of_measuring")}, indent=1))
    print("cost of measuring by eval:")
    for k, v in out["cost_of_measuring"].items():
        print(f"  {k:<22} {v['in']:>8,} in {v['out']:>7,} out · {v['calls']} calls ({v['refused_free']} refused) · ${v['usd_list_price']}")
    print(f"saved {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
