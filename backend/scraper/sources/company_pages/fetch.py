"""Reading a company's career pages: each URL through the handler of its applicant tracking
system, or the generic Playwright reader."""

import logging

from backend.scraper._shared.browser import _close_page, _new_page
from backend.scraper.ats import generic, registry

logger = logging.getLogger("jobnavigator.scraper.sources.company_pages")


async def _dispatch_ats(
    url: str, debug: bool = False, shared_browser=None, max_pages: int | None = None
):
    """Call the handler `ats.registry` picks for this URL, or the generic reader. `max_pages`
    only caps Playwright-paginated readers (Meta, Google, generic). The API handlers read the whole board."""
    handler = registry.detect(url)
    if handler is not None:
        return await handler.scrape(
            url, debug=debug, browser=shared_browser, max_pages=max_pages
        )
    # None keeps generic's own default page cap.
    return await generic.scrape(
        url,
        browser=shared_browser,
        debug=debug,
        **({"max_pages": max_pages} if max_pages else {}),
    )


def _ats_labels_for(urls) -> str:
    """Return a comma-separated list of distinct ATS labels for these URLs, for activity-log messages (e.g. "Acme (Greenhouse): 3 new"); strips the API/AJAX/(Playwright) suffix from the registry labels for compactness."""
    labels = set()
    for u in urls:
        u = (u or "").strip()
        if not u:
            continue
        # "Workday API" → "Workday"; "Generic (Playwright)" → "Generic"; "TalentBrew AJAX" → "TalentBrew"
        label = registry.scrape_type(u).split(" ", 1)[0]
        labels.add(label)
    if not labels:
        return "?"
    return ", ".join(sorted(labels))


async def _fetch_postings(company, target_urls: list, browser) -> tuple[list, list]:
    """The fetch half of a company scrape (MT-8): every URL through its ATS handler, deduped
    by posting URL. Returns (postings, url_errors); one URL failing never stops the rest.
    Reads only what the target key covers (URLs, max_pages, wait_for_selector), so the
    result can be shared by every company with the same key."""
    max_pages = getattr(company, "max_pages", 5) or 5
    unique_jobs = []
    seen_urls = set()
    url_errors = []

    for target_url in target_urls:
        try:
            # Handled explicitly here (not via _dispatch_ats's generic branch) because generic
            # needs company.wait_for_selector + max_pages, not _dispatch_ats's defaults.
            if registry.detect(target_url) is not None:
                page_jobs = await _dispatch_ats(
                    target_url, debug=False, shared_browser=browser, max_pages=max_pages
                )
            else:
                page = await _new_page(browser)
                await generic._setup_route_blocks(page)
                await page.goto(
                    target_url, wait_until="domcontentloaded", timeout=30000
                )
                wait_sel = getattr(company, "wait_for_selector", None)
                await generic._wait_for_content(page, wait_sel)
                page_jobs = await generic._extract_all_pages(
                    page,
                    target_url,
                    max_pages,
                    wait_for_selector=wait_sel,
                )
                await _close_page(page)
            for j in page_jobs:
                if j["url"] not in seen_urls:
                    seen_urls.add(j["url"])
                    unique_jobs.append(j)
        except Exception as e:
            logger.warning(f"Scrape error on {target_url}: {e}")
            url_errors.append(f"{target_url}: {type(e).__name__}: {e}")
    return unique_jobs, url_errors
