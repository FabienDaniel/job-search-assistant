"""Apify dataset items to pipeline rows, one parser per actor. No I/O."""

import re
from datetime import datetime, timedelta, timezone

from backend.analyzer.salary_extractor import extract_salary
from backend.analyzer.work_arrangement import (
    HYBRID,
    ONSITE,
    REMOTE,
)
from backend.scraper._shared.html_text import html_to_text

_NOT_ANNUAL = re.compile(r"\b(hour|hr|day|week|month)\b", re.IGNORECASE)


def _annual_from_text(text: str) -> tuple:
    """(min, max) from a salary line such as "$120,000 - $150,000 a year"; "$25 - $30 an hour" gives (None, None)."""
    if not text or _NOT_ANNUAL.search(text):
        return None, None
    found = extract_salary(text)
    if found["salary_source"] != "posting":
        return None, None
    return found["salary_min"], found["salary_max"]


def _parse_indeed(raw: dict) -> dict:
    sal_min, sal_max = _annual_from_text(str(raw.get("salary") or ""))
    return {
        "title": raw.get("positionName") or "",
        "company": raw.get("company") or "",
        "url": raw.get("url") or "",
        "location": raw.get("location") or "",
        "description": raw.get("description") or "",
        "salary_min": sal_min,
        "salary_max": sal_max,
        "arrangement": None,
        "posted": raw.get("postedAt"),
    }


def _parse_linkedin(raw: dict) -> dict:
    sal_min, sal_max = _annual_from_text(str(raw.get("salary") or ""))
    job_id = str(raw.get("id") or "")
    return {
        "title": raw.get("title") or "",
        "company": raw.get("companyName") or "",
        # The form every other LinkedIn source stores, so the same posting dedups across them.
        "url": f"https://www.linkedin.com/jobs/view/{job_id}"
        if job_id.isdigit()
        else (raw.get("url") or ""),
        "location": raw.get("location") or "",
        "description": raw.get("description") or "",
        "salary_min": sal_min,
        "salary_max": sal_max,
        "arrangement": None,
        "posted": raw.get("postedDate"),
    }


def _parse_glassdoor(raw: dict) -> dict:
    pay = raw.get("pay") or {}
    annual = str(pay.get("period") or "").upper() == "ANNUAL"
    sal_min = pay.get("min") if annual else None
    sal_max = (pay.get("max") or sal_min) if annual else None
    return {
        "title": raw.get("title") or "",
        "company": (raw.get("employer") or {}).get("name") or "",
        "url": raw.get("url") or raw.get("seoUrl") or "",
        "location": (raw.get("location") or {}).get("name") or "",
        "description": html_to_text(raw.get("description") or ""),
        "salary_min": int(sal_min) if sal_min else None,
        "salary_max": int(sal_max) if sal_max else None,
        "arrangement": None,
        # Glassdoor gives an age, not a date.
        "posted": (
            (datetime.now(timezone.utc) - timedelta(days=raw["ageInDays"]))
            .date()
            .isoformat()
            if isinstance(raw.get("ageInDays"), int)
            else None
        ),
    }


def _derived_location(raw: dict) -> str:
    """First entry of `locations_derived` (a string or a {city, admin, country} object), else `locations_alt`."""
    for loc in raw.get("locations_derived") or []:
        if isinstance(loc, str) and loc.strip():
            return loc.strip()
        if isinstance(loc, dict):
            parts = [loc.get(k) for k in ("city", "admin", "country") if loc.get(k)]
            if parts:
                return ", ".join(parts)
    alt = raw.get("locations_alt")
    if isinstance(alt, list):
        alt = ", ".join(str(a) for a in alt if a)
    return str(alt or "")


def _parse_career_site(raw: dict) -> dict:
    sal_min = sal_max = None
    if str(raw.get("ai_salary_unit_text") or "").upper() == "YEAR":
        sal_min = raw.get("ai_salary_min_value") or raw.get("ai_salary_value")
        sal_max = raw.get("ai_salary_max_value") or sal_min
    # "Remote OK" / "Remote Solely" / "Hybrid" / "On-site"
    arrangement = str(raw.get("ai_work_arrangement") or "")
    if arrangement.lower().startswith("remote"):
        arrangement = "remote"
    return {
        "title": raw.get("title") or "",
        "company": raw.get("organization") or "",
        "url": raw.get("url") or "",
        "location": _derived_location(raw),
        "description": raw.get("description_text") or "",
        "salary_min": int(sal_min) if sal_min else None,
        "salary_max": int(sal_max) if sal_max else None,
        "arrangement": arrangement or None,
        "posted": raw.get("date_posted"),
    }


_REMOTE_STATUS = {"REMOTE": REMOTE, "HYBRID": HYBRID, "ONSITE": ONSITE}


def _iso_date(ts) -> str | None:
    """Unix seconds -> "YYYY-MM-DD" (UTC); anything else -> None."""
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def _parse_behance(raw: dict) -> dict:
    """Behance lists no salary on this actor's rows."""
    return {
        "title": raw.get("title") or "",
        "company": raw.get("companyName") or "",
        "url": raw.get("url") or "",
        "location": raw.get("locationDisplay") or "",
        "description": html_to_text(raw.get("description") or ""),
        "salary_min": None,
        "salary_max": None,
        "arrangement": _REMOTE_STATUS.get(str(raw.get("remoteStatus") or "").upper()),
        "posted": _iso_date(raw.get("postedOn")),
    }


def _hollylist_salary(raw: dict) -> tuple:
    """(min, max) of the first salary row that the posting gives per year in USD, else (None, None).
    Another currency stays in the description text, as on caribbeanjobs."""
    for s in raw.get("salaries") or []:
        if (
            isinstance(s, dict)
            and s.get("isOriginal")
            and str(s.get("period") or "").lower() == "year"
            and str(s.get("currency") or "").upper() == "USD"
        ):
            lo, hi = s.get("min"), s.get("max")
            return (int(lo) if lo else None), (int(hi or lo) if (hi or lo) else None)
    return None, None


def _parse_hollylist(raw: dict) -> dict:
    loc = next((l for l in raw.get("locations") or [] if isinstance(l, dict)), {})
    sal_min, sal_max = _hollylist_salary(raw)
    work = next(
        (w.get("type") for w in raw.get("workType") or [] if isinstance(w, dict)), None
    )
    return {
        "title": (raw.get("title") or "").strip(),
        "company": (raw.get("company") or {}).get("name") or "",
        "url": raw.get("url") or "",
        "location": ", ".join(
            p for p in (loc.get("city"), loc.get("region"), loc.get("countryCode")) if p
        ),
        "description": (raw.get("description") or {}).get("text") or "",
        "salary_min": sal_min,
        "salary_max": sal_max,
        "arrangement": work if work in (REMOTE, HYBRID, ONSITE) else None,
        "posted": (raw.get("dates") or {}).get("posted"),
    }
