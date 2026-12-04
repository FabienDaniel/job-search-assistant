"""The LinkedIn browser of an account: its session cookies, the stealth Playwright browser,
sign-in, and LinkedIn's rate-limit page. LinkedIn Personal, the extension import and the
lookup of employer links all read LinkedIn through it."""

import asyncio
import json
import logging
import os
import random

logger = logging.getLogger("jobnavigator.linkedin")


def cookie_path() -> str:
    """The current account's LinkedIn Personal cookie jar (MT-16): the owner keeps
    /tmp/linkedin_cookies.json, a member's is under ~/.linkedin_api/accounts/<id>/."""
    from backend.accounts.credentials import linkedin_personal_cookies

    return linkedin_personal_cookies()


NOT_SET_UP = (
    "LinkedIn is not set up for this account: add your LinkedIn email and "
    "password in Settings › LinkedIn"
)


def _check_set_up(email: str, password: str) -> None:
    """Fail before opening a browser when the account has neither a saved session nor
    credentials (T7-11: a member's copied LinkedIn Personal search on its own, empty
    LinkedIn section fails clearly; it never borrows the owner's credentials)."""
    if email and password:
        return
    import os

    if not os.path.exists(cookie_path()):
        raise RuntimeError(NOT_SET_UP)


# Delay ranges (seconds) — tuned to avoid 429s
DELAY_BETWEEN_CARDS = (1.5, 3.0)  # after clicking each card
DELAY_BEFORE_CLICK = (0.3, 0.7)  # before clicking a card
DELAY_PAGE_LOAD = (3.0, 5.0)  # after navigating to a new page
DELAY_BETWEEN_PAGES = (2.0, 4.0)  # between pagination pages
DELAY_BETWEEN_COLLECTIONS = (5.0, 8.0)  # between collections
DELAY_ENRICHMENT = (5.0, 8.0)  # between enrichment page visits
DELAY_SCROLL = (1.0, 2.0)  # between scroll iterations


async def _check_rate_limit(page) -> bool:
    """Check if LinkedIn is showing a 429 rate limit page. Returns True if rate-limited."""
    try:
        # LinkedIn 429 shows a specific error page or redirect
        url = page.url
        if "/429" in url or "too-many-requests" in url.lower():
            return True
        # Check page content for rate limit indicators
        title = await page.title()
        if title and ("429" in title or "too many" in title.lower()):
            return True
        # Check for the rate limit message in body
        body = await page.evaluate(
            "() => document.body?.innerText?.substring(0, 500) || ''"
        )
        if body and (
            "429" in body
            or "too many requests" in body.lower()
            or "rate limit" in body.lower()
        ):
            return True
    except Exception:
        pass
    return False


class LinkedInRateLimitError(RuntimeError):
    """Raised when LinkedIn returns 429 and retries are exhausted."""

    pass


class LinkedInSessionExpiredError(RuntimeError):
    """Raised when a collection lands on the login wall: every later collection would too."""

    pass


async def _handle_rate_limit(page, context_msg: str = "") -> bool:
    """If rate-limited, wait progressively and return True. Returns False if not rate-limited."""
    if not await _check_rate_limit(page):
        return False
    wait_time = random.uniform(60, 120)
    logger.warning(
        f"LinkedIn 429 rate limit detected{' — ' + context_msg if context_msg else ''}. "
        f"Waiting {wait_time:.0f}s before retry..."
    )
    await asyncio.sleep(wait_time)
    return True


async def _get_linkedin_browser():
    """Launch Playwright Chromium with stealth settings + cookie persistence."""
    from playwright.async_api import async_playwright

    from backend.scraper._shared.browser import _STEALTH_ARGS, _USER_AGENT

    pw = await async_playwright().start()
    browser = await pw.chromium.launch(
        headless=True,
        args=_STEALTH_ARGS,
    )
    context = await browser.new_context(
        user_agent=_USER_AGENT,
        viewport={"width": 1280, "height": 900},
    )
    await context.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )

    path = cookie_path()
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                cookies = json.load(f)
            if cookies:
                await context.add_cookies(cookies)
                logger.info("Loaded LinkedIn cookies from cache")
        except Exception as e:
            logger.warning(f"Failed to load LinkedIn cookies: {e}")

    page = await context.new_page()
    return pw, browser, context, page


# The feed is server-driven: LinkedIn renames its nav and avatar markup often, so
# a DOM probe reports "logged out" for a live session. Ask the API instead —
# voyager /me answers 200 only for a signed-in member (it can also 401 a live
# session outright, which is why _is_logged_in below does not depend on it alone).
_VOYAGER_ME_JS = """
async () => {
  const csrf = (document.cookie.match(/JSESSIONID="?([^;"]+)/) || [])[1] || '';
  try {
    const r = await fetch('https://www.linkedin.com/voyager/api/me',
                          {credentials: 'include', headers: {'csrf-token': csrf}});
    return r.status;
  } catch (e) {
    return 0;
  }
}
"""


async def _voyager_me_status(page) -> int:
    """Return the status of voyager /me for the page session. 0 means the call failed."""
    try:
        return await page.evaluate(_VOYAGER_ME_JS)
    except Exception:
        return 0


