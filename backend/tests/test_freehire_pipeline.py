"""freehire orchestrator wiring and its run and Test through the ingest pipeline (no network:
the API is a mock transport). Uses the shared `test_db` fixture, which rebinds SessionLocal."""

import json

import httpx
import pytest

from backend.models.db import Job, Search, Setting
from backend.scraper.ingest import pipeline, preview
from backend.scraper.targets import SharedFetch


def _job(title, company, url, desc="Great role", salary=None):
    raw = {
        "title": title,
        "company": company,
        "url": url,
        "location": "US",
        "description": f"<p>{desc}</p>",
        "posted_at": "2020-01-01T00:00:00Z",  # old: the search's Hours old must not apply
        "public_slug": url,
    }
    if salary:
        raw["enrichment"] = dict(
            zip(
                ("salary_min", "salary_max", "salary_currency", "salary_period"), salary
            )
        )
    return raw


class FakeApi:
    def __init__(self):
        self.jobs = []
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        offset = int(request.url.params.get("offset", "0"))
        limit = int(request.url.params.get("limit", "100"))
        page = self.jobs[offset : offset + limit]
        return httpx.Response(
            200, json={"data": page, "meta": {"total": len(self.jobs)}}
        )


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi()

    def fake_client(mounts=None):
        return httpx.AsyncClient(transport=httpx.MockTransport(fake))

    monkeypatch.setattr(pipeline, "http_client", fake_client)
    monkeypatch.setattr(preview, "http_client", fake_client)
    return fake


@pytest.fixture
def quiet(monkeypatch):
    async def noop(job, db=None, arrangement=None):
        pass

    monkeypatch.setattr(pipeline, "analyze_inline", noop)
    monkeypatch.setattr("backend.activity.log_activity", lambda *a, **k: None)


def _search(db, **kw):
    base = dict(
        name="t",
        search_mode="freehire",
        search_term="engineer",
        results_wanted=10,
        hours_old=24,
        company_exclude=[],
    )
    base.update(kw)
    search = Search(**base)
    db.add(search)
    db.commit()
    return search


# ── orchestrator wiring ─────────────────────────────────────────────────────


def test_validity_requires_url_or_term():
    from backend.scraper import orchestrator

    assert (
        orchestrator._search_mode_is_valid(
            Search(search_mode="freehire", search_term="go")
        )
        is True
    )
    assert (
        orchestrator._search_mode_is_valid(
            Search(search_mode="freehire", direct_url="https://freehire.me/?x=1")
        )
        is True
    )
    assert orchestrator._search_mode_is_valid(Search(search_mode="freehire")) is False


def test_source_label():
    from backend.scraper import orchestrator

    assert orchestrator._source_for_search(Search(search_mode="freehire")) == "freehire"


@pytest.mark.asyncio
async def test_dispatch_routes_to_freehire(monkeypatch):
    import backend.scraper.sources.freehire as fh
    from backend.scraper import orchestrator

    called = {}

    async def fake_run(search, **kw):
        called["ok"] = True
        return {"jobs_found": 0, "new_jobs": 0, "error": None, "duration": 0}

    monkeypatch.setattr(fh, "run", fake_run)
    await orchestrator.run_search(Search(search_mode="freehire", search_term="go"))
    assert called.get("ok") is True


def test_the_shared_fetch_key_is_the_api_query():
    from backend.scraper.targets import search_key

    a = Search(id=1, search_mode="freehire", search_term="go")
    b = Search(id=2, search_mode="freehire", search_term="go")
    assert search_key(a) == search_key(b) == ("freehire", (("q", "go"),))


# ── Test (preview) ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_preview_applies_title_and_body_filters(api, test_db):
    test_db.add(
        Setting(key="body_exclusion_phrases", value=json.dumps(["us citizen only"]))
    )
    test_db.commit()
    import backend.scraper.sources.freehire as fh

    api.jobs = [
        _job("Backend Engineer", "Acme", "https://a/1", desc="Great backend role"),
        _job("Data Intern", "Acme", "https://a/2", desc="entry role"),
        _job("Senior Engineer", "BadCo", "https://a/3", desc="US citizen only please"),
    ]
    search = _search(
        test_db,
        search_term="",
        direct_url="https://freehire.me/?role=backend&limit=5",
        title_exclude_keywords=["intern"],
    )
    r = await fh.preview(search, test_db)

    assert r["raw_count"] == 3
    by = {j["title"]: j for j in r["jobs"]}
    assert by["Backend Engineer"]["kept"] is True
    assert (
        by["Data Intern"]["kept"] is False
        and "intern" in (by["Data Intern"]["reason"] or "").lower()
    )
    assert by["Senior Engineer"]["kept"] is False and "Body exclusion" in (
        by["Senior Engineer"]["reason"] or ""
    )
    assert r["after_filter"] == 1
    # The Test header shows the URL a freehire search is configured by.
    assert r["config"]["direct_url"] == "https://freehire.me/?role=backend&limit=5"
    assert api.requests[0].url.params["role"] == "backend"
    assert api.requests[0].url.params["limit"] == "100"  # pagination is ours


