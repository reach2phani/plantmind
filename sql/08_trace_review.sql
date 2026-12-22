-- ─────────────────────────────────────────────────────────────────────────
-- 08_trace_review.sql — shared storage for the Eval Insights page
--
--   traces         one row per loaded trace (the LangSmith export itself)
--   trace_reviews  pass/fail, first failure and category, one row per trace
--   review_notes   notes. ADD-ONLY: the app has no edit or delete for them
--   highlights     passages marked as proof. These can be removed
--
-- There is deliberately NO foreign key from reviews, notes or highlights to
-- traces: "Clear loaded traces" empties `traces` and must keep all the rest.
--
-- traces.data is json, not jsonb: jsonb re-orders the fields, which would move
-- the text that highlights point at. json keeps the export exactly as loaded.
--
-- Safe to run more than once.
-- Run in: Supabase dashboard → SQL Editor → paste → Run.
-- ─────────────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS traces (
  trace_id    text PRIMARY KEY,
  data        json NOT NULL,
  source      text,                       -- file name, or "Pasted <time>"
  loaded_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS trace_reviews (
  trace_id                 text PRIMARY KEY,
  question                 text,          -- kept so a review still makes sense after its trace is cleared
  verdict                  text CHECK (verdict IN ('pass','fail')),
  first_failure_run_id     text,
  first_failure_step_name  text,
  category                 text,
  updated_at               timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS review_notes (
  id          text PRIMARY KEY,
  trace_id    text NOT NULL,
  run_id      text,                       -- set when the note was written on a highlight
  note        text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS highlights (
  id            text PRIMARY KEY,
  trace_id      text NOT NULL,
  note_id       text REFERENCES review_notes(id),   -- null = highlight without a note
  run_id        text,
  anchor        text NOT NULL,            -- which box on the page: s:<run> or c:<run>:<chunk>
  quoted_text   text NOT NULL,
  start_offset  int  NOT NULL,
  end_offset    int  NOT NULL,
  label         text,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS review_notes_trace_idx ON review_notes (trace_id);
CREATE INDEX IF NOT EXISTS highlights_trace_idx   ON highlights (trace_id);

-- Same access pattern as the other tables: RLS on, one permissive policy.
ALTER TABLE traces        ENABLE ROW LEVEL SECURITY;
ALTER TABLE trace_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE review_notes  ENABLE ROW LEVEL SECURITY;
ALTER TABLE highlights    ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "backend full access" ON traces;
DROP POLICY IF EXISTS "backend full access" ON trace_reviews;
DROP POLICY IF EXISTS "backend full access" ON review_notes;
DROP POLICY IF EXISTS "backend full access" ON highlights;
CREATE POLICY "backend full access" ON traces        FOR ALL USING (true) WITH CHECK (true);
CREATE POLICY "backend full access" ON trace_reviews FOR ALL USING (true) WITH CHECK (true);
CREATE POLICY "backend full access" ON review_notes  FOR ALL USING (true) WITH CHECK (true);
CREATE POLICY "backend full access" ON highlights    FOR ALL USING (true) WITH CHECK (true);
