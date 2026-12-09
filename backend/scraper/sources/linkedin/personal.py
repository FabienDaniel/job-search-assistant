"""LinkedIn Personal source — scrapes /jobs/collections/recommended/ + /jobs/collections/top-applicant/."""

import asyncio
import json
import logging
import random
import time
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from backend.accounts.settings import get_setting
from backend.activity import job_refs
from backend.models.db import Job, Search, SessionLocal, get_existing_external_ids
from backend.scraper.ingest.dedup import make_content_hash, make_external_id
from backend.scraper.postings.posting_links import counts_as_new
from backend.scraper.postings.postings import resolve_short_links
from backend.scraper.sources.linkedin.apply_urls import _enrich_apply_urls
from backend.scraper.sources.linkedin.browser import (
    DELAY_BETWEEN_COLLECTIONS,
    LinkedInSessionExpiredError,
    _check_set_up,
    _ensure_logged_in,
    _get_linkedin_browser,
    _save_cookies,
)
from backend.scraper.sources.linkedin.collections import (
    ALL_COLLECTIONS,
    _scrape_collection,
)

logger = logging.getLogger("jobnavigator.linkedin")


async def run(search: Search) -> dict:
    """Main entry point for linkedin_personal search mode. Scrape collections and save to DB."""
    start_time = time.time()

    pw = None
    browser = None
    context = None
    try:
        db_settings = SessionLocal()
        try:
            email = get_setting(db_settings, "linkedin_email", "")
            password = get_setting(db_settings, "linkedin_password", "")
        finally:
            db_settings.close()
        _check_set_up(email, password)

        collections_to_scrape = search.sources or ["recommended", "top-applicant"]
        collections_to_scrape = [
            c for c in collections_to_scrape if c in ALL_COLLECTIONS
        ]
        if not collections_to_scrape:
            collections_to_scrape = list(ALL_COLLECTIONS.keys())

        pw, browser, context, page = await _get_linkedin_browser()
        await _ensure_logged_in(page, context, email, password)

        # Scrape each collection (errors per collection are non-fatal)
        all_jobs = []
        for i, coll_name in enumerate(collections_to_scrape):
            if i > 0:
                await asyncio.sleep(random.uniform(*DELAY_BETWEEN_COLLECTIONS))
            coll_url = ALL_COLLECTIONS[coll_name]
            try:
                coll_jobs = await _scrape_collection(page, coll_url, coll_name)
                all_jobs.extend(coll_jobs)
            except LinkedInSessionExpiredError:
                raise
            except Exception as coll_err:
                logger.warning(
                    f"Collection '{coll_name}' error (continuing): {coll_err}"
                )

        # Deduplicate by job_id across collections
        seen_ids = set()
        unique_jobs = []
        for j in all_jobs:
            if j["job_id"] not in seen_ids:
                seen_ids.add(j["job_id"])
                unique_jobs.append(j)

        # Apply search-level + global title filters
        from backend.scraper.ingest.filters import search_title_filters, title_kept

        _gte_db = SessionLocal()
        try:
            include_kw, exclude_kw = search_title_filters(search, _gte_db)
        finally:
            _gte_db.close()
        kept_jobs = [
            j for j in unique_jobs if title_kept(j["title"], include_kw, exclude_kw)[0]
        ]

        # Company exclude (global + per-search + active companies if flag on)
        db_excl = SessionLocal()
        try:
            from backend.scraper.ingest.filters import build_search_exclude_sets

            global_exclude_set, search_exclude_set = build_search_exclude_sets(
                db_excl, search
            )
            if global_exclude_set or search_exclude_set:
                before = len(kept_jobs)
                kept_jobs = [
                    j
                    for j in kept_jobs
                    if (j.get("company") or "").lower() not in global_exclude_set
                    and (j.get("company") or "").lower() not in search_exclude_set
                ]
                if len(kept_jobs) < before:
                    logger.info(
                        f"LinkedIn: company exclude removed {before - len(kept_jobs)} jobs"
                    )
        finally:
            db_excl.close()

        jobs_found = len(kept_jobs)

        # Enrich apply URLs — only for kept jobs, after all filtering (non-fatal)
        if kept_jobs:
            try:
                await _enrich_apply_urls(page, kept_jobs)
            except Exception as enrich_err:
                logger.warning(f"Apply URL enrichment error (continuing): {enrich_err}")

        # Save to DB
        db = SessionLocal()
        new_jobs = 0
        outcomes = {"new": [], "known": []}
        refs = []
        try:
            existing_ids = get_existing_external_ids(db)
            # Load existing LinkedIn job IDs to skip jobs already imported via extension
            existing_li_ids = {
                r[0]
                for r in db.query(Job.linkedin_job_id)
                .filter(Job.linkedin_job_id != None)
                .all()
            }

            # The loop below writes rows; H-1B lookups for the new jobs happen before it (S2-01).
            from backend.scraper.ingest.analysis import prefetch_h1b

            await prefetch_h1b(
                [
                    j["company"]
                    for j in kept_jobs
                    if not (j.get("job_id") and j["job_id"] in existing_li_ids)
                    and make_external_id(
                        j["company"], j["title"], j.get("apply_url") or j["url"]
                    )
                    not in existing_ids
                ]
            )

            landed = await resolve_short_links(
                [j.get("apply_url") or j["url"] for j in kept_jobs]
            )
            for j in kept_jobs:
                # Use apply URL (company career page) as primary, LinkedIn URL as fallback
                job_url = j.get("apply_url") or j["url"]
                linkedin_url = j.get("linkedin_url") or j["url"]

                li_id = j.get("job_id") or ""
                if li_id and li_id in existing_li_ids:
                    continue

                ext_id = make_external_id(j["company"], j["title"], job_url)
                if ext_id in existing_ids:
                    outcomes["known"].append(ext_id)
                    continue
                # Also check LinkedIn URL to avoid duplicates across URL formats
                if job_url != linkedin_url:
                    alt_id = make_external_id(j["company"], j["title"], linkedin_url)
                    if alt_id in existing_ids:
                        outcomes["known"].append(alt_id)
                        continue

                content_hash = make_content_hash(j["company"], j["title"])

                job = Job(
                    external_id=ext_id,
                    content_hash=content_hash,
                    linkedin_job_id=li_id or None,
                    company=j["company"],
                    title=j["title"],
                    url=job_url,
                    apply_url=landed.get(job_url),
                    source="linkedin_personal",
                    search_id=search.id,
                    location=j.get("location") or None,
                    description=j.get("description") or None,
                    status="new",
                    seen=False,
                    saved=False,
                )

                # Salary from LinkedIn card/detail
                if j.get("salary_min"):
                    job.salary_min = j["salary_min"]
                    job.salary_source = "posting"
                if j.get("salary_max"):
                    job.salary_max = j["salary_max"]
                    job.salary_source = "posting"

                # H-1B check + language check + salary extraction
                try:
                    from backend.analyzer.h1b_checker import check_job_h1b
                    from backend.analyzer.location import apply_location_to_job
                    from backend.analyzer.salary_extractor import apply_salary_to_job
                    from backend.analyzer.work_arrangement import (
                        apply_arrangement_to_job,
                    )

                    await check_job_h1b(job, db)
                    from backend.models.db import find_company_by_name

                    company_obj = find_company_by_name(db, j["company"])
                    apply_salary_to_job(job, getattr(job, "_h1b_median", None))
                    apply_arrangement_to_job(job)
                    apply_location_to_job(job)
                except Exception as e:
                    logger.warning(f"Inline analysis failed for {j['title']}: {e}")

                if job.h1b_jd_flag:
                    _phrase = getattr(job, "_h1b_matched_phrase", None) or "?"
                    logger.info(
                        f"Skipping job (body exclusion): {j['title']} @ {job.company or j.get('company') or '?'} — matched phrase: {_phrase!r}"
                    )
                    continue

                # Use savepoint so one duplicate doesn't kill the whole batch
                try:
                    with db.begin_nested():
                        db.add(job)
                        db.flush()
                    new_jobs += counts_as_new(job)
                    existing_ids.add(ext_id)
                    outcomes["new"].append(ext_id)
                except IntegrityError:
                    logger.debug(
                        f"Duplicate external_id for '{j['title']}' at {j.get('company')}, skipping"
                    )
                    continue
                except Exception as e:
                    logger.warning(
                        f"Insert failed for '{j['title']}' at {j.get('company')} ({job_url}): {e}"
                    )
                    continue

            # Update last_run_at
            search_obj = db.query(Search).filter(Search.id == search.id).first()
            if search_obj:
                search_obj.last_run_at = datetime.now(timezone.utc)

            db.commit()
            refs = job_refs(db, outcomes)
        finally:
            db.close()

        # Save cookies on success
        await _save_cookies(context)

        duration = time.time() - start_time
        from backend.activity import log_activity

        log_activity(
            "scrape",
            f"LinkedIn personal '{search.name}': {new_jobs} new / {jobs_found} found in {duration:.1f}s",
            details={"jobs": refs} if refs else None,
        )

        return {
            "jobs_found": jobs_found,
            "new_jobs": new_jobs,
            "error": None,
            "duration": duration,
        }

    except Exception as e:
        duration = time.time() - start_time
        logger.error(f"LinkedIn personal scrape failed for '{search.name}': {e}")
        from backend.activity import log_activity

        log_activity("scrape", f"LinkedIn personal '{search.name}' failed: {e}")
        return {"jobs_found": 0, "new_jobs": 0, "error": str(e), "duration": duration}
    finally:
        if browser:
            await browser.close()
        if pw:
            await pw.stop()


