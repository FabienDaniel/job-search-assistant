"""The Apify boards: each preset's actor, how a Search becomes its input, its parser, its
price, and the per-run caps derived from them."""

import math
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlencode

from backend.countries import (
    DEFAULT_COUNTRY,
    compose_location,
    indeed_host,
    normalize_country,
    split_country_suffix,
    supported_countries,
)
from backend.models.db import Search
from backend.scraper.sources.apify.parse import (
    _parse_behance,
    _parse_career_site,
    _parse_glassdoor,
    _parse_hollylist,
    _parse_indeed,
    _parse_linkedin,
)

# results_wanted is clamped to this per board for every Apify search: on create, on
# PATCH and at run time (the API accepts any integer; the UI's field stops here too).
MAX_RESULTS = 200
# Spend cap per run (maxTotalChargeUsd): results × the board's price × a margin for
# start and compute charges, never below a few cents, never above the ceiling.
_CHARGE_MARGIN = 1.5
_MIN_CHARGE_USD = 0.10
_MAX_CHARGE_USD = 5.00


def clamp_results(value) -> int:
    """results_wanted of an Apify search, within 1..MAX_RESULTS (empty = the column default 50)."""
    try:
        n = int(value) if value is not None else 50
    except (TypeError, ValueError):
        n = 50
    return min(MAX_RESULTS, max(1, n))


def _place(search: Search) -> str:
    """The city or region of a search, without a country segment."""
    return split_country_suffix(search.location or "")[0]


def _country_label(search: Search) -> str:
    """ "usa" -> "United States", the full English name the career-site actor expects."""
    labels = dict(supported_countries())
    return labels.get(normalize_country(search.country) or "") or labels.get(
        DEFAULT_COUNTRY, ""
    )


def _time_range(hours_old) -> str:
    """The narrowest actor timeRange that still covers `hours_old` (0/None = the actor default)."""
    if not hours_old:
        return "7d"
    if hours_old <= 1:
        return "1h"
    if hours_old <= 24:
        return "24h"
    if hours_old <= 168:
        return "7d"
    return "6m"


def _indeed_fromage(hours_old) -> int | None:
    """Indeed's `fromage` (posting age in days: 1, 3, 7 or 14) that still covers `hours_old`.

    Past 14 days, or with no age set, the URL carries no filter: a narrower one
    would drop jobs the search asked for.
    """
    if not hours_old:
        return None
    for days in (1, 3, 7, 14):
        if hours_old <= days * 24:
            return days
    return None


def _indeed_input(search: Search, limit: int) -> dict:
    """One Indeed search URL, because the actor's keyword fields take no posting age.

    The actor runs `position` and every start URL as separate searches, each
    billed up to maxItemsPerSearch, so the input holds the URL and nothing else.
    """
    params = {"q": (search.search_term or "").strip()}
    # Indeed reads "Remote" as a place (see countries.compose_location).
    place = _place(search) or ("Remote" if search.is_remote else "")
    if place:
        params["l"] = place
    fromage = _indeed_fromage(search.hours_old)
    if fromage:
        params["fromage"] = fromage
    host = indeed_host(search.country) or indeed_host(DEFAULT_COUNTRY)
    return {
        "startUrls": [{"url": f"https://{host}/jobs?{urlencode(params)}"}],
        "maxItemsPerSearch": limit,
        "saveOnlyUniqueItems": True,
    }


def _linkedin_input(search: Search, limit: int) -> dict:
    """LinkedIn search params pass through `urlParam`, the way JobSpy builds them: `f_TPR`
    takes any age in seconds (the actor's own datePosted has three steps).

    `f_WT=2` is LinkedIn's remote filter, and LinkedIn ignores it without login: on
    2026-10-22 the guest endpoint and the public /jobs/search page returned the same rows
    with and without it. It stays in the input because it costs nothing and a logged-in
    LinkedIn applies it. `_not_remote` is the filter that works: it drops the rows that
    the posting itself calls hybrid or on-site."""
    params = []
    if search.hours_old:
        params.append({"key": "f_TPR", "value": f"r{int(search.hours_old) * 3600}"})
    if search.is_remote:
        params.append({"key": "f_WT", "value": "2"})
    body = {
        "keywords": (search.search_term or "").strip(),
        # The same composed string JobSpy sends LinkedIn (see countries.compose_location).
        "location": compose_location(search.location, search.country),
        "limit": min(limit, 1000),
    }
    if params:
        body["urlParam"] = params
    return body


