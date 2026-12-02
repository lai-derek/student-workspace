"""Application Studio: resumes stored as data, typeset with Typst, edited directly.

- `db.py`: the SQLite database in the workspace and its migrations.
- `store.py`: every read and change; the CLI and the app both go through it.
- `markup.py`: the small inline markup in resume text (**bold**, *italic*, [text](url)).
- `render.py`: Typst templates, compiling, bullet positions, standalone export source.
- `export.py`: a version as a .typ or .pdf file, wherever the student wants it.
- `usage.py`: which applications use a version, without either owning the other.
- `importer.py`: reads an existing Jake's-style LaTeX resume and evidence matrix.
- `review.py`: reviewing an agent's wording; nothing is saved before Use or Keep.
- `ats.py`: parse check of the PDF and keyword coverage against a posting.
- `handoff.py`: "Ask the AI" through agent requests, and importing its variants.
"""
