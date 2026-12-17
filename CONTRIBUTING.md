# Contributing

PRs welcome. No formal process: open a PR, we iterate.

## Setup

```bash
git clone https://github.com/vesaias/JobNavigator.git
cd JobNavigator
cp .env.example .env
docker compose up --build -d          # dashboard at http://localhost, blank key on first run
```

- Backend: volume-mounted, no hot reload. `docker compose restart backend` after a `.py` change.
- Frontend: built into its image. `docker compose up -d --build --no-deps frontend` after a change.
- Node is only needed inside Docker.

## Tests

```bash
docker compose exec -T backend sh -c "cd /app && python -m pytest backend/tests -q -p no:cacheprovider -m 'not live'"
bash tests/tools/fe-test.sh           # frontend Vitest (node:24-alpine one-off)
bash tests/e2e/run.sh [case-filter]   # Playwright e2e, see tests/e2e/README.md
```

Add tests with the change. Backend tests run with `MT_STRICT=1`: a query with no account context raises.

## Rules

**Accounts (multi-tenancy)**
- Owned models carry `account_id`; ordinary ORM queries are filtered and new rows stamped automatically.
- Raw SQL, `text()` and `Session.get` bypass that. Load by id with `get_owned_or_404(db, Model, id)` (`backend/accounts/owned.py`), and `owned_id_or_404` for ids in request bodies.
- Read settings with `get_setting(db, key, default)` (`backend/accounts/settings.py`), never `Setting.key == ...`. A new key gets a default in `DEFAULT_SETTINGS` (`backend/seed.py`) and a section in `_SECTIONS` (`backend/accounts/settings.py`); an unlisted key is owner-only.
- `backend/tests/test_mt_leaks.py` calls every route as one account with another account's ids. A route that is install-wide on purpose goes in `backend/tests/mt_leak_allowlist.py` with a reason.

**Frontend**
- Build screens from the primitives in `frontend/src/ui.jsx` and the tokens in `frontend/src/theme.css` ([DESIGN-SYSTEM.md](frontend/src/DESIGN-SYSTEM.md)).
- No raw colour, font, radius or shadow outside those two files: `py tests/tools/stylelint.py` must report 0.
- Feedback through `useToasts`; destructive actions through `ConfirmDialog`.

**Commits and PRs**
- Plain, descriptive commit messages; one topic per PR.
- Say what changed and how you tested it; add a screenshot for UI changes.
- Update `CHANGELOG.md` under `[Unreleased]` for anything a user would notice.

## Write translatable text

