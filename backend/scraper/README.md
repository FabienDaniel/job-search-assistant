# backend/scraper

This package turns job searches and company career pages into `Job` rows, once per account. It fetches boards, APIs and career sites, then filters and deduplicates the postings and saves them under the account that owns the search or company. Links that point to the same posting are joined into one job.

LLM scoring, alerts, the dashboard and run tracking sit outside this package. They call in through the entry points below.

Most modules carry a detailed docstring. This file gives the map and points at them.

```
backend/scraper/
  orchestrator.py    entry points, run fan-out, ScrapeLog rows and run summaries
  search_modes.py    the table of search modes (one entry per source)
  targets.py         shared fetches across accounts, target keys, due-ness
  ingest/            the one ingest pipeline sources hand their rows to (run and Test)
  sources/           one module or package per search mode, plus company_pages/
  ats/               one handler per applicant tracking system, used by company_pages
  postings/          which posting a job is: posting keys, link kinds, same-role proof, copies
  web/               reading the web: safe fetches, the browser, page cache, reader, still-open
```

## Entry points

| Caller | Calls | What it does |
|---|---|---|
| `scheduler.run_all_scrapes` (interval job) | `orchestrator.run_all()` | All due searches and companies of every account |
| `POST /api/scrape/run-all` (`main.py`) | `orchestrator.run_all(force=True, account_ids=[me])` | Everything for the caller's account, ignoring intervals |
| `POST /api/searches/{id}/run` (`api/routes_searches.py`) | `orchestrator._run_search_by_id` | One search, caller's account only, no shared fetch |
| `POST /api/scrape/company/{id}` (`main.py`) | `company_pages.scrape_single_career_page` + `record_company_scrape_log` | One company |
| `POST /api/searches/{id}/test` | `sources.<module>.preview(search, db)` | Dry run for the Test button. Writes no jobs |
| `POST /api/companies/{id}/test-scrape` (`api/routes_companies.py`) | `company_pages.preview(company, db)` | Dry run of a company. Writes no jobs |
| `POST /api/jobs/linkedin-import` (`api/routes_jobs.py`) | `sources.linkedin.extension.enrich` | LinkedIn job ids pushed by the Chrome extension |

`orchestrator.run_search(search)` dispatches one search to its source module. `orchestrator.run_company(company)` does the same for one company.

The scraper does not report progress itself. It returns result dicts and writes `ScrapeLog` rows. The callers wrap runs in `job_monitor.tracked_run` or `job_monitor.launch_background`, under job types `scrape_all`, `search_run` and `company_scrape`. All three share the `scraping` limiter. When a scraping run ends, `job_monitor` fires the `on_scrape_finished` hooks. `main.py` registers `scheduler.lookup_after_scrape` there, which runs the LinkedIn employer-link lookup.

## Life of a scheduled run

```
run_all
  load_active (unscoped, every account)  ->  searches, companies
  drop extension modes, manual runs in flight, invalid configs
  group_targets + split_search_targets   ->  targets
  for each due target:
      shared = shared_fetch_for(key)         (shareable modes only)
      for each subscriber, in account_session(account):
          run_search(search, shared=shared)  ->  source.run fetches once, ingests per account
          _record_search_log                 ->  ScrapeLog row, last_run_at
  scoring sweep per account (acting_as)      ->  analyzer.cv_scorer.analyze_unscored_jobs
  company_pages.scrape_career_pages          ->  same pattern for companies
  first run of an account: mark its existing jobs seen
```

Details that matter:

- Each subscriber works in a fresh session of its own account (`accounts.background.account_session`). The batch session that loaded every account's rows is never used to write.
- One subscriber failing does not stop the others. Errors outside a source's result come back in `run_all(...)["errors"]`.
- The rows of one fetch share a `run_id`, so the run history can group them.
- `last_run_at` is stamped on every finished attempt, including empty and failed ones. Otherwise a broken search would run on every tick.
- A run is a warning (`orchestrator.run_is_warning`) when a board failed, when a configured board returned no rows, or when nothing was found and no error was given.

