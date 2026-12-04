"""levels.fyi cards and job data to pipeline rows. No I/O."""

import re

from backend.scraper._shared import levels_jobs
from backend.scraper.ingest.source import make_row
from backend.scraper.postings.postings import is_short_link


def _is_levelsfyi(url: str) -> bool:
    """Check if URL is a levels.fyi job search page."""
    return "levels.fyi" in url.lower() and "/jobs" in url.lower()


def _parse_levelsfyi_salary(
    location_text: str,
) -> tuple[str, str | None, int | None, int | None]:
    """Parse levels.fyi location+salary string like 'San Francisco, CA · Remote · $200K - $300K' into (location, work_arrangement, salary_min, salary_max)."""
    if not location_text:
        return ("", None, None, None)

    # The separator can be a unicode middle dot or a regular dot
    parts = [p.strip() for p in re.split(r"\s*[·\u00b7]\s*", location_text)]
    location = parts[0] if parts else ""
    work_arrangement = None
    salary_min = salary_max = None

    for part in parts[1:]:
        part_lower = part.lower().strip()
        if part_lower in ("remote", "on-site", "hybrid"):
            work_arrangement = part.strip()
        elif "$" in part:
            # "$45/hr" is not a yearly figure (the rule below would read $45 as $45K).
            from backend.analyzer.salary_extractor import is_non_annual

            if is_non_annual(part):
                continue
            amounts = re.findall(r"\$(\d+(?:\.\d+)?)\s*[Kk]?", part)
            for i, amt in enumerate(amounts):
                val = int(float(amt))
                if val < 10000:
                    val *= 1000
                if i == 0:
                    salary_min = val
                elif i == 1:
                    salary_max = val

    return (location, work_arrangement, salary_min, salary_max)


# Ids were 18 digits until 2026-10-09 and are base-36 since ("2ci7r6weraiqb"); \d+ kept only the
# leading digits, which gave a 404 job page and merged unrelated jobs into one id.
_JOB_ID_RE = levels_jobs.JOB_ID_RE


def _levelsfyi_job_id(href: str) -> str | None:
    """The job id from a levels.fyi link, or None."""
    return levels_jobs.job_id(href)


def listing_row(j: dict) -> dict:
    """A scraped job as a pipeline row. `url` is the employer's application link when the job
    page names one, and the job may already be stored under its levels.fyi page. A job page
    with no application link is applied to on levels.fyi itself. The card carries
    "· Remote" / "· Hybrid" next to the salary, which analysis reads as the arrangement."""
    apply_url = j.get("application_url") or ""
    url = apply_url or j["url"]
    return make_row(
        title=j["title"],
        company=j["company"],
        url=url,
        location=j.get("location") or "",
        description=j.get("description") or "",
        salary_min=j.get("salary_min"),
        salary_max=j.get("salary_max"),
        arrangement=j.get("work_arrangement"),
        apply_url=url if is_short_link(url) else None,
        easy_apply=bool(j.get("levels_apply") and not apply_url),
        alt_url=j["url"] if apply_url and apply_url != j["url"] else None,
    )
