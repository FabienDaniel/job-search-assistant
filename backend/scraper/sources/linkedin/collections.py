"""A LinkedIn collection (recommended, top applicant): its pages, scrolled and paginated,
and each card clicked for the job's details."""

import asyncio
import logging
import random
import re

from backend.scraper.sources.linkedin.apply_urls import _extract_apply_url
from backend.scraper.sources.linkedin.browser import (
    _SIGNED_OUT_URLS,
    DELAY_BEFORE_CLICK,
    DELAY_BETWEEN_CARDS,
    DELAY_BETWEEN_PAGES,
    DELAY_PAGE_LOAD,
    DELAY_SCROLL,
    LinkedInRateLimitError,
    LinkedInSessionExpiredError,
    _check_rate_limit,
    _handle_rate_limit,
)
from backend.scraper.sources.linkedin.parse import _parse_salary_text

logger = logging.getLogger("jobnavigator.linkedin")

ALL_COLLECTIONS = {
    "recommended": "https://www.linkedin.com/jobs/collections/recommended/",
    "top-applicant": "https://www.linkedin.com/jobs/collections/top-applicant/",
}


async def _extract_detail_description(page) -> str:
    """Extract job description text from the right-side detail panel."""
    for sel in [
        '[class*="jobs-description-content__text"]',
        '[class*="jobs-description__content"]',
        '[class*="jobs-box__html-content"]',
        ".jobs-description",
        "#job-details",
    ]:
        el = await page.query_selector(sel)
        if el:
            text = (await el.inner_text()).strip()
            if text and len(text) > 30:
                return text
    return ""


async def _extract_detail_salary(page) -> str:
    """Extract salary text from the detail panel top card / insights area, since LinkedIn renders it there alongside location/workplace type with no dedicated selector."""
    # Strategy 1: specific salary selectors
    for sel in [
        '[class*="salary-main-rail"]',
        '[class*="compensation"]',
        '[class*="job-details-jobs-unified-top-card__job-insight"]',
    ]:
        els = await page.query_selector_all(sel)
        for el in els:
            text = (await el.inner_text()).strip()
            if text and "$" in text:
                # Extract just the salary line from multi-line insight text
                for line in text.split("\n"):
                    line = line.strip()
                    if "$" in line:
                        return line
    # Strategy 2: scan the entire top card for any $ amount
    for sel in [
        '[class*="jobs-unified-top-card"]',
        '[class*="job-details-jobs-unified-top-card"]',
        '[class*="top-card"]',
    ]:
        el = await page.query_selector(sel)
        if el:
            text = (await el.inner_text()).strip()
            for line in text.split("\n"):
                line = line.strip()
                if "$" in line and re.search(r"\$[\d,]+", line):
                    return line
    # Strategy 3: look for the metadata wrapper in cards (visible on the left panel)
    for sel in [
        '[class*="job-card-container__metadata-wrapper"]',
        '[class*="metadata-wrapper"]',
    ]:
        # Find the currently active/selected card
        active = await page.query_selector(
            '[class*="job-card--active"]'
        ) or await page.query_selector('[class*="job-card-list__entity--active"]')
        if active:
            el = await active.query_selector(sel)
            if el:
                text = (await el.inner_text()).strip()
                if "$" in text:
                    return text
    return ""


async def _scroll_job_list(page):
    """Scroll the left-side job list panel via mouse wheel to load lazy-rendered cards, since LinkedIn renders only ~7 initially and mouse wheel is the reliable trigger."""
    count_js = "() => document.querySelectorAll('a[href*=\"/jobs/view/\"]').length"
    initial_count = await page.evaluate(count_js)

    first_card = await page.query_selector('a[href*="/jobs/view/"]')
    if not first_card:
        return

    box = await first_card.bounding_box()
    if not box:
        return

    await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    prev_count = initial_count
    no_change = 0
    for i in range(20):
        await page.mouse.wheel(0, 600)
        await asyncio.sleep(random.uniform(*DELAY_SCROLL))
        cur = await page.evaluate(count_js)
        if cur > prev_count:
            prev_count = cur
            no_change = 0
        else:
            no_change += 1
            if no_change >= 3:
                break

    final_count = await page.evaluate(count_js)
    if final_count > initial_count:
        logger.info(
            f"Scroll loaded {final_count - initial_count} cards ({initial_count} → {final_count})"
        )


