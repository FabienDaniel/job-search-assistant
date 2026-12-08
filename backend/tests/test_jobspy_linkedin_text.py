"""JobSpy's LinkedIn rows come without a description; new ones get it from LinkedIn's public
job page before they are stored (body exclusion and scoring need the text)."""

import asyncio
import sys
import types

import pandas as pd

from backend.models.db import Job, Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest.dedup import make_external_id
from backend.tests.jobspy_support import run_jobspy

LONG = "Design distributed systems for payments. " * 20

ROWS = [
    {
        "site": "linkedin",
        "company": "Acme",
        "title": "Engineer",
        "job_url": "https://www.linkedin.com/jobs/view/1",
        "description": None,
    },
    {
        "site": "linkedin",
        "company": "Acme",
        "title": "Old role",
        "job_url": "https://www.linkedin.com/jobs/view/2",
        "description": None,
    },
    {
        "site": "indeed",
        "company": "Beta",
        "title": "Engineer",
        "job_url": "https://www.indeed.com/viewjob?jk=3",
        "description": None,
    },
]


class _Page:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        pass


def _page_text(url, html, job=None):
    """Stands in for the HTML extraction: the fake page's text is the description."""
    return html


def _run(test_db, monkeypatch, get, page_text=_page_text, scrape=None):
    """One JobSpy run over `rows`, with the Old role already stored and analysis left out.
    `get` stands in for safe_get, the job page request."""
    import jobspy.model  # noqa: F401  keep the real Country enum importable

    mod = types.ModuleType("jobspy")
    mod.scrape_jobs = scrape or (lambda **kw: pd.DataFrame(ROWS))
    mod.model = sys.modules["jobspy.model"]
    monkeypatch.setitem(sys.modules, "jobspy", mod)
    monkeypatch.setattr("backend.scraper.web.url_safety.safe_get", get)
    monkeypatch.setattr("backend.scraper.ats._descriptions._page_text", page_text)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(
        "backend.scraper.ingest.details.asyncio.sleep", lambda s: real_sleep(0)
    )

    async def no_analysis(job, db=None, arrangement=None):
        return None

    monkeypatch.setattr(pipeline, "analyze_inline", no_analysis)
    old = "https://www.linkedin.com/jobs/view/2"
    test_db.add(
        Job(
            external_id=make_external_id("Acme", "Old role", old),
            company="Acme",
            title="Old role",
            url=old,
            source="jobspy_linkedin",
            status="new",
        )
    )
    search = Search(
        name="kw",
        search_mode="keyword",
        sources=["linkedin", "indeed"],
        search_term="engineer",
        title_exclude_keywords=[],
        company_exclude=[],
    )
    test_db.add(search)
    test_db.commit()
    return run_jobspy(search)


def test_new_linkedin_rows_get_the_listing_text(test_db, monkeypatch):
    calls = []

    async def fake_get(url, **kw):
        calls.append(url)
        return _Page(LONG)

    _run(test_db, monkeypatch, fake_get)
    # not the stored one, not Indeed
    assert calls == ["https://www.linkedin.com/jobs/view/1"]
    new = (
        test_db.query(Job)
        .filter(Job.source == "jobspy_linkedin", Job.title == "Engineer")
        .one()
    )
    assert new.description == LONG


def test_the_linkedin_fetch_keeps_the_description_html(monkeypatch):
    import backend.scraper.web.url_safety as us
    from backend.scraper.ats import _descriptions
    from backend.tests.test_reader_view import _GUEST_PAGE

    async def fake_get(url, **kw):
        return _Page(_GUEST_PAGE)

    monkeypatch.setattr(us, "safe_get", fake_get)
    monkeypatch.setattr(us, "assert_public_http_url", lambda url: None)
    job = {"url": "https://www.linkedin.com/jobs/view/1"}
    asyncio.run(_descriptions._fetch_job_description(job["url"], job=job))
    html = job["description_html"]
    assert "<strong>Seniority level</strong> Mid-Senior level" in html
    assert "<li> un Chef de Projet Data ; </li>" in html
    assert "Show more" not in html and "Découvrez comment" not in html


def test_the_description_html_reaches_the_job(test_db, monkeypatch):
    async def fake_get(url, **kw):
        return _Page(LONG)

    def page_text(url, html, job=None):
        job["description_html"] = "<p>formatted</p>"
        return html

    _run(test_db, monkeypatch, fake_get, page_text)
    by_source = {
        j.source: j for j in test_db.query(Job).filter(Job.title == "Engineer")
    }
    assert by_source["jobspy_linkedin"].description_html == "<p>formatted</p>"
    assert by_source["jobspy_indeed"].description_html is None  # Indeed: not fetched


