-- A resume imported from a file keeps where the preserved original is, and the name it had.
ALTER TABLE resumes ADD COLUMN source_path TEXT;
ALTER TABLE resumes ADD COLUMN source_name TEXT;
