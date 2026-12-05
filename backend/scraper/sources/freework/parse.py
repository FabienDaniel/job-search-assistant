"""Free-Work API postings to pipeline rows. No I/O."""

from backend.analyzer.work_arrangement import HYBRID, ONSITE, REMOTE
from backend.scraper.ingest.source import employer_apply, make_row
from backend.scraper.web.html_text import html_to_text

_SITE = "https://www.free-work.com/fr/tech-it/job-mission"
_ARRANGEMENTS = {"full": REMOTE, "partial": HYBRID, "none": ONSITE}


def _pay(j: dict) -> str:
    lines = []
    if j.get("annualSalary"):
        lines.append(f"Salary: {j['annualSalary']}")
    if j.get("dailySalary"):
        lines.append(f"Daily rate: {j['dailySalary']}")
    if j.get("duration") or j.get("durationValue"):
        lines.append(
            f"Duration: {j.get('durationValue') or ''} {j.get('durationPeriod') or ''}".strip()
        )
    return "\n".join(lines)


def _row(j: dict) -> dict:
    job_slug = (j.get("job") or {}).get("slug")
    url = f"{_SITE}/{job_slug}/{j.get('slug')}" if job_slug and j.get("slug") else ""
    arrangement = _ARRANGEMENTS.get(j.get("remoteMode"))
    place = (j.get("location") or {}).get("label") or ""
    if arrangement == REMOTE:
        place = f"Remote ({place})" if place else "Remote"
    parts = [
        html_to_text(j.get(k) or "")
        for k in ("description", "candidateProfile", "companyDescription")
    ]
    description = "\n\n".join(p for p in [_pay(j), *parts] if p)
    return make_row(
        title=j.get("title"),
        company=(j.get("company") or {}).get("name") or "",
        url=url,
        location=place,
        description=description,
        arrangement=arrangement,
        posted=j.get("publishedAt"),
        ref=str(j["id"]) if j.get("id") is not None else None,
        apply_url=employer_apply(j.get("applicationUrl")),
    )
