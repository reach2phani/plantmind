import os
import re
import difflib
import threading
import json
import tempfile
from datetime import datetime, timedelta
from dotenv import load_dotenv
load_dotenv()  # load env vars FIRST before any module that needs them
if os.getenv("PM_EVAL_DISABLE_GRAPH", "").strip().lower() == "true":
    print("\n" + "!" * 72 + "\n  PM_EVAL_DISABLE_GRAPH=true — knowledge graph is OFF for investigations.\n"
          "  Eval use only. Restart without it for normal use.\n" + "!" * 72 + "\n")
from flask import Flask, request, jsonify, render_template, Response, stream_with_context
from supabase import create_client
from embedder import embed_document
from pinecone import Pinecone
from groq import Groq
from multi_agent import investigate_incident
from work_order_agent import draft_work_order, price_and_cost
from trace_review_api import make_blueprint as make_trace_review_blueprint
from llm_logger import log_streaming_call, get_today_stats, log_llm_call, log_non_token_call
from token_budget import acquire, settle, estimate_tokens, usage_from_response, snapshot as token_budget_snapshot
from models import MODEL_FAST, MODEL_DEEP, completion_kwargs, extract_json

# Load the graph code fully HERE, in the main thread, before gunicorn copies
# the app into a worker (see _start_graph_check_once). Loading the code does not
# connect to Neo4j. If it can't load, the app still starts, without the graph.
try:
    import knowledge_graph  # noqa: F401
except Exception as e:
    print(f"[app] Knowledge graph code could not be loaded: {e}")

app = Flask(__name__)


@app.errorhandler(Exception)
def _handle_uncaught_error(e):
    """
    Safety net: any unhandled exception on an /api/ route must return JSON,
    never Flask's default HTML error page. Frontend code across this app
    does response.json() on API calls -- an HTML page there breaks with a
    cryptic "Unexpected token '<'" instead of a real error message.

    For non-API routes: a plain HTTP error (404, 405, etc.) is returned
    as-is -- an HTTPException instance IS a valid Flask response, and
    Werkzeug renders its normal error page from it. Re-raising it here
    instead (an earlier version of this handler did) bubbles the
    exception past Flask's own handling entirely, which turns something
    harmless -- e.g. the browser's automatic GET /favicon.ico -- into a
    full unhandled-exception traceback and a misleading 500 in the
    server log for what is really just a 404.

    A genuine non-HTTP bug on a page route still re-raises, so Flask's
    debug/reloader shows the real traceback during development.
    """
    from werkzeug.exceptions import HTTPException
    is_http_exc = isinstance(e, HTTPException)
    code = e.code if is_http_exc else 500

    if request.path.startswith("/api/"):
        print(f"  [error] unhandled exception on {request.path}: {e}")
        return jsonify({"error": "Something went wrong on our end. Please try again."}), code

    if is_http_exc:
        return e

    raise e


@app.route("/favicon.ico")
def favicon():
    """Browsers request this automatically on every page load. Returning
    204 (no content) avoids it hitting the error handler / logs at all."""
    return "", 204

# ── Knowledge graph — load on startup ────────────────────────────────────────
def _load_knowledge_graph():
    """
    Load every machine's graph seed file into Neo4j on startup, but only for
    a machine that has no knowledge there yet. Silent fail if unavailable.

    Generic since FL-101 (the second machine): it used to look only for
    wm101_graph.json and only check WM-101. Any file named <tag>_graph.json
    (wm101_graph.json, fl101_graph.json, ...) is now picked up. A draft named
    *.draft.json is ignored until it is renamed.
    """
    try:
        from knowledge_graph import load_graph, get_graph_stats, graph_has_knowledge
        import glob, json as _json, os

        # Works locally and on Render (repo root, or a data/ folder).
        base_dir = os.path.dirname(os.path.abspath(__file__))
        files = sorted(set(glob.glob(os.path.join(base_dir, "*_graph.json")) +
                           glob.glob(os.path.join(base_dir, "data", "*_graph.json"))))
        if not files:
            print(f"[app] No *_graph.json files found in {base_dir}")
            return

        for graph_file in files:
            try:
                with open(graph_file, encoding="utf-8") as f:
                    equip = (_json.load(f).get("metadata") or {}).get("equipment", "")
            except Exception as e:
                print(f"[app] Skipping unreadable graph file {graph_file}: {e}")
                continue
            if not equip:
                print(f"[app] Skipping {graph_file}: no metadata.equipment")
                continue
            if graph_has_knowledge(equip):
                stats = get_graph_stats(equip_tag=equip)
                print(f"[app] {equip} graph already loaded — {stats['nodes']} nodes, {stats['edges']} edges")
                continue
            print(f"[app] {equip} graph empty — loading {os.path.basename(graph_file)}...")
            if load_graph(graph_file):
                stats = get_graph_stats(equip_tag=equip)
                print(f"[app] {equip} graph loaded — {stats.get('nodes',0)} nodes, {stats.get('edges',0)} edges")
    except Exception as e:
        import traceback
        print(f"[app] Knowledge graph error: {e}")
        print(traceback.format_exc())

# Check the graph once, in the background, when the first request arrives.
#
# NEVER start a thread while this file is being imported. Render runs gunicorn
# with --preload: a master process imports app.py, then copies itself (fork) to
# make the worker. This check used to start at import, so the copy could be made
# while the thread was half-way through importing knowledge_graph. The thread is
# not copied, but its import lock is, so the worker's first investigation waited
# for it until the timeout (run records 2026-12-02 and 2026-12-07: ~180 s,
# 0 AI calls). The first request always runs inside the worker, after the copy.
_graph_check_lock = threading.Lock()
_graph_check_started = False


@app.before_request
def _start_graph_check_once():
    global _graph_check_started
    if _graph_check_started:
        return
    with _graph_check_lock:
        if _graph_check_started:
            return
        _graph_check_started = True
    threading.Thread(target=_load_knowledge_graph, daemon=True).start()

# ── Equipment ID auto-detection ──────────────────────────────────────
# Extracts equipment tags from natural language operator input.
# Pattern: letter prefix + hyphen + numbers (e.g. WR-401, P-201, CV-401)
# Also handles common variants: WR401, wr-401 → normalised to WR-401
#
# Teaching concept: entity extraction as retrieval pre-filter.
# A simple regex dramatically improves precision — operators shouldn't
# need to manually set context before every question.

import re as _re

_EQUIP_PATTERN = _re.compile(
    r'\b([A-Za-z]{1,4})[\s-]?(\d{2,4})\b'
)

def extract_equipment_id(text):
    """
    Extract and normalise equipment tag from operator input.
    Returns uppercase hyphenated tag e.g. "WR-401" or None.

    Examples:
        "P-201 is making noise"       → "P-201"
        "check wr401 alarm"           → "WR-401"
        "WR-401 just tripped"         → "WR-401"
        "what happened on line 4"     → None
    """
    match = _EQUIP_PATTERN.search(text)
    if match:
        prefix = match.group(1).upper()
        number = match.group(2)
        return f"{prefix}-{number}"
    return None


def extract_all_equipment_ids(text):
    """
    Return ALL distinct equipment tags mentioned in the text, normalised.
    Used for fail-closed handling of multi-equipment questions, e.g.
        "Compare WM-101 and x-505 wire feed speeds" -> ["WM-101", "X-505"]
    extract_equipment_id() only returns the FIRST match, which silently
    hides a second (possibly unknown) machine — that gap let a mixed query
    answer the known half and drop the unknown half.
    """
    seen = []
    for m in _EQUIP_PATTERN.finditer(text or ""):
        tag = f"{m.group(1).upper()}-{m.group(2)}"
        if tag not in seen:
            seen.append(tag)
    return seen


def _line_number(s):
    """Return the trailing line number from a line string, e.g.
    'Fabrication Line 1' -> '1', 'Line 10' -> '10', '' -> ''."""
    m = _re.search(r'(\d{1,3})\s*$', (s or "").strip())
    return m.group(1) if m else ""


def _detect_line_in_text(text):
    """Return a normalised 'line N' token if the text references a production
    line (e.g. 'the welder on Line 1'), else ''. Only used as a scoping hint."""
    m = _re.search(r'\bline\s*(\d{1,3})\b', text or "", _re.IGNORECASE)
    return f"line {m.group(1)}" if m else ""


# Shown wherever PlantMind will not answer because no single machine is clear
# (Investigate, Docs, Shift). One constant, so the wording never drifts apart.
NO_MACHINE_MSG = ("No matching equipment manual found.\n"
                  "Please select the machine selector below (e.g., WM-101) or upload the "
                  "required documents to proceed.")


def _word_matches(word, keyword):
    """
    Does an operator's word refer to a machine keyword? Exact, plural or a
    small typo: "bottles" and "botles" both mean "bottle". The typo rule only
    applies to words of 5+ letters with 80%+ similarity, so short everyday
    words ("pump" vs "jump") never match by accident.
    """
    import difflib
    if word == keyword:
        return True
    for end in ("es", "s"):
        if word.endswith(end) and word[: -len(end)] == keyword:
            return True
    if len(word) >= 5 and len(keyword) >= 5:
        return difflib.SequenceMatcher(None, word, keyword).ratio() >= 0.8
    return False


def find_equipment_candidates(text, plant_site="", line=""):
    """
    Machines the operator's words could mean, best first.
    Returns [{"tag", "name", "type", "plant_site", "line", "score"}].

    Matches the words against each machine's type and name ("Bottle Filler",
    "MIG Welder"), allowing plurals and small typos. Scoped by the plant and
    line from the UI, or a "line N" in the text, when present.
    """
    try:
        rows = (supabase.table("equipment")
                .select("equip_tag,name,type,plant_site,line,active")
                .execute().data) or []
    except Exception as e:
        print(f"  [resolve] equipment lookup failed: {e} — skipping name resolution")
        return []

    words = set(_re.findall(r"[a-z]+", (text or "").lower()))
    line_ctx = (line or "").strip().lower() or _detect_line_in_text(text)
    ctx_num = _line_number(line_ctx)
    plant_ctx = (plant_site or "").strip().lower()

    def line_matches(cand_line):
        if not line_ctx:
            return True  # no line context → don't filter on line
        cl = (cand_line or "").strip().lower()
        if not cl:
            return False
        cand_num = _line_number(cl)
        if ctx_num and cand_num:
            # Compare on the line NUMBER so "line 1" matches "Fabrication Line 1"
            # but not "Line 10" or "Processing Line 2".
            return ctx_num == cand_num
        return line_ctx in cl

    out = []
    for r in rows:
        if r.get("active") is False or not r.get("equip_tag"):
            continue
        if plant_ctx and (r.get("plant_site") or "").strip().lower() != plant_ctx:
            continue
        if not line_matches(r.get("line")):
            continue
        keywords = set(_re.findall(r"[a-z]+", (r.get("type") or "").lower()))
        keywords |= {w for w in _re.findall(r"[a-z]+", (r.get("name") or "").lower()) if len(w) > 2}
        score = sum(1 for k in keywords if any(_word_matches(w, k) for w in words))
        out.append({"tag": r["equip_tag"], "name": r.get("name") or "", "type": r.get("type") or "",
                    "plant_site": r.get("plant_site") or "", "line": r.get("line") or "",
                    "score": score})
    out.sort(key=lambda c: (-c["score"], c["tag"]))
    return out


def resolve_equipment_reference(text, plant_site="", line=""):
    """
    Fallback equipment resolver for when the operator names a machine in plain
    language instead of by tag — e.g. "the welder on Line 1" instead of "WM-101".

    Why this exists:
        extract_equipment_id() only recognises TAG-format IDs (letters+digits).
        A natural-language reference ("the welder on Line 1") yields no tag, so
        equipment_id comes back None, no equip_tag metadata filter is applied,
        and semantic search returns the nearest-neighbour equipment instead
        (e.g. a different welding robot, or a coolant pump with 'thermal' NCRs).
        This resolver closes that gap by matching the text against the equipment
        registry (type / name), scoped by plant and line.

    Safety contract (never guesses, never regresses):
        Returns a single equip_tag ONLY when the match is UNAMBIGUOUS (exactly
        one machine matched). Returns None on no match, multiple matches, or any
        lookup error. Since 2026-10-01 plurals and small typos count as a match
        ("bottles", "botles" -> Bottle Filler); before, "Bottles aren't full
        enough" found no machine and the investigation searched every machine.
    """
    if not text:
        return None
    hits = [c for c in find_equipment_candidates(text, plant_site, line) if c["score"] > 0]
    return hits[0]["tag"] if len(hits) == 1 else None


def get_embedding(text, input_type="query"):
    """Get embedding vector using Pinecone's hosted inference API."""
    result = pc.inference.embed(
        model="multilingual-e5-large",
        inputs=[text[:8000]],
        parameters={"input_type": input_type, "truncate": "END"}
    )
    return result[0].values

SUPABASE_BUCKET = "plantmind-docs"

supabase    = create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_KEY"))
app.register_blueprint(make_trace_review_blueprint(supabase))   # Eval Insights storage
pc          = Pinecone(api_key=os.getenv("PINECONE_API_KEY"))
pine_index  = pc.Index(os.getenv("PINECONE_INDEX"))
groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))

ALLOWED = {"pdf", "docx", "txt", "csv", "mp4", "mov"}

def allowed(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED

def parse_revision(rev_str):
    try:
        return float(rev_str.strip())
    except Exception:
        return 0.0

def time_in_range(event_time, time_from, time_to):
    try:
        def _p(s):
            s = s.strip()
            # accept H:MM or HH:MM
            return datetime.strptime(s if len(s.split(":")[0]) == 2 else "0"+s, "%H:%M").time()
        et = _p(event_time)
        tf = _p(time_from)
        tt = _p(time_to)
        if tf <= tt:
            return tf <= et <= tt
        else:
            return et >= tf or et <= tt
    except Exception:
        return True

def extract_time_range(question):
    """
    Pull an explicit time window out of a natural-language shift question.

    Why this exists: the chat box only sends question text — it does NOT send
    structured time_from/time_to fields. Without this, "what happened between
    02:00 and 05:00" never set a window, the time filter never ran, and the
    model would invent timestamps to match the window it was told about.
    This parses the window from the words so the filter can actually apply it.

    Supports:
      "between 02:00 and 05:00"      -> ("02:00","05:00")
      "from 1am to 3am"              -> ("01:00","03:00")
      "before 23:00"                 -> ("00:00","23:00")
      "after 04:00"                  -> ("04:00","23:59")
    Returns (time_from, time_to) as "HH:MM", or ("","") if no window found.
    """
    if not question:
        return "", ""
    q = question.lower()

    def _norm(h, m, ap):
        h = int(h); m = int(m) if m else 0
        if ap == "pm" and h != 12: h += 12
        if ap == "am" and h == 12: h = 0
        if h > 23: h = 23
        if m > 59: m = 59
        return f"{h:02d}:{m:02d}"

    # token: 02:00 | 2:00 | 2 am | 11pm  (optional minutes, optional am/pm)
    tok = r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)?'

    m = re.search(r'\bbetween\s+' + tok + r'\s+(?:and|to|-|–)\s+' + tok, q)
    if not m:
        m = re.search(r'\bfrom\s+' + tok + r'\s+(?:to|until|till|-|–)\s+' + tok, q)
    if m:
        tf = _norm(m.group(1), m.group(2), m.group(3))
        tt = _norm(m.group(4), m.group(5), m.group(6))
        return tf, tt

    m = re.search(r'\bbefore\s+' + tok, q)
    if m:
        return "00:00", _norm(m.group(1), m.group(2), m.group(3))

    m = re.search(r'\bafter\s+' + tok, q)
    if m:
        return _norm(m.group(1), m.group(2), m.group(3)), "23:59"

    return "", ""

