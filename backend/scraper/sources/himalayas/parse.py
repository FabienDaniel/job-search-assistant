"""Himalayas API jobs to pipeline rows. No I/O."""

from backend.analyzer.work_arrangement import REMOTE
from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import annual_usd, iso_from_ts, make_row


def _row(j: dict) -> dict:
    places = [p for p in j.get("locationRestrictions") or [] if p]
    period = (
        "ANNUAL"
        if str(j.get("salaryPeriod") or "").lower() == "annual"
        else j.get("salaryPeriod")
    )
    sal_min, sal_max = annual_usd(
        j.get("minSalary"), j.get("maxSalary"), period, j.get("currency")
    )
    return make_row(
        title=j.get("title"),
        company=j.get("companyName") or "",
        # The API terms ask to send applicants through applicationLink.
        url=j.get("applicationLink") or j.get("guid") or "",
        location="Remote: " + ", ".join(places) if places else "Remote (worldwide)",
        description=html_to_text(j.get("description") or ""),
        salary_min=sal_min,
        salary_max=sal_max,
        arrangement=REMOTE,
        posted=iso_from_ts(j.get("pubDate")),
    )
