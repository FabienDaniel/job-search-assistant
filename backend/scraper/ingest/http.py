"""The HTTP client the pipeline gives each board."""

import httpx

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36"
)


def http_client(mounts=None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(30),
        follow_redirects=True,
        mounts=mounts,
        headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
    )
