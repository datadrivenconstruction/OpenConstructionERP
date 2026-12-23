"""Read and change the upload limits."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core import upload_limits
from app.dependencies import RequireRole, get_current_user_payload

router = APIRouter(tags=["upload-limits"])


class UploadLimitResponse(BaseModel):
    key: upload_limits.LimitKey
    limit_bytes: int
    default_bytes: int
    min_bytes: int
    max_bytes: int


class UploadLimitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit_bytes: int = Field(..., strict=True)


def _response() -> list[UploadLimitResponse]:
    return [
        UploadLimitResponse(
            key=key,
            limit_bytes=value,
            default_bytes=upload_limits.LIMITS[key].default_bytes,
            min_bytes=upload_limits.LIMITS[key].min_bytes,
            max_bytes=upload_limits.upper_bound(),
        )
        for key, value in upload_limits.read_limits().items()
    ]


@router.get(
    "/upload-limits/",
    response_model=list[UploadLimitResponse],
    dependencies=[Depends(get_current_user_payload)],
)
async def get_upload_limits() -> list[UploadLimitResponse]:
    return _response()


@router.put(
    "/upload-limits/{key}/",
    response_model=list[UploadLimitResponse],
    dependencies=[Depends(RequireRole("admin"))],
)
async def put_upload_limit(key: upload_limits.LimitKey, body: UploadLimitUpdate) -> list[UploadLimitResponse]:
    try:
        upload_limits.write_limit(key, body.limit_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _response()