@pytest.mark.asyncio
async def test_preview_and_run_keep_only_the_companies_the_search_names(
    api, quiet, test_db
):
    import backend.scraper.sources.freehire as fh

    api.jobs = [
        _job("Backend Engineer", "Acme", "https://a/1"),
        _job("Backend Engineer", "Globex", "https://a/2"),
    ]
    search = _search(test_db, company_filter=["acme"])

    r = await fh.preview(search, test_db)
    by = {j["company"]: j for j in r["jobs"]}
    assert by["Acme"]["kept"] is True
    assert by["Globex"]["kept"] is False
    assert by["Globex"]["reason"].startswith("Company filter")

    res = await fh.run(search)
    assert res["jobs_found"] == 1 and res["new_jobs"] == 1
    test_db.expire_all()
    assert [j.company for j in test_db.query(Job).all()] == ["Acme"]


# ── run() ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_saves_dedups_and_filters(api, quiet, test_db):
    import backend.scraper.sources.freehire as fh

    api.jobs = [
        _job("Backend Engineer", "Acme", "https://a/1"),
        _job("Backend Engineer", "Acme", "https://a/1"),  # duplicate url
        _job("Data Intern", "Acme", "https://a/2"),  # excluded by title
        _job("No Link Engineer", "Acme", ""),  # nothing to store
    ]
    search = _search(test_db, title_exclude_keywords=["intern"])

    res = await fh.run(search)
    assert res["error"] is None
    assert res["new_jobs"] == 1 and res["jobs_found"] == 1

    test_db.expire_all()
    saved = test_db.query(Job).all()
    assert len(saved) == 1
    assert (saved[0].source, saved[0].title, saved[0].url) == (
        "freehire",
        "Backend Engineer",
        "https://a/1",
    )
    assert saved[0].description == "Great role"


@pytest.mark.asyncio
async def test_run_stores_body_excluded_jobs_as_ignored(api, test_db, monkeypatch):
    import backend.scraper.sources.freehire as fh

    api.jobs = [
        _job("Clean Role", "Acme", "https://a/1"),
        _job("Citizens Only Role", "Acme", "https://a/2", desc="must be a citizen"),
    ]

    async def analyze(job, db=None, arrangement=None):
        if "citizen" in (job.description or "").lower():
            job.h1b_jd_flag = True  # a body exclusion phrase matched

    monkeypatch.setattr(pipeline, "analyze_inline", analyze)
    monkeypatch.setattr("backend.activity.log_activity", lambda *a, **k: None)
    search = _search(test_db)

    res = await fh.run(search)
    assert res["new_jobs"] == 1 and res["ignored_jobs"] == 1

    test_db.expire_all()
    rows = {j.title: j for j in test_db.query(Job).all()}
    assert rows["Clean Role"].status == "new"
    # Stored as ignored, so the next run's dedup knows it and the feed never shows it.
    assert rows["Citizens Only Role"].status == "ignored"
    assert rows["Citizens Only Role"].content_hash is None

    res = await fh.run(search)
    assert (res["new_jobs"], res["ignored_jobs"]) == (0, 0)


@pytest.mark.asyncio
async def test_run_stores_only_a_yearly_usd_salary(api, quiet, test_db):
    import backend.scraper.sources.freehire as fh

    api.jobs = [
        _job("Yearly", "Acme", "https://a/1", salary=(150000, 200000, "USD", "year")),
        _job("Monthly", "Acme", "https://a/2", salary=(9000, 11000, "USD", "month")),
        _job("Euro", "Acme", "https://a/3", salary=(60000, 70000, "EUR", "year")),
    ]
    await fh.run(_search(test_db))
    test_db.expire_all()
    rows = {j.title: j for j in test_db.query(Job).all()}
    assert rows["Yearly"].salary_min == 150000 and rows["Yearly"].salary_max == 200000
    assert rows["Yearly"].salary_source == "posting"
    assert rows["Monthly"].salary_min is None  # month period not stored as annual
    assert rows["Euro"].salary_min is None  # salary columns hold USD


@pytest.mark.asyncio
async def test_a_shared_fetch_calls_the_api_once_and_trims_per_search(
    api, quiet, test_db
):
    import backend.scraper.sources.freehire as fh

    api.jobs = [_job(f"Engineer {i}", f"Co {i}", f"https://a/{i}") for i in range(8)]
    shared = SharedFetch(params={"results_wanted": 8})
    big = _search(test_db, results_wanted=8)
    small = _search(test_db, results_wanted=3)

    res_big = await fh.run(big, shared=shared)
    res_small = await fh.run(small, shared=shared)

    assert len(api.requests) == 1
    assert res_big["jobs_found"] == 8 and res_small["jobs_found"] == 3


@pytest.mark.asyncio
async def test_an_api_failure_is_the_run_error(quiet, test_db, monkeypatch):
    import backend.scraper.sources.freehire as fh

    def fake_client(mounts=None):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(503))
        )

    monkeypatch.setattr(pipeline, "http_client", fake_client)
    res = await fh.run(_search(test_db))
    assert res["error"] == "freehire.me: HTTP 503 from the freehire API"
    assert res["new_jobs"] == 0