## Search modes

`search_modes.SEARCH_MODES` is the single table of modes. The run dispatch, the API's mode and source checks, the Test path and shared fetches all read it. `frontend/src/searchModes.js` mirrors it, and `backend/tests/test_search_modes.py` fails when the two differ.

| Mode | Module | Shared | Technique | Needs |
|---|---|---|---|---|
| `keyword` | `jobspy` | yes | python-jobspy library over LinkedIn, Indeed, ZipRecruiter, Google, Glassdoor, Bayt, Naukri, BDJobs | |
| `levels_fyi` | `levelsfyi` | yes | Playwright on levels.fyi | URL |
| `linkedin_personal` | `linkedin.personal` | no, own session | Playwright with the account's LinkedIn cookies | |
| `jobright` | `jobright` | no, own session | Jobright REST API with the account's login | |
| `freehire` | `freehire` | yes | freehire.me REST API through `ingest/` | term or URL |
| `freework` | `freework` | no | free-work.com JSON API through `ingest/`, French locale only | term |
| `apify` | `apify` | no, billed per account | Apify actors (Indeed, LinkedIn, Glassdoor, Behance, career sites) through `ingest/` | term and a board. Paid |
| `caribbeanjobs` | `caribbeanjobs` | yes | HTML and JSON-LD through `ingest/` | term or URL |
| `trulyremote` | `trulyremote` | yes, one global key | `llms-full.txt` roster plus `.md` job pages through `ingest/` | |
| `creative` | `creative` | no | six boards through `ingest/` | term and a board |
| `himalayas` | `himalayas` | no | JSON API through `ingest/` | term |
| `eluta` | `eluta` | no | RSS plus job pages through `ingest/`, heavily rate limited | term |
| `linkedin_extension`, `extension` | none | | jobs arrive by push from the Chrome extension | |

The `SearchMode` flags are documented on the dataclass. `config_error(search)` gives the human reason a search cannot run.

## Shared fetches across accounts

`targets.py` lets several accounts with identical searches or companies share one fetch. Read its module docstring for the key of each mode.

- A target is a group of searches or companies with the same key (`search_key`, `company_key`). Modes that read an account's own session or bill an account get a key with the search id, so they are never shared.
- `SharedFetch` holds one fetch. The first subscriber fetches through `shared.get(fn)`, or `shared.get_sync(fn)` from a worker thread. Later subscribers get a deep copy, so one account's ingest cannot change what the next account sees.
- `SharedFetch.params` holds the largest `fetch_params` among subscribers (for example `results_wanted`). Each account trims its own copy.
- `SharedFetch.memo` caches raw follow-up pages that are the same for everyone (detail pages, the `<source>_halt` throttle flag).
- `shared_fetch_for` keeps fetches for `REUSE_SECONDS` (10 minutes), so another run in that window reuses the result.
- `split_search_targets` splits JobSpy targets whose `hours_old` or `results_wanted` are too far apart, so one account's 500 rows over 30 days never inflates another's 50 rows over 1 day.
- A target is due when any subscriber is due under its own interval (`search_target_due`, `company_target_due`).

The rule: nothing account-specific goes into the shared part. Filters, dedup and saving happen per account, after the fetch.

## Sources

Every search source exposes `async run(search, ...) -> dict` returning at least `jobs_found`, `new_jobs`, `error` and `duration`, and usually `source_breakdown` (one entry per board). Each also exposes `async preview(search, db)` for the Test button, which reports what every filter layer would do and saves nothing. `test_search_modes.py` checks both exist for every runnable mode. The keyword Test runs inline in the request. The others run in the background and are polled.

Sources come in two kinds:

- **On the ingest pipeline:** jobspy, creative, himalayas, eluta, freework, freehire, trulyremote, caribbeanjobs, apify, jobright and levelsfyi. They only describe their boards (how to list, how to read a job page, their own rules) and hand them to `ingest/`, which filters, dedups, saves and builds the Test report. See "The ingest pipeline" below.
- **Hand-written:** the others carry their own run and preview loops.

