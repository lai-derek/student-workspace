-- The student's own part in a project, kept apart from the team's result.
ALTER TABLE entries ADD COLUMN contribution TEXT NOT NULL DEFAULT '';

-- One row per assistant edit of one bullet in one version: the wording before and after, the
-- passage it cites, and whether it was undone. Undo restores `before_state` only while the bullet
-- still shows `after_state`, so a later manual edit is never overwritten.
CREATE TABLE bullet_edits (
    id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL REFERENCES versions (id) ON DELETE CASCADE,
    bullet_id TEXT NOT NULL REFERENCES bullets (id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    request TEXT NOT NULL DEFAULT '',
    before_state TEXT NOT NULL,
    after_state TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    citation TEXT REFERENCES evidence_notes (id) ON DELETE SET NULL,
    run_id TEXT,
    undone_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX bullet_edits_bullet ON bullet_edits (version_id, bullet_id, created_at);
