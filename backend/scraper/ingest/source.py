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
from backend.scraper.ingest.dedup import make_external_id
from backend.scraper.postings.link_kinds import _on_board

MAX_RESULTS = 500  # results_wanted per board, the UI's bound


class BoardError(Exception):
    """A board failure the run history shows as is."""


class DetailHalt(BoardError):
    """Raised by a detail query when the board asks to be left alone (a 429 that outlived its
    retries, a bot challenge). The board's remaining detail queries wait for the next run, and
    under a shared fetch the later subscribers request none either."""


class BoardPaused(BoardError):
    """Raised by a listing that sends no request because the board refused an earlier one
    (`reason`, at `since`) and is left alone until `until` (UTC datetimes). Not a failure:
    the run records the pause in the board's breakdown row instead of an error."""

    def __init__(self, reason: str, since: datetime, until: datetime):
        self.reason, self.since, self.until = reason, since, until
        super().__init__(pause_text(self.as_dict()))

    def as_dict(self) -> dict:
        return {
            "reason": self.reason,
            "since": self.since.isoformat(),
            "until": self.until.isoformat(),
        }


def pause_text(pause: dict) -> str:
    """ "paused until 13:52 UTC after a 429 at 10:52 UTC" from a breakdown row's `paused`."""

    def hhmm(iso):
        return datetime.fromisoformat(iso).strftime("%H:%M UTC")

    return (
        f"paused until {hhmm(pause['until'])} "
        f"after a {pause['reason']} at {hhmm(pause['since'])}"
    )


class PageGone(BoardError):
    """Raised by a detail query when the job page is gone (404, 410): the posting closed.
    The row waits for the next run like any failed page, but the log stays quiet."""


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
    # Detail queries in flight at once for this board, and the (low, high) seconds each one
    # waits after its answer. Small boards ask for gentle reading.
    detail_concurrency: int = 3
    detail_delay: Optional[tuple] = None
    # A row whose detail query failed waits for the next run even when its listing carried a
    # text: the listing's text is a blurb that must not be stored as the description.
    detail_required: bool = False
    # The listing ignores the limit (the board publishes its whole roster in one file), so
    # results_wanted caps the new rows a run reads instead of the listing.
    cap_new: bool = False
    # The search's Hours old applies to this board's rows. False for a board whose posting
    # age is set elsewhere (freehire's URL), where the editor shows no Hours old field.
    age_filter: bool = True
    # The listing's size comes from the board's own settings (levels.fyi's Max pages), and the
    # editor shows no Results wanted: a shared listing is not trimmed to it.
    own_size: bool = False
    # The Job.source its jobs are stored under, when it is not the board's key (JobSpy's
    # boards are keyed by site in the breakdown and stored as jobspy_<site>).
    job_source: Optional[str] = None
    # The rows the title filters reject are stored as "ignored" too, so a later run skips them
    # before any filter (JobSpy's behaviour; the dashboard counts them as filtered). The
    # breakdown's `filtered` then counts the rows newly stored that way, as JobSpy's always has.
    keep_rejected: bool = False
    # After this many failed detail queries in a row the board has stopped answering (a rate
    # limit that sends empty pages): its remaining queries wait for the next run, as after a
    # DetailHalt. None = never.
    detail_misses: Optional[int] = None
    # Test reads this board's job pages too. False when they are slow and paced (JobSpy's
    # LinkedIn descriptions, 1.5 s apart), since the keyword Test answers in the request: its
    # rows then show as not checked against the body exclusions.
    preview_details: bool = True
    # Last word on the Job once analysis ran, before the insert: (job, row) -> None.
    after_analysis: Optional[Callable[..., None]] = None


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
        # The URL the job's id hashes, when `url` holds another link (the employer's).
        "dedup_url": None,
        # Another URL the same job may already be stored under (the board's own page).
        "alt_url": None,
    }
    base.update(kw)
    base["title"] = " ".join((base["title"] or "").split())
    return base


def external_id(r: dict) -> str:
    """The id dedup knows the row by. It must not change once the job page is read, so a
    source that swaps `url` for the employer's link keeps the board's URL in `dedup_url`."""
    return make_external_id(r["company"], r["title"], r.get("dedup_url") or r["url"])


def is_known(r: dict, existing_ids: set) -> bool:
    """True when the row's job is stored, under its own id or under its `alt_url`'s."""
    if external_id(r) in existing_ids:
        return True
    alt = r.get("alt_url")
    return bool(alt) and make_external_id(r["company"], r["title"], alt) in existing_ids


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
