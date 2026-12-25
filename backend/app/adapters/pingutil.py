from __future__ import annotations

import ssl
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import httpx

from app.config import settings

# In-memory cooldown when Pingutil returns HTTP 429 / quota_exceeded
_RATE_LIMIT_UNTIL: float = 0.0
_CACHE: Dict[str, tuple[dict, float]] = {}  # email -> (payload, ts)
_CACHE_TTL_SECONDS = 3600


@dataclass
class PingutilResult:
    ok: bool
    status: str = "unknown"  # valid | invalid | risky | unknown
    reason: str = ""
    score: Optional[int] = None
    did_you_mean: Optional[str] = None
    checks: Dict[str, Any] = field(default_factory=dict)
    mx_host: str = ""
    smtp: Dict[str, Any] = field(default_factory=dict)
    cached: bool = False
    checked_at: str = ""
    error: str = ""  # missing_api_key | rate_limited | auth_error | network_error | http_error
    error_message: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)


def _parse_payload(data: Dict[str, Any]) -> PingutilResult:
    status = str(data.get("status") or "unknown").lower().strip()
    if status not in ("valid", "invalid", "risky", "unknown"):
        status = "unknown"
    score_val = data.get("score")
    try:
        score = int(score_val) if score_val is not None else None
    except Exception:
        score = None
    return PingutilResult(
        ok=True,
        status=status,
        reason=str(data.get("reason") or ""),
        score=score,
        did_you_mean=data.get("did_you_mean") or None,
        checks=dict(data.get("checks") or {}),
        mx_host=str(data.get("mx_host") or ""),
        smtp=dict(data.get("smtp") or {}),
        cached=bool(data.get("cached")),
        checked_at=str(data.get("checked_at") or ""),
        raw=data,
    )


async def verify_with_pingutil(email: str) -> Optional[PingutilResult]:
    """Call POST https://pingutil.com/v1/verify with Bearer PINGUTIL_API_KEY. Never hardcodes secrets."""
    global _RATE_LIMIT_UNTIL
    api_key = (settings.pingutil_api_key or "").strip()
    if not api_key:
        return None

    addr = (email or "").strip().lower()
    if not addr:
        return None

    now = time.time()
    # Respect active rate-limit cooldown without hammering the API
    if now < _RATE_LIMIT_UNTIL:
        wait_s = int(_RATE_LIMIT_UNTIL - now)
        return PingutilResult(
            ok=False,
            error="rate_limited",
            error_message=f"Pingutil cooldown active ({wait_s}s remaining after rate limit).",
        )

    # Return short-lived local cache to avoid duplicate quota spend
    cached = _CACHE.get(addr)
    if cached and (now - cached[1]) < _CACHE_TTL_SECONDS:
        parsed = _parse_payload(cached[0])
        parsed.cached = True
        return parsed

    url = (settings.pingutil_base_url or "https://pingutil.com/v1/verify").strip()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": settings.crawl_user_agent,
    }

    try:
        async with httpx.AsyncClient(
            timeout=max(4, settings.pingutil_timeout_seconds),
            verify=ssl.create_default_context(),
        ) as client:
            resp = await client.post(url, headers=headers, json={"email": addr})
    except Exception as exc:
        return PingutilResult(
            ok=False,
            error="network_error",
            error_message=f"Pingutil request failed: {type(exc).__name__}",
        )

    if resp.status_code == 200:
        try:
            data = resp.json()
        except Exception:
            return PingutilResult(ok=False, error="http_error", error_message="Invalid JSON from Pingutil")
        if isinstance(data, dict):
            _CACHE[addr] = (data, time.time())
            return _parse_payload(data)
        return PingutilResult(ok=False, error="http_error", error_message="Unexpected Pingutil response shape")

    # Structured error handling (quota/rate limit, auth, invalid input)
    err_body: Dict[str, Any] = {}
    try:
        parsed_err = resp.json()
        if isinstance(parsed_err, dict):
            err_body = parsed_err
    except Exception:
        pass

    err_msg = str(err_body.get("message") or err_body.get("error") or f"HTTP {resp.status_code}")
    if resp.status_code == 429 or str(err_body.get("error") or "") == "quota_exceeded":
        retry_s = int(err_body.get("retry_after_seconds") or 60)
        _RATE_LIMIT_UNTIL = time.time() + min(max(retry_s, 30), 3600)
        return PingutilResult(ok=False, error="rate_limited", error_message=err_msg, raw=err_body)
    if resp.status_code in (401, 403):
        return PingutilResult(ok=False, error="auth_error", error_message=err_msg, raw=err_body)
    return PingutilResult(ok=False, error="http_error", error_message=err_msg, raw=err_body)


def is_pingutil_configured() -> bool:
    return bool((settings.pingutil_api_key or "").strip())


def clear_pingutil_state() -> None:
    """Helper for unit tests."""
    global _RATE_LIMIT_UNTIL
    _RATE_LIMIT_UNTIL = 0.0
    _CACHE.clear()
