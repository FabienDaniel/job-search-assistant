"""freehire API payloads to the pipeline's rows, and a search to its API query."""

from urllib.parse import parse_qsl, urlparse

from backend.models.db import Search
from backend.scraper._shared.html_text import html_to_text
from backend.scraper.ingest.source import make_row

_DROP_PARAMS = {"limit", "offset", "page", "per_page"}


def query_params(search: Search) -> dict:
    """The operator's freehire filters (from direct_url) plus q from search_term. A shared
    fetch's target key is built from it, so two searches with the same query share a fetch."""
    params = {}
    du = (getattr(search, "direct_url", None) or "").strip()
    if du and "freehire" in du:
        for k, v in parse_qsl(urlparse(du).query, keep_blank_values=False):
            if k.lower() not in _DROP_PARAMS:
                params[k] = v
    term = (getattr(search, "search_term", None) or "").strip()
    if term:
        params["q"] = term
    return params


def annual_salary(enrichment: dict) -> tuple:
    """(min, max) of freehire's enrichment only for a yearly USD salary. Month and hour
    periods are not annualised, and another currency stays out of the USD columns."""
    if not enrichment.get("salary_min"):
        return None, None
    if enrichment.get("salary_period") not in ("year", None):
        return None, None
    if str(enrichment.get("salary_currency") or "").upper() != "USD":
        return None, None
    return enrichment.get("salary_min"), enrichment.get("salary_max")


def parse_job(raw: dict) -> dict:
    sal_min, sal_max = annual_salary(raw.get("enrichment") or {})
    return make_row(
        title=raw.get("title") or "",
        company=raw.get("company") or "",
        url=raw.get("url") or "",  # the employer's own ATS apply link
        location=raw.get("location") or "",
        description=html_to_text(raw.get("description") or ""),
        posted=raw.get("posted_at"),
        salary_min=sal_min,
        salary_max=sal_max,
    )
