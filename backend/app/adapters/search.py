from __future__ import annotations

from dataclasses import dataclass
import ssl
from typing import List
import httpx

from app.config import settings


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    provider: str


class SearXNGAdapter:
    name = "searxng"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def is_reachable(self) -> bool:
        if not self.base_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                r = await client.get(f"{self.base_url}/search", params={"q": "test", "format": "json"})
                return r.status_code == 200
        except Exception:
            return False

    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        if not self.base_url:
            return []
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(
                    f"{self.base_url}/search",
                    params={"q": query, "format": "json", "language": "en"},
                )
                if r.status_code != 200:
                    return []
                data = r.json()
                results: List[SearchResult] = []
                for item in (data.get("results") or [])[:max_results]:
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
                return results
        except Exception:
            return []


class SerperAdapter:
    name = "serper"

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        if not self.api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=ssl.create_default_context()) as client:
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


async def run_search(query: str, max_results: int | None = None) -> List[SearchResult]:
    limit = max_results or settings.search_max_results
    if settings.searxng_url:
        sx = SearXNGAdapter(settings.searxng_url)
        res = await sx.search(query, limit)
        if res:
            return res
    if settings.serper_api_key:
        sp = SerperAdapter(settings.serper_api_key)
        return await sp.search(query, limit)
    return []