Dashboard text uses [Lingui](https://lingui.dev). English in the source is the message, so there are no keys to name.

- Use `<Trans>Save</Trans>` in JSX and `` t`Save` `` everywhere else. Import them from `@lingui/react/macro` and `@lingui/core/macro`.
- Use `plural(n, { one: '# job', other: '# jobs' })`, never an `n === 1 ?` ternary. Write whole sentences, because word order differs between languages.
- Never wrap identifiers: option values, statuses, API values, CSS or URLs. English hides this mistake, because `` t`saved` `` is still `saved` until the French catalog changes it.
- Never compare translated text in logic. Compare the id.
- A variable named `t` hides the macro. Rename it.
- Give the same English a `context` when it needs two translations: `t({ message: 'Job', context: 'background task' })`.
- For a backend message users can reach, add it to `frontend/src/serverText.js`.
- Dates and numbers take `intlLocale()` from `frontend/src/i18n.js`.

After changing text, run this and translate the new entries in `frontend/src/locales/fr.po`, using `GLOSSARY.md` in that folder. CI fails if the catalogs are stale or a translation is missing.

```bash
cd frontend && npm run i18n:extract && npm run i18n:check
```

## Add a language

1. Add the code to `locales` in `frontend/lingui.config.js` and to `LANGUAGES` in `frontend/src/i18n.js`.
2. Run `npm run i18n:extract`, then translate `frontend/src/locales/<code>.po` and add its terms to `GLOSSARY.md`.

## Add a job-board source

A new source is a package that describes its board and hands it to the ingest pipeline (`backend/scraper/ingest/`), which filters, dedups, saves and builds the Test report for it. `backend/scraper/README.md` ("The ingest pipeline") lists what the pipeline does and every `Board` option.

Copy the closest source and its tests:

- `backend/scraper/sources/freehire/` and `backend/tests/test_freehire_*.py`: an API whose search response carries everything, shared between accounts.
- `backend/scraper/sources/trulyremote/` and `backend/tests/test_trulyremote_*.py`: a listing plus one job page per new job, a shared fetch, a throttle stop and a cached roster.

1. `backend/scraper/sources/<name>/`:
   - `parse.py`: the board's payloads to rows with `make_row` (`ingest/source.py`). No I/O, so most tests go here. A row names the employer's link in `apply_url` when the posting has one, or sets `easy_apply` when you apply on the board itself. Read salary figures with `amount_range` or `dollar_range` (`ingest/salary.py`).
   - `fetch.py`: `async def listing(client, search, limit) -> list` and, if the board needs one, `async def read_page(client, row)`, which fills the row from its job page. Read through the `client` the pipeline hands you, and `get_with_retry` (`ingest/http.py`) for a board that answers 429. Raise `BoardError` for a failure the run history shows as is, `DetailHalt` when the board asks you to stop, and `PageGone` for a closed posting.
   - `__init__.py`: `BOARDS = {"<name>": Board(...)}` with the options the board needs, then `run` and `preview`:

     ```python
     async def run(search, shared=None) -> dict:
         return await pipeline.run(search, BOARDS, shared=shared)


     async def preview(search, db) -> dict:
         return await ingest_preview.preview(search, db, BOARDS)
     ```

   Under a shared fetch the listing runs once for every subscribing account, so `listing` may read only what the search's target key holds (term, place, boards), never an account's filters. The pipeline keeps everything after it per account.
2. Turn off what the board's editor does not offer. A board with no Hours old field sets `age_filter=False`, or the hidden default of 24 h filters its jobs.
3. Register the mode: one `SearchMode(...)` entry in `backend/scraper/search_modes.py` (label, `module`, and the flags: `shareable` to share fetches across accounts, `background_test` for a slow Test, `needs_query` / `needs_url`, `boards`, `paid`, `fetch_params`). The run dispatch, the API's mode and source checks, the Test path and shared fetches all read it. A shareable mode also needs its target key in `targets.search_key`.
4. Frontend: the matching entry in `frontend/src/searchModes.js` (label, badge, `cls`, `needsQuery`, default sources; a test fails when the two tables differ), the editor fields in `frontend/src/screens/Searches.jsx`, a badge colour pair for its `cls` in `theme.css` (light and dark), and source labels in `JobFeed.jsx` and `Applications.jsx`.
5. Add the board's host to `BOARD_HOSTS` in `backend/scraper/postings/link_kinds.py`.
6. If its links name a posting on a job system, teach `backend/scraper/postings/postings.py` to read the posting key (and bump `READER_VERSION`), so its jobs join the same posting from other sources.

## Add an ATS handler

Copy `backend/scraper/ats/lever.py` (pure HTTP) or `meta.py` (Playwright) and `backend/tests/test_ats_lever.py`.

1. `backend/scraper/ats/<name>.py`: `def is_<name>(url) -> bool` and `async def scrape(url, debug=False)` returning job dicts with `title` and `url` (optional `location`, `locations`, `arrangement`); with `debug=True` return `(jobs, rejected)`. Check rows with `_validate_job` (`ingest/filters.py`).
2. Register it in `HANDLERS` in `backend/scraper/ats/registry.py`: its module, its chip label, and `browser=True` if it drives Playwright. Mind the order: a check that can match any host goes before the hostname checks. The run, the Test scrape, target keys and labels all read this list, and `test_ats_registry.py` fails when a handler module is missing from it.
3. Mirror the check in `detectAts` in `frontend/src/screens/companies/ats.js`.
4. Optional: a description fetcher in `backend/scraper/ats/_descriptions.py`, and `ATS_SLUGS` in `frontend/src/screens/companies/ats.js` for the chip.
5. Read its job links in `backend/scraper/postings/postings.py` (a posting key, then bump `READER_VERSION`). If the API returns the whole board in one go, add it to `_full_board` in `backend/scraper/postings/missing_postings.py`, so postings that leave the board are marked closed.

## Add a résumé or cover-letter template

1. Copy a folder in `backend/resume_templates/` or `backend/cover_letter_templates/` (e.g. `inter/`). The folder name (`[a-z0-9_]+`) is the template id; folders are discovered on every request.
2. Files: `template.html.j2` (required), `meta.json` (`{"name", "description"}`), optional `fonts/*.ttf` (passed to the template as `fonts`, data URIs). Prefer Google Fonts `@import`; the PDF renderer blocks every other host and runs without JavaScript.
3. Keep the print layout the tests check: `@page` margin equal to the `.page` padding, and `.page { width: auto; padding: 0; margin: 0; }` inside `@media print` (the résumé footer is drawn in the `@page` bottom margin).
4. Variables: résumés get `header`, `summary`, `experience`, `skills`, `education`, `projects`, `publications`, `page_format`, `fonts`; cover letters get `header`, `recipient`, `date`, `greeting`, `body_paragraphs`, `closing`, `signature`, `page_format`, `fonts`.

The `garamond/` templates are git-ignored (licensed fonts) and exist only on the maintainer's machine; `garamond_alt/` is the public equivalent.
