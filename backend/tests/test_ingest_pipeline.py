"""The ingest pipeline's board options: shared fetches, detail politeness and halts, rows that
need their page, roster boards capped on new rows, a dedup URL and the after-analysis hook."""

import json

import httpx
import pytest

from backend.models.db import Job, Search, Setting
from backend.scraper._shared.dedup import make_external_id
from backend.scraper.ingest import details, filters, http, pipeline, preview
from backend.scraper.ingest.source import (
    Board,
    BoardError,
    DetailHalt,
    PageGone,
    make_row,
)
from backend.scraper.targets import SharedFetch


def _rows(n, prefix="https://board.test/jobs/"):
    return [
        make_row(
            title=f"Engineer {i}",
            company=f"Acme {i}",
            url=f"{prefix}{i}",
            description="blurb",
        )
        for i in range(n)
    ]


class FakeBoard:
    """A board whose listing and detail calls are counted."""

    def __init__(self, n=3, detail=True, **opts):
        self.n = n
        self.limits = []
        self.pages = []
        self.opts = opts
        self.with_detail = detail

    async def listing(self, client, search, limit):
        self.limits.append(limit)
        return _rows(self.n)[:limit] if not self.opts.get("cap_new") else _rows(self.n)

    async def detail(self, client, row):
        self.pages.append(row["url"])
        row["description"] = f"Full text of {row['title']}"

    def board(self, **overrides):
        return Board(
            "Fake",
            self.listing,
            self.detail if self.with_detail else None,
            **{**self.opts, **overrides},
        )


@pytest.fixture
def quiet(monkeypatch):
    async def fake_analyze(job, db=None, arrangement=None):
        job.work_arrangement = arrangement

    monkeypatch.setattr(pipeline, "analyze_inline", fake_analyze)
    monkeypatch.setattr("backend.activity.log_activity", lambda *a, **k: None)


def _search(db, **kw):
    s = Search(
        name="t",
        search_mode="himalayas",
        search_term="engineer",
        results_wanted=kw.pop("results_wanted", 10),
        hours_old=kw.pop("hours_old", 0),
        company_exclude=kw.pop("company_exclude", []),
        **kw,
    )
    db.add(s)
    db.commit()
    return s


@pytest.mark.asyncio
async def test_a_shared_listing_runs_once_and_each_search_keeps_its_own_count(
    quiet, test_db
):
    fake = FakeBoard(n=5, detail=False)
    boards = {"fake": fake.board()}
    shared = SharedFetch(params={"results_wanted": 5})
    big = _search(test_db, results_wanted=5)
    small = _search(test_db, results_wanted=2)

    res_big = await pipeline.run(big, boards, shared=shared)
    res_small = await pipeline.run(small, boards, shared=shared)

    assert fake.limits == [5]  # one listing, at the largest results_wanted
    assert res_big["source_breakdown"]["fake"]["returned"] == 5
    assert res_small["source_breakdown"]["fake"]["returned"] == 2
    assert res_small["jobs_found"] == 2


@pytest.mark.asyncio
async def test_a_page_read_for_one_subscriber_is_not_requested_again():
    fake = FakeBoard()
    boards = {"fake": fake.board()}
    memo = {}
    async with http.http_client() as c:
        first = [dict(r, source="fake") for r in _rows(2)]
        await details._fill_details(c, first, boards, memo)
        second = [dict(r, source="fake") for r in _rows(2)]
        await details._fill_details(c, second, boards, memo)
    assert len(fake.pages) == 2
    assert [r["description"] for r in second] == [
        "Full text of Engineer 0",
        "Full text of Engineer 1",
    ]


@pytest.mark.asyncio
async def test_a_detail_halt_stops_the_board_for_this_run_and_later_subscribers():
    asked = []

    async def throttled(client, row):
        asked.append(row["url"])
        raise DetailHalt("still rate-limited (429) after retries")

    boards = {"fake": Board("Fake", None, throttled, detail_concurrency=1)}
    memo = {}
    async with http.http_client() as c:
        rows = [dict(r, source="fake") for r in _rows(3)]
        await details._fill_details(c, rows, boards, memo)
        later = [dict(r, source="fake") for r in _rows(3)]
        await details._fill_details(c, later, boards, memo)
    assert len(asked) == 1
    assert all(r["detail_error"] for r in rows + later)
    assert memo["fake_halt"]["reason"].startswith("still rate-limited")