def extract_shift_date(question):
    """
    Pull a calendar date out of a shift question and return it as YYYY-MM-DD,
    matching how dates are written in the shift-log text.

    Why this exists: shift retrieval was not scoped by date, so a question about
    "May 20" could retrieve chunks from May 21 (which has its own in-window
    events) and the model would blend the wrong day's events into the answer.
    Scoping to the asked date keeps the answer on the right shift.

    Supports: "May 20", "20 May", "May 20 2025", "2025-05-20", "05/20".
    Returns "YYYY-MM-DD" or "" if no date found. When the question has no year,
    the year is filled with "????" — resolve_shift_year() then picks it from the
    logs themselves. (It used to default to 2025, which only worked while every
    shift log was from 2025; FL-101's 2026 logs came back as "no events".)
    """
    if not question:
        return ""
    q = question.lower()
    months = {
        "january":1,"jan":1,"february":2,"feb":2,"march":3,"mar":3,"april":4,"apr":4,
        "may":5,"june":6,"jun":6,"july":7,"jul":7,"august":8,"aug":8,
        "september":9,"sep":9,"sept":9,"october":10,"oct":10,
        "november":11,"nov":11,"december":12,"dec":12,
    }

    # 2025-05-20  or  2025/05/20
    m = re.search(r'\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b', q)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y:04d}-{mo:02d}-{d:02d}"

    # "may 20" or "may 20 2025"  /  "20 may" or "20 may 2025"
    mon_pat = "|".join(months.keys())
    m = re.search(r'\b(' + mon_pat + r')\s+(\d{1,2})(?:,?\s+(20\d{2}))?\b', q)
    if not m:
        m2 = re.search(r'\b(\d{1,2})\s+(' + mon_pat + r')(?:,?\s+(20\d{2}))?\b', q)
        if m2:
            d = int(m2.group(1)); mo = months[m2.group(2)]
            y = m2.group(3) or "????"
            return f"{y}-{mo:02d}-{d:02d}"
    if m:
        mo = months[m.group(1)]; d = int(m.group(2))
        y = m.group(3) or "????"
        return f"{y}-{mo:02d}-{d:02d}"

    return ""


def resolve_shift_year(target_date, base_filter, question_vec):
    """
    Fill in a missing year ("????-09-10") from the shift logs themselves.

    Exact lookup, not a guess: asks Pinecone for chunks whose shift_date label
    is that day in any of the last 10 years (plus next year), for the same
    machine/line filter. Uses the labels, so it doesn't depend on which top-12
    chunks a meaning-based search happened to return.

    Returns (date, other_years):
      - one year found      -> that date, []
      - several years found -> the most recent, [older years] (shown to the user)
      - none found          -> "", []   (caller answers "no logs for that day")
    If the lookup itself fails, falls back to the most recent past occurrence
    of that day, so a Pinecone hiccup never blocks the answer.
    """
    if not target_date.startswith("????"):
        return target_date, []
    mm_dd = target_date[5:]
    this_year = datetime.now().year
    candidates = [f"{y}-{mm_dd}" for y in range(this_year + 1, this_year - 10, -1)]
    try:
        f = dict(base_filter)
        f["shift_date"] = {"$in": candidates}
        res = pine_index.query(vector=question_vec, top_k=100,
                               include_metadata=True, filter=f)
        years = sorted({get_match_metadata(m).get("shift_date", "")[:4]
                        for m in res.get("matches", [])} - {""}, reverse=True)
    except Exception as e:
        print(f"[shift-date] year lookup failed, using most recent past date: {e}")
        today = datetime.now().strftime("%Y-%m-%d")
        y = this_year if f"{this_year}-{mm_dd}" <= today else this_year - 1
        return f"{y}-{mm_dd}", []
    if not years:
        return "", []
    return f"{years[0]}-{mm_dd}", years[1:]

def get_match_metadata(m):
    """Safely extract metadata from Pinecone match object or dict."""
    if isinstance(m, dict):
        return m.get("metadata", {})
    return getattr(m, "metadata", {}) or {}

def filter_shift_by_date(matches, target_date):
    """
    Keep only event lines whose date matches target_date (YYYY-MM-DD).

    Mirrors filter_shift_chunks but for date. Night-shift logs span two calendar
    dates within one batched chunk, and chunk metadata only carries the first
    row's date — so we must check the date written into each LINE, not the
    chunk's metadata. Lines with no recognizable date are kept (e.g. summary
    lines) so we don't over-filter.
    """
    if not target_date:
        return matches
    filtered = []
    for md in matches:
        text = md["metadata"].get("text", "")
        kept = []
        for line in text.split("\n"):
            d = re.search(r'\b(20\d{2}-\d{2}-\d{2})\b', line)
            if d:
                if d.group(1) == target_date:
                    kept.append(line)
            else:
                kept.append(line)
        if kept:
            md = dict(md)
            md["metadata"] = dict(md["metadata"])
            md["metadata"]["text"] = "\n".join(kept)
            filtered.append(md)
    return filtered

def get_match_score(m):
    if isinstance(m, dict):
        return m.get("score", 0)
    return getattr(m, "score", 0)

def match_to_dict(m):
    """Convert Pinecone match object to plain dict safely."""
    meta = get_match_metadata(m)
    if not isinstance(meta, dict):
        try:
            meta = dict(meta)
        except Exception:
            meta = {}
    return {
        "score":    get_match_score(m),
        "metadata": meta
    }

def filter_shift_chunks(matches, time_from, time_to):
    if not time_from or not time_to:
        return [match_to_dict(m) for m in matches]
    filtered = []
    for m in matches:
        md   = match_to_dict(m)
        text = md["metadata"].get("text", "")
        lines = text.split("\n")
        kept  = []
        for line in lines:
            # Match ONLY the event timestamp ("at HH:MM" as written by the
            # embedder). Do NOT fall back to a bare HH:MM — description/action
            # text frequently mentions other times in prose, and matching those
            # would wrongly keep out-of-window events.
            t = re.search(r'\bat (\d{1,2}:\d{2})\b', line)
            if t:
                if time_in_range(t.group(1), time_from, time_to):
                    kept.append(line)
            else:
                kept.append(line)
        if kept:
            md["metadata"]["text"] = "\n".join(kept)
            filtered.append(md)
    # G-09 fix: return empty if no events in window — do not silently return all events
    return filtered

# ── Equipment-consistency guard ────────────────────────────────────────
# Post-retrieval safety check. The regex pre-filter (extract_equipment_id)
# can MISS a tag (e.g. "x 505" — space breaks the pattern), in which case
# no equip filter is applied and semantic search returns the nearest chunks
# from ANY machine. This guard inspects what actually came back and refuses
# when the results are about the WRONG or INCONSISTENT equipment.
#
# Teaching concept: don't trust the parser — verify the sources.
def equipment_results_trustworthy(matches, requested_tag):
    """Returns (ok, reason). ok=False => do not answer."""
    if not matches:
        return False, "no_matches"
    top = matches[:5]
    tags = []
    for m in top:
        md = get_match_metadata(m)
        t = (md.get("equip_tag") or "").strip().upper()
        if t:
            tags.append(t)
    if not tags:
        return False, "untagged_results"
    distinct = set(tags)
    if requested_tag:
        rt = requested_tag.strip().upper()
        if rt not in distinct:
            return False, "requested_tag_absent"
        return True, "ok"
    if len(distinct) > 1:
        return False, "conflicting_equipment"
    return True, "ok"

def equipment_has_docs(tag):
    """
    Lightweight existence check: does this equipment have any uploaded
    documents? Used by the multi-equipment fail-closed check so we can
    refuse a comparison the moment one machine is unknown — without
    relying on retrieval scores. On error, returns True (fail-open here,
    because the downstream guards still protect the actual answer).
    """
    if not tag:
        return False
    try:
        res = (supabase.table("documents")
               .select("id")
               .eq("status", "uploaded")
               .eq("equip_tag", tag.strip().upper())
               .limit(1)
               .execute())
        return bool(res.data)
    except Exception:
        return True

# ── Pages ──────────────────────────────────────────────────────────────

@app.route("/")
def index():
    from flask import redirect
    return redirect("/chat")

@app.route("/chat")
def chat():
    return render_template("chat.html")

@app.route("/library")
def library():
    return render_template("library.html")

@app.route("/eval-insights")
def eval_insights_page():
    """Trace review page (static/trace_review.html) inside PlantMind's header.
    Traces, reviews, notes and highlights are shared: see trace_review_api.py."""
    return render_template("eval_insights.html")


@app.route("/expert-capture")
def expert_capture_page():
    """PM-IK-001 — senior-operator field capture. Always-available nav
    entry point; does not depend on any alarm state or acknowledgment flow."""
    return render_template("expert_capture.html")

# ── API ────────────────────────────────────────────────────────────────

@app.route("/gaps")
def gaps():
    return render_template("gaps.html")

@app.route("/api/gaps")
def api_gaps():
    """
    Knowledge gap analysis — which equipment has coverage gaps.
    Groups documents by equip_tag and shows which doc_types are missing.

    Teaching note: this is a pure Supabase aggregation — no LLM needed.
    The query answers "what can PlantMind actually investigate?" before
    an operator wastes time asking a question with no data behind it.
    """
    docs = supabase.table("documents")        .select("equip_tag,doc_type,plant_site,line,name,embed_status")        .eq("status", "uploaded")        .execute()

    # Derive required types dynamically from what exists in the index.
    # Any doc_type uploaded for at least 2 different equipment tags is
    # considered a "standard" type expected across all equipment.
    # This means adding a new category automatically updates gap analysis
    # without any code change.
    all_type_counts = {}
    for doc in (docs.data or []):
        tag   = (doc.get("equip_tag") or "").strip()
        dtype = doc.get("doc_type", "")
        if tag and dtype:
            if dtype not in all_type_counts:
                all_type_counts[dtype] = set()
            all_type_counts[dtype].add(tag)

    # A type is "required" if it appears for 2+ equipment tags
    # (avoids one-off uploads creating phantom requirements)
    required_types = sorted([
        dt for dt, tags in all_type_counts.items()
        if len(tags) >= 2
    ])

    # Always include core types even if only 1 equipment has them
    core_types = ["SOP", "Work Instruction", "Shift Log", "NCR"]
    for ct in core_types:
        if ct not in required_types:
            required_types.append(ct)

    # Group by equip_tag
    coverage = {}
    for doc in (docs.data or []):
        tag   = (doc.get("equip_tag") or "").strip()
        dtype = doc.get("doc_type", "Other")
        if not tag:
            continue
        if tag not in coverage:
            coverage[tag] = {
                "equip_tag":   tag,
                "plant_site":  doc.get("plant_site", ""),
                "line":        doc.get("line", ""),
                "doc_types":   [],
                "docs":        [],
                "missing":     []
            }
        if dtype not in coverage[tag]["doc_types"]:
            coverage[tag]["doc_types"].append(dtype)
        coverage[tag]["docs"].append(doc.get("name", ""))

    # Calculate missing doc types per equipment
    for tag, info in coverage.items():
        info["missing"] = [t for t in required_types if t not in info["doc_types"]]
        info["coverage_pct"] = round(
            (len([t for t in required_types if t in info["doc_types"]]) / len(required_types)) * 100
        )
        info["status"] = (
            "full"    if info["coverage_pct"] == 100 else
            "partial" if info["coverage_pct"] >= 50  else
            "minimal"
        )

    # Also find equipment mentioned in investigations with no documents
    equipment_list = list(coverage.values())
    equipment_list.sort(key=lambda x: x["coverage_pct"])

    return jsonify({
        "equipment":       equipment_list,
        "total_equipment": len(equipment_list),
        "full_coverage":   sum(1 for e in equipment_list if e["status"] == "full"),
        "partial":         sum(1 for e in equipment_list if e["status"] == "partial"),
        "minimal":         sum(1 for e in equipment_list if e["status"] == "minimal"),
        "required_types":  required_types
    })

@app.route("/api/plant-sites", methods=["GET"])
def get_plant_sites():
    result = supabase.table("plant_sites").select("*").order("name").execute()
    return jsonify({"plant_sites": result.data})

@app.route("/api/plant-sites", methods=["POST"])
def add_plant_site():
    data = request.get_json()
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Name is required"}), 400
    existing = supabase.table("plant_sites").select("id").eq("name", name).execute()
    if existing.data:
        return jsonify({"error": f"'{name}' already exists"}), 409
    result = supabase.table("plant_sites").insert({"name": name}).execute()
    return jsonify({"success": True, "plant_site": result.data[0]})


@app.route("/plant-setup")
def plant_setup():
    return render_template("plant_setup.html")

# ── Lines API ──────────────────────────────────────────────────────────────────

@app.route("/api/lines", methods=["GET"])
def get_lines():
    plant_site = request.args.get("plant_site", "")
    q = supabase.table("lines").select("*").order("name")
    if plant_site:
        q = q.eq("plant_site", plant_site)
    result = q.execute()
    return jsonify({"lines": result.data})

@app.route("/api/lines", methods=["POST"])
def add_line():
    data = request.get_json()
    name       = (data.get("name") or "").strip()
    plant_site = (data.get("plant_site") or "").strip()
    if not name or not plant_site:
        return jsonify({"error": "Name and plant_site are required"}), 400
    existing = supabase.table("lines").select("id").eq("name", name).eq("plant_site", plant_site).execute()
    if existing.data:
        return jsonify({"error": f"'{name}' already exists for this site"}), 409
    result = supabase.table("lines").insert({"name": name, "plant_site": plant_site, "active": True}).execute()
    return jsonify({"success": True, "line": result.data[0]})

@app.route("/api/lines/<line_id>", methods=["PATCH"])
def update_line(line_id):
    data = request.get_json()
    allowed = {"name", "plant_site", "active"}
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        return jsonify({"error": "No valid fields"}), 400
    result = supabase.table("lines").update(updates).eq("id", line_id).execute()
    return jsonify({"success": True, "line": result.data[0]})

# ── Equipment API ──────────────────────────────────────────────────────────────

@app.route("/api/equipment", methods=["GET"])
def get_equipment():
    plant_site = request.args.get("plant_site", "")
    line       = request.args.get("line", "")
    q = supabase.table("equipment").select("*").order("equip_tag")
    if plant_site:
        q = q.eq("plant_site", plant_site)
    if line:
        q = q.eq("line", line)
    result = q.execute()
    return jsonify({"equipment": result.data})

def _announce_equipment(row):
    """
    Tell the plant's message bus that this machine exists (or changed).

    A listener turns that into knowledge-graph facts. Plant Setup does not know
    the graph exists — it only announces.

    Runs in a background thread and swallows every error on purpose: saving a
    machine must never fail because a broker is down. If announcing fails, the
    catch-up path is: venv\\Scripts\\python.exe equipment_publisher.py --apply
    """
    def _send():
        try:
            from equipment_publisher import publish_definition
            publish_definition(row)
        except Exception as e:
            print(f"  [equipment] announce failed (machine still saved): {str(e)[:100]}")
    threading.Thread(target=_send, daemon=True).start()


@app.route("/api/equipment", methods=["POST"])
def add_equipment():
    data = request.get_json()
    equip_tag    = (data.get("equip_tag") or "").strip().upper().replace(" ", "-")
    name         = (data.get("name") or "").strip()
    plant_site   = (data.get("plant_site") or "").strip()
    line         = (data.get("line") or "").strip()
    eq_type      = (data.get("type") or "").strip()
    manufacturer = (data.get("manufacturer") or "").strip()
    if not equip_tag or not name or not plant_site or not line:
        return jsonify({"error": "equip_tag, name, plant_site and line are required"}), 400
    existing = supabase.table("equipment").select("id").eq("equip_tag", equip_tag).execute()
    if existing.data:
        return jsonify({"error": f"'{equip_tag}' already exists"}), 409
    result = supabase.table("equipment").insert({
        "equip_tag": equip_tag, "name": name, "plant_site": plant_site,
        "line": line, "type": eq_type, "manufacturer": manufacturer, "active": True
    }).execute()
    _announce_equipment(result.data[0])
    return jsonify({"success": True, "equipment": result.data[0]})

@app.route("/api/equipment/<equip_id>", methods=["PATCH"])
def update_equipment(equip_id):
    data = request.get_json()
    allowed = {"name", "type", "plant_site", "line", "manufacturer", "active"}
    updates = {k: v for k, v in data.items() if k in allowed}
    if not updates:
        return jsonify({"error": "No valid fields"}), 400
    result = supabase.table("equipment").update(updates).eq("id", equip_id).execute()
    _announce_equipment(result.data[0])
    return jsonify({"success": True, "equipment": result.data[0]})


@app.route("/api/plant-sites/<site_id>", methods=["PATCH"])
def update_plant_site(site_id):
    data = request.get_json()
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Name is required"}), 400
    result = supabase.table("plant_sites").update({"name": name}).eq("id", site_id).execute()
    return jsonify({"success": True, "plant_site": result.data[0]})

