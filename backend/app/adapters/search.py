from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Dict, List, Tuple
import httpx

from app.config import settings


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    provider: str


_LAST_SEARXNG_HEALTH: Dict[str, object] = {"state": "unknown", "detail": "", "ts": 0.0}


class SearXNGAdapter:
    name = "searxng"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def is_reachable(self) -> bool:
        """Fast reachability check via /config (does not burn upstream search engine quotas)."""
        if not self.base_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.get(f"{self.base_url}/config")
                if r.status_code == 200:
                    return True
                r2 = await client.get(f"{self.base_url}/")
                return r2.status_code == 200
        except Exception:
            return False

    async def search_with_status(self, query: str, max_results: int = 8) -> Tuple[List[SearchResult], str]:
        """Returns (results, status_note) where status_note is ok | rate_limited | offline."""
        if not self.base_url:
            return [], "offline"
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                r = await client.get(
                    f"{self.base_url}/search",
                    params={"q": query, "format": "json", "language": "en"},
                )
                if r.status_code != 200:
                    _LAST_SEARXNG_HEALTH.update({"state": "rate_limited", "detail": f"HTTP {r.status_code}", "ts": time.time()})
                    return [], "rate_limited"
                data = r.json()
                raw_results = data.get("results") or []
                unresponsive = data.get("unresponsive_engines") or []
                results: List[SearchResult] = []
                for item in raw_results[:max_results]:
                    url = item.get("url") or ""
                    if not url.startswith("http"):
                        continue
                    results.append(
                        SearchResult(
                            title=str(item.get("title") or "")[:300],
                            url=url,
                            snippet=str(item.get("content") or "")[:500],
                            provider=self.name,
                        )
                    )
                if results:
                    _LAST_SEARXNG_HEALTH.update({"state": "healthy", "detail": f"{len(results)} results", "ts": time.time()})
                    return results, "ok"
                if unresponsive:
                    eng_names = ", ".join(str(x[0]) for x in unresponsive[:4] if x)
                    _LAST_SEARXNG_HEALTH.update({
                        "state": "rate_limited",
                        "detail": f"Upstream engines temporarily throttled: {eng_names}",
                        "ts": time.time(),
                    })
                    return [], "rate_limited"
                _LAST_SEARXNG_HEALTH.update({"state": "healthy", "detail": "0 hits for query", "ts": time.time()})
                return [], "ok"
        except Exception as exc:
            _LAST_SEARXNG_HEALTH.update({"state": "offline", "detail": type(exc).__name__, "ts": time.time()})
            return [], "offline"

    async def search(self, query: str, max_results: int = 8) -> List[SearchResult]:
        res, _status = await self.search_with_status(query, max_results=max_results)
        return res


class SerperAdapter:
    name = "serper"

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def search(self, query: str, max_results: int = 8) -> List[SearchResult]:
        if not self.api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": self.api_key, "Content-Type": "application/json"},
                    json={"q": query, "num": max_results},
                )
                if r.status_code != 200:
                    return []
                data = r.json()
                results: List[SearchResult] = []
                for item in (data.get("organic") or [])[:max_results]:
                    url = item.get("link") or ""
                    if not url.startswith("http"):
                        continue
                    results.append(
                        SearchResult(
                            title=str(item.get("title") or "")[:300],
                            url=url,
                            snippet=str(item.get("snippet") or "")[:500],
                            provider=self.name,
                        )
                    )
                return results
        except Exception:
            return []


async def check_searxng_reachable() -> bool:
    if not settings.searxng_url:
        return False
    return await SearXNGAdapter(settings.searxng_url).is_reachable()


def get_searxng_health() -> Dict[str, object]:
    return dict(_LAST_SEARXNG_HEALTH)


async def run_search_with_status(query: str, max_results: int | None = None) -> Tuple[List[SearchResult], str]:
    limit = max_results or settings.search_max_results
    if settings.searxng_url:
        sx = SearXNGAdapter(settings.searxng_url)
        res, status = await sx.search_with_status(query, limit)
        if res:
            return res, "ok"
        if settings.serper_api_key:
            sp_res = await SerperAdapter(settings.serper_api_key).search(query, limit)
            return sp_res, "ok" if sp_res else status
        return [], status
    if settings.serper_api_key:
        sp_res = await SerperAdapter(settings.serper_api_key).search(query, limit)
        return sp_res, "ok" if sp_res else "empty"
    return [], "offline"


async def run_search(query: str, max_results: int | None = None) -> List[SearchResult]:
    res, _st = await run_search_with_status(query, max_results=max_results)
    return res