def test_a_required_detail_defers_a_row_that_kept_only_its_blurb():
    rows = [
        {"source": "roster", "description": "blurb", "detail_error": "HTTP 503"},
        {"source": "feed", "description": "snippet", "detail_error": "HTTP 503"},
    ]
    boards = {
        "roster": Board("Roster", None, detail_required=True),
        "feed": Board("Feed", None),
    }
    breakdown = {"roster": {}, "feed": {}}
    assert details._defer_failed_details(rows, breakdown, boards) == [rows[1]]
    assert breakdown["roster"]["deferred"] == 1


@pytest.mark.asyncio
async def test_a_roster_board_caps_the_new_rows_it_reads_not_the_listing(
    quiet, test_db
):
    fake = FakeBoard(n=6, cap_new=True)
    search = _search(test_db, results_wanted=2)
    res = await pipeline.run(search, {"fake": fake.board()})
    assert res["jobs_found"] == 6  # every listed row passed the filters
    assert len(fake.pages) == 2 and res["new_jobs"] == 2


@pytest.mark.asyncio
async def test_the_id_keeps_the_board_url_when_the_page_names_the_employer_link(
    quiet, test_db
):
    pages = []

    async def listing(client, search, limit):
        return _rows(1)

    async def detail(client, row):
        pages.append(row["url"])
        row["dedup_url"] = row["url"]
        row["url"] = "https://acme.test/careers/1"
        row["description"] = "Full text"

    boards = {"fake": Board("Fake", listing, detail)}
    search = _search(test_db)
    await pipeline.run(search, boards)
    await pipeline.run(search, boards)

    job = test_db.query(Job).one()
    assert job.url == "https://acme.test/careers/1"
    assert job.external_id == make_external_id(
        "Acme 0", "Engineer 0", "https://board.test/jobs/0"
    )
    assert len(pages) == 1  # the second run knows the job before reading its page


@pytest.mark.asyncio
async def test_after_analysis_has_the_last_word_before_the_insert(quiet, test_db):
    seen = []

    def drop_salary(job, row):
        seen.append(row["url"])
        job.salary_min = job.salary_max = None
        job.salary_source = "unknown"

    async def listing(client, search, limit):
        return [dict(r, salary_min=90000) for r in _rows(1)]

    boards = {"fake": Board("Fake", listing, after_analysis=drop_salary)}
    await pipeline.run(_search(test_db), boards)
    job = test_db.query(Job).one()
    assert seen == ["https://board.test/jobs/0"]
    assert (job.salary_min, job.salary_source) == (None, "unknown")


@pytest.mark.asyncio
async def test_get_with_retry_waits_out_a_429_then_returns_the_answer(monkeypatch):
    waits = []

    async def no_sleep(s):
        waits.append(s)

    monkeypatch.setattr(http.asyncio, "sleep", no_sleep)
    answers = iter(
        [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)]
    )
    agents = []

    def answer(request):
        agents.append(request.headers["User-Agent"])
        return next(answers)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    async with client:
        resp = await http.get_with_retry(
            client, "https://board.test/", headers={"User-Agent": "Board/1"}
        )
    assert resp.status_code == 200 and waits == [7.0]
    assert agents == ["Board/1", "Board/1"]  # every attempt sends the board's headers


def test_a_detail_halt_is_a_board_error_shown_as_is():
    assert issubclass(DetailHalt, BoardError)


def test_a_board_without_an_age_field_ignores_the_search_hours_old():
    """freehire takes posting age from its URL: the hidden default of 24 h must not apply."""
    old = dict(make_row(title="Engineer", posted="2020-01-01T00:00:00Z"), source="b")
    search = Search(hours_old=24, company_filter=[])

    def why(board):
        return filters._rejection(old, search, {"b": board}, [], [], set(), set())

    assert why(Board("B", None)) == "Older than 24 h"
    assert why(Board("B", None, age_filter=False)) is None


@pytest.mark.asyncio
async def test_the_test_marks_kept_rows_whose_page_was_not_read(test_db, monkeypatch):
    """The dashboard flags them: the body scan saw only the listing's text."""
    test_db.add(Setting(key="body_exclusion_phrases", value=json.dumps(["no visa"])))
    test_db.commit()
    monkeypatch.setattr(preview, "PREVIEW_DETAIL_LIMIT", 1)
    fake = FakeBoard(n=2)
    search = Search(name="t", search_mode="himalayas", company_exclude=[])
    r = await preview.preview(search, test_db, {"fake": fake.board()})
    assert r["body_phrase_count"] == 1
    read, unread = r["jobs"]
    assert "body_checked" not in read
    assert unread["body_checked"] is False


