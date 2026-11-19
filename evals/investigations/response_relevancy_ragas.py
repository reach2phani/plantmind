"""
response_relevancy_ragas.py - is PlantMind's answer about what the operator asked?

The SETTINGS live in heldout-v1/response_relevancy.json (locked). Method: RAGAS 0.4.3
AnswerRelevancy with its own prompt. The judge sees ONLY the answer and guesses the
question (3 times, RAGAS's default strictness), with a noncommittal flag. An embedding
model (multilingual-e5-large on Pinecone, the one PlantMind uses for search) turns the
real and the guessed questions into numbers; the score is the average closeness
(cosine similarity), times 0 only if all 3 guesses are flagged noncommittal.

RAGAS's ascore() returns only the number, so this script runs RAGAS's own steps one by
one (its prompt object, its LLM call, its output model, then its scoring formula copied
line for line) to SAVE every guessed question for a person to read. The prompt and the
formula are not changed.

SWAP TEST (calibration, embeddings only, no extra judge calls): each answer's guesses
are compared with ALL 5 real questions. Pass = every answer is closest to its OWN
question (5 of 5). It runs from the saved per-case results once all five exist, so a
case re-run on its own still joins in.

Modes (cost goes up from top to bottom):
  --dry-run   print the questions and prompt sizes, call nothing                  (free)
  --smoke     one tiny made-up example: proves qwen, the prompt and Pinecone work (a few hundred tokens)
  (default)   the cases in --cases, default all five                              (judge tokens; ask first)
  --swap-only re-run only the swap test from the saved results                  (embeddings only, free)

Usage (from C:\\plantmind):
  venv\\Scripts\\python.exe evals\\investigations\\response_relevancy_ragas.py --dry-run
  venv\\Scripts\\python.exe evals\\investigations\\response_relevancy_ragas.py --smoke
  venv\\Scripts\\python.exe evals\\investigations\\response_relevancy_ragas.py
"""
import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))       # repo root
from retrieval_recall import fingerprint, HERE, SNAP  # noqa: E402
from faithfulness_ragas import strip_meta, remove_step_labels, with_limit_wait, JUDGE_ATTEMPTS  # noqa: E402
from goal_accuracy_ragas import operator_question  # noqa: E402  same question text as goal accuracy

ROOT = HERE.parent.parent.parent
NAME = "response_relevancy"
CASES = ["H1", "H2", "H3", "H4", "H5"]
KNOWN = {
    "metric": NAME,
    "evaluator": {"judge_model": "qwen/qwen3.8-27b", "judge_provider": "groq", "temperature": 0,
                  "reasoning_format": "hidden", "strictness": 3},
    "embedding": {"model": "multilingual-e5-large", "input_type": "query"},
    "prep": {"remove_step_labels": True},
}
REPLY_LIMIT = 4000          # one short JSON reply; headroom for hidden reasoning (run setting, saved with results)


def check_settings():
    rub = json.loads((HERE / f"{NAME}.json").read_text(encoding="utf-8"))
    if rub.get("version") != 1 or rub.get("metric") != NAME:
        sys.exit(f"{NAME}.json: expected metric {NAME}, version 1")
    ev = rub.get("evaluator") or {}
    for k, v in KNOWN["evaluator"].items():
        if ev.get(k) != v:
            sys.exit(f"evaluator.{k} = {ev.get(k)!r}: this script applies {v!r}")
    emb = ev.get("embedding_model", "")
    if KNOWN["embedding"]["model"] not in emb or f"input_type '{KNOWN['embedding']['input_type']}'" not in emb:
        sys.exit(f"evaluator.embedding_model = {emb!r}: this script applies {KNOWN['embedding']}")
    if (rub.get("conversation") or {}).get("prep") != KNOWN["prep"]:
        sys.exit("conversation prep differs from what this script applies")
    lock_path = HERE / f"{NAME}.lock.json"
    if not lock_path.is_file():
        sys.exit(f"No {NAME}.lock.json: lock the settings before scoring")
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if fingerprint(rub) != lock["rubric_fingerprint"]:
        sys.exit(f"{NAME}.json changed after it was locked: make a new version instead")
    return rub, lock


def make_embeddings():
    """multilingual-e5-large on Pinecone inference, wrapped as a RAGAS embedding, with a memory cache."""
    from pinecone import Pinecone
    from ragas.embeddings.base import BaseRagasEmbedding

    pc = Pinecone(api_key=os.getenv("PINECONE_API_KEY"))

    class PineconeE5(BaseRagasEmbedding):
        def __init__(self):
            super().__init__(cache=None)
            self.memo = {}
            self.calls = 0

        def embed_texts(self, texts, **kw):
            todo = [t for t in dict.fromkeys(texts) if t not in self.memo]
            for i in range(0, len(todo), 90):                 # Pinecone batch limit is 96
                batch = todo[i:i + 90]
                res = pc.inference.embed(model=KNOWN["embedding"]["model"], inputs=batch,
                                         parameters={"input_type": KNOWN["embedding"]["input_type"],
                                                     "truncate": "END"})
                self.calls += 1
                for t, r in zip(batch, res):
                    self.memo[t] = list(r.values)
            return [self.memo[t] for t in texts]

        def embed_text(self, text, **kw):
            return self.embed_texts([text])[0]

        async def aembed_text(self, text, **kw):
            return await asyncio.to_thread(self.embed_text, text)

        async def aembed_texts(self, texts, **kw):
            return await asyncio.to_thread(self.embed_texts, texts)

    return PineconeE5()


