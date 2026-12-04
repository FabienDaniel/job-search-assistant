"""Creative boards source: Behance, Hollylist, Wana Create, Dribbble, ArtStation and Work With
Indies, read from each site's own JSON API or feed through the ingest pipeline. A search
picks boards in `sources`, the way a keyword search picks JobSpy boards, and each board's key
("behance", "hollylist", "wanacreate", ...) is the stored Job.source. The Apify mode has paid
fallbacks for two of them (apify_behance, apify_hollylist).

| board      | listing                                   | description                         |
| ---------- | ----------------------------------------- | ----------------------------------- |
| behance    | GraphQL combinedJobListings, 50 per page  | one GraphQL query per new job       |
| hollylist  | GraphQL getJobs, US and Europe markets    | one GraphQL query per new job       |
| wanacreate | Typesense search with its public key      | in the listing                      |
| dribbble   | keyword RSS, ~50 newest                   | job page JSON-LD, per new job       |
| artstation | public jobs JSON, 100 per page            | in the listing                      |
| workwithindies | RSS, 100 newest, no search            | job page JSON-LD, per new job       |

Where each board names the employer's apply link, and what a row without one means (the
meaning of `apply_url` and `easy_apply` is in ingest/__init__.py):

| board      | employer's link                  | without it                                      |
| ---------- | -------------------------------- | ----------------------------------------------- |
| behance    | applicationUrl in the detail     | its /joblist/apply/ page or a brief: on the board |
| hollylist  | applyAt in the detail            | no applyAt: on the board                        |
| wanacreate | jobLink, stored as the job's url | no jobLink: on the board                        |
| dribbble   | /apply_now redirects to it       | no redirect: Board link                         |
| artstation | apply_link in the listing        | an e-mail in how_to_apply: Board link           |
| workwithindies | the page's Apply button      | an e-mail, or LinkedIn: Board link              |

What each board applies itself: Remote on Behance, Hollylist and Wana Create; Location on Hollylist
(inside a market) and Wana Create (exact city name). Dribbble, ArtStation and Work With Indies take
no Location, so ingest.filters._rejection keeps their rows in the city or remote; ArtStation filters
Remote itself. For every board, Remote drops a row the posting calls on-site or hybrid. Hours old
is applied by Wana Create and checked in the pipeline for the others (listing date; Behance:
detail date).

Behance answers the first request with a cookie challenge (`js_challenge_value`, set by an
inline script) and checks a double-submit token: the same random value in the `bcp` cookie
and the `X-BCP` header. Hollylist hides members-only offers (no company, no text, no apply
link); they are dropped.
"""

from backend.models.db import Search
from backend.scraper.ingest import pipeline
from backend.scraper.ingest import preview as ingest_preview
from backend.scraper.ingest.source import Board
from backend.scraper.sources.creative.artstation import _artstation_list
from backend.scraper.sources.creative.behance import (
    _behance_check,
    _behance_detail,
    _behance_list,
)
from backend.scraper.sources.creative.dribbble import _dribbble_detail, _dribbble_list
from backend.scraper.sources.creative.hollylist import (
    _hollylist_detail,
    _hollylist_list,
)
from backend.scraper.sources.creative.wanacreate import _wana_list
from backend.scraper.sources.creative.workwithindies import _wwi_detail, _wwi_list

BOARDS = {
    "behance": Board("Behance", _behance_list, _behance_detail, check=_behance_check),
    "hollylist": Board("Hollylist", _hollylist_list, _hollylist_detail),
    "wanacreate": Board("Wana Create", _wana_list),
    "dribbble": Board("Dribbble", _dribbble_list, _dribbble_detail, local_city=True),
    "artstation": Board("ArtStation", _artstation_list, local_city=True),
    "workwithindies": Board(
        "Work With Indies", _wwi_list, _wwi_detail, local_city=True
    ),
}


def _picked(search: Search) -> dict:
    return {s: BOARDS[s] for s in (search.sources or []) if s in BOARDS}


async def run(search: Search) -> dict:
    return await pipeline.run(search, _picked(search))


async def preview(search: Search, db) -> dict:
    return await ingest_preview.preview(search, db, _picked(search))
