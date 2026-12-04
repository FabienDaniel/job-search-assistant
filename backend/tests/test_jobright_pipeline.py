"""Jobright through the ingest pipeline (no network: the session, the search page and the
employer's text are faked). Uses the shared `test_db` fixture, which rebinds SessionLocal."""

import pytest

from backend.models.db import Job, Search
from backend.scraper._shared.dedup import make_external_id
from backend.scraper.ingest import pipeline
from backend.scraper.sources import jobright
from backend.scraper.sources.jobright import fetch as jr_fetch


def _raw(job_id, title, company, apply="", score=None, salary="", summary="AI summary"):
    return {
        "jobResult": {
            "jobId": job_id,
            "jobTitle": title,
            "applyLink": apply,
            "jobSummary": summary,
            "salaryDesc": salary,
            "workModel": "Remote",
        },
        "companyResult": {"companyName": company},
        "displayScore": score,
    }


@pytest.fixture
def board(monkeypatch):
    """Serve `board.jobs` as the search page; `board.employer` maps a link to its text."""

    class Fake:
        jobs: list = []
        employer: dict = {}
        analyzed: list = []

    async def session(force_relogin=False):
        return "sess"

    async def search_page(keyword, location=""):
        return Fake.jobs, len(Fake.jobs)

    async def employer_text(jobs, landed=None, max_concurrent=5):
        for j in jobs:
            if j["url"] in Fake.employer:
                j["description"] = Fake.employer[j["url"]]
        return len(jobs)

    async def analyze(job, db=None, arrangement=None):
        Fake.analyzed.append(arrangement)
        job.h1b_jd_flag = "citizen" in (job.description or "")

    monkeypatch.setattr(jr_fetch, "_ensure_session", session)
    monkeypatch.setattr(jr_fetch, "_fetch_search_ssr", search_page)
    monkeypatch.setattr(jr_fetch, "employer_descriptions", employer_text)
    monkeypatch.setattr(pipeline, "analyze_inline", analyze)
    monkeypatch.setattr("backend.activity.log_activity", lambda *a, **k: None)
    Fake.jobs, Fake.employer, Fake.analyzed = [], {}, []
    return Fake


def _search(db, **kw):
    base = dict(
        name="jr",
        search_mode="jobright",
        search_term="engineer",
        min_fit_score=0,
        require_salary=False,
        title_exclude_keywords=[],
        company_exclude=[],
    )
    base.update(kw)
    search = Search(**base)
    db.add(search)
    db.commit()
    return search


@pytest.mark.asyncio
async def test_a_new_job_stores_the_employers_text_and_workmodel(board, test_db):
    board.jobs = [_raw("1", "Engineer", "Acme", apply="https://acme.test/jobs/1")]
    board.employer = {"https://acme.test/jobs/1": "The employer's own description."}

    res = await jobright.run(_search(test_db))
    assert (res["error"], res["new_jobs"]) == (None, 1)
    job = test_db.query(Job).one()
    assert job.url == "https://acme.test/jobs/1"
    assert job.description == "The employer's own description."
    assert board.analyzed == ["Remote"]


@pytest.mark.asyncio
async def test_a_job_stored_under_its_jobright_page_is_known(board, test_db):
    jobright_page = "https://jobright.ai/jobs/info/1"
    test_db.add(
        Job(
            external_id=make_external_id("Acme", "Engineer", jobright_page),
            company="Acme",
            title="Engineer",
            url=jobright_page,
            source="jobright",
            status="new",
        )
    )
    test_db.commit()
    board.jobs = [_raw("1", "Engineer", "Acme", apply="https://acme.test/jobs/1")]

    res = await jobright.run(_search(test_db))
    assert (res["jobs_found"], res["new_jobs"]) == (1, 0)


@pytest.mark.asyncio
async def test_score_and_salary_filters_name_their_reason(board, test_db):
    board.jobs = [
        _raw("1", "Paid", "A", "https://a.test/1", score=90, salary="$120K - $150K/yr"),
        _raw("2", "Unpaid", "B", "https://b.test/2", score=90),
        _raw("3", "Low", "C", "https://c.test/3", score=40, salary="$120K/yr"),
    ]
    search = _search(test_db, require_salary=True, min_fit_score=60)

    r = await jobright.preview(search, test_db)
    assert {j["title"]: j["reason"] for j in r["jobs"]} == {
        "Paid": None,
        "Unpaid": "No salary info",
        "Low": "Score 40 < 60",
    }
    res = await jobright.run(search)
    assert (res["jobs_found"], res["new_jobs"]) == (1, 1)


@pytest.mark.asyncio
async def test_a_body_excluded_job_is_kept_as_ignored(board, test_db):
    board.jobs = [
        _raw("1", "Clean", "A", "https://a.test/1"),
        _raw("2", "Citizens", "B", "https://b.test/2", summary="must be a citizen"),
    ]
    search = _search(test_db)

    res = await jobright.run(search)
    assert (res["new_jobs"], res["ignored_jobs"]) == (1, 1)
    assert {(j.title, j.status) for j in test_db.query(Job).all()} == {
        ("Clean", "new"),
        ("Citizens", "ignored"),
    }
    res = await jobright.run(search)
    assert (res["new_jobs"], res["ignored_jobs"]) == (0, 0)


@pytest.mark.asyncio
async def test_company_include_keeps_only_the_named_companies(board, test_db):
    board.jobs = [
        _raw("1", "Engineer", "Acme", "https://a.test/1"),
        _raw("2", "Engineer", "Globex", "https://g.test/2"),
    ]
    res = await jobright.run(_search(test_db, company_filter=["acme"]))
    assert res["new_jobs"] == 1
    assert [j.company for j in test_db.query(Job).all()] == ["Acme"]


@pytest.mark.asyncio
async def test_a_failed_employer_read_keeps_the_summary(board, test_db, monkeypatch):
    async def unreachable(jobs, landed=None, max_concurrent=5):
        raise RuntimeError("employer page down")

    monkeypatch.setattr(jr_fetch, "employer_descriptions", unreachable)
    board.jobs = [_raw("1", "Engineer", "Acme", "https://a.test/1")]

    res = await jobright.run(_search(test_db))
    assert res["new_jobs"] == 1
    assert "AI summary" in test_db.query(Job).one().description


@pytest.mark.asyncio
async def test_a_missing_login_is_the_run_error(test_db, monkeypatch):
    async def not_set_up(force_relogin=False):
        raise RuntimeError("Jobright is not set up for this account")

    monkeypatch.setattr(jr_fetch, "_ensure_session", not_set_up)
    monkeypatch.setattr("backend.activity.log_activity", lambda *a, **k: None)
    res = await jobright.run(_search(test_db))
    assert res["error"] == "Jobright: Jobright is not set up for this account"
