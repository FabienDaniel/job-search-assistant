"""One company's scrape: fetch, filter, read the new postings' text, analyse and save, then
its ScrapeLog row."""

import logging
import time
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from backend.models.db import (
    Company,
    Job,
    ScrapeLog,
    SessionLocal,
    get_existing_external_ids,
)
from backend.scraper._shared.browser import _get_browser
from backend.scraper._shared.dedup import (
    _normalize_url,
    make_content_hash,
    make_external_id,
    mark_ignored,
)
from backend.scraper._shared.filters import _apply_company_filters
from backend.scraper._shared.posting_links import counts_as_new
from backend.scraper.ats import registry
from backend.scraper.ats._descriptions import _fetch_descriptions_parallel
from backend.scraper.sources.company_pages.fetch import _ats_labels_for, _fetch_postings

logger = logging.getLogger("jobnavigator.scraper.sources.company_pages")


def _refresh_known_jobs(db, known: dict) -> int:
    """Fill location/arrangement on rows the feed already holds, from what this pass
    scraped. Only empty fields are written: both apply_* helpers leave set values
    alone, and `location` is filled only when the row has none. This is how a
    normal company pass back-fills postings scraped before the handlers emitted
    these fields, without re-fetching anything."""
    from backend.analyzer.location import apply_location_to_job
    from backend.analyzer.work_arrangement import apply_arrangement_to_job

    ids = list(known)
    rows = (
        db.query(Job)
        .filter(
            Job.external_id.in_(ids),
            (
                (Job.loc_country == None)
                & (Job.loc_region == None)
                & (Job.loc_city == None)
            )
            | (
                (Job.arr_remote == None)
                & (Job.arr_hybrid == None)
                & (Job.arr_onsite == None)
            ),
        )
        .all()
    )
    touched = 0
    for job in rows:
        j = known.get(job.external_id) or {}
        before = (
            job.location,
            job.loc_country,
            job.loc_region,
            job.loc_city,
            job.arr_remote,
            job.arr_hybrid,
            job.arr_onsite,
        )
        try:
            if not (job.location or "").strip() and j.get("location"):
                job.location = j["location"]
            apply_arrangement_to_job(job, structured=j.get("arrangement"))
            apply_location_to_job(job, extra=j.get("locations"))
        except Exception as e:
            logger.warning(f"Refresh failed for '{job.title}': {e}")
            continue
        after = (
            job.location,
            job.loc_country,
            job.loc_region,
            job.loc_city,
            job.arr_remote,
            job.arr_hybrid,
            job.arr_onsite,
        )
        if after != before:
            touched += 1
    return touched


def record_company_scrape_log(
    company_id, company_name: str, result: dict, db=None, run_id=None, scraped_at=None
):
    """Write the per-company ScrapeLog row for one career-page scrape; single source of truth for both the batch path and the manual single-company trigger so /api/scrape-log, is_warning and /health/entities see manual runs like scheduled ones. `db` lets a caller reuse an open session. The row belongs to the current account; `run_id` links the rows of every account one shared fetch fed (MT-8)."""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        # QA F6 / R4-06, T3-03: every finished attempt stamps last_scraped_at, also an empty
        # board or a failed one; otherwise the company stays due and is fetched on every
        # scheduler tick whatever its interval. The error / warning lives on this row.
        comp = db.query(Company).filter(Company.id == company_id).first()
        if comp is None:
            # Deleted while it was being scraped (T5-01): no row to log against.
            logger.info(f"'{company_name}' no longer exists, no scrape log written")
            return
        # QA V-02: the scheduled batch passes its start time (`scraped_at`), so the
        # next tick measures the interval from start to start, not from the end of a
        # fetch that ran minutes into the previous tick.
        comp.last_scraped_at = scraped_at or datetime.now(timezone.utc)
        is_warning = result.get("jobs_found", 0) == 0 and not result.get("error")
        log = ScrapeLog(
            source=f"playwright_{company_name}",
            company_id=company_id,
            jobs_found=result.get("jobs_found", 0),
            new_jobs=result.get("new_jobs", 0),
            error=result.get("error"),
            is_warning=is_warning,
            duration_seconds=result.get("duration", 0),
            run_id=run_id,
        )
        db.add(log)
        db.commit()
    finally:
        if own_db:
            db.close()


