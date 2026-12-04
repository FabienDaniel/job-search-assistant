"""The Apify REST API: the stored key, actor runs with their caps, the plan probe, and each
board's listing for the pipeline."""

import logging
import time

import httpx

from backend.accounts.settings import get_setting
from backend.models.db import Search, SessionLocal

logger = logging.getLogger("jobnavigator.apify")
from backend.scraper.ingest.source import BoardError
from backend.scraper.sources.apify.presets import (
    _MAX_CHARGE_USD,
    MAX_RESULTS,
    PRESETS,
    charge_cap_usd,
)

API_BASE = "https://api.apify.com/v2"
TOKEN_SETTING = "apify_api_key"
_WAIT_STEP = 60  # the API holds one status request open for 60 s at most
_MAX_WAIT = 15 * 60  # a run still going after this is aborted, so it stops billing
_TERMINAL = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}


class ApifyError(BoardError):
    """A failure the run history shows as is. The text never carries the API key."""


# Apify's error.type when the account plan may not run Store actors (the $1 Creator plan).
PLAN_BLOCKS_STORE = "public-actor-disabled"
_PLAN_BLOCKS_STORE_TEXT = (
    "the Apify plan of this key cannot run Apify Store actors (the Creator plan blocks them); "
    "switch the account to the Free or a paid plan at https://console.apify.com/billing"
)


def _api_error(resp: httpx.Response) -> ApifyError:
    """One readable line per HTTP failure; Apify puts the reason in error.message and error.type."""
    try:
        err = resp.json().get("error") or {}
    except ValueError:
        err = {}
    if err.get("type") == PLAN_BLOCKS_STORE:
        return ApifyError(f"HTTP {resp.status_code}: {_PLAN_BLOCKS_STORE_TEXT}")
    message = err.get("message") or ""
    hint = {
        401: "the Apify API key is wrong or revoked",
        402: "the Apify account has no credit left",
        403: "the Apify API key cannot run this actor",
        404: "the actor or run does not exist",
    }.get(resp.status_code, "")
    if resp.status_code == 402 and message:
        # R30 S-17: a 402 is also a rented actor without a subscription, a monthly platform
        # limit or a charge cap below the actor's minimum; Apify's own message names which.
        hint = "Apify refused to charge for this run"
    text = "; ".join(t for t in (hint, message[:200]) if t)
    return ApifyError(f"HTTP {resp.status_code}" + (f": {text}" if text else ""))


async def _call(client: httpx.AsyncClient, method: str, path: str, **kw) -> dict:
    resp = await client.request(method, f"{API_BASE}{path}", **kw)
    if resp.status_code >= 400:
        raise _api_error(resp)
    return resp.json()


async def _run_actor(
    client: httpx.AsyncClient,
    actor: str,
    body: dict,
    limit: int,
    max_charge_usd: float = _MAX_CHARGE_USD,
) -> list:
    """Start the actor, wait for it, return its dataset items (at most `limit`)."""
    # maxItems caps what a pay-per-result actor may charge for, whatever its input says;
    # maxTotalChargeUsd caps the money whatever the actor bills for; timeout makes the
    # platform end the run at our own deadline even if this process dies mid-poll.
    run = (
        await _call(
            client,
            "POST",
            f"/acts/{actor.replace('/', '~')}/runs",
            params={
                "maxItems": limit,
                "maxTotalChargeUsd": max_charge_usd,
                "timeout": _MAX_WAIT,
            },
            json=body,
        )
    )["data"]
    deadline = time.monotonic() + _MAX_WAIT
    while run.get("status") not in _TERMINAL:
        if time.monotonic() > deadline:
            try:
                await _call(client, "POST", f"/actor-runs/{run['id']}/abort")
            except (ApifyError, httpx.HTTPError) as e:
                logger.warning(f"Apify abort of run {run['id']} failed: {e}")
            raise ApifyError(
                f"run {run['id']} took longer than {_MAX_WAIT // 60} min and was aborted"
            )
        run = (
            await _call(
                client,
                "GET",
                f"/actor-runs/{run['id']}",
                params={"waitForFinish": _WAIT_STEP},
            )
        )["data"]
    if run["status"] != "SUCCEEDED":
        detail = run.get("statusMessage") or ""
        raise ApifyError(
            f"run {run['id']} {run['status']}" + (f": {detail[:200]}" if detail else "")
        )
    resp = await client.get(
        f"{API_BASE}/datasets/{run['defaultDatasetId']}/items",
        params={"clean": "true", "format": "json", "limit": limit},
    )
    if resp.status_code >= 400:
        raise _api_error(resp)
    items = resp.json()
    return items if isinstance(items, list) else []


def _token() -> str:
    db = SessionLocal()
    try:
        token = (get_setting(db, TOKEN_SETTING) or "").strip()
    finally:
        db.close()
    if not token:
        raise ApifyError("the Apify API key is not set (Settings → Apify)")
    return token


def _client(token: str, read_timeout: float) -> httpx.AsyncClient:
    # The key goes in a header, never in the URL, so httpx errors and logs cannot show it.
    return httpx.AsyncClient(
        timeout=httpx.Timeout(30, read=read_timeout),
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "JobNavigator/1.0 (+apify source)",
        },
    )


# Caps on the plan probe, in case the platform starts a run for input that breaks the schema.
_PROBE_LIMITS = {"timeout": 1, "memory": 128, "maxTotalChargeUsd": 0.001}


async def account_name() -> str:
    """The Apify username of the stored key, once the key and its plan both work.

    GET /users/me proves the key. It cannot prove the plan: a Creator-plan key
    passes it and then has every board refused. So the first board's actor is
    started with an input that is not an object. A plan without Store access
    answers 403 PLAN_BLOCKS_STORE, any other plan 400 invalid-input; neither
    creates a run. Should a run start anyway, _PROBE_LIMITS bound it and it is
    aborted at once.
    """
    actor = next(iter(PRESETS.values())).actor.replace("/", "~")
    async with _client(_token(), 30) as client:
        data = (await _call(client, "GET", "/users/me"))["data"]
        resp = await client.post(
            f"{API_BASE}/acts/{actor}/runs", params=_PROBE_LIMITS, json=[]
        )
        if resp.status_code == 201:
            run_id = (resp.json().get("data") or {}).get("id")
            logger.warning(f"Apify plan probe started run {run_id}; aborting it")
            if run_id:
                try:
                    await _call(client, "POST", f"/actor-runs/{run_id}/abort")
                except (ApifyError, httpx.HTTPError) as e:
                    logger.warning(f"Apify abort of probe run {run_id} failed: {e}")
        elif resp.status_code != 400:
            raise _api_error(resp)
    return data.get("username") or "?"


def listing_for(key: str):
    """The pipeline listing of preset `key`: one actor run, at most MAX_RESULTS results. It
    leaves the pipeline's client unused: the Apify API needs the key in a header and a read
    timeout longer than one status request."""
    preset = PRESETS[key]

    async def listing(client: httpx.AsyncClient, search: Search, limit: int) -> list:
        limit = min(limit, MAX_RESULTS)
        token = _token()
        try:
            # A status request is held open for _WAIT_STEP seconds, so the read timeout must exceed it.
            async with _client(token, _WAIT_STEP + 30) as api:
                items = await _run_actor(
                    api,
                    preset.actor,
                    preset.build_input(search, limit),
                    limit,
                    charge_cap_usd(preset, limit),
                )
        except ApifyError:
            raise
        except Exception as e:
            # httpx errors can echo the request; ApifyError text is ours and key-free.
            raise ApifyError(type(e).__name__) from e
        return [preset.parse(raw) for raw in items]

    return listing
