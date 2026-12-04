"""JobSpy's LinkedIn rows come without a description; new ones get it from LinkedIn's public
job page before they are stored (body exclusion and scoring need the text)."""

import asyncio
import sys
import types

import pandas as pd

from backend.models.db import Job, Search
from backend.scraper._shared.dedup import make_external_id
from backend.scraper.ingest import pipeline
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


def _run(test_db, monkeypatch, fetch):
    """One JobSpy run over ROWS, with the Old role already stored and analysis left out."""
    import jobspy.model  # noqa: F401  keep the real Country enum importable

    mod = types.ModuleType("jobspy")
    mod.scrape_jobs = lambda **kw: pd.DataFrame(ROWS)
    mod.model = sys.modules["jobspy.model"]
    monkeypatch.setitem(sys.modules, "jobspy", mod)
    monkeypatch.setattr(
        "backend.scraper.ats._descriptions._fetch_job_description", fetch
    )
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

    async def fake_fetch(url, job=None):
        calls.append(url)
        return LONG

    _run(test_db, monkeypatch, fake_fetch)
    # not the stored one, not Indeed
    assert calls == ["https://www.linkedin.com/jobs/view/1"]
    new = (
        test_db.query(Job)
        .filter(Job.source == "jobspy_linkedin", Job.title == "Engineer")
        .one()
    )
    assert new.description == LONG


class _Page:
    status_code = 200

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def test_the_linkedin_fetch_keeps_the_description_html(monkeypatch):
    import backend.scraper._shared.url_safety as us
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
    async def fake_fetch(url, job=None):
        job["description_html"] = "<p>formatted</p>"
        return LONG

    _run(test_db, monkeypatch, fake_fetch)
    by_source = {
        j.source: j for j in test_db.query(Job).filter(Job.title == "Engineer")
    }
    assert by_source["jobspy_linkedin"].description_html == "<p>formatted</p>"
    assert by_source["jobspy_indeed"].description_html is None  # Indeed: not fetched