async def preview(search, db) -> dict:
    """Test endpoint handler — scrape collections, apply filters, enrich URLs, and return partial results with warnings if a stage fails rather than discarding earlier results."""
    import time as _time

    start = _time.time()

    pw = None
    browser = None
    context = None
    page = None
    all_jobs = []
    warnings = []
    collections_to_scrape = []

    # --- Phase 1: Browser setup + login ---
    try:
        email = get_setting(db, "linkedin_email", "")
        password = get_setting(db, "linkedin_password", "")
        _check_set_up(email, password)

        collections_to_scrape = search.sources or ["recommended", "top-applicant"]
        collections_to_scrape = [
            c for c in collections_to_scrape if c in ALL_COLLECTIONS
        ]
        if not collections_to_scrape:
            collections_to_scrape = list(ALL_COLLECTIONS.keys())

        pw, browser, context, page = await _get_linkedin_browser()
        await _ensure_logged_in(page, context, email, password)
    except Exception as e:
        # Login failure is fatal — no partial results possible
        if browser:
            await browser.close()
        if pw:
            await pw.stop()
        return {
            "search_name": search.name,
            "error": str(e),
            "config": {
                "mode": "linkedin_personal",
                "collections": collections_to_scrape,
            },
        }

    # --- Phase 2: Scrape collections (errors are non-fatal per collection) ---
    try:
        for i, coll_name in enumerate(collections_to_scrape):
            if i > 0:
                await asyncio.sleep(random.uniform(*DELAY_BETWEEN_COLLECTIONS))
            coll_url = ALL_COLLECTIONS[coll_name]
            try:
                coll_jobs = await _scrape_collection(page, coll_url, coll_name)
                all_jobs.extend(coll_jobs)
            except Exception as coll_err:
                msg = f"{coll_name}: {coll_err}"
                logger.warning(f"Collection scrape error: {msg}")
                warnings.append(msg)

        await _save_cookies(context)

        # --- Phase 3: Filtering ---
        seen_ids = set()
        unique_jobs = []
        for j in all_jobs:
            if j["job_id"] not in seen_ids:
                seen_ids.add(j["job_id"])
                unique_jobs.append(j)

        raw_count = len(unique_jobs)
        from backend.scraper.ingest.filters import (
            build_search_exclude_sets,
            search_title_filters,
            title_kept,
        )

        include_kw, exclude_kw = search_title_filters(search, db)
        global_exclude_set, search_exclude_set = build_search_exclude_sets(db, search)
        all_exclude = list(global_exclude_set | search_exclude_set)

        body_raw = get_setting(db, "body_exclusion_phrases")
        body_phrases = []
        if body_raw:
            try:
                body_phrases = json.loads(body_raw)
            except json.JSONDecodeError:
                pass

        from collections import Counter

        collection_counts = (
            Counter(j["collection"] for j in unique_jobs) if unique_jobs else Counter()
        )
        company_counts = Counter(j["company"] for j in unique_jobs if j.get("company"))
        company_breakdown = dict(company_counts.most_common(20))

        kept_jobs = []
        results = []
        for j in unique_jobs:
            title = j["title"]
            kept, reason = title_kept(title, include_kw, exclude_kw)
            if kept and (global_exclude_set or search_exclude_set):
                company_lower = (j.get("company") or "").lower()
                if company_lower in global_exclude_set:
                    kept = False
                    reason = f"Company excluded (global): {company_lower}"
                elif company_lower in search_exclude_set:
                    kept = False
                    reason = f"Company excluded: {company_lower}"
            if kept and body_phrases:
                desc_text = j.get("description") or ""
                if desc_text:
                    from backend.analyzer.h1b_checker import scan_jd_for_h1b_flags

                    body_result = scan_jd_for_h1b_flags(desc_text, body_phrases)
                    if body_result["jd_flag"]:
                        kept = False
                        reason = f"Body exclusion: {body_result['jd_snippet'][:80] if body_result['jd_snippet'] else 'matched'}"

            if kept:
                kept_jobs.append(j)
            results.append({"job": j, "kept": kept, "reason": reason})

        # --- Phase 4: Enrich apply URLs (non-fatal) ---
        if kept_jobs:
            try:
                await _enrich_apply_urls(page, kept_jobs)
            except Exception as enrich_err:
                msg = f"Apply URL enrichment: {enrich_err}"
                logger.warning(msg)
                warnings.append(msg)

    except Exception as e:
        # Unexpected error during filtering — still return whatever we have
        warnings.append(f"Processing error: {e}")
        logger.error(f"Test processing error: {e}")
    finally:
        if browser:
            await browser.close()
        if pw:
            await pw.stop()

    duration = round(_time.time() - start, 1)

    if not all_jobs:
        return {
            "search_name": search.name,
            "duration": duration,
            "raw_count": 0,
            "after_filter": 0,
            "source_breakdown": {"linkedin_personal": 0},
            "company_breakdown": {},
            "include_keywords": search.title_include_keywords or [],
            "exclude_keywords": search.title_exclude_keywords or [],
            "company_exclude": [],
            "jobs": [],
            "warnings": warnings or None,
            "config": {
                "mode": "linkedin_personal",
                "collections": collections_to_scrape,
            },
        }

    final_results = []
    for r in results:
        j = r["job"]
        salary = None
        if j.get("salary_min"):
            salary = f"${j['salary_min']:,}"
            if j.get("salary_max"):
                salary += f" – ${j['salary_max']:,}"
        elif j.get("salary_text"):
            salary = j["salary_text"]

        desc = j.get("description") or ""
        has_desc = bool(desc and len(desc) > 50)
        display_url = j.get("apply_url") or j.get("url", "")

        final_results.append(
            {
                "title": j["title"],
                "company": j.get("company", ""),
                "url": display_url,
                "linkedin_url": j.get("linkedin_url", ""),
                "source": "linkedin_personal",
                "location": j.get("location", ""),
                "salary": salary,
                "has_description": has_desc,
                "desc_length": len(desc) if has_desc else 0,
                "kept": r["kept"],
                "reason": r["reason"],
                "collection": j.get("collection", ""),
            }
        )

    after_filter = sum(1 for r in final_results if r["kept"])

    return {
        "search_name": search.name,
        "duration": duration,
        "raw_count": raw_count,
        "after_filter": after_filter,
        "source_breakdown": dict(collection_counts),
        "company_breakdown": company_breakdown,
        "include_keywords": include_kw,
        "exclude_keywords": exclude_kw,
        "company_exclude": all_exclude,
        "jobs": final_results,
        "warnings": warnings or None,
        "config": {"mode": "linkedin_personal", "collections": collections_to_scrape},
    }
