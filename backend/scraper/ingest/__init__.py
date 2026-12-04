"""The ingest pipeline every search source goes through.

A source describes what it reads (its listing, its detail query, its own rules) and hands it to
`pipeline.run` and `preview.preview`. The pipeline does the rest the same way for every source:
filters, dedup, details for new rows only, H-1B prefetch, short links, analysis and the insert.

A row says how its job is applied to, which sets the job's link kind (link_kinds.py):
- `apply_url`: the employer's link the posting names (`employer_apply`), so the job is Direct and
  dedup can join it to the employer's own posting;
- `easy_apply`: the posting is applied to on the board itself;
- neither: only the board's page is known, and the job stays a Board link.
"""
