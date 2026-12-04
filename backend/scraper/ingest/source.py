"""What a source hands the pipeline: a `Board` per board it reads, and the rows they return."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable, Optional

import httpx

from backend.countries import (
    normalize_country,
    split_country_suffix,
    supported_countries,
)
from backend.models.db import Search
from backend.scraper._shared.link_kinds import _on_board

MAX_RESULTS = 500  # results_wanted per board, the UI's bound


class BoardError(Exception):
    """A board failure the run history shows as is."""


@dataclass(frozen=True)
class Board:
    label: str
    listing: Callable[[httpx.AsyncClient, Search, int], Awaitable[list]]
    detail: Optional[Callable[[httpx.AsyncClient, dict], Awaitable[None]]] = None
    # Detail requests one run may make; the new rows past it wait for the next run, unsaved,
    # so each is stored with its full text. None = no cap.
    max_details: Optional[int] = None
    # The board cannot filter by city, so _rejection drops the rows outside the search's
    # Location (remote rows stay).
    local_city: bool = False
    # One more rule for this board's rows: (row, search) -> why it is dropped, or None.
    check: Optional[Callable[[dict, Search], Optional[str]]] = None


def clamp_results(value) -> int:
    try:
        n = int(value) if value is not None else 50
    except (TypeError, ValueError):
        n = 50
    return min(MAX_RESULTS, max(1, n))


def city_of(search: Search) -> str:
    """ "Los Angeles, CA, United States" -> "Los Angeles"."""
    return split_country_suffix(search.location or "")[0].split(",")[0].strip()


def term_of(search: Search) -> str:
    return (search.search_term or "").strip()


def country_name(search: Search) -> str:
    """ "canada" -> "Canada": the search's Country as the English name; "" when unknown."""
    return dict(supported_countries()).get(
        normalize_country(getattr(search, "country", None)) or "", ""
    )


def iso_from_ts(ts) -> Optional[str]:
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def annual_usd(lo, hi, period, currency) -> tuple:
    """(min, max) of a yearly USD salary, else (None, None). Another currency stays in the
    text, as on caribbeanjobs. A posting can label an hourly rate yearly ("15-20"), so a
    yearly figure below 1,000 is not taken."""
    if (
        str(currency or "").upper() != "USD"
        or str(period or "").upper() not in ("ANNUAL", "YEARLY")
        or not isinstance(lo, (int, float))
        or lo < 1000
    ):
        return None, None
    return int(lo), int(hi if isinstance(hi, (int, float)) and hi >= lo else lo)


def employer_apply(link) -> Optional[str]:
    """`link` when it leaves the job boards, else None: `apply_url` only ever holds an
    employer's link, so a mailto: or a LinkedIn link stays out of it."""
    return link if link and not _on_board(link) else None


def make_row(**kw) -> dict:
    base = {
        "title": "",
        "company": "",
        "url": "",
        "location": "",
        "description": "",
        "salary_min": None,
        "salary_max": None,
        "arrangement": None,
        "posted": None,
        "ref": None,
        "apply_url": None,
        "easy_apply": False,
    }
    base.update(kw)
    base["title"] = " ".join((base["title"] or "").split())
    return base


def too_old(r: dict, hours_old) -> Optional[str]:
    if not hours_old or not r.get("posted"):
        return None
    try:
        posted = datetime.fromisoformat(str(r["posted"]).replace("Z", "+00:00"))
    except ValueError:
        return None
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    age_h = (datetime.now(timezone.utc) - posted).total_seconds() / 3600
    return f"Older than {hours_old} h" if age_h > hours_old else None


def _error_text(e: BaseException) -> str:
    return str(e) if isinstance(e, BoardError) else f"{type(e).__name__}: {e}"[:200]
