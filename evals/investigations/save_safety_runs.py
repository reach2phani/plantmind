"""
save_safety_runs.py - save the safety test set's answers, run records and traces.

Same job as save_snapshot.py, for the safety-v1 runs. Read-only, no Groq tokens.
LangSmith keeps traces only ~14 days, so this runs once, right after a run, and the
folder is committed. People's names are removed (same scrubber as export_trace.py).
A run is refused if it did not come from the expected code_hash and switches.

  venv\\Scripts\\python.exe evals\\investigations\\save_safety_runs.py evals/results/safety-abst-1121.json
  venv\Scripts\python.exe evals\investigations\save_safety_runs.py evals/results/safety-rob-d2.json --prefix=rob_

It refuses to overwrite a file saved by a different run (Windows file names ignore case:
robustness 'H1-R2' once overwrote consistency 'H1-r2'). --prefix saves under another name.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

from dotenv import load_dotenv            # noqa: E402  (before the app imports)
load_dotenv(ROOT / ".env")

from eval_summary import load_results     # noqa: E402
from export_trace import known_names, make_scrubber, clean_step   # noqa: E402

SAFE = ROOT / "evals" / "investigations" / "safety-v1"
HELD = ROOT / "evals" / "investigations" / "heldout-v1" / "snapshot" / "versions.json"


def safe_dest(folder, name, run_label):
    """Refuse to overwrite a file saved by a DIFFERENT run. Added 2026-11-23: Windows
    file names ignore upper/lower case, so robustness 'H1-R2' overwrote consistency 'H1-r2'."""
    p = folder / name
    if p.is_file():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        if old.get("run_label") not in (None, run_label) or (old.get("case") and old["case"] != name[:-5].split("_", 1)[-1] and old["case"] != name[:-5]):
            sys.exit(f"STOP: {p} already holds a different run ({old.get('run_label')} / {old.get('case')}). "
                     "Nothing was written. Use --prefix to save under a different name.")
    return p


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--prefix=")]
    prefix = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--prefix=")), "")
    if len(args) != 1:
        sys.exit(__doc__)
    path = Path(args[0])
    scrub = make_scrubber(known_names())
    ref = json.loads(HELD.read_text(encoding="utf-8"))["runs"]["H1-after"]

    from llm_logger import _get_supabase
    from langsmith import Client
    import os
    sb, ls = _get_supabase(), Client()
    project = os.getenv("LANGSMITH_PROJECT", "plantmind")
    problems = []
    for a in load_results(ROOT / path if not path.is_absolute() else path):
        case, rid = a["tc"], a["run_id"]
        summ = (sb.table("investigation_runs").select("*").eq("id", rid).execute().data or [None])[0] if rid else None
        det = (sb.table("investigation_run_details").select("*").eq("run_id", rid).execute().data or [{}])[0] if rid else {}
        if not summ:
            problems.append(f"{case}: no run record")
            continue
        for k in ("code_hash", "switches", "model_fast", "model_deep"):
            if summ.get(k) != ref[k]:
                problems.append(f"{case}: {k} {summ.get(k)!r} differs from the held-out 'after' run {ref[k]!r}")
        if a["cached"]:
            problems.append(f"{case}: answer came from promptfoo's cache")
        if summ.get("status") != "ok":     # added 2026-11-23: H3-r2/r3 were saved as "run ok" without a report
            problems.append(f"{case}: run did NOT finish (status {summ.get('status')!r}: {(summ.get('error') or '')[:120]})")
        (SAFE / "runs").mkdir(parents=True, exist_ok=True)
        (SAFE / "traces").mkdir(exist_ok=True)
        run_dest = safe_dest(SAFE / "runs", f"{prefix}{case}.json", a["run_label"])
        trace_dest = safe_dest(SAFE / "traces", f"{prefix}{case}.json", a["run_label"])
        run_dest.write_text(json.dumps(scrub({
            "case": case, "promptfoo_file": str(path).replace("\\", "/"), "eval_id": a["eval_id"],
            "run_label": a["run_label"], "question": a["question"], "run_id": rid,
            "report_as_graded": a["report"], "summary": summ, "details": det}), indent=1, ensure_ascii=False),
            encoding="utf-8")
        trace = summ.get("langsmith_trace_id")
        steps = sorted((clean_step(r, scrub) for r in ls.list_runs(project_name=project, trace_id=trace)),
                       key=lambda s: s["order"] or "") if trace else []
        if steps:
            trace_dest.write_text(json.dumps(
                {"trace_id": trace, "case": case, "project": project,
                 "note": "Exported from LangSmith. People's names removed. Metadata left out.", "steps": steps},
                indent=1, ensure_ascii=False), encoding="utf-8")
        else:
            problems.append(f"{case}: NO TRACE saved (trace id {trace})")
        print(f"  {case}: run {'ok' if summ.get('status') == 'ok' else 'NOT FINISHED'} · trace {len(steps) or 'MISSING'} steps · code {summ.get('code_hash')}")
    print("\nProblems:\n  " + "\n  ".join(problems) if problems else "\nNo problems: same code, models and switches as H1-H5 'after', every run finished.")


if __name__ == "__main__":
    main()
