"""freehire source: param forwarding and parsing (no network)."""

from types import SimpleNamespace

from backend.scraper._shared.html_text import html_to_text
from backend.scraper.sources.freehire import parse


def test_base_params_forwards_url_filters_and_drops_pagination():
    s = SimpleNamespace(
        direct_url="https://freehire.me/?q=go&category=backend&limit=9&offset=40&page=2",
        search_term="",
    )
    assert parse.query_params(s) == {"q": "go", "category": "backend"}


def test_search_term_overrides_url_q():
    s = SimpleNamespace(direct_url="https://freehire.me/?q=old", search_term="new term")
    assert parse.query_params(s)["q"] == "new term"


def test_base_params_ignores_non_freehire_url():
    s = SimpleNamespace(direct_url="https://example.com/?q=go", search_term="")
    assert parse.query_params(s) == {}


def test_html_descriptions_flatten_and_unescape():
    out = html_to_text("<p>Hello <b>world</b></p><ul><li>a</li></ul>")
    assert "<" not in out
    assert "Hello world" in out.replace("\n", " ")
    assert "<" not in html_to_text("<p>x &amp; y</p>")
    assert html_to_text("") == ""


def test_parse_job_maps_fields_and_strips_description():
    raw = {
        "title": "Backend Engineer",
        "company": "Acme",
        "location": "Remote",
        "url": "https://acme.com/apply/1",
        "description": "<p>Build <b>things</b></p>",
        "posted_at": "2026-08-21T00:00:00Z",
        "public_slug": "backend-acme-x",
        "enrichment": {
            "seniority": "senior",
            "employment_type": "full_time",
            "salary_min": 150000,
            "salary_max": 200000,
            "salary_currency": "USD",
            "salary_period": "year",
        },
    }
    j = parse.parse_job(raw)
    assert j["title"] == "Backend Engineer"
    assert j["company"] == "Acme"
    assert j["url"] == "https://acme.com/apply/1"
    assert j["location"] == "Remote"
    assert "<" not in j["description"] and "Build things" in j["description"]
    assert j["posted"] == "2026-08-21T00:00:00Z"
    assert j["salary_min"] == 150000 and j["salary_max"] == 200000


def test_parse_job_tolerates_missing_fields():
    j = parse.parse_job({})
    assert j["title"] == "" and j["company"] == "" and j["url"] == ""
    assert j["description"] == "" and j["salary_min"] is None


def test_annual_salary_keeps_yearly_skips_non_annual():
    usd = {"salary_currency": "USD"}
    assert parse.annual_salary(
        {"salary_min": 100000, "salary_max": 120000, "salary_period": "year", **usd}
    ) == (100000, 120000)
    assert parse.annual_salary(
        {"salary_min": 100000, "salary_period": None, **usd}
    ) == (100000, None)
    assert parse.annual_salary(
        {"salary_min": 8000, "salary_period": "month", **usd}
    ) == (None, None)
    assert parse.annual_salary({"salary_min": 50, "salary_period": "hour", **usd}) == (
        None,
        None,
    )
    assert parse.annual_salary({"salary_min": None}) == (None, None)


def test_annual_salary_keeps_usd_only():
    """A EUR or unnamed currency would land in the USD columns the salary filters read."""
    yearly = {"salary_min": 60000, "salary_max": 70000, "salary_period": "year"}
    assert parse.annual_salary({**yearly, "salary_currency": "EUR"}) == (None, None)
    assert parse.annual_salary({**yearly, "salary_currency": None}) == (None, None)
    assert parse.annual_salary({**yearly, "salary_currency": "usd"}) == (
        60000,
        70000,
    )