A source on the pipeline is a package. `parse.py` turns the board's payloads into rows and holds no I/O, so it is the most tested part. `fetch.py` does the network reads. `__init__.py` declares the `Board` and the two entry points. creative reads six boards, so it has one module per board (`behance.py`, `hollylist.py`...) instead, with their shared helpers in `common.py` and `jsonld.py`.

| Module | Notes |
|---|---|
| `jobspy/` | Pipeline. Each board of the search is a `Board` whose listing is one `scrape_jobs` call for that board alone, in a worker thread (`fetch.listing_for`). A board that failed with no rows fails with the text `errors.py` gives it (known block messages for ZipRecruiter and Google). Jobs are stored as `jobspy_<board>` (`job_source`) and title-rejected rows as `ignored` (`keep_rejected`). LinkedIn rows have no description, so the LinkedIn board reads LinkedIn's public job page for new ones, one at a time, and stops after misses in a row (`detail_misses`). Test skips that read (`preview_details`). A shared fetch's subscribers cut its rows to their own Hours old by day, as JobSpy dates are. |
| `levelsfyi/` | Pipeline. Playwright, because the site's API responses are encrypted. The listing reads the search URL's pages, then every listed job's page in the same browser, and retries on zero results. Its size is the search's Max pages (`own_size`). `url` is the employer's application link, and a job stored under its levels.fyi page is still known (`alt_url`). The company's own title rules are a board check. Job data comes from `web/levels_jobs`. |
| `linkedin/` | Everything that reads LinkedIn with an account's own session. `personal.py` is the LinkedIn Personal mode: the account's recommended and top-applicant collections (`collections.py`), then each kept job's employer link (`apply_urls.py`), with human-like delays, session-expiry and rate-limit errors. `extension.py` has no `run()`: `enrich(ids)` reads LinkedIn's Voyager API from a logged-in Playwright page, with progress kept in memory per account for `GET /api/jobs/linkedin-import/progress`. `session.py` signs the main or mock account in through Playwright, relays LinkedIn's emailed PIN and saves the cookie jar the others read (also the CLI `python -m backend.refresh_linkedin_session`). `lookup.py` finds the employer link of LinkedIn listings through the mock account's session, never the user's own, after every scrape. `browser.py` holds the cookies, the browser and sign-in they share. |
| `jobright/` | Pipeline. Logs in with the account's credentials. A search term reads the search page's first 20 jobs, otherwise the recommendations come in pages of 20 with a 7 s delay. Its job-page step replaces Jobright's AI summary with the employer's own text when it can. `url` is the employer link, and a job stored under its Jobright page is still known (`alt_url`). Jobright's match score and Require salary are board checks. |
| `freehire/` | Pipeline. Open API: descriptions and employer links come in the search response, so there is no job-page read. Posting age comes from the URL, so the board turns off Hours old. |
| `apify/` | Pipeline. Each preset in `presets.PRESETS` is a board whose listing runs its actor (`fetch.listing_for`), capped by `maxItems`, a USD charge cap and a 15 minute timeout. The actors apply Hours old themselves, so the boards turn the pipeline's age check off. |
| `caribbeanjobs/` | Pipeline. One search-page query per comma-separated keyword, merged. A Cloudflare challenge fails the listing with its own message and stops the job pages like a persistent 429. A salary that is not USD per year stays in the description. |
| `trulyremote/` | Pipeline. One roster (`llms-full.txt`, cached in-process for as long as Cache-Control allows) and one `.md` page per new job. `url` holds the employer link while the id hashes the board URL (`dedup_url`). |
| `creative/`, `himalayas/`, `eluta/` | Pipeline. Each board is a `Board`. creative picks its boards from `sources`. |
| `freework/` | Pipeline. Open API asked in French (it answers English with no results). The listing carries the full posting, so there is no job-page read. Job type picks the contracts, Remote asks for fully remote jobs, and Location is a city matched on the client (`local_city`). Euro salaries and daily rates stay in the description. |
| `company_pages/` | Company career pages. See the next section. |

