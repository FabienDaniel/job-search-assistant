"""Why a row is dropped: the search's filters plus the board's own rules."""

from typing import Optional

from backend.analyzer.work_arrangement import HYBRID, ONSITE, REMOTE
from backend.models.db import Search
from backend.scraper._shared.filters import company_included, title_kept
from backend.scraper.ingest.source import city_of, too_old


def _rejection(
    r: dict,
    search: Search,
    boards: dict,
    include_kw,
    exclude_kw,
    global_ex: set,
    search_ex: set,
) -> Optional[str]:
    ok, reason = title_kept(r["title"], include_kw, exclude_kw)
    if not ok:
        return reason
    ok, reason = company_included(r.get("company"), search.company_filter)
    if not ok:
        return reason
    company = (r.get("company") or "").lower()
    if company and company in global_ex:
        return f"Company excluded (global): {company}"
    if company and company in search_ex:
        return f"Company excluded: {company}"
    # Boards that cannot filter Remote or Location themselves: drop only what the posting
    # itself contradicts; a row the posting says nothing about stays.
    if search.is_remote and r.get("arrangement") in (ONSITE, HYBRID):
        return f"Not remote: {r['arrangement']}"
    board = boards.get(r.get("source"))
    reason = board.check(r, search) if board and board.check else None
    if reason:
        return reason
    city = city_of(search)
    if (
        board
        and board.local_city
        and city
        and r.get("arrangement") != REMOTE
        and city.lower() not in (r.get("location") or "").lower()
    ):
        return f"Not in {city}"
    if board and not board.age_filter:
        return None
    return too_old(r, search.hours_old)