async def scrape_single_career_page(
    company: Company,
    shared_browser=None,
    known_external_ids: set = None,
    shared_fetch=None,
) -> dict:
    """Scrape a single company career page via company.scrape_urls, optionally reusing shared_browser; `known_external_ids`, when passed, is the batch's dedup set (of the current account) loaded once and mutated in place so later companies see earlier inserts.

    `shared_fetch` (a `backend.scraper.targets.SharedFetch`) makes several companies with
    the same target key (MT-8) share one fetch: the first call fetches, later calls ingest a
    copy of the same postings. Everything after the fetch (filters, dedup, H-1B, salary,
    location) is this company's own ingest, under the current account."""
    start_time = time.time()
    # Plain values: the row may be deleted (and expired) while the board is fetched.
    company_id = company.id
    company_name = company.name

    target_urls = company.scrape_urls or []

    target_urls = [u.strip() for u in target_urls if u and u.strip()]

    if not target_urls:
        return {"jobs_found": 0, "new_jobs": 0, "error": "No career page URLs"}

    prefetched = shared_fetch is not None and shared_fetch.done
    # Only launch a browser if a URL needs one; API-only ATS batches (Lever, Greenhouse, etc.)
    # skip Chromium, avoiding failures on hosts without Playwright browsers installed (CI).
    # A subscriber whose postings were already fetched needs no browser at all.
    needs_browser = not prefetched and registry.needs_browser(target_urls)
    own_browser = shared_browser is None and needs_browser
    pw = None
    browser = shared_browser
    try:
        if own_browser:
            pw, browser = await _get_browser()

        if shared_fetch is None:
            unique_jobs, url_errors = await _fetch_postings(
                company, target_urls, browser
            )
        else:
            unique_jobs, url_errors = await shared_fetch.get(
                lambda: _fetch_postings(company, target_urls, browser)
            )
            if prefetched:
                # This account's run includes the fetch it rode on, so durations compare.
                start_time -= shared_fetch.duration

        all_postings = list(
            unique_jobs
        )  # before the title filters: what the board lists
        if not unique_jobs:
            duration = time.time() - start_time
            return {
                "jobs_found": 0,
                "new_jobs": 0,
                "error": "; ".join(url_errors) if url_errors else None,
                "duration": duration,
            }

        from backend.models.db import get_global_title_exclude

        _gte_db = SessionLocal()
        try:
            _global_title_excl = get_global_title_exclude(_gte_db)
        finally:
            _gte_db.close()
        filtered_out = []
        has_filters = (
            (company.title_include_expr and company.title_include_expr.strip())
            or (
                company.title_exclude_keywords
                and len(company.title_exclude_keywords) > 0
            )
            or _global_title_excl
        )
        if has_filters:
            before_count = len(unique_jobs)
            unique_jobs, filtered_out = _apply_company_filters(
                unique_jobs, company, _global_title_excl
            )
            logger.info(
                f"Keyword filter for {company.name}: {before_count} -> {len(unique_jobs)} kept, {len(filtered_out)} ignored"
            )

        db = SessionLocal()
        new_jobs = 0
        try:
            existing_ids = (
                known_external_ids
                if known_external_ids is not None
                else get_existing_external_ids(db)
            )
            # Per-company hoist for the per-job H-1B scan, avoiding a Settings read + JSON parse
            # and a company lookup per job.
            from backend.analyzer.h1b_checker import load_exclusion_phrases

            _phrases = load_exclusion_phrases(db)
            _company_lookup = {company.name.strip().lower(): company}

            jobs_needing_desc = []
            known_here = {}  # ext_id -> scraped dict, for rows the feed already holds
            for j in unique_jobs:
                ext_id = make_external_id(company.name, j["title"], j["url"])
                content_hash = make_content_hash(company.name, j["title"])
                if ext_id in existing_ids:
                    known_here[ext_id] = j
                    continue
                j["_ext_id"] = ext_id
                j["_content_hash"] = content_hash
                jobs_needing_desc.append(j)

            if jobs_needing_desc:
                desc_results = await _fetch_descriptions_parallel(jobs_needing_desc)
                desc_map = {}
                for result in desc_results:
                    if isinstance(result, Exception):
                        continue
                    job_dict, desc = result
                    desc_map[job_dict["url"]] = desc
            else:
                desc_map = {}

            # QA F6 / T5-04: the description fetch is the long await; a company deleted
            # meanwhile gets nothing inserted. (The locked re-check before the commit
            # covers the rest of the ingest.)
            if (
                jobs_needing_desc
                and db.query(Company.id).filter(Company.id == company_id).first()
                is None
            ):
                db.rollback()
                logger.info(
                    f"{company_name} was deleted during its scrape; ingest discarded"
                )
                return {
                    "jobs_found": len(unique_jobs),
                    "new_jobs": 0,
                    "error": None,
                    "duration": time.time() - start_time,
                    "deleted": True,
                }

            # The loop below writes rows; the H-1B lookup happens before it (S2-01).
            if jobs_needing_desc:
                from backend.scraper._shared.analysis import prefetch_h1b

                await prefetch_h1b([company.name])

            for j in jobs_needing_desc:
                ext_id = j["_ext_id"]
                content_hash = j["_content_hash"]
                desc = desc_map.get(j["url"])

                job = Job(
                    external_id=ext_id,
                    content_hash=content_hash,
                    company=company.name,
                    title=j["title"],
                    url=_normalize_url(j["url"]) or j["url"],
                    source="direct",
                    status="new",
                    seen=False,
                    saved=False,
                    description=desc,
                    # Optional: an ATS handler supplies it only when its board does.
                    location=j.get("location") or None,
                )

                # Always run even without a description — the company-level LCA check doesn't need it.
                try:
                    from backend.analyzer.h1b_checker import check_job_h1b
                    from backend.analyzer.location import apply_location_to_job
                    from backend.analyzer.salary_extractor import apply_salary_to_job
                    from backend.analyzer.work_arrangement import (
                        apply_arrangement_to_job,
                    )

                    await check_job_h1b(
                        job, db, company_lookup=_company_lookup, phrases=_phrases
                    )
                    apply_salary_to_job(job, getattr(job, "_h1b_median", None))
                    apply_arrangement_to_job(job, structured=j.get("arrangement"))
                    apply_location_to_job(job, extra=j.get("locations"))
                except Exception as analysis_err:
                    logger.warning(
                        f"Inline analysis failed for {j['title']}: {analysis_err}"
                    )

                if job.h1b_jd_flag:
                    _phrase = getattr(job, "_h1b_matched_phrase", None) or "?"
                    logger.info(
                        f"Skipping job (body exclusion): {j['title']} @ {job.company or company_name} — matched phrase: {_phrase!r}"
                    )
                    mark_ignored(job)

                try:
                    with db.begin_nested():
                        db.add(job)
                        db.flush()
                    if job.status == "new":
                        new_jobs += counts_as_new(job)
                    existing_ids.add(ext_id)
                except IntegrityError:
                    logger.debug(
                        f"Duplicate external_id for '{j['title']}' at {company.name}, skipping"
                    )
                    continue
                except Exception as e:
                    logger.warning(
                        f"Insert failed for '{j['title']}' at {company.name} ({j['url']}): {e}"
                    )
                    continue

            # Save filtered-out jobs as "ignored" for dedup purposes
            for j in filtered_out:
                ext_id = make_external_id(company.name, j["title"], j["url"])
                if ext_id in existing_ids:
                    continue

                job = Job(
                    external_id=ext_id,
                    company=company.name,
                    title=j["title"],
                    url=_normalize_url(j["url"]) or j["url"],
                    source="direct",
                    status="ignored",
                    seen=False,
                    saved=False,
                    location=j.get("location") or None,
                )
                try:
                    with db.begin_nested():
                        db.add(job)
                        db.flush()
                    existing_ids.add(ext_id)
                except IntegrityError:
                    continue
                except Exception as e:
                    logger.warning(
                        f"Insert failed for ignored job '{j['title']}' at {company.name} ({j['url']}): {e}"
                    )
                    continue

            refreshed = _refresh_known_jobs(db, known_here) if known_here else 0

            # QA F6 / T5-04: the company (or its account) may have been deleted while the
            # board was fetched. Re-read it with a row lock just before the commit: gone →
            # throw this ingest away, so a deleted company's postings never reappear; there
            # → a concurrent DELETE waits for this commit (Postgres; SQLite has no FOR UPDATE).
            comp = (
                db.query(Company)
                .filter(Company.id == company_id)
                .with_for_update()
                .first()
            )
            if comp is None:
                db.rollback()
                logger.info(
                    f"{company_name} was deleted during its scrape; ingest discarded"
                )
                return {
                    "jobs_found": len(unique_jobs),
                    "new_jobs": 0,
                    "error": None,
                    "duration": time.time() - start_time,
                    "deleted": True,
                }
            comp.last_scraped_at = datetime.now(timezone.utc)
            # Postings gone from a full scrape twice in a row are marked closed.
            from backend.scraper._shared.missing_postings import note_scrape

            missing = note_scrape(db, comp, target_urls, all_postings, url_errors)
            if missing["closed"] or missing["reopened"]:
                logger.info(
                    f"{company_name}: {missing['closed']} closed (missing from the board), "
                    f"{missing['reopened']} open again"
                )

            db.commit()
            if refreshed:
                logger.info(
                    f"{company_name}: location/arrangement filled on {refreshed} existing job(s)"
                )
        finally:
            db.close()

        duration = time.time() - start_time

        from backend.activity import log_activity

        ats_label = _ats_labels_for(target_urls)
        log_activity(
            "scrape",
            f"{company_name} ({ats_label}): {new_jobs} new / {len(unique_jobs)} found in {duration:.1f}s",
            company=company_name,
        )

        return {
            "jobs_found": len(unique_jobs),
            "new_jobs": new_jobs,
            "error": "; ".join(url_errors) if url_errors else None,
            "duration": duration,
        }

    except Exception as e:
        duration = time.time() - start_time
        ats_label = _ats_labels_for(target_urls)
        logger.error(f"{company_name} ({ats_label}) scrape failed: {e}")

        from backend.activity import log_activity

        log_activity(
            "scrape", f"{company_name} ({ats_label}) failed: {e}", company=company_name
        )

        return {"jobs_found": 0, "new_jobs": 0, "error": str(e), "duration": duration}
    finally:
        if own_browser:
            if browser:
                await browser.close()
            if pw:
                await pw.stop()