## Company career pages and ATS handlers

`sources/company_pages/` scrapes each company's `scrape_urls`. Each URL goes to the handler of the applicant tracking system it belongs to, or to the generic Playwright scraper. `fetch.py` reads the URLs, `company.py` ingests one company, `batch.py` runs the scheduled pass over every due company and `dry_run.py` is the Test button. `ats/` stays outside the package, because the reader view, the still-open checks and the API routes use the handlers too.

Handler contract (`ats/<name>.py`):

- `is_<name>(url) -> bool`, matched on the hostname.
- `async scrape(url, debug=False)` returns job dicts with `title` and `url`, and optionally `location`, `locations`, `arrangement` and `description`. With `debug=True` it returns `(jobs, rejected)`. Playwright handlers also take `browser` and `max_pages`.
- Rows are checked with `ingest/filters._validate_job`. A board that answers 404 or 410 raises `BoardNotFoundError` through `ats/errors.raise_if_board_gone`, so a closed company shows as an error rather than an empty board.

| Handler | Technique |
|---|---|
| `greenhouse`, `lever`, `ashby`, `rippling`, `smartrecruiters`, `workday`, `oracle_hcm` | Public JSON APIs. Filters from the URL are applied client-side where the API ignores them. Workday splits a search that hits its result ceiling by facet. |
| `phenom` | POST to a per-company endpoint, stored as `POST\|{api_url}\|{json}` |
| `talentbrew` | AJAX endpoint of legacy TalentBrew pages |
| `amazon`, `uber` | The JSON endpoints their own search pages render from |
| `meta`, `google` | Playwright DOM scraping with pagination |
| `generic` | Playwright fallback: link heuristics, pagination, the company's `wait_for_selector` |

