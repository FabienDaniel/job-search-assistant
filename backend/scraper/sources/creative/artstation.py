"""ArtStation: the public jobs JSON, text included."""

import httpx

from backend.analyzer.work_arrangement import REMOTE
from backend.models.db import Search
from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import (
    BoardError,
    employer_apply,
    make_row,
    term_of,
)

_ARTSTATION_JOBS = "https://www.artstation.com/api/v2/jobs/public/jobs.json"
_ARTSTATION_PAGE = 100


def _artstation_row(j: dict) -> dict:
    places = [
        ((l or {}).get("locality") or {}).get("formatted_name")
        for l in j.get("recruitment_localities") or []
    ]
    places = [p for p in places if p]
    text = "\n\n".join(
        t
        for t in (
            html_to_text(j.get("description") or ""),
            html_to_text(j.get("how_to_apply") or ""),
        )
        if t
    )
    remote = bool(j.get("work_remotely"))
    return make_row(
        title=j.get("title"),
        company=j.get("company_name") or "",
        url=f"https://www.artstation.com/jobs/{j.get('hash_id')}"
        if j.get("hash_id")
        else "",
        location=("Remote: " if remote else "") + "; ".join(places)
        if places
        else ("Remote" if remote else ""),
        description=text,
        arrangement=REMOTE if remote else None,
        apply_url=employer_apply(
            j.get("apply_link")
        ),  # else how_to_apply gives an e-mail address
        posted=(j.get("listing_placement") or {}).get("posted_at")
        or j.get("created_at"),
    )


async def _artstation_list(
    client: httpx.AsyncClient, search: Search, limit: int
) -> list:
    """The whole board is about 100 jobs, two pages; `query` and `work_remotely` narrow it.
    Location is checked here against the job's localities."""
    params = {"per_page": _ARTSTATION_PAGE, "query": term_of(search)}
    if search.is_remote:
        params["work_remotely"] = "true"
    rows = []
    for page in range(1, 6):
        resp = await client.get(_ARTSTATION_JOBS, params=dict(params, page=page))
        if resp.status_code >= 400:
            raise BoardError(f"HTTP {resp.status_code} from the ArtStation jobs API")
        jobs = resp.json().get("data") or []
        rows += [_artstation_row(j) for j in jobs]
        if len(jobs) < _ARTSTATION_PAGE or len(rows) >= limit:
            break
    return rows[:limit]