# A URL that only a signed-out visitor lands on. An anonymous /feed redirects here, so the URL
# check alone catches the common case; `li_at` (below) covers the public surfaces it does not.
_SIGNED_OUT_URLS = ("/login", "/checkpoint", "/authwall", "/signup")
# Surfaces only a session reaches, so with the cookie they count as signed in. /jobs is not one:
# LinkedIn serves public job pages there to anyone, so a revoked `li_at` still in the jar would
# pass, and every run would scrape empty collections instead of logging in again.
_SIGNED_IN_SURFACES = ("/feed", "/mynetwork")


async def _has_auth_cookie(context) -> bool:
    """`li_at` is LinkedIn's authentication cookie; without it the session is anonymous."""
    try:
        return any(
            c.get("name") == "li_at" and c.get("value") for c in await context.cookies()
        )
    except Exception:
        return False


async def _is_logged_in(page, context=None) -> bool:
    """Check if the current page holds a live LinkedIn session.

    /me is definitive when it answers 200, but it can 401/403 on a live session (a cold page,
    app-level blocks), and a false negative used to send every run into a credential login that
    an already-authenticated browser redirects straight back to the feed — the fill then times
    out on a username field that never renders. So when /me refuses, a signed-in surface
    (/feed, /mynetwork) reached with the `li_at` cookie still counts as logged in."""
    try:
        url = page.url or ""
    except Exception:
        return False
    if any(part in url for part in _SIGNED_OUT_URLS):
        return False
    if await _voyager_me_status(page) == 200:
        return True
    if context is not None and await _has_auth_cookie(context):
        return any(surface in url for surface in _SIGNED_IN_SURFACES)
    return False


# The login page renders no <form>, gives each input a generated id ("«r0»"),
# localizes the submit button and keeps a second, hidden copy of every field.
# Only the autocomplete attributes are stable, so select on them and press Enter.
_LOGIN_EMAIL = 'input[autocomplete="username"]:visible'
_LOGIN_PASSWORD = 'input[autocomplete="current-password"]:visible'


async def _fill_login_form(page, email: str, password: str, timeout: int = 30000):
    """Fill the credentials on an open LinkedIn login page and submit them. `_login` passes a
    short wait so a page redirecting to the feed doesn't stall; the manual session refresh keeps
    the full wait for a slow login page."""
    await page.locator(_LOGIN_EMAIL).first.fill(email, timeout=timeout)
    await asyncio.sleep(random.uniform(0.5, 1.0))
    pwd = page.locator(_LOGIN_PASSWORD).first
    await pwd.fill(password, timeout=timeout)
    await asyncio.sleep(random.uniform(0.5, 1.0))
    await pwd.press("Enter")


async def _save_session(context, message: str) -> None:
    """A live session found without filling the form: log why, then persist the cookies."""
    logger.info(message)
    await _save_cookies(context)


async def _login(page, context, email: str, password: str):
    """Log in to LinkedIn with credentials. Raises on CAPTCHA/challenge."""
    logger.info("Logging in to LinkedIn...")
    await page.goto(
        "https://www.linkedin.com/login", wait_until="domcontentloaded", timeout=30000
    )
    await asyncio.sleep(random.uniform(1.5, 3.0))

    # An authenticated session redirects /login to the feed, so the username field never
    # renders; filling it would time out. Treat that redirect as the login.
    if await _is_logged_in(page, context):
        await _save_session(
            context, "LinkedIn already signed in — /login redirected to the feed"
        )
        return

    try:
        await _fill_login_form(page, email, password, timeout=10000)
    except Exception:
        # Waiting for the username field can time out because the browser is being redirected to
        # the feed (already signed in), so the form never renders. Landing on a signed-in page is
        # a login, not a failure.
        if await _is_logged_in(page, context):
            await _save_session(
                context,
                "LinkedIn already signed in — the login page redirected to the feed",
            )
            return
        raise

    try:
        await page.wait_for_url(
            lambda url: "/feed" in url or "/jobs" in url or "/mynetwork" in url,
            timeout=30000,
        )
    except Exception:
        # Check for security challenge / CAPTCHA
        current_url = page.url
        if "/checkpoint" in current_url or "/challenge" in current_url:
            raise RuntimeError(
                "LinkedIn security challenge detected (CAPTCHA or verification). "
                "Log in manually in a browser first to clear the challenge, then retry."
            )
        if "/login" in current_url:
            raise RuntimeError(
                "LinkedIn login failed — still on login page. Check credentials."
            )
        # Might have landed on an unexpected page but still logged in
        if not await _is_logged_in(page, context):
            raise RuntimeError(
                f"LinkedIn login failed — landed on unexpected page: {current_url}"
            )

    await _save_cookies(context)
    logger.info("LinkedIn login successful, cookies saved")


async def _save_cookies(context):
    """Persist browser cookies to disk for session reuse."""
    try:
        cookies = await context.cookies()
        path = cookie_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(cookies, f)
    except Exception as e:
        logger.warning(f"Failed to save LinkedIn cookies: {e}")


async def _ensure_logged_in(page, context, email: str, password: str):
    """Navigate to LinkedIn and ensure we're logged in (cookie or credential login)."""
    # Try loading feed with existing cookies
    await page.goto(
        "https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=30000
    )
    await asyncio.sleep(random.uniform(2.0, 3.5))

    if await _is_logged_in(page, context):
        logger.info("LinkedIn session active via cookies")
        return

    # Cookies didn't work — do credential login
    if not email or not password:
        raise RuntimeError(
            "LinkedIn cookies expired and no credentials configured. "
            "Set linkedin_email and linkedin_password in Settings."
        )
    await _login(page, context, email, password)