async def _scrape_page_with_clicks(
    page, seen_ids: set, collection_name: str
) -> list[dict]:
    """Extract all cards on the page by clicking each to load its detail panel for salary + description, returning fully enriched job dicts."""
    await _scroll_job_list(page)

    job_links = await page.query_selector_all('a[href*="/jobs/view/"]')
    # Build ordered unique list
    ordered = []
    for link in job_links:
        try:
            href = await link.get_attribute("href") or ""
            match = re.search(r"/jobs/view/(\d+)", href)
            if not match:
                continue
            job_id = match.group(1)
            if job_id in seen_ids:
                continue
            seen_ids.add(job_id)
            ordered.append((job_id, link))
        except Exception:
            continue

    if not ordered:
        return []

    jobs = []
    for idx, (job_id, link) in enumerate(ordered):
        try:
            job_url = f"https://www.linkedin.com/jobs/view/{job_id}/"

            # --- Card-level extraction ---
            title = ""
            sr_span = await link.query_selector("span.sr-only")
            if sr_span:
                title = (await sr_span.inner_text()).strip()
            if not title:
                aria = await link.get_attribute("aria-label") or ""
                if aria:
                    title = aria.strip()
            if not title:
                for sel in ["h3", "h4"]:
                    el = await link.query_selector(sel)
                    if el:
                        title = (await el.inner_text()).strip()
                        if title:
                            break
            if not title:
                continue

            # Clean LinkedIn title suffixes
            title = re.sub(r"\s+with verification$", "", title, flags=re.IGNORECASE)

            company = ""
            location = ""
            card_li = await link.evaluate_handle("el => el.closest('li')")
            card_el = card_li.as_element() if card_li else None
            if card_el:
                for sel in [
                    '[class*="subtitle"]',
                    '[class*="company"]',
                    '[class*="artdeco-entity-lockup__subtitle"]',
                ]:
                    el = await card_el.query_selector(sel)
                    if el:
                        company = (await el.inner_text()).strip()
                        if company:
                            break
                for sel in [
                    '[class*="caption"]',
                    '[class*="location"]',
                    '[class*="artdeco-entity-lockup__caption"]',
                ]:
                    el = await card_el.query_selector(sel)
                    if el:
                        location = (await el.inner_text()).strip()
                        if location:
                            break

            # --- Click card to load detail panel ---
            try:
                await link.scroll_into_view_if_needed()
                await asyncio.sleep(random.uniform(*DELAY_BEFORE_CLICK))
                await link.click()
                # Wait for detail panel to update — watch for description element
                try:
                    await page.wait_for_selector(
                        '[class*="jobs-description-content__text"], [class*="jobs-description__content"], #job-details',
                        timeout=5000,
                    )
                except Exception:
                    pass
                await asyncio.sleep(random.uniform(*DELAY_BETWEEN_CARDS))

                # Check for 429 after loading detail
                if await _handle_rate_limit(page, f"card {idx + 1}/{len(ordered)}"):
                    # After waiting, re-click to retry
                    try:
                        await link.click()
                        await asyncio.sleep(random.uniform(*DELAY_BETWEEN_CARDS))
                    except Exception:
                        pass
            except Exception as click_err:
                logger.debug(f"Click failed for {job_id}: {click_err}")

            # --- Detail panel extraction ---
            description = await _extract_detail_description(page)
            salary_text = await _extract_detail_salary(page)
            salary_info = _parse_salary_text(salary_text)
            apply_url = await _extract_apply_url(page, job_id)

            primary_url = apply_url if apply_url else job_url

            jobs.append(
                {
                    "title": title,
                    "company": company,
                    "url": primary_url,
                    "linkedin_url": job_url,
                    "apply_url": apply_url,
                    "location": location,
                    "job_id": job_id,
                    "collection": collection_name,
                    "description": description,
                    "salary_text": salary_info["salary_text"],
                    "salary_min": salary_info["salary_min"],
                    "salary_max": salary_info["salary_max"],
                }
            )
        except Exception as e:
            logger.debug(f"Error processing card {job_id}: {e}")
            continue

    return jobs


async def _scrape_collection(page, url: str, collection_name: str) -> list[dict]:
    """Scrape a LinkedIn collection: paginate via ?start=N, click each card for detail panel."""
    logger.info(f"Scraping LinkedIn collection: {collection_name}")

    PAGE_SIZE = 25
    all_jobs = []
    seen_ids = set()

    rate_limit_hits = 0
    for page_num in range(20):  # up to 500 jobs
        start = page_num * PAGE_SIZE
        page_url = f"{url}?start={start}" if "?" not in url else f"{url}&start={start}"
        logger.info(f"Loading {collection_name} page {page_num + 1} (start={start})")

        await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(random.uniform(*DELAY_PAGE_LOAD))

        # A session that died mid-run lands on the login wall: say so instead of reporting 0 jobs.
        if any(part in (page.url or "") for part in _SIGNED_OUT_URLS):
            raise LinkedInSessionExpiredError(
                f"LinkedIn session expired — {collection_name} redirected to the login page."
            )

        if await _handle_rate_limit(page, f"page {page_num + 1}"):
            rate_limit_hits += 1
            await page.goto(page_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(random.uniform(*DELAY_PAGE_LOAD))
            if await _check_rate_limit(page):
                if rate_limit_hits >= 2 or not all_jobs:
                    # No jobs collected yet or repeated — raise so caller reports error
                    raise LinkedInRateLimitError(
                        f"LinkedIn 429 rate limit on {collection_name} page {page_num + 1}. "
                        f"Try again in 15-30 minutes."
                    )
                # We have some jobs already, stop gracefully
                logger.warning(
                    f"Still rate-limited after retry, returning {len(all_jobs)} jobs collected so far"
                )
                break

        page_jobs = await _scrape_page_with_clicks(page, seen_ids, collection_name)
        logger.info(f"Page {page_num + 1}: {len(page_jobs)} new jobs")

        if not page_jobs:
            logger.info(f"No new jobs on page {page_num + 1}, stopping pagination")
            break

        all_jobs.extend(page_jobs)

        if (page_num + 1) % 3 == 0:
            logger.info(f"Progress: {len(all_jobs)} total jobs from {collection_name}")

        await asyncio.sleep(random.uniform(*DELAY_BETWEEN_PAGES))

    logger.info(f"Extracted {len(all_jobs)} jobs from {collection_name}")
    return all_jobs
