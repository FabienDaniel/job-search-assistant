"""What a JobSpy board's failure is called in the run history and on Test."""

import re

# A board that fails does not stop the others; jobspy (1.4+) names each failed board and its
# error in `jobs_df.attrs["errors"]`, keyed by the same site values we pass in `site_name`.


def _condense_error(msg: str) -> str:
    """ "ZipRecruiter response status code 403" -> "403"; anything else trimmed."""
    text = " ".join(str(msg).split())
    m = re.search(r"\b([45]\d\d)\b", text)
    if m:
        return m.group(1)
    return text[:120]


# Known blocks: the board refuses this scraper on every measured run, and no query
# change helps. Each signature maps to a stable text. Every other failure keeps
# its condensed text, so a failure nobody diagnosed stays visible as it is.
# The frontend flags the same two boards in frontend/src/sourceBlocks.js.
ZIP_RECRUITER_REDIRECTED = "the US site redirects this location to a regional ZipRecruiter site, which this scraper does not read: HTTP 307"
ZIP_RECRUITER_BLOCKED = (
    "the server refuses the requests that this scraper sends: HTTP 403"
)
# The capture sees the log line, not the page. A real page with zero jobs logs the
# same error, so the Google text names the likely cause, not a certain one.
GOOGLE_BLOCKED = "the server returned no job data, which is usually a JavaScript check page that this scraper cannot read"
_KNOWN_BLOCKS = {
    # jobspy/ziprecruiter/__init__.py logs only "response status code <n>" at ERROR,
    # without the body. From an EU address the US site answers 307 to its .de site.
    "zip_recruiter": [
        (re.compile(r"response status code 307\b", re.I), ZIP_RECRUITER_REDIRECTED),
        (re.compile(r"response status code 403\b", re.I), ZIP_RECRUITER_BLOCKED),
    ],
    # jobspy/google/__init__.py fails with this when page 1 has neither jobs nor a cursor
    # ("no job data returned" since 1.4, "returned no job data" before).
    "google": [
        (re.compile(r"returned no job data|no job data returned", re.I), GOOGLE_BLOCKED)
    ],
}


def _describe_error(key: str, msg: str) -> str:
    """The stable text for a known block signature of this board, else _condense_error(msg)."""
    for signature, text in _KNOWN_BLOCKS.get(key, ()):
        if signature.search(str(msg)):
            return text
    return _condense_error(msg)


def _board_errors(errors: dict, jobs_df, sources) -> dict:
    """The board errors to report for one scrape_jobs() call: only the boards this run asked for.

    A Google board that returned rows was not blocked, so a "no job data" error
    on it is dropped (cross-talk from another run, or a later page). A different
    Google failure keeps its text.
    """
    returned = set()
    if jobs_df is not None and not jobs_df.empty and "site" in jobs_df.columns:
        returned = {str(s).lower() for s in jobs_df["site"].unique()}
    return {
        k: v
        for k, v in (errors or {}).items()
        if k in sources
        and not (k == "google" and v == GOOGLE_BLOCKED and k in returned)
    }


def _errors_of(jobs_df) -> dict:
    """{board: text} for each board that failed in one scrape_jobs() call."""
    raw = (getattr(jobs_df, "attrs", None) or {}).get("errors") or {}
    return {
        str(site).lower(): _describe_error(str(site).lower(), msg)
        for site, msg in raw.items()
    }