@app.route("/api/plant-sites/<site_id>", methods=["DELETE"])
def delete_plant_site(site_id):
    try:
        supabase.table("plant_sites").delete().eq("id", site_id).execute()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/lines/<line_id>", methods=["DELETE"])
def delete_line(line_id):
    try:
        supabase.table("lines").delete().eq("id", line_id).execute()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/equipment/<equip_id>", methods=["DELETE"])
def delete_equipment(equip_id):
    try:
        supabase.table("equipment").delete().eq("id", equip_id).execute()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/documents")
def api_documents():
    docs = supabase.table("documents").select("*").order("created_at", desc=True).execute()
    return jsonify({"documents": docs.data})

@app.route("/api/documents/<doc_id>", methods=["PATCH"])
def update_document(doc_id):
    data    = request.get_json()
    allowed_fields = {"plant_site", "line", "doc_type", "revision", "equip_tag"}
    updates = {k: v for k, v in data.items() if k in allowed_fields}
    if not updates:
        return jsonify({"error": "No valid fields to update"}), 400
    result = supabase.table("documents").update(updates).eq("id", doc_id).execute()
    if not result.data:
        return jsonify({"error": "Document not found"}), 404
    saved = result.data[0]
    def run_reembed():
        doc_id       = saved["id"]
        storage_path = saved.get("file_path", "")
        if not storage_path:
            return
        try:
            supabase.table("documents").update({
                "embed_status": "pending"
            }).eq("id", doc_id).execute()
            embed_document(doc_id, storage_path, saved)
            supabase.table("documents").update({
                "embed_status": "done",
                "last_embedded_at": datetime.utcnow().isoformat()
            }).eq("id", doc_id).execute()
        except Exception as e:
            supabase.table("documents").update({
                "embed_status": "failed"
            }).eq("id", doc_id).execute()
            print(f"  Re-embed failed for {doc_id}: {e}")
    threading.Thread(target=run_reembed, daemon=True).start()
    return jsonify({"success": True, "document": saved})

@app.route("/api/feedback", methods=["POST"])
def save_feedback():
    data   = request.get_json()
    record = {
        "question": data.get("question", ""),
        "answer":   data.get("answer",   ""),
        "rating":   data.get("rating",   0),
        "sources":  json.dumps(data.get("sources", [])),
    }
    supabase.table("feedback").insert(record).execute()
    return jsonify({"success": True})

@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"error": "No file selected"}), 400
    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "No file selected"}), 400
    if not allowed(file.filename):
        return jsonify({"error": f"'{file.filename}' is not supported. Accepted: PDF, DOCX, TXT, CSV, MP4"}), 400

    filename   = file.filename
    file_type  = filename.rsplit(".", 1)[1].lower()
    new_rev    = request.form.get("revision",   "1.0").strip()
    plant_site = request.form.get("plant_site", "")
    line       = request.form.get("line",       "")
    doc_type   = request.form.get("doc_type",   "SOP")
    equip_tag  = request.form.get("equip_tag",  "")

    existing = supabase.table("documents").select("*") \
        .eq("name", filename).eq("status", "uploaded").execute()
    if existing.data:
        existing_doc = existing.data[0]
        existing_rev = existing_doc.get("revision", "1.0")
        if parse_revision(new_rev) <= parse_revision(existing_rev):
            return jsonify({"error": f"'{filename}' already exists at Rev {existing_rev}. Increase the revision number to upload a new version."}), 409
        supabase.table("documents").update({"status": "archived"}).eq("id", existing_doc["id"]).execute()

    safe_rev  = new_rev.replace(".", "_")
    save_name = f"rev{safe_rev}_{filename}"

    # Upload to Supabase Storage
    file_bytes   = file.read()
    storage_path = f"documents/{save_name}"
    supabase.storage.from_(SUPABASE_BUCKET).upload(
        path=storage_path,
        file=file_bytes,
        file_options={"content-type": "application/octet-stream", "upsert": "true"}
    )

    record = {
        "name": filename, "file_type": file_type, "plant_site": plant_site,
        "line": line, "doc_type": doc_type, "revision": new_rev,
        "file_path": storage_path, "status": "uploaded", "equip_tag": equip_tag,
    }
    result = supabase.table("documents").insert(record).execute()
    saved  = result.data[0]

    was_sup = existing.data and parse_revision(new_rev) > parse_revision(existing.data[0].get("revision","1.0"))
    message = (f"Rev {new_rev} uploaded. Previous Rev {existing.data[0]['revision']} archived."
               if was_sup else f"{filename} uploaded successfully.")

    def run_embed():
        doc_id = saved["id"]
        try:
            supabase.table("documents").update({
                "embed_status": "pending"
            }).eq("id", doc_id).execute()
            embed_document(doc_id, storage_path, saved)
            supabase.table("documents").update({
                "embed_status": "done",
                "last_embedded_at": datetime.utcnow().isoformat()
            }).eq("id", doc_id).execute()
        except Exception as e:
            supabase.table("documents").update({
                "embed_status": "failed"
            }).eq("id", doc_id).execute()
            print(f"  Embed failed for {doc_id}: {e}")
    threading.Thread(target=run_embed, daemon=True).start()

    return jsonify({"success": True, "message": message, "document": saved})

# ─────────────────────────────────────────────────────────────────────────────
# RETRIEVAL — shared by /ask and the retrieval eval (Phase 1 step 1.5)
#
# Why these are separate functions: the retrieval eval must measure the REAL
# search, not a copy of it. A copy would keep measuring the old search after
# Phase 3 changes this one — and report "no change" exactly when the change
# is the thing being measured. Moved out of /ask unchanged; /ask calls them.
# ─────────────────────────────────────────────────────────────────────────────
ASK_TOP_K = 12


def resolve_ask_equipment(question, equip_tag, plant, line):
    """Which machine the question is about: explicit tag first, else detected."""
    # Normalise explicitly-passed equip_tag (e.g. "wm 101" → "WM-101")
    # so cosmetic ID variations from the UI don't bypass normalisation.
    if equip_tag:
        _norm = extract_equipment_id(equip_tag)
        if _norm:
            equip_tag = _norm

    # Auto-detect equipment ID from question if not explicitly set
    # Teaching note: operators often mention equipment in natural language
    # e.g. "P-201 is making noise" — extract and use as Pinecone filter
    if not equip_tag:
        detected = extract_equipment_id(question)
        if detected:
            equip_tag = detected
        else:
            # No tag in the text — try resolving a plain-language reference
            # ("the welder on Line 1" -> WM-101). Unambiguous matches only; if
            # this returns None, equip_tag stays empty and behaviour is unchanged.
            resolved = resolve_equipment_reference(question, plant_site=plant, line=line)
            if resolved:
                equip_tag = resolved
    return equip_tag


def build_ask_filter(mode, plant, line, equip_tag):
    """Pinecone metadata filter. Shift mode only searches CSVs, doc mode excludes CSVs."""
    filter_dict = {}
    if mode == "shift":
        filter_dict["file_type"] = {"$eq": "csv"}
        if line:
            filter_dict["line"] = {"$eq": line}
        # Batch E1: shift chunks now carry each row's own machine, so Shift
        # mode can finally honour the selected/detected equipment.
        if equip_tag:
            filter_dict["equip_tag"] = {"$eq": equip_tag}
    else:
        # Docs mode = official documents only (decision A, Batch E3).
        # Operator field captures ("expert_fix") stay in investigations,
        # where they are labelled and cross-checked against the SOP.
        filter_dict["file_type"] = {"$nin": ["csv", "expert_fix"]}
        if plant:     filter_dict["plant_site"] = {"$eq": plant}
        if line:      filter_dict["line"]       = {"$eq": line}
        if equip_tag: filter_dict["equip_tag"]  = {"$eq": equip_tag}
    return filter_dict


def retrieve_chunks(question_vec, filter_dict):
    """Top-K chunks for a question. Returns (matches, was_fallback)."""
    results  = pine_index.query(
        vector=question_vec, top_k=ASK_TOP_K, include_metadata=True,
        filter=filter_dict
    )
    matches      = results.get("matches", [])
    was_fallback = False

    # Fallback — only relax plant/line filters, NEVER drop equip_tag
    low_confidence   = not matches or matches[0]["score"] < 0.35
    has_equip_filter = bool(filter_dict.get("equip_tag"))

    if low_confidence and not has_equip_filter and len(filter_dict) > 1:
        fallback_filter = {"file_type": filter_dict["file_type"]}
        results  = pine_index.query(vector=question_vec, top_k=ASK_TOP_K, include_metadata=True, filter=fallback_filter)
        matches  = results.get("matches", [])
        was_fallback = True
    return matches, was_fallback


def ask_score_threshold(has_equip_filter):
    # Lower threshold when equip filter active — spec chunks score lower than procedure chunks
    return 0.30 if has_equip_filter else 0.35


@app.route("/api/eval/retrieve", methods=["POST"])
def eval_retrieve():
    """
    READ-ONLY. For the retrieval eval (evals/retrieval_eval.py): runs exactly
    the search /ask runs and returns the ranked chunks, WITHOUT calling any LLM.
    Costs one embedding call (Pinecone, free) and zero Groq tokens.

    Also reports whether /ask would have refused at the search stage, so a
    "the right chunk was found but the app still said No manuals found" case
    shows up as its own failure, not as a mysterious miss.

    Doc mode only for now — shift mode adds date/time scoping on top, which is
    a separate question from "did search find the right chunk".
    """
    data      = request.get_json() or {}
    question  = (data.get("question") or "").strip()
    plant     = data.get("plant_site", "")
    line      = data.get("line", "")
    mode      = data.get("mode", "doc")
    if not question:
        return jsonify({"error": "question is required"}), 400
    if mode != "doc":
        return jsonify({"error": "only mode 'doc' is supported"}), 400

    equip_tag    = resolve_ask_equipment(question, data.get("equip_tag", ""), plant, line)
    filter_dict  = build_ask_filter(mode, plant, line, equip_tag)
    question_vec = get_embedding(question)
    matches, was_fallback = retrieve_chunks(question_vec, filter_dict)

    has_equip_filter = bool(filter_dict.get("equip_tag"))
    threshold = ask_score_threshold(has_equip_filter)
    below_threshold = (not matches) or matches[0]["score"] < threshold
    trustworthy = True
    if matches and not below_threshold:
        trustworthy, _ = equipment_results_trustworthy(matches, equip_tag)

    chunks = []
    for rank, m in enumerate(matches, start=1):
        md = m.get("metadata", {}) if isinstance(m, dict) else (m.metadata or {})
        chunks.append({
            "rank":     rank,
            "id":       m["id"],
            "score":    round(m["score"], 4),
            "name":     md.get("name", ""),
            "doc_type": md.get("doc_type", ""),
            "text":     md.get("text", ""),
        })

    return jsonify({
        "equip_tag":    equip_tag,
        "was_fallback": was_fallback,
        "threshold":    threshold,
        "would_refuse": below_threshold or not trustworthy,
        "refuse_reason": ("below score threshold" if below_threshold
                          else "equipment guard" if not trustworthy else ""),
        "chunks":       chunks,
    })


