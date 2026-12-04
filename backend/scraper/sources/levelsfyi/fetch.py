"""Reading levels.fyi in a browser. Its API responses are encrypted, so the search page is
read from the DOM and each job's data from its page's `__NEXT_DATA__`."""

import asyncio
import logging
import time

from backend.models.db import Search
from backend.scraper._shared import levels_jobs
from backend.scraper._shared.browser import _close_page, _get_browser, _new_page
from backend.scraper.sources.levelsfyi.parse import (
    _levelsfyi_job_id,
    _parse_levelsfyi_salary,
    listing_row,
)

logger = logging.getLogger("jobnavigator.playwright")


async def _levelsfyi_extract_jobs_from_card(
    card, page, seen_ids: set, debug: bool = False
):
    """Extract all job links from a single company card. Returns (jobs, rejected)."""
    jobs = []
    rejected_list = []

    company_name = ""
    try:
        h2 = await card.query_selector("h2")
        if h2:
            company_name = (await h2.inner_text()).strip()
    except Exception:
        pass

    scope = card if card else page
    links = await scope.query_selector_all('a[href*="jobId="]')

    for link in links:
        href = await link.get_attribute("href") or ""
        if not href:
            continue

        job_id = _levelsfyi_job_id(href)
        if not job_id:
            continue
        if job_id in seen_ids:
            continue
        seen_ids.add(job_id)

        title = ""
        try:
            title_el = await link.query_selector('[class*="__companyJobTitle"]')
            if title_el:
                title = await title_el.evaluate("""el => {
                    const clone = el.cloneNode(true);
                    const spans = clone.querySelectorAll('span');
                    spans.forEach(s => s.remove());
                    return clone.textContent.trim();
                }""")
        except Exception:
            pass

        location = ""
        work_arrangement = None
        salary_min = salary_max = None
        try:
            loc_el = await link.query_selector('[class*="__companyJobLocation"]')
            if loc_el:
                loc_text = (await loc_el.inner_text()).strip()
                location, work_arrangement, salary_min, salary_max = (
                    _parse_levelsfyi_salary(loc_text)
                )
        except Exception:
            pass

        date_posted = ""
        try:
            date_el = await link.query_selector('[class*="__companyJobDate"]')
            if date_el:
                date_posted = (await date_el.inner_text()).strip()
        except Exception:
            pass

        job_url = f"https://www.levels.fyi/jobs?jobId={job_id}"

        if not title:
            if debug:
                rejected_list.append(
                    {
                        "title": "(empty)",
                        "url": job_url,
                        "company": company_name,
                        "reason": "No title",
                    }
                )
            continue

        jobs.append(
            {
                "title": title,
                "url": job_url,
                "company": company_name,
                "location": location,
                "work_arrangement": work_arrangement,
                "salary_min": salary_min,
                "salary_max": salary_max,
                "date_posted": date_posted,
            }
        )

    return jobs, rejected_list


async def _levelsfyi_extract_detail(page, job_url: str) -> dict:
    """Visit a levels.fyi job detail page and extract application URL, salary and description from
    its __NEXT_DATA__ JSON (levels_jobs.job_fields). `found` is True when the page had the job's
    data, so a missing application URL means the job is applied to on levels.fyi itself."""
    result = {
        "application_url": None,
        "salary_min": None,
        "salary_max": None,
        "description": None,
        "found": False,
    }

    try:
        await page.goto(job_url, wait_until="domcontentloaded", timeout=20000)

        # __NEXT_DATA__ is SSR — available immediately on domcontentloaded
        try:
            next_data = await page.evaluate("""() => {
                const el = document.getElementById('__NEXT_DATA__');
                if (!el) return null;
                try { return JSON.parse(el.textContent); } catch { return null; }
            }""")

            job_data = levels_jobs.job_object(next_data) if next_data else {}
            if job_data:
                result.update(levels_jobs.job_fields(job_data), found=True)
        except Exception as e:
            logger.debug(
                f"levels.fyi detail __NEXT_DATA__ extraction failed for {job_url}: {e}"
            )

    except Exception as e:
        logger.debug(f"levels.fyi detail page failed for {job_url}: {e}")

    return result


