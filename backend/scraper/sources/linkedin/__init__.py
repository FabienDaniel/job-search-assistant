"""LinkedIn, read through the account's own browser session.

- `personal`: the LinkedIn Personal search mode (the recommended and top-applicant collections).
- `extension`: no search run. `enrich` reads the jobs the browser extension pushed.
- `lookup`: the employer links of stored LinkedIn jobs, read with the mock account.
- `session`: signs the main or mock account in (`python -m backend.refresh_linkedin_session`).
- `browser`: the session cookies, the browser and sign-in all of them share.
"""