def _glassdoor_input(search: Search, limit: int) -> dict:
    """The actor requires a location; compose_location gives at least the country name."""
    body = {
        "keywords": (search.search_term or "").strip(),
        "location": compose_location(search.location, search.country),
        "limit": min(limit, 1000),
        "sortBy": "date_desc",
    }
    if search.hours_old:
        body["daysOld"] = -(-int(search.hours_old) // 24)  # whole days, rounded up
    if search.is_remote:
        body["remoteWorkType"] = True
    return body


def _first_place(search: Search) -> str:
    """ "Los Angeles, CA" -> "Los Angeles": the creative-board actors match a bare city name."""
    return _place(search).split(",")[0].strip()


def _behance_input(search: Search, limit: int) -> dict:
    """The actor takes no posting age and no remote filter: its `isWorldwide` switch is not
    one (on 2026-10-24 a Remote run with it returned 15 on-site rows in Asia and Africa, and
    0 remote ones). `_not_remote` drops the on-site rows instead."""
    body = {
        "search": (search.search_term or "").strip(),
        "maxItems": limit,
        "jobTypes": ["CONTRACT", "FULLTIME"],
    }
    city = _first_place(search)
    if city:
        body["city"] = city
    return body


def _hollylist_input(search: Search, limit: int) -> dict:
    """Members-only offers carry no company and no text, so the actor skips them."""
    body = {
        "searchQueries": [(search.search_term or "").strip()],
        "maxResults": limit,
        "extractFullDetails": True,
        "includePremiumOffers": False,
    }
    city = _first_place(search)
    if city:
        body["locations"] = [city]
    if search.is_remote:
        body["workType"] = ["remote"]
    return body


def _career_site_input(ats: str) -> Callable[[Search, int], dict]:
    """Input builder for one ATS on the career-site actor; `ats` is a value of its `ats` enum."""
    return lambda search, limit: _career_site_body(search, limit, ats)


def _career_site_body(search: Search, limit: int, ats: str) -> dict:
    body = {
        "ats": [ats],
        "titleSearch": [(search.search_term or "").strip()],
        "timeRange": _time_range(search.hours_old),
        "limit": min(
            max(limit, 10), 5000
        ),  # the actor refuses a limit outside 10..5000
        "descriptionType": "text",
    }
    # The actor matches its own derived "City, Region, Country" strings, so a
    # composed "Austin, United States" would miss "Austin, Texas, United States".
    loc = _place(search) or _country_label(search)
    if loc:
        body["locationSearch"] = [loc]
    if search.is_remote:
        body["aiWorkArrangementFilter"] = ["Remote OK", "Remote Solely"]
    return body


@dataclass(frozen=True)
class Preset:
    actor: str  # "owner/name" as the Apify Store shows it
    label: str  # board name in the UI and in job source labels
    hint: str  # one line under the board picker: scope and posting-age steps
    build_input: Callable[[Search, int], dict]
    parse: Callable[[dict], dict]
    # USD per 1,000 results on the Free plan (the Store price when this was written);
    # feeds the per-run spend cap and the Test button's cost estimate.
    price_per_1k: float


def _career_site(ats: str, label: str) -> Preset:
    """A cross-company search on one ATS: same actor and parser, only the `ats` filter differs."""
    return Preset(
        "fantastic-jobs/career-site-job-listing-api",
        label,
        f"Every company that hires through {label}. Hours old rounds up to 1 h, 24 h, 7 days or 6 months.",
        _career_site_input(ats),
        _parse_career_site,
        12.0,
    )


PRESETS = {
    "apify_indeed": Preset(
        "misceres/indeed-scraper",
        "Indeed",
        "Indeed in the selected country. Hours old rounds up to 1, 3, 7 or 14 days; past 14 days, no age limit.",
        _indeed_input,
        _parse_indeed,
        6.0,
    ),
    "apify_linkedin": Preset(
        "valig/linkedin-jobs-scraper",
        "LinkedIn",
        "LinkedIn public job search. Hours old is exact. LinkedIn ignores Remote without login, "
        "so Remote only drops the rows that the posting calls hybrid or on-site.",
        _linkedin_input,
        _parse_linkedin,
        0.40,
    ),
    "apify_glassdoor": Preset(
        "valig/glassdoor-jobs-scraper",
        "Glassdoor",
        "Glassdoor, newest first. Hours old rounds up to whole days; empty means the last 30 days.",
        _glassdoor_input,
        _parse_glassdoor,
        0.40,
    ),
    # Fallbacks for the creative mode's own Behance and Hollylist clients (sources/creative/).
    "apify_behance": Preset(
        "piotrv1001/behance-jobs-scraper",
        "Behance",
        "Behance full-time and contract jobs; freelance briefs are not included. Hours old is not "
        "applied. Location matches the first city name. The actor has no remote filter, so Remote "
        "only drops the rows that Behance marks hybrid or on-site; Apify still bills them.",
        _behance_input,
        _parse_behance,
        1.0,
    ),
    "apify_hollylist": Preset(
        "datawatcher/hollylist-scraper",
        "Hollylist",
        "Hollylist entertainment jobs, with full text. Members-only offers are skipped. Hours old "
        "is not applied. Location matches the first city name. Remote also returns on-site rows, "
        "so Remote drops the rows that the posting calls hybrid or on-site.",
        _hollylist_input,
        _parse_hollylist,
        1.90,
    ),
    "apify_greenhouse": _career_site("greenhouse", "Greenhouse"),
    "apify_lever": _career_site("lever.co", "Lever"),
    "apify_ashby": _career_site("ashby", "Ashby"),
    "apify_workday": _career_site("workday", "Workday"),
}


def configured_presets(search: Search) -> list:
    """The preset keys of a search that this module knows, in their stored order."""
    return [s for s in (search.sources or []) if s in PRESETS]


def charge_cap_usd(preset: Preset, limit: int) -> float:
    """The maxTotalChargeUsd a run of `preset` for `limit` results is started with."""
    raw = limit * preset.price_per_1k / 1000 * _CHARGE_MARGIN
    cents = math.ceil(
        round(raw * 100, 6)
    )  # whole cents, rounded up (float noise removed first)
    return min(_MAX_CHARGE_USD, max(_MIN_CHARGE_USD, cents / 100))
