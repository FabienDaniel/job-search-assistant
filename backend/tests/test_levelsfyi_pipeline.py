"""levels.fyi through the ingest pipeline. The browser scrape is faked: these tests start from
the job dicts `_scrape_levelsfyi` returns."""

import pytest

from backend.models.db import Company, Job, Search
from backend.scraper._shared.dedup import make_external_id
from backend.scraper._shared.link_kinds import EASY_APPLY
from backend.scraper.sources import levelsfyi
from backend.scraper.sources.levelsfyi import fetch as lv_fetch

URL = "https://www.levels.fyi/jobs?searchText=engineer"


def _job(i, title="Engineer", company="Acme", **kw):
    return {
        "title": title,
        "company": company,
        "url": f"https://www.levels.fyi/jobs?jobId={i}",
        "location": "Austin, TX",
        **kw,
    }


@pytest.fixture
def scrape(monkeypatch):
    """`scrape.pages` is what each scrape returns in turn (the last one repeats)."""

    class Closeable:
        async def close(self):
            return None

        async def stop(self):
            return None

    class Fake:
        pages: list = []
        calls = 0

    async def get_browser():
        return Closeable(), Closeable()

    async def fake_scrape(url, browser=None, max_pages=50):
        Fake.calls += 1
        return Fake.pages[min(Fake.calls, len(Fake.pages)) - 1]

    async def no_wait(_seconds):
        return None

    async def no_h1b(job, db=None, **kw):
        job.h1b_jd_flag = "citizen" in (job.description or "")

    monkeypatch.setattr(lv_fetch, "_get_browser", get_browser)
    monkeypatch.setattr(lv_fetch, "_scrape_levelsfyi", fake_scrape)
    monkeypatch.setattr(lv_fetch.asyncio, "sleep", no_wait)
    monkeypatch.setattr("backend.scraper._shared.analysis.check_job_h1b", no_h1b)
    monkeypatch.setattr("backend.activity.log_activity", lambda *a, **k: None)
    Fake.pages, Fake.calls = [[]], 0
    return Fake


def _search(db, **kw):
    base = dict(
        name="lv",
        search_mode="levels_fyi",
        direct_url=URL,
        title_exclude_keywords=[],
        company_exclude=[],
    )
    search = Search(**{**base, **kw})
    db.add(search)
    db.commit()
    return search


@pytest.mark.asyncio
async def test_the_employer_link_is_the_url_and_the_levels_page_is_still_known(
    scrape, test_db
):
    test_db.add(
        Job(
            external_id=make_external_id(
                "Acme", "Old", "https://www.levels.fyi/jobs?jobId=1"
            ),
            company="Acme",
            title="Old",
            url="https://www.levels.fyi/jobs?jobId=1",
            source="levels_fyi",
            status="new",
        )
    )
    test_db.commit()
    scrape.pages = [
        [
            _job(1, application_url="https://acme.test/apply/1"),
            _job(2, application_url="https://acme.test/apply/2"),
        ]
    ]

    res = await levelsfyi.run(_search(test_db))
    assert (res["error"], res["jobs_found"], res["new_jobs"]) == (None, 2, 1)
    new = test_db.query(Job).filter(Job.title == "Engineer").one()
    assert new.url == "https://acme.test/apply/2"


@pytest.mark.asyncio
async def test_a_job_with_no_application_link_is_applied_to_on_levels(scrape, test_db):
    scrape.pages = [[_job(1, levels_apply=True)]]

    await levelsfyi.run(_search(test_db))
    job = test_db.query(Job).one()
    assert (job.url, job.link_kind) == (
        "https://www.levels.fyi/jobs?jobId=1",
        EASY_APPLY,
    )


@pytest.mark.asyncio
async def test_the_levels_salary_is_kept(scrape, test_db):
    """The description names no salary: the figures levels.fyi gives stay."""
    scrape.pages = [
        [_job(1, salary_min=180000, salary_max=240000, description="A role " * 20)]
    ]

    await levelsfyi.run(_search(test_db))
    job = test_db.query(Job).one()
    assert (job.salary_min, job.salary_max, job.salary_source) == (
        180000,
        240000,
        "posting",
    )


@pytest.mark.asyncio
async def test_a_company_title_rule_names_its_reason_and_drops_the_job(scrape, test_db):
    test_db.add(Company(name="Acme", title_exclude_keywords=["sales"]))
    test_db.commit()
    scrape.pages = [[_job(1), _job(2, title="Sales Engineer")]]
    search = _search(test_db)

    out = await levelsfyi.preview(search, test_db)
    assert [(j["title"], j["reason"]) for j in out["jobs"]] == [
        ("Engineer", None),
        ("Sales Engineer", "Company 'Acme' excludes: sales"),
    ]
    res = await levelsfyi.run(search)
    assert (res["jobs_found"], res["new_jobs"]) == (1, 1)


@pytest.mark.asyncio
async def test_company_include_keeps_only_the_named_companies(scrape, test_db):
    scrape.pages = [[_job(1), _job(2, company="Globex")]]

    res = await levelsfyi.run(_search(test_db, company_filter=["Globex"]))
    assert res["new_jobs"] == 1
    assert [j.company for j in test_db.query(Job).all()] == ["Globex"]


@pytest.mark.asyncio
async def test_a_body_excluded_job_is_kept_as_ignored(scrape, test_db):
    scrape.pages = [[_job(1), _job(2, title="Cleared Engineer", description="citizen")]]
    search = _search(test_db)

    res = await levelsfyi.run(search)
    assert (res["new_jobs"], res["ignored_jobs"]) == (1, 1)
    assert {(j.title, j.status) for j in test_db.query(Job).all()} == {
        ("Engineer", "new"),
        ("Cleared Engineer", "ignored"),
    }


@pytest.mark.asyncio
async def test_zero_results_are_retried(scrape, test_db):
    scrape.pages = [[], [], [_job(1)]]

    res = await levelsfyi.run(_search(test_db))
    assert (scrape.calls, res["new_jobs"]) == (3, 1)


@pytest.mark.asyncio
async def test_a_search_without_a_levels_url_fails_before_any_scrape(scrape, test_db):
    res = await levelsfyi.run(_search(test_db, direct_url="https://example.com/jobs"))
    assert res["error"] == "No levels.fyi URL configured"
    assert scrape.calls == 0
