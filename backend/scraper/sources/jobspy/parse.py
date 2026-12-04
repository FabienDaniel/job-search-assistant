"""JobSpy DataFrame rows to pipeline rows. No I/O."""

from backend.scraper.ingest.source import make_row
from backend.scraper.postings.posting_links import employer_link
from backend.scraper.postings.postings import is_short_link


def _clean(v):
    """Null-safe scalar → clean string, or None when empty; a bare str(cell) on a pandas NaN yields the literal text 'nan', which passes emptiness checks downstream and broke resume tailoring."""
    import pandas as pd

    try:
        if v is None or pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass  # non-scalar (list/array) — fall through and stringify
    s = str(v).strip()
    return s or None


def _jobspy_yearly(interval, *amounts) -> bool:
    """True when a JobSpy row's pay may be stored as a yearly salary: its interval is yearly or
    unstated, and each amount given is at least 1000 (JobSpy runs without enforce_annual_salary,
    so an hourly row carries the hourly figure). Not annualised, as no source does that."""
    unit = (_clean(interval) or "yearly").lower()
    if unit not in ("yearly", "annual", "year"):
        return False
    try:
        return all(float(a) >= 1000 for a in amounts if _clean(a) is not None)
    except (TypeError, ValueError):
        return False


# Boards whose `is_remote` reads the board's own remote tag (python-jobspy 1.4.1): Indeed's
# remote attribute unless it is also tagged hybrid, Glassdoor's remoteWorkTypes, ZipRecruiter's
# locationTypes. LinkedIn and Google still guess it from the title, location or text, which
# marked "remote state" (Terraform) remote, so theirs stays unused.
_TAGGED_REMOTE_BOARDS = frozenset({"indeed", "glassdoor", "zip_recruiter"})


def _structured_arrangement(row, site: str):
    """What the board itself says about the work arrangement, for apply_arrangement_to_job.

    Naukri's `work_from_home_type` names it; a tagged board's `is_remote` True means remote.
    False only means "not tagged remote", so it is no answer (None) and the JD cascade decides.
    """
    wfh = _clean(row.get("work_from_home_type"))
    if wfh:
        return wfh
    if site in _TAGGED_REMOTE_BOARDS and str(row.get("is_remote")) == "True":
        return True
    return None


def _employer_link(row, url: str):
    """The employer's own posting for a JobSpy row (`job_url_direct`: Indeed, ZipRecruiter,
    Naukri and BDJobs fill it when the job is not hosted on the board), or None.

    A short link (grnh.se) is kept as it is: the pipeline follows it for the new jobs. A link
    that names no known employer system is kept only when it leaves the board's own site.
    """
    from urllib.parse import urlparse

    direct = _clean(row.get("job_url_direct"))
    if not direct or not direct.startswith(("http://", "https://")):
        return None
    if is_short_link(direct):
        return direct
    link = employer_link(direct)
    if link:
        return link
    board = (urlparse(url).hostname or "").removeprefix("www.")
    host = (urlparse(direct).hostname or "").removeprefix("www.")
    return direct if host and host != board and not host.endswith("." + board) else None


def _yearly_amount(value):
    """A salary figure as an int, or None (a pandas NaN, a non-number)."""
    if not value or str(value) == "nan":
        return None
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return None


def listing_row(row, site: str, fetched_hours) -> dict:
    """A JobSpy DataFrame row as a pipeline row. Only a yearly amount (or one with no
    interval) is a salary: hourly, daily, weekly or monthly pay is not a yearly figure, and a
    "yearly" one under 1000 is not a salary. `fetched_hours` is the Hours old the call asked
    for, which a shared fetch's subscribers cut their own copy by."""
    url = _clean(row.get("job_url")) or ""
    min_amount, max_amount = row.get("min_amount"), row.get("max_amount")
    if not _jobspy_yearly(row.get("interval"), min_amount, max_amount):
        min_amount = max_amount = None
    return make_row(
        title=_clean(row.get("title")) or "",
        company=_clean(row.get("company")) or "",
        url=url,
        location=_clean(row.get("location")) or "",
        description=_clean(row.get("description")) or "",
        salary_min=_yearly_amount(min_amount),
        salary_max=_yearly_amount(max_amount),
        arrangement=_structured_arrangement(row, site),
        apply_url=_employer_link(row, url),
        date_posted=_clean(row.get("date_posted")),
        fetched_hours=fetched_hours,
    )