async def _scrape_levelsfyi(
    url: str, browser=None, debug: bool = False, max_pages: int = 50
) -> list[dict] | tuple:
    """Scrape levels.fyi job listings via Playwright DOM extraction (paginate, then enrich detail pages); returns a list of job dicts, or (jobs, rejected) when debug=True."""
    own_browser = browser is None
    pw = None
    if own_browser:
        pw, browser = await _get_browser()

    jobs = []
    rejected = []
    page = None
    page_num = 0
    try:
        page = await _new_page(browser)
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)

        # Wait for job cards to render (client-side decryption + React render)
        try:
            await page.wait_for_selector('a[href*="jobId="]', timeout=20000)
        except Exception:
            logger.warning(
                "levels.fyi: job card selector timed out, trying fallback wait"
            )
            await asyncio.sleep(8)
        await asyncio.sleep(3)

        # Dismiss cookie consent + onboarding modal overlay via JS
        # (Playwright .click() fails because the onboarding overlay intercepts pointer events)
        try:
            await page.evaluate("""() => {
                // Accept cookies via JS click (bypasses overlay)
                const cookieBtn = document.querySelector('[data-cky-tag="accept-button"]');
                if (cookieBtn) cookieBtn.click();
                // Remove onboarding overlay that blocks pointer events
                // Do NOT click closeButton — it triggers React re-render that unmounts content
                document.querySelectorAll('[class*="onboarding-modal"][class*="overlay"]').forEach(el => el.remove());
            }""")
        except Exception:
            pass

        seen_ids = set()

        # ── Pass 1: Paginate through search results ──────────────────────
        while page_num < max_pages:
            page_num += 1

            # Primary card selector, with fallback using :has() pseudo-class
            cards = await page.query_selector_all(
                '[class*="company-jobs-preview-card"][class*="__container"]'
            )
            if not cards:
                cards = await page.query_selector_all('div:has(> a[href*="jobId="])')
            if not cards:
                cards = [None]

            page_count = 0
            for card in cards:
                card_jobs, card_rejected = await _levelsfyi_extract_jobs_from_card(
                    card, page, seen_ids, debug
                )
                jobs.extend(card_jobs)
                rejected.extend(card_rejected)
                page_count += len(card_jobs)

            logger.info(
                f"levels.fyi: page {page_num} — {page_count} new jobs ({len(jobs)} total)"
            )

            # Click next pagination button
            has_next = False
            try:
                pag_buttons = await page.query_selector_all(
                    '[class*="paginationButton"] button.MuiButton-root'
                )
                if not pag_buttons:
                    logger.info("levels.fyi: no pagination buttons, single page")
                    break

                next_page = page_num + 1
                for btn in pag_buttons:
                    btn_text = (await btn.inner_text()).strip()
                    if btn_text == str(next_page):
                        # Snapshot current job IDs before navigating
                        old_links = await page.query_selector_all('a[href*="jobId="]')
                        old_first_href = ""
                        if old_links:
                            old_first_href = (
                                await old_links[0].get_attribute("href") or ""
                            )

                        # Use JS click to bypass any overlay interception
                        await btn.evaluate("el => el.click()")
                        has_next = True
                        logger.info(f"levels.fyi: clicked page {next_page}")

                        # Wait for React SPA re-render: either first job link changes
                        # or the clicked button becomes "outlined" (current page indicator)
                        for _wait in range(15):
                            await asyncio.sleep(1)
                            try:
                                new_links = await page.query_selector_all(
                                    'a[href*="jobId="]'
                                )
                                new_first = ""
                                if new_links:
                                    new_first = (
                                        await new_links[0].get_attribute("href") or ""
                                    )
                                if new_first and new_first != old_first_href:
                                    break  # Content changed
                                # Also check if MUI button got outlined class (current page)
                                cur_btns = await page.query_selector_all(
                                    '[class*="paginationButton"] button.MuiButton-root'
                                )
                                for cb in cur_btns:
                                    cb_text = (await cb.inner_text()).strip()
                                    cb_class = await cb.get_attribute("class") or ""
                                    if (
                                        cb_text == str(next_page)
                                        and "outlined" in cb_class.lower()
                                    ):
                                        break
                                else:
                                    continue
                                break  # outlined button found
                            except Exception:
                                continue
                        else:
                            logger.warning(
                                f"levels.fyi: page {next_page} content didn't change after 15s"
                            )

                        await asyncio.sleep(1)  # Extra settle time
                        break

                if not has_next:
                    logger.info(
                        f"levels.fyi: no button for page {next_page}, done paginating"
                    )
                    break

            except Exception as e:
                logger.warning(f"levels.fyi pagination error: {e}")
                break

            if page_count == 0 and page_num > 2:
                logger.info("levels.fyi: 0 new jobs for 2+ consecutive pages, stopping")
                break

        # ── Pass 3: Enrich jobs with detail page data (concurrent) ────────
        if jobs:
            NUM_TABS = 5
            start_p3 = time.time()
            logger.info(
                f"levels.fyi: Pass 3 — enriching {len(jobs)} jobs with {NUM_TABS} tabs"
            )
            enriched = 0
            detail_pages = []

            try:
                for _ in range(NUM_TABS):
                    detail_pages.append(await _new_page(browser))

                # Each tab processes its own slice — no contention
                async def _worker(_tab_idx, pg, job_slice):
                    nonlocal enriched
                    for j in job_slice:
                        job_id = _levelsfyi_job_id(j["url"])
                        if not job_id:
                            continue
                        detail_url = f"https://www.levels.fyi/jobs?jobId={job_id}"
                        try:
                            detail = await _levelsfyi_extract_detail(pg, detail_url)
                            if detail.get("application_url"):
                                j["application_url"] = detail["application_url"]
                            elif detail.get("found"):
                                j["levels_apply"] = (
                                    True  # no employer link: applied to on levels.fyi
                                )
                            if detail.get("description"):
                                j["description"] = detail["description"]
                            if detail.get("salary_min") and (
                                not j.get("salary_min")
                                or detail["salary_min"] != j["salary_min"]
                            ):
                                j["salary_min"] = detail["salary_min"]
                                j["salary_max"] = detail.get("salary_max")
                            enriched += 1
                        except Exception as e:
                            logger.debug(
                                f"levels.fyi: detail failed for {j.get('title', '?')}: {e}"
                            )

                slices = [[] for _ in range(NUM_TABS)]
                for i, j in enumerate(jobs):
                    slices[i % NUM_TABS].append(j)

                await asyncio.gather(
                    *[
                        _worker(idx, detail_pages[idx], slices[idx])
                        for idx in range(NUM_TABS)
                    ]
                )

                logger.info(
                    f"levels.fyi: Pass 3 done — enriched {enriched}/{len(jobs)} jobs in {time.time() - start_p3:.1f}s"
                )
            finally:
                for dp in detail_pages:
                    await _close_page(dp)

    except Exception as e:
        logger.error(f"levels.fyi scraper error: {e}")
        if debug:
            rejected.append(
                {"title": "(error)", "url": url, "company": "", "reason": str(e)}
            )
    finally:
        if page:
            await _close_page(page)
        if own_browser:
            if browser:
                await browser.close()
            if pw:
                await pw.stop()

    logger.info(
        f"levels.fyi: {len(jobs)} jobs extracted, {len(rejected)} rejected across {page_num} pages"
    )
    if debug:
        return jobs, rejected
    return jobs


async def listing(client, search: Search, limit: int) -> list:
    """Every job of the search URL's first Max pages, with its job page read. Retries up to 3
    times on zero results (levels.fyi rate-limiting or slow render). The size is the search's
    Max pages, not `limit` (the board's own_size)."""
    pw, browser = await _get_browser()
    try:
        search_max_pages = search.max_pages or 50
        raw = await _scrape_levelsfyi(
            search.direct_url, browser=browser, max_pages=search_max_pages
        )

        retry_delays = [10, 20, 30]
        for attempt, delay in enumerate(retry_delays, 1):
            if raw:
                break
            logger.info(f"levels.fyi: 0 results, retry {attempt}/3 in {delay}s")
            await asyncio.sleep(delay)
            raw = await _scrape_levelsfyi(
                search.direct_url, browser=browser, max_pages=search_max_pages
            )
    finally:
        if browser:
            await browser.close()
        if pw:
            await pw.stop()
    return [listing_row(j) for j in raw]
