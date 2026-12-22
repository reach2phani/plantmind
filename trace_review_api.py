"""
trace_review_api.py — saves the Eval Insights page's data in Supabase.

The page (static/trace_review.html) talks only to these routes, so the Supabase
key stays on the server. Tables: sql/08_trace_review.sql.

Rules kept here, not only in the page:
  - notes are add-only: there is no route that edits or deletes one
  - clearing the loaded traces needs the password, and touches only `traces`

There is no sign-in yet: anyone who can open the page can add and change reviews.
"""
import gzip
import json
import re
from datetime import datetime, timezone

from flask import Blueprint, Response, jsonify, request

PAGE = 1000                                   # Supabase returns at most 1,000 rows a call
OK_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # ids end up in page selectors: keep them plain
OK_ANCHOR = re.compile(r"^[A-Za-z0-9_:.-]{1,200}$")
CLEAR_KEY = 5111120674456974                  # same check the page has always used; not the password


def password_hash(s):
    """The page's pwHash(), line for line, so both sides agree."""
    m = 0xFFFFFFFF
    h1, h2 = 0xDEADBEEF ^ 7, 0x41C6CE57 ^ 7
    b = s.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(b), 2):
        ch = b[i] | (b[i + 1] << 8)
        h1 = ((h1 ^ ch) * 2654435761) & m
        h2 = ((h2 ^ ch) * 1597334677) & m
    h1 = ((h1 ^ (h1 >> 16)) * 2246822507) & m
    h1 ^= ((h2 ^ (h2 >> 13)) * 3266489909) & m
    h2 = ((h2 ^ (h2 >> 16)) * 2246822507) & m
    h2 ^= ((h1 ^ (h1 >> 13)) * 3266489909) & m
    return 4294967296 * (2097151 & h2) + h1


def make_blueprint(supabase):
    bp = Blueprint("trace_review", __name__, url_prefix="/api/trace-review")

    def bad(msg, code=400):
        return jsonify({"error": msg}), code

    def rows(table, cols, order):
        out = []
        while True:
            got = supabase.table(table).select(cols).order(order).range(len(out), len(out) + PAGE - 1).execute().data or []
            out += got
            if len(got) < PAGE:
                return out

    def when(v):
        """A time from the page (kept, so restored notes keep their real time), or now."""
        try:
            return datetime.fromisoformat(str(v).replace("Z", "+00:00")).isoformat()
        except ValueError:
            return datetime.now(timezone.utc).isoformat()

    def text(v, limit):
        v = str(v).strip() if v is not None else ""
        return v[:limit] or None

    @bp.errorhandler(Exception)
    def failed(e):
        print(f"  [trace-review] {request.method} {request.path}: {str(e)[:200]}")
        missing = "PGRST205" in str(e) or "42P01" in str(e)
        return bad("The Eval Insights tables aren't in Supabase yet. Run sql/08_trace_review.sql."
                   if missing else "PlantMind couldn't reach its storage.", 503)

    @bp.get("/state")
    def state():
        """Everything except the trace files themselves, which are fetched one by one."""
        return jsonify({
            "traces": rows("traces", "trace_id,source,loaded_at", "trace_id"),
            "reviews": rows("trace_reviews", "*", "trace_id"),
            "notes": rows("review_notes", "*", "id"),
            "highlights": rows("highlights", "*", "id")})

    @bp.get("/traces/<trace_id>")
    def get_trace(trace_id):
        r = supabase.table("traces").select("data").eq("trace_id", trace_id).execute().data
        if not r:
            return bad("That trace is no longer loaded.", 404)
        # json.dumps, not jsonify: jsonify sorts the fields, and highlights rely on their order.
        body = gzip.compress(json.dumps(r[0]["data"], ensure_ascii=False).encode("utf-8"), 5)
        return Response(body, mimetype="application/json", headers={
            "Content-Encoding": "gzip",
            # The page adds ?v=<loaded_at>, so a reloaded trace has a new address.
            "Cache-Control": "private, max-age=2592000" if request.args.get("v") else "no-store"})

    @bp.put("/traces/<trace_id>")
    def put_trace(trace_id):
        b = request.get_json(silent=True) or {}
        if not OK_ID.match(trace_id) or not isinstance(b.get("data"), (dict, list)) or not b["data"]:
            return bad("That is not a trace.")
        at = datetime.now(timezone.utc).isoformat()
        supabase.table("traces").upsert({"trace_id": trace_id, "data": b["data"],
                                         "source": text(b.get("source"), 300), "loaded_at": at},
                                        on_conflict="trace_id").execute()
        return jsonify({"loaded_at": at})

    @bp.post("/traces/clear")
    def clear_traces():
        b = request.get_json(silent=True) or {}
        if password_hash(str(b.get("password") or "")) != CLEAR_KEY:
            return bad("Wrong password. Nothing was cleared.", 403)
        supabase.table("traces").delete().neq("trace_id", "").execute()
        return jsonify({"ok": True})

    @bp.put("/reviews/<trace_id>")
    def put_review(trace_id):
        b = request.get_json(silent=True) or {}
        verdict = b.get("verdict") or None
        if not OK_ID.match(trace_id) or verdict not in (None, "pass", "fail"):
            return bad("That is not a review.")
        supabase.table("trace_reviews").upsert({
            "trace_id": trace_id, "verdict": verdict,
            "question": text(b.get("question"), 300),
            "first_failure_run_id": text(b.get("first_failure_run_id"), 100),
            "first_failure_step_name": text(b.get("first_failure_step_name"), 200),
            "category": text(b.get("category"), 200),
            "updated_at": datetime.now(timezone.utc).isoformat()}, on_conflict="trace_id").execute()
        return jsonify({"ok": True})

    @bp.post("/notes")
    def add_note():
        b = request.get_json(silent=True) or {}
        note = text(b.get("note"), 20000)
        if not OK_ID.match(str(b.get("id"))) or not OK_ID.match(str(b.get("trace_id"))) or not note:
            return bad("That is not a note.")
        # Sending the same note twice (a retry) must neither duplicate nor change it.
        supabase.table("review_notes").upsert({
            "id": b["id"], "trace_id": b["trace_id"], "run_id": text(b.get("run_id"), 100),
            "note": note, "created_at": when(b.get("created_at"))},
            on_conflict="id", ignore_duplicates=True).execute()
        return jsonify({"ok": True})

    @bp.post("/highlights")
    def add_highlight():
        b = request.get_json(silent=True) or {}
        quote = b.get("quoted_text")
        if (not OK_ID.match(str(b.get("id"))) or not OK_ID.match(str(b.get("trace_id")))
                or not OK_ANCHOR.match(str(b.get("anchor"))) or not isinstance(quote, str) or not quote
                or not isinstance(b.get("start_offset"), int) or not isinstance(b.get("end_offset"), int)):
            return bad("That is not a highlight.")
        supabase.table("highlights").upsert({
            "id": b["id"], "trace_id": b["trace_id"], "note_id": b.get("note_id") or None,
            "run_id": text(b.get("run_id"), 100), "anchor": b["anchor"], "quoted_text": quote[:50000],
            "start_offset": b["start_offset"], "end_offset": b["end_offset"],
            "label": text(b.get("label"), 300), "created_at": when(b.get("created_at"))},
            on_conflict="id", ignore_duplicates=True).execute()
        return jsonify({"ok": True})

    @bp.delete("/highlights/<hid>")
    def remove_highlight(hid):
        supabase.table("highlights").delete().eq("id", hid).execute()
        return jsonify({"ok": True})

    return bp
