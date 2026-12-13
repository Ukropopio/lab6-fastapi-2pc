"""Shared FastAPI authentication helpers for service-to-service endpoints."""
import secrets
from typing import Optional
from fastapi import Header, HTTPException, status
from services.common.config import INTERNAL_API_TOKEN


def require_internal_token(x_internal_token: Optional[str] = Header(default=None, alias="X-Internal-Token")) -> None:
    # In isolated local Docker networking an empty token is permitted. In AWS,
    # set INTERNAL_API_TOKEN and additionally restrict traffic with Security Groups.
    if INTERNAL_API_TOKEN and not secrets.compare_digest(x_internal_token or "", INTERNAL_API_TOKEN):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"error": "forbidden"})


def internal_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if INTERNAL_API_TOKEN:
        headers["X-Internal-Token"] = INTERNAL_API_TOKEN
    return headers
