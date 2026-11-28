from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(
    response: Response, db: Annotated[AsyncSession, Depends(get_db)]
) -> dict[str, str]:
    try:
        version = await db.scalar(text("SELECT postgis_version()"))
    except (OSError, SQLAlchemyError):
        # OSError: can't reach the DB at all (refused, DNS, timeout).
        # SQLAlchemyError: reached it but the query failed (bad password, no postgis...).
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "error", "detail": "database unavailable"}
    return {"status": "ok", "postgis_version": str(version)}
