"""The JSON shape of a company in the API."""

from backend.models.db import Company
from backend.scraper.ats.registry import scrape_type


def _company_to_dict(
    c: Company,
    application_count: int = 0,
    h1b=None,
    open_jobs: int = 0,
    open_jobs_week: int = 0,
    avg_fit=None,
    last_error=None,
    last_run_warning: bool = False,
    last_run_at=None,
    warning_acknowledged: bool = False,
) -> dict:
    urls = c.scrape_urls or []
    detected_types = {url: scrape_type(url) for url in urls if url.strip()}
    # h1b is a VisaCache row (or None) for this company — H-1B metrics live there now.
    return {
        "id": str(c.id),
        "name": c.name,
        "aliases": c.aliases or [],
        "auto_scoring_depth": c.auto_scoring_depth,
        "active": c.active,
        "hidden": c.hidden,
        "scrape_urls": urls,
        "tier": c.tier,
        "selected_resume_ids": c.selected_resume_ids or [],
        "playwright_enabled": c.playwright_enabled,
        "scrape_interval_minutes": c.scrape_interval_minutes,
        "title_include_expr": c.title_include_expr,
        "title_exclude_keywords": c.title_exclude_keywords or [],
        "wait_for_selector": c.wait_for_selector,
        "max_pages": c.max_pages or 5,
        "jobspy_search_term": c.jobspy_search_term,
        "h1b_slug": c.h1b_slug,
        "detected_scrape_types": detected_types,
        "application_count": application_count,
        "open_jobs": open_jobs,
        "open_jobs_week": open_jobs_week,
        "avg_fit": avg_fit,
        "last_error": last_error,
        "last_run_warning": last_run_warning,
        "last_run_at": last_run_at,
        "warning_acknowledged_at": c.warning_acknowledged_at.isoformat()
        if c.warning_acknowledged_at
        else None,
        # True while the acknowledgement still covers the newest run — the UI
        # mutes the warning instead of hiding it, so the history stays readable.
        "warning_acknowledged": warning_acknowledged,
        "h1b_lca_count": h1b.lca_count if h1b else None,
        "h1b_approval_rate": h1b.approval_rate if h1b else None,
        "h1b_median_salary": h1b.median_salary if h1b else None,
        "h1b_last_checked": h1b.fetched_at.isoformat()
        if (h1b and h1b.fetched_at)
        else None,
        "last_scraped_at": c.last_scraped_at.isoformat() if c.last_scraped_at else None,
        "notes": c.notes,
    }
