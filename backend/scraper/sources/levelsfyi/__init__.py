"""Levels.fyi source: a levels.fyi search URL (its filters applied), read in a browser, with
each job's page read for its description, salary and application link."""

import re

from backend.models.db import Search, SessionLocal, find_company_by_name
from backend.scraper._shared.filters import _apply_company_filters
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.levelsfyi.fetch import listing
from backend.scraper.sources.levelsfyi.parse import _is_levelsfyi


def _company_title_rules(row: dict, search: Search):
    """The title rules set on the job's company (Companies: title include and exclude)."""
    if not row.get("company"):
        return None
    db = SessionLocal()
    try:
        co_obj = find_company_by_name(db, row["company"])
    finally:
        db.close()
    if not co_obj or not (
        co_obj.title_exclude_keywords
        or (co_obj.title_include_expr and co_obj.title_include_expr.strip())
    ):
        return None
    if _apply_company_filters([row], co_obj)[0]:
        return None
    title_lower = row["title"].lower()
    matched_kw = [
        kw
        for kw in co_obj.title_exclude_keywords or []
        if re.search(r"\b" + re.escape(kw.lower()) + r"\b", title_lower)
    ]
    if matched_kw:
        return f"Company '{co_obj.name}' excludes: {', '.join(matched_kw)}"
    if co_obj.title_include_expr:
        return f"Company '{co_obj.name}' include expr: {co_obj.title_include_expr}"
    return f"Company '{co_obj.name}' filter"


BOARDS = {
    "levels_fyi": Board(
        "levels.fyi",
        listing,
        check=_company_title_rules,
        age_filter=False,
        own_size=True,
    )
}


async def run(search: Search, shared=None) -> dict:
    """`shared` (MT-8 SharedFetch): searches with the same URL + max_pages share one browser
    scrape."""
    if not search.direct_url or not _is_levelsfyi(search.direct_url):
        return {"jobs_found": 0, "new_jobs": 0, "error": "No levels.fyi URL configured"}
    return await pipeline.run(search, BOARDS, shared=shared)


async def preview(search: Search, db) -> dict:
    if not search.direct_url:
        raise ValueError("No levels.fyi URL configured")
    return await ingest_preview.preview(search, db, BOARDS)