`ats/registry.py` holds the one ordered list of handlers (`HANDLERS`). `detect(url)` picks the handler, `scrape_type(url)` gives its label for the dashboard chip, target keys and telemetry, and `needs_browser(urls)` decides whether Chromium is launched at all, so a company that only uses API handlers never starts a browser. The order matters: checks that can match any host (Phenom's `POST|` spec, TalentBrew's AJAX path, Oracle's `/sites/` path) come first. `detectAts` in `frontend/src/screens/Companies.jsx` mirrors the list for the live chip.

`company_pages.fetch._dispatch_ats` calls the registry's handler or the generic reader. `_fetch_postings` is the fetch half that a shared company target runs once. Max pages reaches the Playwright handlers on runs and on Test alike.

`ats/_descriptions.py` fetches a job's description after the listing. `_fetch_job_description` tries the ATS's own detail API first (`_fetch_description_ats`), then falls back to the page HTML through the SSRF guard, rejecting bot walls and script blobs.

## The ingest pipeline

`ingest/` is the one pipeline the boards of the sources above go through. A source declares a `Board` per board it reads (`ingest/source.py`) and calls `pipeline.run(search, boards, shared=shared)` and `preview.preview(search, db, boards)`.

| Module | Holds |
|---|---|
| `source.py` | `Board`, the row helpers (`make_row`, `external_id`, `too_old`, `annual_usd`...), `BoardError`, `DetailHalt`, `PageGone` |
| `details.py` | Listing every board, the per-run detail budget, and the detail runner: concurrency, delay, halt and the shared-fetch page memo |
| `reject.py` | `_rejection`: title, company include and exclude, Remote, the board's city and own `check`, Hours old |
| `filters.py` | The title and company filters every source and company page uses, the include expression parser, `_validate_job` |
| `dedup.py` | URL normalisation, `external_id`, `content_hash`, `mark_ignored` |
| `analysis.py` | `prefetch_h1b` and `analyze_inline`: H-1B, location, salary and arrangement on a new job |
| `salary.py` | `amount_range` and `dollar_range`, the salary figures in a board's salary text |
| `store.py` | The savepoint insert |
| `pipeline.py` | `run` |
| `preview.py` | `preview`, the Test report |
| `http.py` | `http_client` and `get_with_retry`, a GET that waits out a 429 |

A `Board` needs a label and `listing(client, search, limit)`. Everything else is optional and documented on the dataclass:

- `detail(client, row)` reads a job page into the row. Set `detail_concurrency` and `detail_delay` for politeness, `max_details` to cap pages per run, and `detail_required` when a row must never be stored with only its listing's text.
- A detail query raises `DetailHalt` when the board asks to be left alone (the board's other pages wait for the next run, for every subscriber), and `PageGone` for a closed posting (the row waits, quietly). Any other exception defers the row too.
- `check(row, search)` adds a board-only rule. `local_city` drops rows outside the search's city. `age_filter=False` turns off Hours old for a board whose editor has none.
- `cap_new` is for a board that lists its whole roster: `results_wanted` caps the new jobs read, not the listing.
- `own_size` is for a board whose listing is sized by its own settings (levels.fyi's Max pages): `results_wanted` caps nothing, even under a shared fetch.
- `after_analysis(job, row)` has the last word before the insert.
- A row's `dedup_url` keeps the job's id when `url` is swapped for the employer's link after the page is read.
- A row's `alt_url` names a second URL the job may already be stored under. The row counts as known when either id is stored.

What `pipeline.run` does, in order:

1. List every board, through `shared.get` when there is a shared fetch (at the largest `results_wanted` of the subscribers, then trimmed per search).
2. Filter each row (`reject._rejection`) and skip known ids (`external_id`, `get_existing_external_ids`).
3. Read the job pages of the new rows that passed, within each board's budget. Under a shared fetch the pages and a throttle stop are kept in `shared.memo` as `<board>_details` and `<board>_halt`, so no page is read twice.
4. Filter again with what the page said. A row dropped here is stored through `mark_ignored`, so its page is never read again.
5. `prefetch_h1b`, then `resolve_short_links` on the employer links.
6. Build each `Job`, run `analyze_inline` and `after_analysis`, and store a body-excluded job as ignored.
7. Insert in a savepoint (`store._store`) and count with `counts_as_new`, so a copy of a known posting is not "+1 new".
8. Stamp `last_run_at`, commit, `log_activity`, and return the result with its `source_breakdown` (`seen`, `new`, `filtered`, `deferred`, `error` per board).

The hand-written sources and `company_pages.scrape_single_career_page` follow the same order with the same helpers (company pages insert through `store._store` too): the filters in `ingest/filters.py`, `make_external_id` and `make_content_hash` in `ingest/dedup.py`, and `prefetch_h1b` before the first `db.add`.

After the source returns, the orchestrator writes the `ScrapeLog` row. When the search has auto-scoring on and found new jobs, it runs `analyzer.cv_scorer.analyze_unscored_jobs`, which also sends the Telegram alert for jobs above the fit threshold.

## One job per posting

One posting reaches the app through many links: the company's board, LinkedIn, Jobright, levels.fyi, a tracking redirect. These modules join them.

- `postings/postings.py`: `posting_key(url)` reads the posting's identity out of a link (`greenhouse:8686811002`) through a chain of per-system readers. `READER_VERSION` must be bumped when a reader changes what key a link gets. `seed.migrate_posting_keys` then re-keys stored jobs on the next boot.
- `postings/posting_links.py`: a SQLAlchemy `before_flush` listener (`install_posting_links`, called from `models/db.py`) that gives every new job a `posting_key`, `apply_url` and `link_kind`, then links it to the posting it repeats. It applies three rules: same key, same role proven from the text within 60 days, or a board-only copy that a newly arrived employer posting supersedes. Copies get `duplicate_of` and `copy_kind`.
- `postings/same_role.py`: decides whether two texts with one company and title are one role. Near enough is not enough: the texts must match apart from places, codes and pay, and a company template proves nothing.
- `ingest/dedup.py`: URL normalisation (tracking parameters come from settings) and the `external_id` and `content_hash` hashes.
- `postings/link_kinds.py`: `direct`, `board` or `easy_apply` for every job. A new board's host goes in `BOARD_HOSTS`.

## Posting status and safety

- `web/still_open.py`: checks on demand whether a posting is still open (when a job is opened, or a résumé is made for it), cached for a day. A bot wall or an error gives `unknown`, never closed.
- `postings/missing_postings.py`: marks a company's posting closed when it is missing from two full scrapes in a row. Only handlers that return the whole board count (`_full_board`).
- `web/url_safety.py`: SSRF guard. `safe_get` resolves the host once and connects to the checked IP, so DNS rebinding cannot reach internal addresses. Use it for any URL a user can supply.
- `web/bot_wall.py`: recognises Cloudflare and login interstitials, so they are never stored as job text.

## Other shared modules

| Module | Responsibility |
|---|---|
| `web/browser.py` | Playwright lifecycle (`_get_browser`, `_new_page`, `_close_page`) and stealth settings |
| `web/urls.py` | Strict hostname matching (`host_matches`), path matching, apply-link cleanup |
| `web/html_text.py` | HTML descriptions to plain text |
| `web/page_cache.py` | Fetches a job's posting page (HTTP, then Playwright for thin pages) and stores it as clean HTML and text for the reader view, scoring and tailoring. Refuses unsafe URLs and bot walls |
| `ats/errors.py` | `BoardNotFoundError` and `raise_if_board_gone` |
| `web/employer_text.py` | Replaces a board's summary with the employer's own description |
| `web/levels_jobs.py` | Reads a levels.fyi job from its page's `__NEXT_DATA__` |

## Extending

Follow the recipes in `CONTRIBUTING.md`: "Add a job-board source" and "Add an ATS handler". A new ATS handler is registered once, in `ats/registry.HANDLERS`. `test_ats_registry.py` fails when an `ats/<name>.py` with an `is_<name>` check is missing from it.

## Tests

117 files in `backend/tests/` import this package. Their names follow the area:

- Core: `test_orchestrator`, `test_search_modes`, `test_mt_shared_scrape`, `test_shared_fetch_reuse`.
- Ingest pipeline: `test_ingest_pipeline` (the board options), plus the run and Test tests of each pipeline source.
- Sources: `test_sources_*` and `test_<source>_*`.
- Handlers: `test_ats_*`.
- `postings/` and `web/`: `test_postings`, `test_posting_links`, `test_same_role`, `test_shared_*`, `test_url_safety` and similar.

```bash
docker compose exec -T backend sh -c "cd /app && python -m pytest backend/tests -q -p no:cacheprovider -m 'not live'"
docker compose exec -T backend sh -c "cd /app && python -m pytest backend/tests/test_ats_lever.py -q -p no:cacheprovider -m 'not live'"
```

Use the `test_db` or `api_client` fixture in any test that touches the database. Without it the session points at the live Postgres.

## Known issues

These are places where scraping logic lives outside this package, or where the package depends on layers above it.

- **Company filters outside `ingest/filters.py`.** `company_pages` applies its per-company layers inline, and its preview repeats them to report a reason per row.
- **Posting-URL parsing in a route.** `api/routes_applications.extract_posting` and its helpers (`_company_from_url`, `_known_posting`) read a posting's title and company from its URL inside the API layer.
- **LinkedIn cookie paths.** The per-account jar and PIN file paths (`linkedin_*_cookies`, `linkedin_pin_file`) live in `accounts/credentials.py` with the other per-account credential paths.
- **Smaller items.** `backend/countries.py` is the Indeed and JobSpy country vocabulary. `main.trigger_backfill_descriptions` loops over the private `_fetch_job_description`. Scrape summaries and health rules are in `scheduler.py` (`_format_scrape_summary`, `check_scrape_health`). `models/db.get_existing_external_ids` is only used by sources. `targets.now_utc` has no callers.
- **Scoring from inside the scraper.** `orchestrator`, `company_pages` and `linkedin.extension` call `analyzer.cv_scorer.analyze_unscored_jobs` themselves rather than leaving it to the caller.