@pytest.mark.asyncio
async def test_the_test_shows_a_non_usd_salary_as_posted(test_db):
    async def listing(client, search, limit):
        return [
            make_row(
                title="Paid", company="A", url="https://b.test/1", salary_min=90000
            ),
            make_row(
                title="Euro", company="B", url="https://b.test/2", salary_text="€65K"
            ),
        ]

    search = Search(name="t", search_mode="himalayas", company_exclude=[])
    r = await preview.preview(search, test_db, {"fake": Board("Fake", listing)})
    assert [j["salary"] for j in r["jobs"]] == ["90,000", "€65K"]


@pytest.mark.asyncio
async def test_the_test_config_names_a_roster_boards_cap_on_new_jobs(test_db):
    search = Search(
        name="t", search_mode="himalayas", company_exclude=[], results_wanted=7
    )
    roster = FakeBoard(n=1, detail=False, cap_new=True)
    r = await preview.preview(search, test_db, {"fake": roster.board()})
    assert r["config"]["results_wanted"] == 7
    r = await preview.preview(search, test_db, {"fake": FakeBoard(n=1).board()})
    assert r["config"]["results_wanted"] == preview.PREVIEW_LIMIT


@pytest.mark.asyncio
async def test_a_gone_page_waits_like_a_failed_one_without_a_warning(caplog):
    async def gone(client, row):
        raise PageGone("HTTP 404")

    rows = [dict(r, source="fake") for r in _rows(1)]
    boards = {"fake": Board("Fake", None, gone, detail_required=True)}
    with caplog.at_level("DEBUG", logger="jobnavigator.ingest"):
        async with http.http_client() as c:
            await details._fill_details(c, rows, boards)
    assert rows[0]["detail_error"] == "HTTP 404"
    assert details._defer_failed_details(rows, {"fake": {}}, boards) == []
    assert not [rec for rec in caplog.records if rec.levelname != "DEBUG"]


@pytest.mark.asyncio
async def test_a_test_whose_boards_all_failed_reports_their_error(test_db):
    async def listing(client, search, limit):
        raise BoardError("blocked")

    async def fine(client, search, limit):
        return [make_row(title="Role", company="A", url="https://b.test/1")]

    search = Search(name="t", search_mode="himalayas", company_exclude=[])
    r = await preview.preview(search, test_db, {"fake": Board("Fake", listing)})
    assert r["error"] == "Fake: blocked"
    boards = {"fake": Board("Fake", listing), "ok": Board("Ok", fine)}
    r = await preview.preview(search, test_db, boards)
    assert "error" not in r and r["source_errors"] == {"fake": "blocked"}


def test_boards_that_failed_the_same_way_share_one_line():
    boards = {"a": Board("A", None), "b": Board("B", None), "c": Board("C", None)}
    failed = {
        "a": {"error": "no key"},
        "b": {"error": "HTTP 500"},
        "c": {"error": "no key"},
    }
    assert pipeline._all_failed(failed, boards) == "A, C: no key · B: HTTP 500"
    assert pipeline._all_failed({**failed, "b": {"returned": 1}}, boards) is None


@pytest.mark.asyncio
async def test_a_row_stored_under_its_alt_url_is_known(quiet, test_db):
    """A board whose `url` is the employer's link still knows a job it stored under its own
    page."""
    test_db.add(
        Job(
            external_id=make_external_id("A", "Role", "https://board.test/jobs/1"),
            company="A",
            title="Role",
            url="https://board.test/jobs/1",
            source="fake",
            status="new",
        )
    )
    test_db.commit()

    async def listing(client, search, limit):
        return [
            make_row(
                title="Role",
                company="A",
                url="https://employer.test/apply/1",
                alt_url="https://board.test/jobs/1",
            )
        ]

    res = await pipeline.run(_search(test_db), {"fake": Board("Fake", listing)})
    assert (res["jobs_found"], res["new_jobs"]) == (1, 0)


@pytest.mark.asyncio
async def test_a_board_that_sizes_its_own_listing_is_not_trimmed_when_shared(
    quiet, test_db
):
    fake = FakeBoard(
        n=5, detail=False, cap_new=True
    )  # a listing that ignores the limit
    boards = {"fake": fake.board(cap_new=False, own_size=True)}
    shared = SharedFetch(params={"results_wanted": 2})

    res = await pipeline.run(_search(test_db, results_wanted=2), boards, shared=shared)
    assert (res["jobs_found"], res["new_jobs"]) == (5, 5)


@pytest.mark.asyncio
async def test_a_board_can_name_the_source_its_jobs_are_stored_under(quiet, test_db):
    fake = FakeBoard(n=1, detail=False)
    boards = {"site": fake.board(job_source="vendor_site")}

    res = await pipeline.run(_search(test_db), boards)
    assert res["source_breakdown"]["site"]["new"] == 1
    assert [j.source for j in test_db.query(Job).all()] == ["vendor_site"]


