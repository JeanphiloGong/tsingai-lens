"""HTTP authorization for training-data operations."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from http_api.authentication import CurrentUser
from infra.identity import client as identity
from infra.identity.client import (
    IdentityUnavailableError,
    SESSION_COOKIE_NAME,
    SessionNotFoundError,
)


async def require_training_data_reader(
    request: Request, user: CurrentUser
) -> dict[str, str]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    try:
        allowed = await identity.Client.check(token, "training_data.read")
    except SessionNotFoundError as exc:
        raise HTTPException(401, detail={"code": "authentication_required"}) from exc
    except IdentityUnavailableError as exc:
        raise HTTPException(503, detail={"code": "identity_unavailable"}) from exc
    if not allowed:
        raise HTTPException(403, detail={"code": "permission_denied"})
    return user


TrainingDataReader = Annotated[
    dict[str, str], Depends(require_training_data_reader)
]


async def require_training_data_exporter(
    request: Request, user: CurrentUser
) -> dict[str, str]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    try:
        allowed = await identity.Client.check(token, "training_data.export")
    except SessionNotFoundError as exc:
        raise HTTPException(401, detail={"code": "authentication_required"}) from exc
    except IdentityUnavailableError as exc:
        raise HTTPException(503, detail={"code": "identity_unavailable"}) from exc
    if not allowed:
        raise HTTPException(403, detail={"code": "permission_denied"})
    return user


TrainingDataExporter = Annotated[
    dict[str, str], Depends(require_training_data_exporter)
]