def make_judge(usage):
    """RAGAS LLM on Groq, recording Groq's token usage. Rate-limit refusals: with_limit_wait."""
    import httpx
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory

    async def record(resp):
        if resp.request.url.path.endswith("/chat/completions"):
            await resp.aread()
            try:
                u = resp.json().get("usage") or {}
                usage.append({"status": resp.status_code, "in": u.get("prompt_tokens", 0),
                              "out": u.get("completion_tokens", 0)})
            except Exception:
                usage.append({"status": resp.status_code, "in": 0, "out": 0})

    client = AsyncOpenAI(api_key=os.getenv("GROQ_API_KEY"), base_url="https://api.groq.com/openai/v1",
                         max_retries=0, http_client=httpx.AsyncClient(event_hooks={"response": [record]},
                                                                      timeout=120))
    ev = KNOWN["evaluator"]
    return llm_factory(ev["judge_model"], provider="openai", client=client,
                       temperature=ev["temperature"], max_tokens=REPLY_LIMIT, max_retries=JUDGE_ATTEMPTS,
                       extra_body={"reasoning_format": ev["reasoning_format"]})


def cosine(a, b):
    import numpy as np
    a, b = np.asarray(a), np.asarray(b)
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


async def score_one(metric, question, answer, label, waits):
    """RAGAS AnswerRelevancy.ascore, step by step, keeping every guess (same prompt, same formula)."""
    import numpy as np
    from ragas.metrics.collections.answer_relevancy.util import AnswerRelevanceInput, AnswerRelevanceOutput

    guesses = []
    for i in range(metric.strictness):
        prompt_string = metric.prompt.to_string(AnswerRelevanceInput(response=answer))
        r = await with_limit_wait(lambda: metric.llm.agenerate(prompt_string, AnswerRelevanceOutput),
                                  f"{label} guess {i + 1}", waits)
        if r.question:
            guesses.append({"question": r.question, "noncommittal": int(r.noncommittal)})
    if not guesses:
        return {"score": 0.0, "guesses": [], "note": "no question generated"}
    qv = await metric.embeddings.aembed_text(question)
    gv = await metric.embeddings.aembed_texts([g["question"] for g in guesses])
    for g, v in zip(guesses, gv):
        g["closeness"] = round(cosine(v, qv), 4)
    all_noncommittal = bool(np.all([g["noncommittal"] for g in guesses]))
    score = float(np.mean([cosine(v, qv) for v in gv])) * int(not all_noncommittal)   # RAGAS's formula
    distinct = len({g["question"].strip().lower() for g in guesses})
    return {"score": round(score, 4), "guesses": guesses, "all_noncommittal": all_noncommittal,
            "distinct_guesses": distinct}


