-- A resume is an independent item with its own name instead of a folder.
-- Resumes made in 0.2.0 start with their folder's name; no files move.
ALTER TABLE resumes RENAME COLUMN application_folder TO name;
UPDATE resumes SET name = substr(name, length('applications/') + 1) WHERE name LIKE 'applications/%';
ALTER TABLE resumes ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1));

-- Downloads are not tracked, so nothing compares files with what was exported.
ALTER TABLE versions DROP COLUMN exported_source_sha256;
ALTER TABLE versions DROP COLUMN exported_pdf_sha256;
ALTER TABLE versions DROP COLUMN exported_at;
