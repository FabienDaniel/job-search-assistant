"""The employer's application link of a LinkedIn job, read from its job page."""

import asyncio
import logging
import random

from backend.scraper.sources.linkedin.browser import (
    DELAY_ENRICHMENT,
    _check_rate_limit,
    _handle_rate_limit,
)

logger = logging.getLogger("jobnavigator.linkedin")


async def _extract_apply_url(page, job_id: str = "") -> str:
    """Extract the external apply URL from the Apply button or embedded data; external Apply buttons are <a> tags linking to /redir/redirect/?url=..., while Easy Apply is a <button> with no href."""
    from urllib.parse import parse_qs, unquote, urlparse

    # Strategy 1: Find <a> tags whose text is "Apply" (not "Easy Apply")
    apply_url = await page.evaluate("""
    () => {
        const links = document.querySelectorAll('a');
        for (const a of links) {
            const text = (a.textContent || '').trim();
            // Match "Apply" but not "Easy Apply" or "Save & apply"
            if (text === 'Apply' || text === 'Apply now') {
                const href = a.getAttribute('href') || '';
                if (href && href.includes('/redir/redirect') || href.startsWith('http')) {
                    return href;
                }
            }
        }
        // Fallback: any <a> with href containing /redir/redirect
        for (const a of links) {
            const href = a.getAttribute('href') || '';
            if (href.includes('/redir/redirect')) {
                return href;
            }
        }
        return '';
    }
    """)

    if apply_url:
        # Parse the real URL from LinkedIn's redirect wrapper
        parsed = urlparse(apply_url)
        url_param = parse_qs(parsed.query).get("url", [])
        if url_param:
            return unquote(url_param[0])
        # If no url param but it's already external, return as-is
        apply_host = (parsed.hostname or "").lower()
        if not (apply_host == "linkedin.com" or apply_host.endswith(".linkedin.com")):
            return apply_url

    # Strategy 2: Search <code> elements (legacy LinkedIn pages)
    code_url = await _search_code_elements_for_apply_url(page, job_id)
    if code_url:
        return code_url

    return ""


async def _search_code_elements_for_apply_url(page, job_id: str = "") -> str:
    """Search <code> elements in current page DOM for JSON containing apply URL."""
    try:
        apply_url = await page.evaluate(
            """
        (jobId) => {
            const codes = document.querySelectorAll('code');
            for (const code of codes) {
                try {
                    const text = code.textContent;
                    if (!text || text.length < 20) continue;
                    // Quick text checks before expensive JSON parse
                    if (!text.includes('companyApplyUrl') && !text.includes('applyUrl')
                        && !text.includes('applyStarter')) continue;
                    // If we have a job ID, prefer code blocks that reference it
                    if (jobId && !text.includes(jobId)) continue;

                    const trimmed = text.trim();
                    if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) continue;
                    const data = JSON.parse(trimmed);

                    function findApplyUrl(obj, depth) {
                        if (depth > 8 || !obj || typeof obj !== 'object') return null;
                        // Direct field: companyApplyUrl
                        if (typeof obj.companyApplyUrl === 'string'
                            && obj.companyApplyUrl.startsWith('http')) {
                            return obj.companyApplyUrl;
                        }
                        // Nested in applyMethod
                        if (obj.applyMethod && typeof obj.applyMethod === 'object') {
                            if (typeof obj.applyMethod.companyApplyUrl === 'string'
                                && obj.applyMethod.companyApplyUrl.startsWith('http')) {
                                return obj.applyMethod.companyApplyUrl;
                            }
                        }
                        // applyStarters array
                        if (Array.isArray(obj.applyStarters)) {
                            for (const s of obj.applyStarters) {
                                if (s && typeof s.companyApplyUrl === 'string'
                                    && s.companyApplyUrl.startsWith('http')) {
                                    return s.companyApplyUrl;
                                }
                            }
                        }
                        // applyUrl (non-LinkedIn)
                        if (typeof obj.applyUrl === 'string'
                            && obj.applyUrl.startsWith('http')
                            && !obj.applyUrl.includes('linkedin.com')) {
                            return obj.applyUrl;
                        }
                        // Recurse
                        if (Array.isArray(obj)) {
                            for (const item of obj) {
                                const found = findApplyUrl(item, depth + 1);
                                if (found) return found;
                            }
                        } else {
                            for (const key of Object.keys(obj)) {
                                const found = findApplyUrl(obj[key], depth + 1);
                                if (found) return found;
                            }
                        }
                        return null;
                    }

                    const found = findApplyUrl(data, 0);
                    if (found) return found;
                } catch(e) { /* JSON parse error or other — skip */ }
            }

            // Fallback: check <script type="application/ld+json"> for JobPosting
            const scripts = document.querySelectorAll('script[type="application/ld+json"]');
            for (const script of scripts) {
                try {
                    const data = JSON.parse(script.textContent);
                    const items = Array.isArray(data) ? data : [data];
                    for (const item of items) {
                        if (item['@type'] === 'JobPosting') {
                            if (item.url && !item.url.includes('linkedin.com'))
                                return item.url;
                        }
                    }
                } catch(e) {}
            }

            return '';
        }
        """,
            job_id,
        )
        if apply_url:
            logger.debug(f"Found apply URL for job {job_id}: {apply_url[:80]}")
            return apply_url
    except Exception as e:
        logger.debug(f"Code element apply URL search failed: {e}")
    return ""


async def _enrich_apply_urls(page, jobs: list[dict]):
    """Navigate to individual job pages to backfill apply URLs, as a separate pass after all cards are collected so it doesn't break card element references during the main scrape loop."""
    needs_enrichment = [j for j in jobs if not j.get("apply_url")]
    if not needs_enrichment:
        logger.info("All jobs already have apply URLs, skipping enrichment")
        return

    logger.info(
        f"Enriching apply URLs for {len(needs_enrichment)} jobs via individual pages"
    )
    enriched = 0
    rate_limit_hits = 0
    for idx, j in enumerate(needs_enrichment):
        job_id = j["job_id"]
        try:
            await page.goto(
                f"https://www.linkedin.com/jobs/view/{job_id}/",
                wait_until="domcontentloaded",
                timeout=15000,
            )
            await asyncio.sleep(random.uniform(*DELAY_ENRICHMENT))

            # 429 check — abort enrichment gracefully (jobs are already collected)
            if await _handle_rate_limit(
                page, f"enrichment {idx + 1}/{len(needs_enrichment)}"
            ):
                rate_limit_hits += 1
                if rate_limit_hits >= 2:
                    logger.warning(
                        f"Hit 429 twice during enrichment, skipping remaining {len(needs_enrichment) - idx} URLs"
                    )
                    break
                await page.goto(
                    f"https://www.linkedin.com/jobs/view/{job_id}/",
                    wait_until="domcontentloaded",
                    timeout=15000,
                )
                await asyncio.sleep(random.uniform(*DELAY_ENRICHMENT))
                if await _check_rate_limit(page):
                    logger.warning(
                        f"Still rate-limited after retry, skipping remaining {len(needs_enrichment) - idx} URLs"
                    )
                    break

            url = await _extract_apply_url(page, job_id)
            if url:
                j["apply_url"] = url
                j["url"] = url
                enriched += 1
                logger.debug(f"Enriched apply URL for {job_id}: {url[:80]}")
        except Exception as e:
            logger.debug(f"Apply URL enrichment failed for {job_id}: {e}")

    logger.info(
        f"Apply URL enrichment: {enriched}/{len(needs_enrichment)} jobs enriched"
    )
