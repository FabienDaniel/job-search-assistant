"""Jobright.ai source: the account's personalized recommendations, or a search, read with its
own login. Each new job's description is replaced with the employer's own text when its link
reaches one."""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.jobright.fetch import listing, read_employer_text


def _score_and_salary(row: dict, search: Search):
    """Jobright's own filters on the search: a salary required, a minimum match score."""
    if getattr(search, "require_salary", False) and not row.get("salary_min"):
        return "No salary info"
    min_score = search.min_fit_score or 0
    score = row.get("display_score") or 0
    if min_score > 0 and score < min_score:
        return f"Score {score} < {min_score}"
    return None


BOARDS = {
    "jobright": Board(
        "Jobright",
        listing,
        read_employer_text,
        check=_score_and_salary,
        detail_concurrency=5,
        age_filter=False,
    )
}


async def run(search: Search) -> dict:
    return await pipeline.run(search, BOARDS)


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS)
