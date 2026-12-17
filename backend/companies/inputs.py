"""Checks on company fields a client sends, and the error answers they give."""


class _CompanyInputError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def response(self):
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=self.status,
            content={"detail": self.code, "message": self.message},
        )


def _checked_resume_ids(db, value, stored=()) -> list:
    """QA F10 / T4-01: `selected_resume_ids` holds "persona" and ids of the caller's own
    base résumés only (the Resume query is account-scoped, so another account's id is not
    found). Anything else is a 422 `invalid_resume_ids`, nothing written. An id the row
    already holds that is no longer valid (the résumé was deleted since) is dropped
    silently instead, so editing an older company never gets stuck on it."""
    import uuid as _uuid

    from backend.analyzer.cv_scorer import _PERSONA_KEY as PERSONA_ID
    from backend.models.db import Resume

    bad_shape = _CompanyInputError(
        422,
        "invalid_resume_ids",
        "selected_resume_ids must be a list of your base résumé ids",
    )
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise bad_shape
    parsed = {}
    for v in value:
        if v == PERSONA_ID:
            continue
        try:
            parsed[v] = _uuid.UUID(v)
        except ValueError:
            parsed[v] = None
    wanted = [u for u in parsed.values() if u is not None]
    own = (
        {
            str(r)
            for (r,) in db.query(Resume.id)
            .filter(Resume.id.in_(wanted), Resume.is_base == True)
            .all()
        }
        if wanted
        else set()
    )  # noqa: E712 (scoped)
    stored = {str(s) for s in (stored or [])}
    out, invalid = [], []
    for v in value:
        if v == PERSONA_ID or (parsed.get(v) is not None and str(parsed[v]) in own):
            out.append(v)
        elif v in stored:
            continue  # stale id already on the row: dropped
        else:
            invalid.append(v)
    if invalid:
        raise _CompanyInputError(
            422,
            "invalid_resume_ids",
            f"Not one of your base résumés: {', '.join(invalid[:5])}",
        )
    return out


def _name_taken(name: str) -> _CompanyInputError:
    return _CompanyInputError(
        409, "name_taken", f"You already have a company named {name}."
    )