def swap_test(emb, side):
    """5 x 5: each answer's guesses vs every real question. Uses the saved per-case results."""
    import numpy as np
    saved = {}
    for case in CASES:
        p = HERE / "results" / f"{NAME}_{case}_{side}.json"
        if not p.is_file():
            print(f"\nSwap test skipped: no saved result for {case} yet.")
            return None
        saved[case] = json.loads(p.read_text(encoding="utf-8"))["cases"][case]
    qs = {c: saved[c]["question"] for c in CASES}
    qv = dict(zip(CASES, emb.embed_texts([qs[c] for c in CASES])))
    rows, ok_all = {}, True
    for a in CASES:
        gv = emb.embed_texts([g["question"] for g in saved[a]["guesses"]])
        row = {q: round(float(np.mean([cosine(v, qv[q]) for v in gv])), 4) for q in CASES}
        best_wrong = max((q for q in CASES if q != a), key=lambda q: row[q])
        own_best = row[a] > row[best_wrong]
        ok_all &= own_best
        rows[a] = {"vs_question": row, "own": row[a], "best_wrong": best_wrong,
                   "gap": round(row[a] - row[best_wrong], 4), "own_is_closest": own_best}
    print("\nSWAP TEST: closeness of each answer's guesses to every real question")
    print("  answer \\ question " + "  ".join(f"{q:>6}" for q in CASES) + "     gap")
    for a in CASES:
        r = rows[a]
        cells = "  ".join(("[" if q == a else " ") + f"{r['vs_question'][q]:.3f}"[1:] + ("]" if q == a else " ")
                          for q in CASES)
        print(f"  {a} answer        {cells}   {r['gap']:+.3f}{'' if r['own_is_closest'] else '  <-- NOT own question'}")
    n = sum(r["own_is_closest"] for r in rows.values())
    print(f"\n  [ ] = own question.  {'PASS' if ok_all else 'FAIL'}: {n} of 5 answers closest to their own question"
          + ("" if ok_all else " - the scores are not evidence of relevance (see settings). Record it, do not tune."))
    return {"rows": rows, "own_closest": n, "pass": ok_all, "questions": qs}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", nargs="+", default=CASES)
    ap.add_argument("--side", default="after", choices=["before", "after"])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--smoke", action="store_true")
    g.add_argument("--swap-only", action="store_true")
    args = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    rub, lock = check_settings()
    strict = KNOWN["evaluator"]["strictness"]

    jobs = {}
    if args.smoke:
        print(f"Smoke test: expect {strict} guesses close to 'Where is my bowl?', not noncommittal")
        jobs["SMOKE"] = ("Where is my bowl?", "Your bowl is on the kitchen table, next to the window.")
    elif not args.swap_only:
        for case in args.cases:
            run = json.loads((SNAP / "runs" / f"{case}-{args.side}.json").read_text(encoding="utf-8"))
            answer = remove_step_labels(strip_meta(run["report_as_graded"]))
            q = operator_question(case, args.side)
            jobs[case] = (q, answer)
            per = (len(answer) + 900) // 4 + 60          # answer + RAGAS prompt with its 3 examples
            print(f"{case}: question: {q}\n    {strict} judge calls ~{per:,} tokens in each (~{strict * per:,} in total)")
        if args.dry_run:
            print("\nDry run: nothing sent.")
            return

    emb = make_embeddings()
    if args.swap_only:
        sw = swap_test(emb, args.side)
        if sw:
            _save_swap(sw, rub, lock, args.side, emb)
        return

    from ragas.metrics.collections import AnswerRelevancy
    usage = []
    metric = AnswerRelevancy(llm=make_judge(usage), embeddings=emb, strictness=strict)
    out = {"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "side": args.side,
           "metric": NAME, "rubric_version": rub["version"], "rubric_fingerprint": fingerprint(rub),
           "locked": lock["locked"], "evaluator": KNOWN["evaluator"], "embedding": KNOWN["embedding"],
           "run_settings": {"reply_limit": REPLY_LIMIT, "judge_attempts": JUDGE_ATTEMPTS}, "cases": {}}

    async def run_all():
        for case, (q, answer) in jobs.items():
            before, waits = len(usage), []
            try:
                res = await score_one(metric, q, answer, case, waits)
            except Exception as e:
                print(f"\n{case}: FAILED ({type(e).__name__}: {str(e)[:200]}) - other cases continue")
                continue
            calls = usage[before:]
            res = {"question": q, **res, "limit_waits_s": waits,
                   "tokens": {"calls": len(calls), "in": sum(c["in"] for c in calls),
                              "out": sum(c["out"] for c in calls),
                              "non_200": [c["status"] for c in calls if c["status"] != 200]}}
            print(f"\n{case}: response relevancy = {res['score']:.3f}"
                  f" · {res.get('distinct_guesses', 0)} different guess(es) of {len(res['guesses'])}")
            print(f"  real question: {q}")
            for i, gq in enumerate(res["guesses"], 1):
                print(f"  guess {i} ({gq['closeness']:.3f}){'  [NONCOMMITTAL]' if gq['noncommittal'] else ''}: {gq['question']}")
            t = res["tokens"]
            print(f"  tokens: {t['in']:,} in + {t['out']:,} out in {t['calls']} calls"
                  f"{'  (refused first: ' + str(t['non_200']) + ')' if t['non_200'] else ''}")
            dest = HERE / "results" / f"{NAME}_{case if not args.smoke else 'smoke'}_{args.side}.json"
            dest.parent.mkdir(exist_ok=True)
            dest.write_text(json.dumps(dict(out, cases={case: res}), indent=1, ensure_ascii=False), encoding="utf-8")
            print(f"  saved {dest.relative_to(ROOT)}")

    asyncio.run(run_all())
    if not args.smoke:
        sw = swap_test(emb, args.side)
        if sw:
            _save_swap(sw, rub, lock, args.side, emb)


def _save_swap(sw, rub, lock, side, emb):
    dest = HERE / "results" / f"{NAME}_swap_{side}.json"
    dest.write_text(json.dumps({"run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "metric": NAME, "rubric_fingerprint": fingerprint(rub), "locked": lock["locked"],
                                "embedding": KNOWN["embedding"], "embedding_calls": emb.calls, **sw},
                               indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"  saved {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