@pytest.mark.asyncio
async def test_a_board_that_keeps_rejected_rows_stores_title_rejections_as_ignored(
    quiet, test_db
):
    """Only the title filters' rejections are kept: a company exclusion can be lifted."""
    fake = FakeBoard(n=3, detail=False)
    boards = {"fake": fake.board(keep_rejected=True)}
    search = _search(test_db, title_exclude_keywords=["1"], company_exclude=["Acme 2"])

    res = await pipeline.run(search, boards)
    assert (res["new_jobs"], res["ignored_jobs"]) == (1, 1)
    assert res["source_breakdown"]["fake"]["filtered"] == 1
    assert {(j.title, j.status) for j in test_db.query(Job).all()} == {
        ("Engineer 0", "new"),
        ("Engineer 1", "ignored"),
    }
    res = await pipeline.run(search, boards)
    assert (res["new_jobs"], res["ignored_jobs"]) == (0, 0)
    assert "filtered" not in res["source_breakdown"]["fake"]


@pytest.mark.asyncio
async def test_a_board_without_the_option_stores_no_rejected_row(quiet, test_db):
    fake = FakeBoard(n=2, detail=False)
    search = _search(test_db, title_exclude_keywords=["1"])

    res = await pipeline.run(search, {"fake": fake.board()})
    assert (res["new_jobs"], res["ignored_jobs"]) == (1, 0)


@pytest.mark.asyncio
async def test_a_shared_listing_reads_the_fetch_side_values(quiet, test_db):
    """The fetch serves every subscriber, so it asks for the largest Hours old among them."""
    asked = []

    async def listing(client, search, limit):
        asked.append((search.hours_old, search.name))
        return []

    shared = SharedFetch(params={"results_wanted": 5, "hours_old": 72})
    await pipeline.run(
        _search(test_db), {"fake": Board("Fake", listing)}, shared=shared
    )
    assert asked == [(72, "t")]  # the rest is the subscriber's own


@pytest.mark.asyncio
async def test_a_board_stops_reading_pages_after_its_misses_in_a_row(quiet, test_db):
    read = []

    async def listing(client, search, limit):
        return _rows(5)

    async def empty_page(client, row):
        read.append(row["url"])
        raise ValueError("no description on the page")

    board = Board("Fake", listing, empty_page, detail_concurrency=1, detail_misses=2)
    res = await pipeline.run(_search(test_db), {"fake": board})
    assert len(read) == 2  # the other three are stored with the listing's text
    assert res["new_jobs"] == 5


@pytest.mark.asyncio
async def test_a_board_can_skip_its_job_pages_on_test(test_db):
    test_db.add(Setting(key="body_exclusion_phrases", value='["citizen"]'))
    test_db.commit()
    fake = FakeBoard(n=2)

    out = await preview.preview(
        _search(test_db), test_db, {"fake": fake.board(preview_details=False)}
    )
    assert fake.pages == []
    assert [j.get("body_checked") for j in out["jobs"]] == [False, False]
    assert out["preview_note"] is None


@pytest.mark.asyncio
async def test_the_test_reports_the_global_title_layer_and_the_body_counts(test_db):
    """The keyword Test footer: what this search's own filters kept, then what the global
    title list and the body phrases dropped, each named on its row."""
    import json

    test_db.add(Setting(key="title_exclude_global", value=json.dumps(["2"])))
    test_db.add(Setting(key="body_exclusion_phrases", value=json.dumps(["citizen"])))
    test_db.commit()

    async def listing(client, search, limit):
        rows = _rows(4)
        rows[0]["description"] = "Must be a citizen."
        rows[3]["description"] = ""
        return rows

    search = _search(
        test_db, title_exclude_keywords=["1"], hours_old=24, is_remote=True
    )
    out = await preview.preview(search, test_db, {"fake": Board("Fake", listing)})

    by_title = {j["title"]: j for j in out["jobs"]}
    assert by_title["Engineer 0"]["body_excluded_by"] == "citizen"
    assert by_title["Engineer 1"]["reason"] == "Excluded by: 1"
    assert by_title["Engineer 2"]["reason"] == "[Global] Excluded by: 2"
    assert by_title["Engineer 2"]["global_excluded_by"] == ["2"]
    assert by_title["Engineer 3"]["body_checked"] is False
    assert (
        out["after_search_filter"],
        out["global_excluded_count"],
        out["global_exclude_keyword_count"],
        out["body_excluded_count"],
        out["body_unchecked_count"],
        out["after_filter"],
    ) == (3, 1, 1, 1, 1, 1)
    assert (out["config"]["hours_old"], out["config"]["is_remote"]) == (24, True)