@app.route("/ask", methods=["POST"])
def ask():
    data      = request.get_json()
    question  = data.get("question",   "").strip()
    plant     = data.get("plant_site", "")
    line      = data.get("line",       "")
    equip_tag = resolve_ask_equipment(question, data.get("equip_tag", ""), plant, line)
    mode      = data.get("mode",       "doc")
    time_from = data.get("time_from",  "")
    time_to   = data.get("time_to",    "")

    # If the UI didn't send an explicit window, parse one from the question.
    # The chat box sends only text, so "between 02:00 and 05:00" must be
    # extracted here — otherwise no window is applied and the model is left
    # to invent timestamps to match the range it was told about.
    #
    # IMPORTANT: a window stated in the QUESTION takes priority over the UI's
    # default range. The Shift tab sends a broad default (e.g. 22:00–06:00 for
    # "the whole night shift"); if the operator asked for a specific sub-window
    # like "between 02:00 and 05:00", that intent must win over the default.
    if mode == "shift":
        tf, tt = extract_time_range(question)
        if tf and tt:
            time_from, time_to = tf, tt
    # Date scoping: parse the asked date so retrieval results from OTHER shifts
    # don't bleed into the answer (a "May 20" question must not surface May 21).
    target_date = extract_shift_date(question) if mode == "shift" else ""

    if not question:
        def err():
            yield "NOANSWER:Please enter a question."
        return Response(stream_with_context(err()), mimetype="text/plain")

    # Never search every machine (2026-10-01): a question needs a machine, or
    # at least a selected line (line-level questions such as PPE, or a whole
    # night shift on one line, are fine). Neither -> ask the operator to pick.
    if not equip_tag and not (line or "").strip():
        def no_machine():
            yield "NOANSWER:" + NO_MACHINE_MSG
        return Response(stream_with_context(no_machine()), mimetype="text/plain")

    # ── Multi-equipment & scope-conflict fail-closed check (doc mode) ──
    # Two related failures this catches, both BEFORE retrieval:
    #  (a) Scope conflict: operator is viewing one machine (equip_tag) but
    #      asks about a different one in the question text.
    #  (b) Multi-equipment query: the question names MORE THAN ONE machine
    #      (e.g. "compare WM-101 and x-505"). If ANY named machine has no
    #      documents, we fail closed and refuse the whole thing — a partial
    #      answer that silently drops the unknown machine implies it exists.
    if mode != "shift":
        asked_ids = extract_all_equipment_ids(question)

        # (a) scope conflict — asked about a machine other than the one in view
        if equip_tag and asked_ids:
            mismatched = [a for a in asked_ids if a.upper() != equip_tag.upper()]
            if mismatched:
                other = mismatched[0]
                def no_ans_conflict():
                    yield (f"NOANSWER:\u26a0\ufe0f No manuals found for {other}.\n"
                           f"You're viewing {equip_tag}, but asked about {other}. "
                           f"Switch to {other} in the equipment selector, or check that its documents are uploaded.")
                return Response(stream_with_context(no_ans_conflict()), mimetype="text/plain")

        # (b) multi-equipment query — refuse if any named machine is unknown
        if len(asked_ids) > 1:
            unknown = [a for a in asked_ids if not equipment_has_docs(a)]
            if unknown:
                missing = unknown[0]
                def no_ans_multi():
                    yield (f"NOANSWER:\u26a0\ufe0f No manuals found for {missing}.\n"
                           f"Your question references multiple machines and I don't have documentation "
                           f"for {missing}. I won't answer part of a comparison and leave the rest — "
                           f"please ask about one machine at a time, or upload {missing}'s documents.")
                return Response(stream_with_context(no_ans_multi()), mimetype="text/plain")

    try:
        question_vec = get_embedding(question)
    except Exception as e:
        def err_stream():
            yield "NOANSWER:Search service temporarily unavailable. Please try again in a few seconds."
        return Response(stream_with_context(err_stream()), mimetype="text/plain",
                        headers={"X-Accel-Buffering": "no"})

    # Search lives in shared functions (Phase 1 step 1.5) so the retrieval eval
    # measures THIS code, not a copy that would drift when Phase 3 changes it.
    filter_dict  = build_ask_filter(mode, plant, line, equip_tag)

    # Shift date without a year ("10 September"): take the year from the logs,
    # then search only that day (plus the day before, because a night shift's
    # batch can start on the previous date). Without this, with many logs the
    # asked day may never make the top-12 and the answer says "no events".
    year_note = ""
    if mode == "shift" and target_date:
        target_date, other_years = resolve_shift_year(target_date, filter_dict, question_vec)
        if not target_date:
            _day = datetime.strptime("2000-" + extract_shift_date(question)[5:], "%Y-%m-%d").strftime("%d %B")
            def no_day():
                yield (f"NOANSWER:No shift logs were found for {_day} in any year "
                       f"for this selection. Check the date, or confirm the shift log is uploaded.")
            return Response(stream_with_context(no_day()), mimetype="text/plain")
        _prev = (datetime.strptime(target_date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        filter_dict = dict(filter_dict)
        filter_dict["shift_date"] = {"$in": [_prev, target_date]}
        if other_years:
            year_note = (f"\n\nNote: showing {target_date}. Shift logs also exist for the same day in "
                         f"{', '.join(other_years)}. Add the year to your question to see those.")

    matches, was_fallback = retrieve_chunks(question_vec, filter_dict)
    has_equip_filter = bool(filter_dict.get("equip_tag"))

    # Lower threshold when equip filter active — spec chunks score lower than procedure chunks
    score_threshold = ask_score_threshold(has_equip_filter)
    if not matches or matches[0]["score"] < score_threshold:
        def no_ans():
            if mode == "shift":
                yield "NOANSWER:No shift log events found for this time range. Check that a shift log has been uploaded for this period."
            elif equip_tag:
                # Equipment was detected but no documents exist for it
                yield "NOANSWER:" + NO_MACHINE_MSG
            else:
                yield "NOANSWER:I could not find a confident answer in the uploaded documents. Try rephrasing your question or check that the relevant document has been uploaded."
        return Response(stream_with_context(no_ans()), mimetype="text/plain")

    # ── Equipment-consistency guard (doc mode) ─────────────────────────
    # Score passed, but verify results are about the RIGHT machine.
    # Catches the "x 505" failure: regex missed the tag, semantic search
    # returned chunks from unrelated equipment, system answered anyway.
    if mode != "shift":
        trustworthy, _reason = equipment_results_trustworthy(matches, equip_tag)
        if not trustworthy:
            def no_ans_equip():
                yield "NOANSWER:" + NO_MACHINE_MSG
            return Response(stream_with_context(no_ans_equip()), mimetype="text/plain")

    # For shift mode — scope to the asked date first, then the time window
    if mode == "shift" and (target_date or (time_from and time_to)):
        matches = [match_to_dict(m) for m in matches]
        if target_date:
            matches = filter_shift_by_date(matches, target_date)
        if time_from and time_to:
            matches = filter_shift_chunks(matches, time_from, time_to)

        # Honesty guard. After scoping, decide if any REAL event line remains.
        # Date-only: any line carrying target_date. Time: any line whose event
        # timestamp is in-window. Combined: a line must satisfy both.
        def _line_qualifies(ln):
            ok_date = True
            ok_time = True
            if target_date:
                dm = re.search(r'\b(20\d{2}-\d{2}-\d{2})\b', ln)
                ok_date = bool(dm) and dm.group(1) == target_date
            if time_from and time_to:
                tm = re.search(r'\bat (\d{1,2}:\d{2})\b', ln)
                ok_time = bool(tm) and time_in_range(tm.group(1), time_from, time_to)
            return ok_date and ok_time
        has_real = any(
            _line_qualifies(ln)
            for mm in matches
            for ln in mm.get("metadata", {}).get("text", "").split("\n")
        )
        if not has_real:
            if target_date and time_from and time_to:
                _scope = f"on {target_date} between {time_from} and {time_to}"
            elif target_date:
                _scope = f"on {target_date}"
            else:
                _scope = f"between {time_from} and {time_to}"
            def no_window():
                yield (f"NOANSWER:No shift log events were recorded {_scope}. "
                       f"The log shows no activity for that period — check a different "
                       f"date or time range, or confirm the shift log is loaded.")
            return Response(stream_with_context(no_window()), mimetype="text/plain")

    context_parts = []
    sources       = []
    seen          = set()
    # Convert any remaining raw Pinecone matches to dicts. In shift mode the
    # matches were already converted and filtered above; match_to_dict is safe
    # on dicts (it reads metadata either way), so filtered text is preserved.
    matches       = [m if isinstance(m, dict) and "metadata" in m else match_to_dict(m) for m in matches]
    for m in matches:
        meta = m.get("metadata", {})
        text = meta.get("text", "")
        name = meta.get("name", "")
        rev  = meta.get("revision", "")
        key  = name + rev
        if key not in seen:
            seen.add(key)
            sources.append({
                "name":      name,
                "revision":  rev,
                "doc_type":  meta.get("doc_type",  ""),
                "equip_tag": meta.get("equip_tag", ""),
                "score":     round(m["score"], 2)
            })
        context_parts.append(f"[From {name}]:\n{text}")

    context = "\n\n".join(context_parts)

    if mode == "shift":
        time_ctx = f" between {time_from} and {time_to}" if time_from and time_to else ""
        line_ctx = f" on {line}" if line else ""
        system_prompt = (
            "You are PlantMind, a shift intelligence assistant for manufacturing plant operators. "
            "Answer questions using ONLY the provided shift log context. "
            "Format your answer as a clear bulleted list of events with timestamps where available. "
            "Group events by category: Alarms, Maintenance, Quality, Process. "
            "Be concise and factual. "
            "FORMATTING (quick lookup, not a formal report): plain text only. "
            "Do NOT use Markdown tables, bold (**), italics, or headings (#). "
            "Use simple single-level '- ' bullets; do NOT nest them. "
            "CRITICAL: Use only the exact timestamps that appear in the context. "
            "NEVER invent, adjust, or relabel a timestamp to fit a requested time window. "
            "If an event's time is outside the asked window, do not include it. "
            "If the context contains no events inside the asked window, reply exactly: "
            "'No events were recorded in that time window.' Do not summarise out-of-window events."
        )
        user_prompt = (
            f"Shift log context{line_ctx}{time_ctx}:\n\n{context}\n\n"
            f"Question: {question}\n\n"
            "Summarise the relevant shift events as a structured list with timestamps. "
            "Group by category if multiple types of events exist."
        )
    else:
        system_prompt = (
            "You are PlantMind, an AI assistant for manufacturing plant operators. "
            "Answer questions using ONLY the provided document context. "
            "Be specific and practical. Never fabricate information not in the context. "
            "FORMATTING (this is a quick lookup, not a formal report): "
            "Answer in plain text, kept short and scannable. "
            "Do NOT use Markdown tables, bold (**), italics, or headings (#). "
            "Prefer a few simple '- ' bullets or 1-2 short sentences. "
            "Do NOT nest bullets. Lead with the direct answer, then only essential detail."
        )
        user_prompt = (
            f"Context:\n\n{context}\n\n"
            f"Question: {question}\n\n"
            "Answer clearly and specifically based only on the context above."
        )

    sources_json = json.dumps(sources)

    def full_stream():
        import time as _t
        if was_fallback:
            yield "FALLBACK:"
        yield f"SOURCES:{sources_json}\n\n"
        _output = []
        _finish = None
        _usage  = None
        _qa_cap = completion_kwargs(MODEL_FAST, "qa", 800)
        _reservation = acquire(MODEL_FAST, estimate_tokens(
            [system_prompt, user_prompt],
            _qa_cap.get("max_completion_tokens") or _qa_cap.get("max_tokens") or 800))
        # Timer starts AFTER the budget queue (Phase 1 step 1.6). It used to
        # start before acquire(), so latency_ms mixed "waiting for our own
        # per-minute token budget" with "the model working" — a 76 s average
        # that was mostly queueing. End-to-end time (queue included) is still
        # measured by the evals from the outside.
        _start = _t.time()
        try:
            stream = groq_client.chat.completions.create(
                model=MODEL_FAST,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": user_prompt}
                ],
                stream=True, temperature=0.1,
                **completion_kwargs(MODEL_FAST, "qa", 800)
            )
            for chunk in stream:
                # Groq puts the REAL token counts (including hidden reasoning
                # tokens) on the final chunk. Previously ignored, so every Docs
                # and Shift answer was logged — and budgeted — as characters/4,
                # which undercounts reasoning models badly.
                if getattr(chunk, "usage", None):
                    _usage = chunk.usage
                elif getattr(getattr(chunk, "x_groq", None), "usage", None):
                    _usage = chunk.x_groq.usage
                if not chunk.choices:
                    continue
                if getattr(chunk.choices[0], "finish_reason", None):
                    _finish = chunk.choices[0].finish_reason
                delta = chunk.choices[0].delta
                # GPT-OSS reasoning models stream chain-of-thought on a separate
                # `reasoning` field. Only stream real answer content; never leak
                # reasoning tokens into the operator's chat window.
                if delta and getattr(delta, "content", None):
                    _output.append(delta.content)
                    yield delta.content
            if year_note:
                # Tell the operator which year they're seeing when others exist.
                _output.append(year_note)
                yield year_note
            log_streaming_call(
                call_type  = data.get("mode", "qa"),
                model      = MODEL_FAST,
                input_text = system_prompt + user_prompt,
                output_text= "".join(_output),
                latency_ms = int((_t.time() - _start) * 1000),
                plant_site = data.get("plant_site", ""),
                equip_tag  = equip_tag or data.get("equip_tag", ""),
                finish_reason = _finish,
                usage      = _usage,
            )
            # Settle the budget with what Groq actually counted; fall back to
            # the old estimate only if the usage chunk never arrived.
            _real_total = getattr(_usage, "total_tokens", None) if _usage else None
            settle(_reservation, _real_total or
                   (len(system_prompt + user_prompt) + len("".join(_output))) // 4)
        except Exception as e:
            settle(_reservation, None)
            log_streaming_call(
                call_type="qa", model=MODEL_FAST,
                input_text=system_prompt, output_text="",
                latency_ms=int((_t.time()-_start)*1000), error=e
            )
            yield f"Error: {e}"

    return Response(stream_with_context(full_stream()), mimetype="text/plain",
                    headers={"X-Accel-Buffering": "no"})

@app.route("/embed-all", methods=["POST"])
def embed_all():
    docs  = supabase.table("documents").select("*").eq("status", "uploaded").execute()
    total = 0
    for doc in docs.data:
        storage_path = doc.get("file_path", "")
        if storage_path:
            total += embed_document(doc["id"], storage_path, doc)
    return jsonify({"success": True, "message": f"Embedded {total} chunks from {len(docs.data)} documents"})

@app.route("/api/history", methods=["POST"])
def save_history():
    data = request.get_json()
    record = {
        "mode":       data.get("mode",       "doc"),
        "question":   data.get("question",   ""),
        "answer":     data.get("answer",     ""),
        "sources":    json.dumps(data.get("sources", [])),
        "plant_site": data.get("plant_site", ""),
        "line":       data.get("line",       ""),
        "equip_tag":  data.get("equip_tag",  ""),
    }
    result = supabase.table("chat_history").insert(record).execute()
    return jsonify({"success": True, "id": result.data[0]["id"] if result.data else None})

@app.route("/api/recent-equipment")
def recent_equipment():
    """
    Returns the 4 most recently investigated equipment tags
    for the current plant site, from chat_history.

    Falls back to all equipment tags from documents table
    if no investigation history exists yet.
    """
    plant = request.args.get("plant_site", "")
    line  = request.args.get("line", "")

    # Try chat_history first — most recently used equipment
    try:
        query = supabase.table("chat_history")            .select("equip_tag, created_at")            .eq("mode", "agent")            .neq("equip_tag", "")            .order("created_at", desc=True)            .limit(50)            .execute()

        seen = []
        recent = []
        for row in (query.data or []):
            tag = (row.get("equip_tag") or "").strip()
            if tag and tag not in seen:
                seen.append(tag)
                recent.append({"equip_tag": tag, "source": "history"})
            if len(recent) >= 4:
                break

        if recent:
            return jsonify({"equipment": recent, "source": "history"})
    except Exception as e:
        print(f"  recent-equipment history query failed: {e}")

    # Fallback — equipment from documents table filtered by context
    docs_query = supabase.table("documents")        .select("equip_tag, line, plant_site")        .eq("status", "uploaded")        .neq("equip_tag", "")

    if plant:
        docs_query = docs_query.eq("plant_site", plant)
    if line:
        docs_query = docs_query.eq("line", line)

    docs = docs_query.execute()
    seen = []
    fallback = []
    for doc in (docs.data or []):
        tag = (doc.get("equip_tag") or "").strip()
        if tag and tag not in seen:
            seen.append(tag)
            fallback.append({
                "equip_tag": tag,
                "line":      doc.get("line", ""),
                "source":    "documents"
            })
        if len(fallback) >= 4:
            break

    return jsonify({"equipment": fallback, "source": "documents"})

@app.route("/api/history", methods=["GET"])
def get_history():
    limit = request.args.get("limit", 30)
    result = supabase.table("chat_history")         .select("id, mode, question, answer, sources, plant_site, line, created_at")         .order("created_at", desc=True)         .limit(limit)         .execute()
    return jsonify({"history": result.data})

@app.route("/investigate", methods=["POST"])
def investigate():
    data     = request.get_json()
    incident = data.get("incident", "").strip()
    plant    = data.get("plant_site", "")
    line     = data.get("line", "")
    # Run record labels (run_record.py): evals send source "eval" and a
    # run_tag such as "baseline-d1-TC1"; the web page sends neither.
    run_tag  = (data.get("run_tag") or "").strip()[:100]
    source   = data.get("source") if data.get("source") in ("ui", "eval", "script") else "ui"

    if not incident:
        return jsonify({"error": "Please describe the incident"}), 400

    # Equipment: from the UI picker if sent (Batch D1), normalised the same way
    # /ask does it ("wm 101" -> "WM-101"); otherwise detected from the text.
    equip = (data.get("equip_tag") or "").strip()
    if equip:
        equip = extract_equipment_id(equip) or equip.upper()
    else:
        equip = extract_equipment_id(incident)

    # Fallback: resolve a natural-language reference ("the welder on Line 1")
    # to a concrete tag when no tag pattern was found. Without this, equip is
    # None, no equip_tag filter is applied, and semantic search drifts to the
    # nearest-neighbour machine (wrong equipment in the report). Unambiguous
    # matches only — otherwise equip stays empty and behaviour is unchanged.
    if not equip:
        equip = resolve_equipment_reference(incident, plant_site=plant, line=line)

    # No single machine: ASK, never search every machine (2026-10-01). A plant
    # has many machines; an answer from the wrong machine's manual sounds sure
    # and can be dangerous. The page shows the choices and re-sends with one.
    if not equip:
        def ask_machine():
            yield "NEEDMACHINE:" + json.dumps({"message": NO_MACHINE_MSG})
        return Response(stream_with_context(ask_machine()), mimetype="text/plain",
                        headers={"X-Accel-Buffering": "no"})

    if plant or line:
        context  = f"[Plant: {plant}, Line: {line}] "
        incident = context + incident

    # The run_id is made HERE, before the investigation starts, so it can go
    # back in a response header (X-PM-Run-Id): promptfoo saves response
    # headers in its results, which links every eval score to its run record.
    # Sent for failed runs too, since headers go out before the first chunk.
    import uuid
    run_id = str(uuid.uuid4())

    def stream():
        try:
            for chunk in investigate_incident(incident, equipment_id=equip,
                                              run_tag=run_tag, source=source,
                                              plant_site=plant, line=line,
                                              run_id=run_id):
                yield chunk
        except Exception as e:
            err = str(e)
            if "rate_limit" in err.lower() or "429" in err:
                yield "\n\nRate limit reached — Groq TPM limit hit. Please wait 60 seconds and try again."
            else:
                yield f"\n\nInvestigation error: {err}"

    return Response(stream_with_context(stream()), mimetype="text/plain",
                    headers={"X-Accel-Buffering": "no", "X-PM-Run-Id": run_id})

@app.route("/api/llm-stats", methods=["GET"])
def llm_stats():
    """
    Returns today's LLM usage stats.
    Call this anytime to see token consumption before hitting limits.
    Example: GET http://localhost:5000/api/llm-stats
    """
    stats = get_today_stats() or {}
    if isinstance(stats, dict):
        import run_record
        stats["run_record_write_failures"] = run_record.write_failures()
    return jsonify(stats)

# ─────────────────────────────────────────────────────────────────────────────
# ALERTS ROUTES — Session 11
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/alerts")
def alerts_page():
    return render_template("alerts.html")

@app.route("/api/alerts", methods=["GET"])
def get_alerts():
    try:
        result = supabase.table("chat_history")            .select("*")            .eq("mode", "proactive")            .eq("read", False)            .order("created_at", desc=True)            .limit(20)            .execute()
        return jsonify({"alerts": result.data or []})
    except Exception as e:
        return jsonify({"alerts": [], "error": str(e)})

@app.route("/api/alerts/count", methods=["GET"])
def get_alerts_count():
    try:
        result = supabase.table("chat_history")            .select("id", count="exact")            .eq("mode", "proactive")            .eq("read", False)            .execute()
        return jsonify({"count": result.count or 0})
    except Exception as e:
        return jsonify({"count": 0})

@app.route("/api/alerts/<alert_id>/dismiss", methods=["POST"])
def dismiss_alert(alert_id):
    try:
        supabase.table("chat_history")            .update({"read": True})            .eq("id", alert_id)            .execute()
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/live-events", methods=["GET"])
def get_live_events():
    try:
        equip = request.args.get("equip_tag", "")
        limit = int(request.args.get("limit", 20))
        q = supabase.table("live_events")            .select("*")            .order("created_at", desc=True)            .limit(limit)
        if equip:
            q = q.eq("equip_tag", equip)
        result = q.execute()
        return jsonify({"events": result.data or []})
    except Exception as e:
        return jsonify({"events": []})


# ─────────────────────────────────────────────────────────────────────────────
# WORK ORDERS / INVENTORY ROUTES  (M0 — read-only; approval arrives in M2)
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/work-orders")
def work_orders_page():
    return render_template("work_orders.html")


# ── Evals dashboard (read-only) ─────────────────────────────────────────────
# Shows report folders written by evals/eval_summary.py. It only DISPLAYS
# stored results (summary.json, runs.json); it never grades or calls an AI.
# Reads files, not Supabase, so a committed baseline still shows if Supabase
# is paused. Reached from the menu under the user's name (static/user_menu.js).
_EVAL_DIRS = {
    "baseline": os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "baselines", "fl101_eval"),
    "preview":  os.path.join(os.path.dirname(os.path.abspath(__file__)), "evals", "results", "summary_test"),
}
_EVAL_NAME_OK = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_langsmith_urls = {}


def _eval_folder(kind, name):
    """The report folder, or None. Names are checked so a request can never
    reach outside the two report folders."""
    if kind not in _EVAL_DIRS or not _EVAL_NAME_OK.match(name or ""):
        return None
    path = os.path.join(_EVAL_DIRS[kind], name)
    return path if os.path.isfile(os.path.join(path, "summary.json")) else None


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@app.route("/admin/evals")
def evals_page():
    return render_template("evals.html")


@app.route("/api/evals/reports")
def evals_reports():
    out = []
    for kind, base in _EVAL_DIRS.items():
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            folder = _eval_folder(kind, name)
            if not folder:
                continue
            try:
                s = _read_json(os.path.join(folder, "summary.json"))
            except Exception:
                continue
            if not isinstance(s, dict):   # older format (a plain list): skip
                continue
            out.append({"kind": kind, "name": name, "written_utc": s.get("written_utc"),
                        "repeats": s.get("repeats"), "scenarios": len(s.get("scenarios") or [])})
    out.sort(key=lambda r: (r["kind"] != "baseline", r["written_utc"] or ""), reverse=False)
    return jsonify({"reports": out})


@app.route("/api/evals/report/<kind>/<name>")
def evals_report(kind, name):
    folder = _eval_folder(kind, name)
    if not folder:
        return jsonify({"error": "report not found"}), 404
    data = _read_json(os.path.join(folder, "summary.json"))
    # The failure analysis (evals/trace_failures.py), when it has been run.
    attr = os.path.join(folder, "attribution.json")
    data["attribution"] = _read_json(attr) if os.path.isfile(attr) else None
    # What changed since an earlier report (hand-written changes.json), and
    # that report's numbers, so the page can show before -> after.
    chg = os.path.join(folder, "changes.json")
    data["changes"] = _read_json(chg) if os.path.isfile(chg) else None
    data["compare"] = None
    base = (data["changes"] or {}).get("compare_with")
    base_folder = next((f for f in (_eval_folder(k, base) for k in _EVAL_DIRS) if f), None) if base else None
    if base_folder:
        b = _read_json(os.path.join(base_folder, "summary.json"))
        b_attr = os.path.join(base_folder, "attribution.json")
        groups = _read_json(b_attr).get("groups", []) if os.path.isfile(b_attr) else []
        data["compare"] = {"name": base, "dimensions": b.get("dimensions"),
                           "groups": {g["type"]: g for g in groups}}
    return jsonify(data)


@app.route("/api/evals/run/<kind>/<name>/<run_id>")
def evals_run(kind, name, run_id):
    """One run's evidence from the frozen runs.json: the report, the pieces it
    read, the graph warnings, its timeline, plus a LangSmith link if possible."""
    folder = _eval_folder(kind, name)
    if not folder or not _EVAL_NAME_OK.match(run_id or ""):
        return jsonify({"error": "run not found"}), 404
    runs_path = os.path.join(folder, "runs.json")
    rec = (_read_json(runs_path) if os.path.isfile(runs_path) else {}).get(run_id)
    if not rec:
        return jsonify({"error": "no run record saved for this answer"}), 404
    summ, det = rec.get("summary") or {}, rec.get("details") or {}
    trace = summ.get("langsmith_trace_id")
    if trace and trace not in _langsmith_urls:
        try:   # one small API call, only when a run is opened
            from langsmith import Client
            c = Client()
            _langsmith_urls[trace] = c.get_run_url(run=c.read_run(trace))
        except Exception:
            _langsmith_urls[trace] = None
    return jsonify({
        "run_id": run_id,
        "summary": {k: summ.get(k) for k in (
            "run_tag", "status", "criticality", "confidence", "fault_matched", "match_confidence",
            "graph_source", "agents_used", "tokens_total", "cost_usd", "total_ms", "git_commit",
            "code_hash", "model_fast", "model_deep")},
        "report": det.get("report"),
        "pieces": [{k: p.get(k) for k in ("step", "doc_type", "document", "rank", "score", "reranked", "text")}
                   for p in det.get("pieces") or []],
        "graph_warnings": det.get("graph_warnings") or [],
        "sources_cited": det.get("sources_cited") or [],
        "events": det.get("events") or [],
        "langsmith_url": _langsmith_urls.get(trace),
    })


def _equip_context(equip_tag):
    """Look up plant_site/line for an equip_tag from the equipment config table.
    Plant/line are NOT stored on work_orders/parts — derived here so the
    equipment table is the single source of truth."""
    try:
        res = (supabase.table("equipment")
               .select("plant_site,line")
               .eq("equip_tag", equip_tag)
               .limit(1)
               .execute())
        if res.data:
            return {"plant_site": res.data[0].get("plant_site", ""),
                    "line":       res.data[0].get("line", "")}
    except Exception:
        pass
    return {"plant_site": "", "line": ""}


@app.route("/api/work-orders", methods=["GET"])
def get_work_orders():
    try:
        equip  = request.args.get("equip_tag", "")
        status = request.args.get("status", "")
        q = (supabase.table("work_orders")
             .select("*")
             .order("created_at", desc=True)
             .limit(50))
        if equip:
            q = q.eq("equip_tag", equip)
        if status:
            q = q.eq("status", status)
        rows = q.execute().data or []

        ctx_cache = {}
        for w in rows:
            tag = w.get("equip_tag", "")
            if tag and tag not in ctx_cache:
                ctx_cache[tag] = _equip_context(tag)
            ctx = ctx_cache.get(tag, {"plant_site": "", "line": ""})
            w["plant_site"] = ctx["plant_site"]
            w["line"]       = ctx["line"]

        # Resolve assigned_technician id -> name for display
        tech_ids = list({w.get("assigned_technician") for w in rows if w.get("assigned_technician")})
        tech_names = {}
        if tech_ids:
            try:
                tres = supabase.table("technicians").select("id,name").in_("id", tech_ids).execute()
                tech_names = {t["id"]: t.get("name") for t in (tres.data or [])}
            except Exception:
                pass
        for w in rows:
            w["technician_name"] = tech_names.get(w.get("assigned_technician"))

        return jsonify({"work_orders": rows})
    except Exception as e:
        return jsonify({"work_orders": [], "error": str(e)})


@app.route("/api/technicians", methods=["GET"])
def get_technicians():
    """Active technicians (optionally filtered by line) for the edit dropdown."""
    try:
        line = request.args.get("line", "")
        q = supabase.table("technicians").select("*").eq("active", True).order("name")
        if line:
            q = q.eq("line", line)
        rows = q.execute().data or []
        for r in rows:
            sk = r.get("skills")
            if isinstance(sk, str):
                try: r["skills"] = json.loads(sk)
                except Exception: r["skills"] = []
        return jsonify({"technicians": rows})
    except Exception as e:
        return jsonify({"technicians": [], "error": str(e)})


@app.route("/api/work-orders/count", methods=["GET"])
def get_work_orders_count():
    """Count of work orders awaiting human approval — for the nav badge (M2)."""
    try:
        result = (supabase.table("work_orders")
                  .select("id", count="exact")
                  .eq("status", "pending_approval")
                  .execute())
        return jsonify({"count": result.count or 0})
    except Exception:
        return jsonify({"count": 0})


@app.route("/api/inventory", methods=["GET"])
def get_inventory():
    try:
        equip = request.args.get("equip_tag", "")
        q = supabase.table("parts_inventory").select("*").order("sku")
        if equip:
            # this equipment's parts PLUS shared consumables (equip_tag is null)
            q = q.or_(f"equip_tag.eq.{equip},equip_tag.is.null")
        parts = q.execute().data or []

        for p in parts:
            qty = p.get("qty_on_hand") or 0
            rop = p.get("reorder_point") or 0
            p["needs_reorder"] = qty <= rop

        return jsonify({"parts": parts})
    except Exception as e:
        return jsonify({"parts": [], "error": str(e)})


@app.route("/api/draft-work-order", methods=["POST"])
def draft_work_order_route():
    """M1 — turn a finished investigation report into a DRAFT work order
    (status 'pending_approval') via the separate work-order agent.
    Drafts only: no approval, no execution (those are M2/M3)."""
    try:
        data         = request.get_json() or {}
        report_text  = (data.get("report") or "").strip()
        equip_tag    = (data.get("equip_tag") or "").strip()
        incident_ref = data.get("incident_ref")
        line_hint    = data.get("line", "")

        if not report_text:
            return jsonify({"error": "No investigation report provided"}), 400
        if not equip_tag:
            equip_tag = extract_equipment_id(report_text)
        if not equip_tag:
            return jsonify({"error": "Could not determine equipment for this work order"}), 400

        wo = draft_work_order(report_text, equip_tag,
                              incident_ref=incident_ref, line_hint=line_hint)
        return jsonify({"success": True, "work_order": wo})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── M2: human-in-the-loop — edit (draft only) / approve / reject ──────────────

def _audit(work_order_id, event_type, actor, detail=None):
    try:
        supabase.table("wo_audit").insert({
            "work_order_id": work_order_id,
            "event_type":    event_type,
            "actor":         actor,
            "detail":        detail or {},
        }).execute()
    except Exception:
        pass


def _get_wo(wo_id):
    res = supabase.table("work_orders").select("*").eq("id", wo_id).limit(1).execute()
    return (res.data or [None])[0]


@app.route("/api/work-orders/<wo_id>", methods=["PATCH"])
def edit_work_order(wo_id):
    """Edit a DRAFT work order. Allowed only while status == pending_approval.
    Title/parts(qty)/technician/downtime are editable; cost + tier ALWAYS
    recomputed in Python from the parts — never taken from the request."""
    try:
        wo = _get_wo(wo_id)
        if not wo:
            return jsonify({"error": "Work order not found"}), 404
        if wo.get("status") != "pending_approval":
            return jsonify({"error": "Only draft (pending_approval) work orders can be edited"}), 409

        data = request.get_json() or {}
        updates = {}

        if "title" in data:
            updates["title"] = (data.get("title") or "").strip()
        if "summary" in data:
            updates["summary"] = data.get("summary") or ""
        if "assigned_technician" in data:
            updates["assigned_technician"] = data.get("assigned_technician")

        # Parts / downtime drive a cost + tier recompute (guardrail).
        parts        = data.get("parts", wo.get("parts") or [])
        downtime_min = int(data.get("est_downtime_min", wo.get("est_downtime_min") or 60))
        priced_parts, est_cost, tier, approver_role = price_and_cost(parts, downtime_min)
        updates["parts"]            = priced_parts
        updates["est_downtime_min"] = downtime_min
        updates["est_cost_usd"]     = est_cost
        updates["approval_tier"]    = tier
        updates["edited_at"]        = datetime.utcnow().isoformat()

        supabase.table("work_orders").update(updates).eq("id", wo_id).execute()
        _audit(wo_id, "edited", data.get("actor", "human"),
               {"changes": list(updates.keys()), "new_cost_usd": est_cost, "new_tier": tier})

        out = _get_wo(wo_id)
        if out:
            out["approver_role"] = approver_role
        return jsonify({"success": True, "work_order": out})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/work-orders/<wo_id>/approve", methods=["POST"])
def approve_work_order(wo_id):
    """Approve a DRAFT work order: pending_approval -> approved.
    The human approval gate. Nothing executes here (execution is M3)."""
    try:
        wo = _get_wo(wo_id)
        if not wo:
            return jsonify({"error": "Work order not found"}), 404
        if wo.get("status") != "pending_approval":
            return jsonify({"error": "Only pending_approval work orders can be approved"}), 409

        data       = request.get_json() or {}
        approver   = data.get("approved_by", "Shift Supervisor")
        updates = {"status": "approved", "approved_by": approver, "approved_at": datetime.utcnow().isoformat()}
        supabase.table("work_orders").update(updates).eq("id", wo_id).execute()
        _audit(wo_id, "approved", approver,
               {"tier": wo.get("approval_tier"), "est_cost_usd": wo.get("est_cost_usd")})

        return jsonify({"success": True, "work_order": _get_wo(wo_id)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/work-orders/<wo_id>/reject", methods=["POST"])
def reject_work_order(wo_id):
    """Reject a DRAFT work order: pending_approval -> rejected (terminal)."""
    try:
        wo = _get_wo(wo_id)
        if not wo:
            return jsonify({"error": "Work order not found"}), 404
        if wo.get("status") != "pending_approval":
            return jsonify({"error": "Only pending_approval work orders can be rejected"}), 409

        data   = request.get_json() or {}
        reason = (data.get("reason") or "").strip()
        actor  = data.get("actor", "human")
        updates = {"status": "rejected", "rejected_reason": reason}
        supabase.table("work_orders").update(updates).eq("id", wo_id).execute()
        _audit(wo_id, "rejected", actor, {"reason": reason})

        return jsonify({"success": True, "work_order": _get_wo(wo_id)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─────────────────────────────────────────────────────────────────────────────
# EXPERT FIX CAPTURE ROUTES (PM-IK-001)
# ─────────────────────────────────────────────────────────────────────────────
# Always-available capture flow (nav button "Capture knowledge"), deliberately
# NOT wired to any alarm-acknowledge/resolve lifecycle — see CONTEXT.md
# discussion history. Operator picks the equipment/alarm themselves, records
# a voice note, reviews the transcript, reviews an LLM-structured card, then
# confirms. Confirmed fixes are embedded into Pinecone as doc_type
# "Expert Fix" and become a fifth searchable source for the investigation
# pipeline (see multi_agent.py: run_expert_fix_agent).

from embedder import embed_expert_fix

EXPERT_FIX_STRUCTURE_PROMPT = """You structure a senior operator's spoken field report into a
clean record for PlantMind's knowledge base. You are given a transcript of what the operator
said. The operator was NOT asked to pick equipment from a list first — they just talked, so
you must also identify which equipment they're describing from the transcript itself.

CRITICAL RULE — never invent or infer content the transcript does not support. If the
transcript does not clearly state a field, return an empty string "" for that field. Do not
pad thin input with plausible-sounding detail. A sparse transcript should produce a sparse,
honest result — that is correct behaviour, not a failure.

EQUIPMENT TAG EXTRACTION:
- equip_tag_candidate: the equipment tag as the operator said it, normalised to the plant's
  format (uppercase, hyphenated — e.g. "wm one oh one" or "WM 101" both become "WM-101").
  Empty string if no equipment was named at all.

FIX SHAPE — decide which of three shapes this fix actually is, do not force a mismatch:
- "steps": the operator described an ordered sequence of concrete actions (with or without
  exact numeric values) that another person could follow to reproduce the fix. Populate
  fix_steps as an ordered array of short, imperative strings, e.g.
  ["Open the tension dial cover", "Reset tension from 18 to 22", "Run one test weld"].
  Keep each step to what the operator actually said — do not add steps they didn't mention.
- "diagnostic": the operator described a symptom, signal, or observation that explains WHAT
  the problem was, but not a repeatable action sequence (e.g. "the grinding sound meant it
  was the bearing, not the belt"). Leave fix_steps as an empty array; put the description in
  what_fixed_it as plain text.
- "insufficient": the operator's account is too thin to reproduce or even use as a diagnostic
  lead (e.g. "I just knew from experience" with no further detail). Leave fix_steps empty;
  put whatever they did say into what_fixed_it so it isn't lost, however small.

Extract exactly these fields:
- equip_tag_candidate: as defined above
- what_was_different: what was different/unusual about this occurrence (root cause detail)
- fix_shape: "steps" | "diagnostic" | "insufficient", as defined above
- fix_steps: ordered array of strings, ONLY when fix_shape is "steps", otherwise []
- what_fixed_it: plain-text description of the fix — always populate this as a human-readable
  summary regardless of fix_shape, even when fix_steps is also populated
- when_it_applies: any stated conditions under which this fix applies (e.g. "only after
  liner replacement") — empty string if the operator didn't state a condition
- sop_gap_identified: true only if the operator explicitly said the SOP/procedure doesn't
  cover this, is wrong, or is missing something — otherwise false
- sop_gap_reason: one sentence on what the SOP misses, ONLY if sop_gap_identified is true,
  otherwise empty string

Respond with ONLY a JSON object, nothing else, no markdown fences:
{"equip_tag_candidate": "WM-101", "what_was_different": "...", "fix_shape": "steps",
 "fix_steps": ["...", "..."], "what_fixed_it": "...", "when_it_applies": "...",
 "sop_gap_identified": true, "sop_gap_reason": "..."}"""


_WORD_TO_DIGIT = {
    "ZERO": "0", "OH": "0", "O": "0",
    "ONE": "1", "TWO": "2", "THREE": "3", "FOUR": "4", "FIVE": "5",
    "SIX": "6", "SEVEN": "7", "EIGHT": "8", "NINE": "9",
}


def _words_to_digits(text):
    """
    Converts spelled-out digits to numerals before matching, so a spoken
    tag like "V two oh one" becomes "V 2 0 1" instead of staying stuck as
    words that will never string-match "V-201". Whisper frequently spells
    numbers out in speech even when the underlying tag is numeric, so this
    has to run BEFORE simplification/matching, not after.
    """
    words = re.split(r"(\W+)", text.upper())
    return "".join(_WORD_TO_DIGIT.get(w, w) for w in words)


def _simplify_tag(s):
    return re.sub(r"[^A-Z0-9]", "", _words_to_digits(s or "").upper())


def _normalise_candidate_tag(raw_tag, known_tags):
    """
    Validates an LLM-extracted equipment tag candidate against the plant's
    real, known equipment tags before it's ever treated as confirmed.

    This exists because search_expert_fixes filters on equip_tag with an
    EXACT match — there is no fuzzy fallback at retrieval time. A candidate
    that's close-but-not-exact (e.g. "WM101" vs "WM-101", or "Vee two oh
    one" vs "V-201") would silently make this fix unfindable forever, with
    no error anywhere. So matching runs in three tiers, each one a fallback
    for the last:

      "exact"  — candidate matches a known tag after digit-word conversion
                 and punctuation stripping. Highest confidence -- accepted
                 with no operator prompt needed.
      "fuzzy"  — no exact match, but one known tag is a close string match
                 (handles partial mishears / extra or dropped characters).
                 Accepted, but the UI flags it for a quick confirm rather
                 than silently trusting a guess.
      "none"   — no exact or fuzzy match found. The raw candidate is still
                 returned (better than nothing) but must be confirmed or
                 corrected by the operator before it's trustworthy.

    Returns (matched_tag, confidence) where confidence is one of the three
    strings above.
    """
    if not raw_tag:
        return "", "none"

    simplified_candidate = _simplify_tag(raw_tag)
    simplified_known = {_simplify_tag(t): t for t in known_tags}

    if simplified_candidate in simplified_known:
        return simplified_known[simplified_candidate], "exact"

    if simplified_known:
        close = difflib.get_close_matches(
            simplified_candidate, simplified_known.keys(), n=1, cutoff=0.72
        )
        if close:
            return simplified_known[close[0]], "fuzzy"

    return raw_tag.strip().upper(), "none"


def _get_known_equipment(days=90, limit=500):
    """
    Shared source of truth for 'what equipment tags actually exist and are
    active right now' -- used by the equipment-list endpoint (edit fallback
    UI), the Whisper vocabulary prompt (transcription), and tag matching
    (structuring). One query, three consumers, so they can never drift out
    of sync with each other.
    """
    cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
    result = (supabase.table("live_events")
              .select("equip_tag, plant_site, line")
              .gte("created_at", cutoff)
              .limit(limit)
              .execute())
    seen = set()
    tags = []
    for row in (result.data or []):
        tag = (row.get("equip_tag") or "").strip().upper()
        if not tag or tag in seen:
            continue
        seen.add(tag)
        tags.append({"equip_tag": tag, "plant_site": row.get("plant_site", ""), "line": row.get("line", "")})
    tags.sort(key=lambda t: t["equip_tag"])
    return tags


@app.route("/api/expert-fixes/equipment-list", methods=["GET"])
def expert_fix_equipment_list():
    """
    Powers the "Edit" fallback on the recording screen — used only when the
    auto-extracted tag needs correcting, not as a gate before recording.
    Pulls distinct equip_tags from live_events (last 90 days) so the list
    stays relevant to equipment that's actually active, rather than every
    tag that's ever existed in the plant.
    """
    try:
        return jsonify({"equipment": _get_known_equipment()})
    except Exception as e:
        print(f"  [expert-fix] equipment-list error: {e}")
        return jsonify({"equipment": []})


def _build_vocabulary_prompt(max_chars=800):
    """
    Whisper's `prompt` parameter accepts up to ~224 tokens of context that
    biases transcription toward expected vocabulary -- e.g. it's the
    difference between hearing "Vee two oh one" and correctly transcribing
    "V-201". Scoped to recently-active equipment (same source as the edit
    fallback list) rather than the full plant registry, so it stays well
    under budget even at a large site, and stays relevant rather than
    diluted by equipment nobody's touched in months.
    """
    try:
        tags = [e["equip_tag"] for e in _get_known_equipment()]
    except Exception:
        tags = []
    if not tags:
        return ""
    prompt = "Vocabulary: " + ", ".join(tags)
    return prompt[:max_chars]


@app.route("/api/expert-fixes/transcribe", methods=["POST"])
def expert_fix_transcribe():
    """
    Accepts a recorded audio file (multipart form, field name 'audio') and
    returns the Whisper transcript. No fields are saved here — this is a
    pure transcription step; nothing persists until /save is called.
    """
    if "audio" not in request.files:
        return jsonify({"error": "No audio file provided"}), 400
    audio_file = request.files["audio"]
    if audio_file.filename == "":
        return jsonify({"error": "No audio file provided"}), 400

    import time as _t
    _start = _t.time()
    try:
        transcript = groq_client.audio.transcriptions.create(
            file=(audio_file.filename or "recording.webm", audio_file.read()),
            model="whisper-large-v3",
            prompt=_build_vocabulary_prompt(),
        )
        text = getattr(transcript, "text", "") or ""
        log_non_token_call("transcribe", "whisper-large-v3", int((_t.time() - _start) * 1000))
        return jsonify({"transcript": text.strip()})
    except Exception as e:
        log_non_token_call("transcribe", "whisper-large-v3", int((_t.time() - _start) * 1000), error=e)
        print(f"  [expert-fix] transcription error: {e}")
        return jsonify({"error": "Transcription failed. Please try recording again."}), 500


@app.route("/api/expert-fixes/structure", methods=["POST"])
def expert_fix_structure():
    """
    Takes a (possibly operator-edited) transcript and returns:
      - the LLM-structured card fields (adaptive fix_shape/fix_steps)
      - an auto-detected, canonically-normalised equipment tag candidate

    Talk-first design: the operator never picked equipment beforehand, so
    this is the ONE place equipment gets identified — from what they said,
    not from a list they browsed. Structuring only; nothing is saved here.
    """
    data       = request.get_json() or {}
    transcript = (data.get("transcript") or "").strip()

    if not transcript:
        return jsonify({"error": "No transcript provided"}), 400

    user_prompt = f"""Operator's transcript:
\"\"\"{transcript}\"\"\"

Structure this into the required JSON fields, including identifying the equipment tag."""

    try:
        _kw = completion_kwargs(MODEL_DEEP, "orchestrator", 500)
        _res = acquire(MODEL_DEEP, estimate_tokens(
            [EXPERT_FIX_STRUCTURE_PROMPT, user_prompt],
            _kw.get("max_completion_tokens") or _kw.get("max_tokens") or 500))
        try:
            response = log_llm_call(
                fn=lambda: groq_client.chat.completions.create(
                    model=MODEL_DEEP,
                    messages=[
                        {"role": "system", "content": EXPERT_FIX_STRUCTURE_PROMPT},
                        {"role": "user",   "content": user_prompt}
                    ],
                    temperature=0.1,
                    **_kw
                ),
                call_type="expert_fix_structure", model=MODEL_DEEP)
            settle(_res, usage_from_response(response))
        except Exception:
            settle(_res, None)
            raise
        raw = response.choices[0].message.content or ""
        structured = extract_json(raw)
    except Exception as e:
        print(f"  [expert-fix] structuring error: {e}")
        # Fail soft — operator can still confirm with a manually-filled card
        # rather than losing their whole recording over an LLM hiccup.
        structured = {
            "equip_tag_candidate": "", "what_was_different": "",
            "fix_shape": "insufficient", "fix_steps": [], "what_fixed_it": "",
            "when_it_applies": "", "sop_gap_identified": False, "sop_gap_reason": ""
        }

    # Validate the extracted tag against real, known equipment tags before
    # it's treated as confirmed — see _normalise_candidate_tag docstring
    # for why this matters (exact-match retrieval downstream).
    raw_candidate = structured.get("equip_tag_candidate", "") or ""
    try:
        known_tags = [e["equip_tag"] for e in _get_known_equipment()]
    except Exception:
        known_tags = []
    equip_tag, tag_confidence = _normalise_candidate_tag(raw_candidate, known_tags)

    fix_shape = structured.get("fix_shape") or "diagnostic"
    if fix_shape not in ("steps", "diagnostic", "insufficient"):
        fix_shape = "diagnostic"
    fix_steps = structured.get("fix_steps") or []
    if fix_shape != "steps":
        fix_steps = []

    return jsonify({
        "equip_tag":             equip_tag,
        "equip_tag_confidence":  tag_confidence,             # "exact" | "fuzzy" | "none"
        "equip_tag_confirmed":   tag_confidence != "none",   # kept for simpler UI checks
        "what_was_different":    structured.get("what_was_different", "") or "",
        "fix_shape":             fix_shape,
        "fix_steps":             fix_steps,
        "what_fixed_it":         structured.get("what_fixed_it", "") or "",
        "when_it_applies":       structured.get("when_it_applies", "") or "",
        "sop_gap_identified":    bool(structured.get("sop_gap_identified", False)),
        "sop_gap_reason":        structured.get("sop_gap_reason", "") or "",
    })


@app.route("/api/expert-fixes/save", methods=["POST"])
def expert_fix_save():
    """
    Final confirm step. Accepts multipart form data (so the optional photo
    can ride along in the same request):
      equip_tag, equip_tag_source ("auto"/"edited"), plant_site, line,
      alarm_id, alarm_description (all alarm fields now optional — talk-first
      flow is not anchored to a specific alarm event),
      captured_by_name, captured_by_role, raw_transcript,
      what_was_different, fix_shape, fix_steps (JSON-encoded array string),
      what_fixed_it, when_it_applies,
      sop_gap_identified ("true"/"false"), sop_gap_reason,
      photo (optional file)

    Inserts the row, uploads the photo if present, then embeds into
    Pinecone in a background thread (mirrors the existing /upload pattern)
    so the operator gets an immediate response rather than waiting on
    the embedding call.
    """
    form = request.form
    equip_tag = (form.get("equip_tag") or "").strip().upper()
    captured_by_name = (form.get("captured_by_name") or "").strip()
    raw_transcript   = (form.get("raw_transcript") or "").strip()

    if not equip_tag:
        return jsonify({"error": "Equipment tag is required — please confirm which equipment this is"}), 400
    if not captured_by_name:
        return jsonify({"error": "Captured-by name is required"}), 400
    if not raw_transcript:
        return jsonify({"error": "A transcript is required — please record your fix"}), 400

    photo_path = None
    photo_file = request.files.get("photo")
    if photo_file and photo_file.filename:
        try:
            ext = photo_file.filename.rsplit(".", 1)[-1].lower() if "." in photo_file.filename else "jpg"
            photo_path = f"expert-fix-photos/{equip_tag}_{int(datetime.utcnow().timestamp())}.{ext}"
            supabase.storage.from_(SUPABASE_BUCKET).upload(
                path=photo_path,
                file=photo_file.read(),
                file_options={"content-type": photo_file.mimetype or "image/jpeg", "upsert": "true"}
            )
        except Exception as e:
            print(f"  [expert-fix] photo upload failed (continuing without photo): {e}")
            photo_path = None

    sop_gap_raw = (form.get("sop_gap_identified") or "false").strip().lower()

    fix_shape = (form.get("fix_shape") or "diagnostic").strip().lower()
    if fix_shape not in ("steps", "diagnostic", "insufficient"):
        fix_shape = "diagnostic"

    fix_steps = []
    if fix_shape == "steps":
        try:
            fix_steps = json.loads(form.get("fix_steps") or "[]")
            if not isinstance(fix_steps, list):
                fix_steps = []
            fix_steps = [str(s).strip() for s in fix_steps if str(s).strip()]
        except Exception as e:
            print(f"  [expert-fix] fix_steps parse error (continuing with empty steps): {e}")
            fix_steps = []

    equip_tag_source = (form.get("equip_tag_source") or "auto").strip().lower()
    if equip_tag_source not in ("auto", "edited"):
        equip_tag_source = "auto"

    # NEW Session 15 — optional operator judgment call: "this matters even
    # if nobody else has found it yet". Does NOT get stored on the fix row
    # itself (nothing about the capture flow changes) -- it only decides
    # whether the background clustering step below creates a solo
    # graph_candidate instead of doing nothing when no match is found.
    flagged_critical = (form.get("flagged_critical") or "false").strip().lower() in ("true", "1", "yes")

    record = {
        "equip_tag":           equip_tag,
        "equip_tag_source":    equip_tag_source,
        "plant_site":          form.get("plant_site", "") or "",
        "line":                form.get("line", "") or "",
        "alarm_id":            form.get("alarm_id") or None,
        "alarm_description":   form.get("alarm_description", "") or "",
        "captured_by_name":    captured_by_name,
        "captured_by_role":    form.get("captured_by_role", "") or "",
        "raw_transcript":      raw_transcript,
        "what_was_different":  form.get("what_was_different", "") or "",
        "fix_shape":           fix_shape,
        "fix_steps":           fix_steps,
        "what_fixed_it":       form.get("what_fixed_it", "") or "",
        "when_it_applies":     form.get("when_it_applies", "") or "",
        "sop_gap_identified":  sop_gap_raw in ("true", "1", "yes"),
        "sop_gap_reason":      form.get("sop_gap_reason", "") or "",
        "photo_path":          photo_path,
        "embed_status":        "pending",
    }

    try:
        result = supabase.table("expert_fixes").insert(record).execute()
        saved  = result.data[0] if result.data else None
    except Exception as e:
        # Never let a DB error fall through to Flask's default HTML error
        # page -- the frontend does response.json() and a stray HTML page
        # breaks with a cryptic "Unexpected token '<'" instead of a real
        # message. A common real-world cause: the table was created before
        # a later column (fix_shape/fix_steps/equip_tag_source) existed --
        # see the ALTER TABLE ADD COLUMN IF NOT EXISTS block in the schema.
        print(f"  [expert-fix] save insert failed: {e}")
        return jsonify({"error": "Could not save the fix — the database rejected it. "
                                  "If this keeps happening, check that expert_fixes has all "
                                  "required columns (see sql_04_expert_fixes.sql)."}), 500

    if not saved:
        return jsonify({"error": "Could not save the fix. Please try again."}), 500

    fix_id = saved["id"]

    def run_embed():
        try:
            success = embed_expert_fix(fix_id, saved)
            supabase.table("expert_fixes").update({
                "embed_status":     "done" if success else "failed",
                "last_embedded_at": datetime.utcnow().isoformat(),
            }).eq("id", fix_id).execute()
        except Exception as e:
            print(f"  [expert-fix] background embed failed for {fix_id}: {e}")
            try:
                supabase.table("expert_fixes").update({"embed_status": "failed"}).eq("id", fix_id).execute()
            except Exception:
                pass

    threading.Thread(target=run_embed, daemon=True).start()

    # NEW Session 15 — background pattern-clustering check. Deliberately
    # separate thread from run_embed above: this needs the fix's Pinecone
    # vector to exist to compare against others, but must never block or
    # slow down the operator's save response either way.
    def run_clustering():
        try:
            _cluster_new_fix(fix_id, saved, flagged_critical)
        except Exception as e:
            print(f"  [graph-candidate] clustering check failed for {fix_id}: {e}")

    threading.Thread(target=run_clustering, daemon=True).start()

    # Stats for the confirmation-screen counter ("N saved / N cited")
    try:
        stats = supabase.rpc("expert_fix_operator_stats", {"operator_name": captured_by_name}).execute()
        row = (stats.data or [{}])[0]
        saved_count = row.get("saved_count", 1)
        cited_count = row.get("cited_count", 0)
    except Exception as e:
        print(f"  [expert-fix] stats lookup failed: {e}")
        saved_count, cited_count = 1, 0

    return jsonify({
        "success":     True,
        "fix":         saved,
        "saved_count": saved_count,
        "cited_count": cited_count,
    })


@app.route("/api/expert-fixes/stats", methods=["GET"])
def expert_fix_stats():
    """Standalone stats lookup — used if the confirm screen is reopened
    later without a fresh /save call (e.g. after 'capture another')."""
    name = (request.args.get("name") or "").strip()
    if not name:
        return jsonify({"saved_count": 0, "cited_count": 0})
    try:
        stats = supabase.rpc("expert_fix_operator_stats", {"operator_name": name}).execute()
        row = (stats.data or [{}])[0]
        return jsonify({
            "saved_count": row.get("saved_count", 0),
            "cited_count": row.get("cited_count", 0),
        })
    except Exception as e:
        print(f"  [expert-fix] stats error: {e}")
        return jsonify({"saved_count": 0, "cited_count": 0})


@app.route("/api/expert-fixes/mine", methods=["GET"])
def expert_fix_mine():
    """
    Lists an operator's own captures, most recent first. Powers the
    capture page's list-first landing view — until this existed, a
    confirmed capture just disappeared from view with no way to look
    back at what you'd saved or how it's being used.
    """
    name  = (request.args.get("name") or "").strip()
    limit = int(request.args.get("limit", 50))
    if not name:
        return jsonify({"fixes": []})
    try:
        result = (supabase.table("expert_fixes")
                  .select("id, equip_tag, plant_site, line, what_was_different, "
                          "fix_shape, fix_steps, what_fixed_it, when_it_applies, "
                          "sop_gap_identified, sop_gap_reason, times_cited, "
                          "last_cited_at, captured_at")
                  .eq("captured_by_name", name)
                  .order("captured_at", desc=True)
                  .limit(limit)
                  .execute())
        return jsonify({"fixes": result.data or []})
    except Exception as e:
        print(f"  [expert-fix] mine list error: {e}")
        return jsonify({"fixes": []})


@app.route("/api/expert-fixes/<fix_id>", methods=["GET"])
def expert_fix_get_one(fix_id):
    """Fetch one fix's full detail — used to populate the edit form."""
    try:
        result = (supabase.table("expert_fixes")
                  .select("*")
                  .eq("id", fix_id)
                  .execute())
        rows = result.data or []
        if not rows:
            return jsonify({"error": "Capture not found"}), 404
        return jsonify({"fix": rows[0]})
    except Exception as e:
        print(f"  [expert-fix] get-one error: {e}")
        return jsonify({"error": "Could not load this capture"}), 500


@app.route("/api/expert-fixes/<fix_id>", methods=["PUT"])
def expert_fix_update(fix_id):
    """
    Updates the STRUCTURED fields only (equip_tag, what_was_different,
    fix_shape/fix_steps, what_fixed_it, when_it_applies, sop_gap_*) —
    never the raw_transcript, which stays a read-only record of what the
    operator actually said. Editing structured fields re-embeds the fix
    so a correction actually reaches future investigations, not just the
    display on this page — editing without re-embedding would silently
    desync what's shown here from what's actually searchable.
    """
    data = request.get_json() or {}

    editable_fields = ["equip_tag", "what_was_different", "fix_shape",
                        "fix_steps", "what_fixed_it", "when_it_applies",
                        "sop_gap_identified", "sop_gap_reason"]
    updates = {k: data[k] for k in editable_fields if k in data}
    if not updates:
        return jsonify({"error": "No editable fields provided"}), 400

    if "equip_tag" in updates:
        updates["equip_tag"] = (updates["equip_tag"] or "").strip().upper()
        if not updates["equip_tag"]:
            return jsonify({"error": "Equipment tag can't be empty"}), 400

    if "fix_shape" in updates and updates["fix_shape"] not in ("steps", "diagnostic", "insufficient"):
        return jsonify({"error": "Invalid fix shape"}), 400

    updates["embed_status"] = "pending"

    try:
        result = (supabase.table("expert_fixes")
                  .update(updates)
                  .eq("id", fix_id)
                  .execute())
    except Exception as e:
        print(f"  [expert-fix] update failed: {e}")
        return jsonify({"error": "Could not save your changes. Please try again."}), 500

    fetch_result = supabase.table("expert_fixes").select("*").eq("id", fix_id).execute()
    rows = fetch_result.data or []
    if not rows:
        return jsonify({"error": "Capture not found"}), 404
    updated_row = rows[0]

    def run_reembed():
        try:
            success = embed_expert_fix(fix_id, updated_row)
            supabase.table("expert_fixes").update({
                "embed_status":     "done" if success else "failed",
                "last_embedded_at": datetime.utcnow().isoformat(),
            }).eq("id", fix_id).execute()
        except Exception as e:
            print(f"  [expert-fix] background re-embed failed for {fix_id}: {e}")
            try:
                supabase.table("expert_fixes").update({"embed_status": "failed"}).eq("id", fix_id).execute()
            except Exception:
                pass

    threading.Thread(target=run_reembed, daemon=True).start()

    # NEW Session 15 — if this fix fed an already-promoted graph node,
    # editing it may invalidate that node's evidence. Re-open for review
    # rather than leaving a permanent fact standing on changed data.
    try:
        _reopen_candidates_for_fix(fix_id)
    except Exception as e:
        print(f"  [expert-fix] orphan re-review check failed (edit still succeeded): {e}")

    return jsonify({"success": True, "fix": updated_row})


@app.route("/api/expert-fixes/<fix_id>", methods=["DELETE"])
def expert_fix_delete(fix_id):
    """
    Deletes the Supabase row AND the matching Pinecone vector — a delete
    that only removed the row but left the vector behind would mean the
    fix keeps surfacing in investigations after the operator thought
    they'd removed it, which would be worse than not deleting at all.
    """
    try:
        pine_index.delete(ids=[f"expertfix_{fix_id}"])
    except Exception as e:
        print(f"  [expert-fix] Pinecone delete failed (continuing with DB delete): {e}")

    # NEW Session 15 — same orphan check as PUT, run before the row is
    # gone so _reopen_candidates_for_fix can still see which candidates
    # referenced this fix_id.
    try:
        _reopen_candidates_for_fix(fix_id)
    except Exception as e:
        print(f"  [expert-fix] orphan re-review check failed (delete still proceeds): {e}")

    try:
        supabase.table("expert_fixes").delete().eq("id", fix_id).execute()
    except Exception as e:
        print(f"  [expert-fix] Supabase delete failed: {e}")
        return jsonify({"error": "Could not delete this capture. Please try again."}), 500

    return jsonify({"success": True})


@app.route("/api/expert-fixes/<fix_id>/flag-critical", methods=["POST"])
def expert_fix_flag_critical(fix_id):
    """
    NEW Session 15 follow-up -- lets an operator retroactively flag an
    ALREADY-SAVED capture as critical, from the edit modal on their
    library. The original "Flag as critical" toggle only fired at save
    time; this closes the gap for a fix Dave forgot to flag, or decided
    later actually mattered.

    Deliberately a separate action, not folded into the general PUT edit
    endpoint -- this needs its own idempotency check (don't create a
    second candidate for a fix that's already pending review or already
    promoted), which is a different concern from editing structured
    fields. Still never writes to Neo4j -- only ever creates a pending
    graph_candidates row for a human to review, same as the save-time path.
    """
    result = supabase.table("expert_fixes").select("*").eq("id", fix_id).execute()
    rows = result.data or []
    if not rows:
        return jsonify({"error": "Capture not found"}), 404
    fix_row = rows[0]
    equip_tag = fix_row.get("equip_tag", "")

    existing = _find_candidate_containing_fix(equip_tag, fix_id)
    if existing is not None:
        return jsonify({
            "success": True, "already_tracked": True,
            "status": existing["status"],
        })

    _create_new_candidate(equip_tag, [str(fix_id)], flagged_by_operator=True)
    return jsonify({"success": True, "already_tracked": False})


# ─────────────────────────────────────────────────────────────────────────────
# GRAPH CANDIDATES — expert-fix pattern clustering + human review (NEW Session 15)
# ─────────────────────────────────────────────────────────────────────────────
# The pipeline that lets confirmed operator knowledge earn its way into the
# knowledge graph, without ever writing automatically. Nothing here touches
# Neo4j except the two approve branches below -- everything else is Supabase
# bookkeeping. See CONTEXT.md "Expert knowledge capture -> graph promotion"
# for the full design rationale (why review is required, why rejection is
# scoped to the exact fix combination, why reinforcement still needs a human).

GRAPH_CANDIDATE_SIMILARITY_THRESHOLD = 0.75  # deliberately higher than the
# 0.4 retrieval threshold -- this asserts "same fault", a stronger claim
# than "relevant to this query".


def _rejection_key(fix_ids):
    """Deterministic key for a fix_ids combination -- sorted so [A,B] and
    [B,A] collide to the same suppression record."""
    return ",".join(sorted(str(f) for f in fix_ids))


def _is_combination_suppressed(fix_ids):
    key = _rejection_key(fix_ids)
    try:
        result = (supabase.table("graph_candidate_rejections")
                  .select("id").eq("fix_ids_key", key).execute())
        return bool(result.data)
    except Exception as e:
        print(f"  [graph-candidate] suppression check failed: {e}")
        return False  # fail open -- a missed suppression check just means
        # a rejected pairing might resurface once, not a data-safety issue


def _find_candidate_containing_fix(equip_tag, fix_id):
    """Returns the graph_candidates row (pending or approved) that already
    contains this fix_id, or None. Small-scale linear scan -- fine at
    current volume, see CONTEXT.md performance note."""
    try:
        result = (supabase.table("graph_candidates")
                  .select("*").eq("equip_tag", equip_tag)
                  .in_("status", ["pending", "approved"])
                  .execute())
        for row in (result.data or []):
            if str(fix_id) in [str(f) for f in (row.get("fix_ids") or [])]:
                return row
    except Exception as e:
        print(f"  [graph-candidate] candidate lookup failed: {e}")
    return None


def _synthesize_candidate_summary(fix_rows):
    """
    LLM synthesis of what multiple (or one) captures agree on -- same
    'never invent, never infer beyond the sources' discipline as the
    original structuring prompt. A hallucinated connection here would mean
    a reviewer approves based on something the sources never actually said.
    """
    sources_text = "\n\n".join(
        f"Source {i+1} ({f.get('captured_by_name','Unknown')}): "
        f"{f.get('what_was_different','')} {f.get('what_fixed_it','')}"
        for i, f in enumerate(fix_rows)
    )
    prompt = """Summarise what these operator fix reports have in common, in one or
two sentences. ONLY state what the sources actually say -- never infer a connection,
cause, or fix the text doesn't directly support. If the sources don't clearly agree
on anything specific, say that plainly rather than inventing a connection.

Respond with ONLY the summary text, no preamble, no markdown."""
    try:
        _kw = completion_kwargs(MODEL_FAST, "specialist", 150)
        _res = acquire(MODEL_FAST, estimate_tokens(
            [prompt, sources_text],
            _kw.get("max_completion_tokens") or _kw.get("max_tokens") or 150))
        try:
            response = log_llm_call(
                fn=lambda: groq_client.chat.completions.create(
                    model=MODEL_FAST,
                    messages=[{"role": "system", "content": prompt},
                              {"role": "user", "content": sources_text}],
                    temperature=0.1, **_kw
                ),
                call_type="graph_candidate_summary", model=MODEL_FAST,
                equip_tag=(fix_rows[0].get("equip_tag", "") if fix_rows else ""))
            settle(_res, usage_from_response(response))
        except Exception:
            settle(_res, None)
            raise
        return (response.choices[0].message.content or "").strip()
    except Exception as e:
        print(f"  [graph-candidate] summary synthesis failed: {e}")
        return fix_rows[0].get("what_fixed_it", "") if fix_rows else ""


def _cluster_new_fix(fix_id, fix_row, flagged_critical):
    """
    Runs in a background thread right after a fix saves. Embeds the fix's
    own content fresh (does NOT depend on run_embed's Pinecone upsert
    having finished -- the two threads are independent, no race condition)
    and searches for similar Expert Fix vectors already in Pinecone for
    the same equipment. Branches exactly as specced in CONTEXT.md.
    """
    equip_tag = fix_row.get("equip_tag", "")
    text = f"{fix_row.get('what_was_different','')} {fix_row.get('what_fixed_it','')}".strip()
    if not text:
        return

    try:
        query_vec = get_embedding(text, input_type="passage")
    except Exception as e:
        print(f"  [graph-candidate] embedding failed for {fix_id}: {e}")
        return

    try:
        results = pine_index.query(
            vector=query_vec, top_k=5, include_metadata=True,
            filter={"doc_type": {"$eq": "Expert Fix"}, "equip_tag": {"$eq": equip_tag}}
        )
    except Exception as e:
        print(f"  [graph-candidate] Pinecone query failed for {fix_id}: {e}")
        return

    matches = [m for m in results.matches
               if m.score >= GRAPH_CANDIDATE_SIMILARITY_THRESHOLD
               and m.metadata.get("expert_fix_id") != str(fix_id)]

    if not matches:
        if flagged_critical:
            _create_new_candidate(equip_tag, [fix_id], flagged_by_operator=True)
        return

    matched_fix_id = matches[0].metadata.get("expert_fix_id")
    existing = _find_candidate_containing_fix(equip_tag, matched_fix_id)

    if existing is None:
        combo = [matched_fix_id, str(fix_id)]
        if _is_combination_suppressed(combo):
            return
        _create_new_candidate(equip_tag, combo, flagged_by_operator=False)

    elif existing["status"] == "pending":
        new_fix_ids = list(set([str(f) for f in existing["fix_ids"]] + [str(fix_id)]))
        try:
            fix_rows = _fetch_fix_rows(new_fix_ids)
            summary = _synthesize_candidate_summary(fix_rows)
            supabase.table("graph_candidates").update({
                "fix_ids": new_fix_ids, "summary": summary
            }).eq("id", existing["id"]).execute()
        except Exception as e:
            print(f"  [graph-candidate] failed to grow candidate {existing['id']}: {e}")

    elif existing["status"] == "approved":
        _create_new_candidate(
            equip_tag, [str(fix_id)], flagged_by_operator=False,
            candidate_type="reinforcement", promoted_node_id=existing.get("promoted_node_id")
        )


def _fetch_fix_rows(fix_ids):
    if not fix_ids:
        return []
    try:
        result = (supabase.table("expert_fixes").select("*")
                  .in_("id", fix_ids).execute())
        return result.data or []
    except Exception as e:
        print(f"  [graph-candidate] fetch fix rows failed: {e}")
        return []


def _reopen_candidates_for_fix(fix_id):
    """
    Called from PUT/DELETE on an expert fix. If that fix fed an already
    APPROVED candidate, the graph node it produced may no longer be
    supported by real evidence -- flip that candidate back to pending
    and flag it so it resurfaces in the review queue distinctly, rather
    than leaving a permanent Neo4j node standing on deleted/changed data.
    """
    try:
        result = (supabase.table("graph_candidates").select("*")
                  .eq("status", "approved").execute())
        for row in (result.data or []):
            if str(fix_id) in [str(f) for f in (row.get("fix_ids") or [])]:
                supabase.table("graph_candidates").update({
                    "status": "pending", "needs_review": True,
                }).eq("id", row["id"]).execute()
                print(f"  [graph-candidate] candidate {row['id']} reopened for review -- source fix {fix_id} was edited/deleted")
    except Exception as e:
        print(f"  [graph-candidate] reopen check failed for fix {fix_id}: {e}")


def _create_new_candidate(equip_tag, fix_ids, flagged_by_operator=False,
                           candidate_type="new", promoted_node_id=None):
    fix_rows = _fetch_fix_rows(fix_ids)
    summary  = _synthesize_candidate_summary(fix_rows) if fix_rows else ""
    record = {
        "equip_tag":          equip_tag,
        "fix_ids":            fix_ids,
        "candidate_type":     candidate_type,
        "promoted_node_id":   promoted_node_id,
        "status":             "pending",
        "flagged_by_operator": flagged_by_operator,
        "summary":            summary,
    }
    try:
        supabase.table("graph_candidates").insert(record).execute()
    except Exception as e:
        print(f"  [graph-candidate] insert failed: {e}")


@app.route("/api/graph-candidates/debug/<equip_tag>", methods=["GET"])
def graph_candidates_debug(equip_tag):
    """
    Diagnostic only -- not part of the normal review flow. Bypasses every
    filtering/rendering layer (get_full_graph, layoutNodes, get_fault_chain)
    and returns exactly what's in Neo4j for this equipment: every Pattern
    node's raw equip_tag value, the Equipment node(s) matching the searched
    tag, and every HAS_FAULT edge in the database. Built specifically to
    answer "did the write fail, or is something downstream not finding it"
    without needing terminal/DB access.
    """
    from knowledge_graph import debug_pattern_nodes
    try:
        return jsonify(debug_pattern_nodes(equip_tag))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/graph-candidates", methods=["GET"])
def graph_candidates_list():
    """Lists pending review candidates, sorted by source count (strongest
    evidence first). Optional ?equip_tag= and ?q= (searches summary text)."""
    equip_tag = (request.args.get("equip_tag") or "").strip().upper()
    q         = (request.args.get("q") or "").strip().lower()
    try:
        query = supabase.table("graph_candidates").select("*").eq("status", "pending")
        if equip_tag:
            query = query.eq("equip_tag", equip_tag)
        result = query.execute()
        rows = result.data or []
        if q:
            rows = [r for r in rows if q in (r.get("summary") or "").lower()
                    or q in (r.get("equip_tag") or "").lower()]
        rows.sort(key=lambda r: len(r.get("fix_ids") or []), reverse=True)
        for r in rows:
            r["source_count"] = len(r.get("fix_ids") or [])
        return jsonify({"candidates": rows})
    except Exception as e:
        print(f"  [graph-candidate] list error: {e}")
        return jsonify({"candidates": []})


@app.route("/api/graph-candidates/<candidate_id>", methods=["GET"])
def graph_candidate_detail(candidate_id):
    """Full detail for the review screen -- summary plus every raw source
    fix, so the reviewer judges the actual words, not just the synthesis."""
    try:
        result = supabase.table("graph_candidates").select("*").eq("id", candidate_id).execute()
        rows = result.data or []
        if not rows:
            return jsonify({"error": "Candidate not found"}), 404
        candidate = rows[0]
        candidate["sources"] = _fetch_fix_rows(candidate.get("fix_ids") or [])
        candidate["source_count"] = len(candidate["sources"])

        # For a reinforcement, show WHAT IT WILL MERGE INTO. Without this the
        # reviewer only ever saw the new capture and had no way to notice a bad
        # match: three unrelated fixes (duty cycle, gas flow, spatter) were
        # approved into one arc-voltage note before anyone spotted it.
        if candidate.get("candidate_type") == "reinforcement" and candidate.get("promoted_node_id"):
            try:
                from knowledge_graph import _run as _kg_run
                target = _kg_run(
                    "MATCH (n:Pattern {_id: $id}) RETURN n.operator_summary AS summary, "
                    "n.contributors AS contributors, n.confirmed_count AS confirmed_count, "
                    "n.status AS status",
                    {"id": candidate["promoted_node_id"]}
                )
                candidate["merge_target"] = target[0] if target else None
            except Exception as e:
                print(f"  [graph-candidate] could not load merge target: {e}")
                candidate["merge_target"] = None

        return jsonify({"candidate": candidate})
    except Exception as e:
        print(f"  [graph-candidate] detail error: {e}")
        return jsonify({"error": "Could not load this candidate"}), 500


@app.route("/api/graph-candidates/<candidate_id>/approve", methods=["POST"])
def graph_candidate_approve(candidate_id):
    """
    The only route in this whole feature that writes into Neo4j. Branches
    on candidate_type: 'new' creates a Pattern node, 'reinforcement'
    strengthens an already-approved one. Always audited, always requires
    this explicit call -- nothing upstream can reach this automatically.
    """
    data = request.get_json() or {}
    reviewed_by = (data.get("reviewed_by") or "").strip()

    result = supabase.table("graph_candidates").select("*").eq("id", candidate_id).execute()
    rows = result.data or []
    if not rows:
        return jsonify({"error": "Candidate not found"}), 404
    candidate = rows[0]
    if candidate["status"] != "pending":
        return jsonify({"error": "This candidate has already been reviewed"}), 409

    fix_rows = _fetch_fix_rows(candidate.get("fix_ids") or [])
    if not fix_rows:
        return jsonify({"error": "No source fixes found for this candidate"}), 400

    from knowledge_graph import promote_candidate_to_graph, reinforce_promoted_node
    try:
        if candidate["candidate_type"] == "reinforcement" and candidate.get("promoted_node_id"):
            original = supabase.table("graph_candidates").select("*") \
                .eq("promoted_node_id", candidate["promoted_node_id"]) \
                .eq("candidate_type", "new").execute()
            original_row = (original.data or [{}])[0]
            combined_fix_ids = list(set(
                [str(f) for f in (original_row.get("fix_ids") or [])] +
                [str(f) for f in candidate["fix_ids"]]
            ))
            node_id = reinforce_promoted_node(
                candidate["promoted_node_id"], _fetch_fix_rows(combined_fix_ids),
                len(combined_fix_ids),
                # The new capture's own words. Without this the merge keeps only
                # the original note and the count rises for nothing.
                new_summary=candidate.get("summary") or ""
            )
        else:
            node_id = promote_candidate_to_graph(candidate, fix_rows)
    except Exception as e:
        print(f"  [graph-candidate] Neo4j write failed for {candidate_id}: {e}")
        return jsonify({"error": "Could not write to the knowledge graph. Please try again."}), 500

    supabase.table("graph_candidates").update({
        "status": "approved", "promoted_node_id": node_id,
        "reviewed_by": reviewed_by, "reviewed_at": datetime.utcnow().isoformat(),
        "needs_review": False,
    }).eq("id", candidate_id).execute()

    try:
        supabase.table("graph_promotion_audit").insert({
            "candidate_id": candidate_id, "action": "approved",
            "performed_by": reviewed_by,
            "detail": {"node_id": node_id, "fix_ids": candidate["fix_ids"]},
        }).execute()
    except Exception as e:
        print(f"  [graph-candidate] audit write failed (promotion still succeeded): {e}")

    return jsonify({"success": True, "node_id": node_id})


@app.route("/api/graph-candidates/<candidate_id>/reject", methods=["POST"])
def graph_candidate_reject(candidate_id):
    """Rejecting changes nothing about the underlying fixes -- they stay
    exactly as searchable via Pinecone as before. Only suppresses this
    EXACT fix_ids combination from resurfacing as a duplicate candidate."""
    data = request.get_json() or {}
    reviewed_by = (data.get("reviewed_by") or "").strip()

    result = supabase.table("graph_candidates").select("*").eq("id", candidate_id).execute()
    rows = result.data or []
    if not rows:
        return jsonify({"error": "Candidate not found"}), 404
    candidate = rows[0]
    if candidate["status"] != "pending":
        return jsonify({"error": "This candidate has already been reviewed"}), 409

    try:
        supabase.table("graph_candidate_rejections").insert({
            "fix_ids_key": _rejection_key(candidate["fix_ids"]),
            "rejected_by": reviewed_by,
        }).execute()
    except Exception as e:
        print(f"  [graph-candidate] suppression record failed (rejection still recorded): {e}")

    supabase.table("graph_candidates").update({
        "status": "rejected", "reviewed_by": reviewed_by,
        "reviewed_at": datetime.utcnow().isoformat(),
    }).eq("id", candidate_id).execute()

    try:
        supabase.table("graph_promotion_audit").insert({
            "candidate_id": candidate_id, "action": "rejected",
            "performed_by": reviewed_by, "detail": {"fix_ids": candidate["fix_ids"]},
        }).execute()
    except Exception as e:
        print(f"  [graph-candidate] audit write failed (rejection still succeeded): {e}")

    return jsonify({"success": True})


# ─────────────────────────────────────────────────────────────────────────────
# KNOWLEDGE GRAPH ROUTES
# ─────────────────────────────────────────────────────────────────────────────

@app.route("/graph")
def graph_page():
    """Serves the graph explorer page."""
    return render_template("graph.html")


@app.route("/api/graph/fault-chain", methods=["GET"])
def graph_fault_chain():
    """
    Returns fault chain for an equipment and optional fault type.
    Used by chat.html to render the fault chain below investigation report.
    Used by multi_agent.py to enrich orchestrator context.

    Query params:
      ?equip=WM-101
      ?fault=wire_feed_overload (optional)
    """
    equip = request.args.get("equip", "").strip()
    fault = request.args.get("fault", "").strip()
    # The incident text lets the graph lead with the fault that matches THIS
    # incident. Without it the panel drew the wire-feed chain under an
    # arc-instability report, because it simply took the first fault.
    incident = request.args.get("incident", "").strip()

    if not equip:
        return jsonify({"error": "equip parameter required"}), 400

    try:
        from knowledge_graph import get_fault_chain
        chain = get_fault_chain(equip, fault or None, incident_text=incident)
        return jsonify(chain)
    except Exception as e:
        print(f"  [graph] fault-chain error: {e}")
        # Say it failed: an empty answer here once hid a real bug for FL-101
        # (5 Oct 2026, a date the JSON step couldn't convert) as "no graph".
        return jsonify({"has_data": False, "chain_nodes": [], "chain_edges": [],
                        "chain_text": "", "warnings": [], "downtime": "",
                        "error": f"Could not load the knowledge graph: {str(e)[:200]}"})


@app.route("/api/graph/nodes", methods=["GET"])
def graph_nodes():
    """
    Returns all nodes and edges for the graph explorer.
    Used by graph.html to render the vis.js interactive diagram.

    Query params:
      ?equip=WM-101       (optional — filter by equipment)
      ?plant=greenfield   (optional — filter by plant)
      ?type=Fault         (optional — filter by node type)
    """
    equip      = request.args.get("equip", "").strip() or None
    plant_site = request.args.get("plant", "").strip() or None
    node_type  = request.args.get("type", "").strip()  or None

    try:
        from knowledge_graph import get_full_graph
        graph = get_full_graph(
            equip_tag  = equip,
            plant_site = plant_site,
            node_type  = node_type
        )
        return jsonify(graph)
    except Exception as e:
        print(f"  [graph] nodes error: {e}")
        # Say it failed, so the page doesn't show a broken graph as "0 nodes"
        # (that is how the FL-101 date bug hid on 5 Oct 2026).
        return jsonify({"nodes": [], "edges": [], "count": {"nodes": 0, "edges": 0},
                        "error": f"Could not load the knowledge graph: {str(e)[:200]}"})


@app.route("/api/graph/debug", methods=["GET"])
def graph_debug():
    """Debug endpoint to check graph status on Render."""
    import os
    results = {}
    # Check JSON file
    graph_file = os.path.join(os.path.dirname(__file__), "wm101_graph.json")
    results["json_path"]   = graph_file
    results["json_exists"] = os.path.exists(graph_file)
    # Check Neo4j env vars
    results["neo4j_uri"]      = bool(os.getenv("NEO4J_URI"))
    results["neo4j_username"] = bool(os.getenv("NEO4J_USERNAME"))
    results["neo4j_password"] = bool(os.getenv("NEO4J_PASSWORD"))
    # Check graph stats
    try:
        from knowledge_graph import get_graph_stats, get_graphed_equipment
        stats = get_graph_stats(equip_tag="WM-101")
        results["graph_stats"] = stats
        results["graphed_equipment"] = get_graphed_equipment()
    except Exception as e:
        results["graph_error"] = str(e)
    return jsonify(results)


@app.route("/api/health", methods=["GET"])
def health():
    """
    Batch C3 — one place that says whether PlantMind's dependencies are up.

    Checks Supabase, Pinecone and Neo4j with a real (cheap, read-only) request
    each. Groq is NOT called — that would spend tokens just to check — so it
    reports the configured models and today's logged usage instead.

    status: "ok"       everything up
            "degraded" core search works but the knowledge graph is down
                       (investigations still run, from the local graph file)
            "down"     Supabase or Pinecone is unreachable
    The eval runner can call this first, so a paused database never shows up
    as a quality regression.
    """
    import time as _t
    checks = {}

    def check(name, fn):
        t0 = _t.time()
        try:
            detail = fn()
            checks[name] = {"status": "up", "ms": int((_t.time() - t0) * 1000), "detail": detail}
        except Exception as e:
            checks[name] = {"status": "down", "ms": int((_t.time() - t0) * 1000), "error": str(e)[:200]}

    check("supabase", lambda: f"{len(supabase.table('equipment').select('id').limit(1).execute().data or [])} row read")
    check("pinecone", lambda: f"{pine_index.describe_index_stats().total_vector_count} vectors")

    def _neo4j():
        from knowledge_graph import _get_driver
        driver = _get_driver()          # includes verify_connectivity()
        driver.close()
        return "connected"
    check("neo4j", _neo4j)

    # Today's usage per model vs the free-tier daily limit
    daily_limit = int(os.getenv("PM_TPD_LIMIT", "200000"))
    usage = {}
    try:
        today = datetime.utcnow().strftime("%Y-%m-%d")
        rows = (supabase.table("llm_logs").select("model,input_tokens,output_tokens")
                .gte("created_at", f"{today}T00:00:00Z").execute().data or [])
        for r in rows:
            m = r.get("model") or "unknown"
            usage[m] = usage.get(m, 0) + (r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)
    except Exception as e:
        usage = {"error": str(e)[:120]}

    core_up  = checks["supabase"]["status"] == "up" and checks["pinecone"]["status"] == "up"
    graph_up = checks["neo4j"]["status"] == "up"
    status   = "ok" if core_up and graph_up else ("degraded" if core_up else "down")

    return jsonify({
        "status": status,
        "checks": checks,
        "models": {"fast": MODEL_FAST, "deep": MODEL_DEEP},
        "tokens_today": {m: {"used": t, "daily_limit": daily_limit,
                             "pct": round(100 * t / daily_limit, 1)}
                         for m, t in usage.items()} if "error" not in usage else usage,
        "token_budget_last_60s": token_budget_snapshot(),
    }), (200 if status != "down" else 503)


@app.route("/api/graph/equipment", methods=["GET"])
def graph_equipment():
    """
    Returns list of equipment that have graph data.
    Used by graph.html to populate the equipment dropdown.
    """
    try:
        from knowledge_graph import get_graphed_equipment
        equipment = get_graphed_equipment()
        return jsonify({"equipment": equipment})
    except Exception as e:
        print(f"  [graph] equipment error: {e}")
        return jsonify({"equipment": []})


if __name__ == "__main__":
    app.run(debug=True, port=5000)