def test_a_429_on_a_job_page_stops_the_others_and_pauses_linkedin(test_db, monkeypatch):
    from backend.scraper.sources.jobspy import fetch

    more = ROWS + [
        {
            "site": "linkedin",
            "company": "Gamma",
            "title": "Analyst",
            "job_url": "https://www.linkedin.com/jobs/view/4",
            "description": None,
        }
    ]
    calls = []

    async def throttled(url, **kw):
        calls.append(url)
        return _Page("", status_code=429)

    out = _run(
        test_db,
        monkeypatch,
        throttled,
        scrape=lambda **kw: pd.DataFrame(more),
    )
    assert len(calls) == 1
    assert out["source_breakdown"]["linkedin"]["deferred"] == 2
    assert fetch._linkedin_paused_until > fetch.time.time()


def _search():
    return Search(name="kw", search_term="engineer", sources=["linkedin"])


def _fake_jobspy(monkeypatch, scrape):
    import jobspy.model  # noqa: F401  keep the real Country enum importable

    mod = types.ModuleType("jobspy")
    mod.scrape_jobs = scrape
    mod.model = sys.modules["jobspy.model"]
    monkeypatch.setitem(sys.modules, "jobspy", mod)


def test_a_listing_429_pauses_linkedin_for_three_hours(monkeypatch):
    import pytest

    from backend.scraper.ingest.source import BoardError, BoardPaused
    from backend.scraper.sources.jobspy import fetch

    calls = []

    def scrape(**kw):
        calls.append(kw["site_name"])
        df = pd.DataFrame([])
        df.attrs["errors"] = {"linkedin": "response status code 429"}
        return df

    _fake_jobspy(monkeypatch, scrape)
    listing = fetch.listing_for("linkedin")
    with pytest.raises(BoardError, match="^429$"):
        asyncio.run(listing(None, _search(), 10))
    with pytest.raises(
        BoardPaused, match=r"^paused until \d\d:\d\d UTC after a 429 at"
    ):
        asyncio.run(listing(None, _search(), 10))
    assert len(calls) == 1  # the second run asked LinkedIn nothing

    later = fetch.time.time() + fetch.LINKEDIN_PAUSE + 1
    monkeypatch.setattr(fetch.time, "time", lambda: later)
    with pytest.raises(BoardError):
        asyncio.run(listing(None, _search(), 10))
    assert len(calls) == 2


def test_a_closed_job_page_is_gone_without_a_pause(monkeypatch):
    import pytest

    from backend.scraper.ingest.source import PageGone
    from backend.scraper.sources.jobspy import fetch

    async def gone(url, **kw):
        return _Page("", status_code=404)

    monkeypatch.setattr("backend.scraper.web.url_safety.safe_get", gone)
    row = {"url": "https://www.linkedin.com/jobs/view/1"}
    with pytest.raises(PageGone):
        asyncio.run(fetch.read_linkedin_text(None, row))
    assert fetch._linkedin_paused_until == 0.0


def test_a_paused_linkedin_is_recorded_as_a_pause_not_a_failure(test_db, monkeypatch):
    from backend.scraper.orchestrator import run_is_warning, source_errors
    from backend.scraper.sources.jobspy import fetch

    async def never(url, **kw):
        raise AssertionError("no LinkedIn request while paused")

    fetch._pause_linkedin()
    out = _run(test_db, monkeypatch, never)
    linkedin = out["source_breakdown"]["linkedin"]
    assert "error" not in linkedin
    assert linkedin["paused"]["reason"] == "429"
    assert linkedin["paused"]["until"] > linkedin["paused"]["since"]
    assert source_errors(out["source_breakdown"]) == []
    assert not run_is_warning(out, out["source_breakdown"])


def test_a_run_with_every_board_paused_is_not_a_warning():
    from backend.scraper.orchestrator import run_is_warning

    paused = {
        "reason": "429",
        "since": "2026-12-08T10:52:00+00:00",
        "until": "2026-12-08T13:52:00+00:00",
    }
    breakdown = {"linkedin": {"seen": 0, "new": 0, "paused": paused}}
    assert not run_is_warning({"jobs_found": 0, "error": None}, breakdown)


def test_the_search_dict_lists_the_last_run_pauses():
    from types import SimpleNamespace

    from backend.api.routes_searches import _last_source_pauses
    from backend.scraper.ingest.source import pause_text

    paused = {
        "reason": "429",
        "since": "2026-12-08T10:52:00+00:00",
        "until": "2026-12-08T13:52:00+00:00",
    }
    log = SimpleNamespace(
        source_breakdown={
            "linkedin": {"seen": 0, "new": 0, "paused": paused},
            "indeed": {"seen": 9, "new": 1, "returned": 35},
        }
    )
    assert _last_source_pauses(log) == [
        {"source": "linkedin", "label": "LinkedIn", **paused}
    ]
    assert pause_text(paused) == "paused until 13:52 UTC after a 429 at 10:52 UTC"
