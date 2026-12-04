"""trulyremotework.com source. The board publishes a machine-readable corpus and invites
ingestion: `llms-full.txt` lists every worldwide-remote job, and each job has a `.md` twin with
its full description and the employer's apply link. So the roster is one request, and only the
new jobs need a page read. Every role is screened worldwide-remote, so the search needs no term,
URL or Hours old: the title and company filters do the narrowing.

Every trulyremote search of every account shares one roster fetch, and each `.md` page is read
once per shared fetch (targets.py, `SharedFetch.memo`).
"""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.trulyremote.fetch import (
    _DETAIL_CONCURRENCY,
    _DETAIL_DELAY,
    listing,
    read_page,
)


def _named_company(row: dict, search: Search):
    return None if row.get("company") else "No company"


def _drop_inferred_salary(job, row: dict) -> None:
    """The JD extractor reads any "$" as USD. On a posting whose salary is in another currency
    or period, drop the figure it inferred."""
    local_salary = row.get("salary_text") and not row.get("salary_usd_annual")
    if local_salary and job.salary_source == "posting":
        job.salary_min = job.salary_max = None
        job.salary_source = "unknown"


BOARDS = {
    "trulyremote": Board(
        "TrulyRemoteWork.com",
        listing,
        read_page,
        check=_named_company,
        detail_concurrency=_DETAIL_CONCURRENCY,
        detail_delay=_DETAIL_DELAY,
        detail_required=True,
        cap_new=True,
        age_filter=False,
        after_analysis=_drop_inferred_salary,
    )
}


async def run(search: Search, shared=None) -> dict:
    return await pipeline.run(search, BOARDS, shared=shared)


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, BOARDS)
